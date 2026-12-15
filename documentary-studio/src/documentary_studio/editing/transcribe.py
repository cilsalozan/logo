"""Speech-to-text with word timestamps (faster-whisper), fully local.

* The recording is never touched: FFmpeg writes a 16 kHz mono WAV *copy* into ``Project_Data/cache/audio``.
* Models are downloaded once into ``<app data>/models/whisper/<name>`` (or the user points to a folder).
* GPU (CUDA) is used when its libraries are present; otherwise the CPU (int8) is used automatically.
"""

from __future__ import annotations

import logging
import re
import subprocess
import threading
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from documentary_studio.core.errors import DocumentaryStudioError, ValidationError

log = logging.getLogger(__name__)

# name → (approximate download size, what it is good for)
MODELS: dict[str, tuple[str, str]] = {
    "tiny": ("75 MB", "fastest, rough; only for quick tests"),
    "base": ("145 MB", "fast; fine for clear English"),
    "small": ("480 MB", "recommended on CPU; good for English and Turkish"),
    "medium": ("1.5 GB", "more accurate; slow without a GPU"),
    "large-v3-turbo": ("1.6 GB", "best quality; use with an NVIDIA GPU"),
}
SAMPLE_RATE = 16000


class TranscriptionCancelled(DocumentaryStudioError):
    pass


class Word(BaseModel):
    text: str
    start: float  # seconds in the source file
    end: float
    prob: float = 1.0


class Transcript(BaseModel):
    language: str
    duration: float
    model: str
    device: str = ""
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text.strip() for w in self.words)


ProgressFn = Callable[[float, str], None]  # fraction 0..1, status text


class Transcriber(Protocol):
    name: str

    def transcribe(
        self,
        audio_wav: Path,
        language: str | None,
        prompt: str,
        progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
    ) -> Transcript: ...


def extract_audio(ffmpeg: Path, src: Path, dst: Path) -> Path:
    """16 kHz mono PCM WAV copy of the recording's audio (the original stays untouched)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp.wav")
    cmd = [str(ffmpeg), "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE)]
    cmd += ["-c:a", "pcm_s16le", str(tmp)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=3600, creationflags=_no_window())
    except subprocess.CalledProcessError as exc:
        tmp.unlink(missing_ok=True)
        err = (exc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["unknown error"]
        raise ValidationError(f"Could not read the audio of {src.name}: {err[0]}") from exc
    tmp.replace(dst)
    return dst


def read_wav(path: Path):
    import numpy as np

    with wave.open(str(path), "rb") as w:
        if w.getframerate() != SAMPLE_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValidationError("Unexpected audio format for transcription.")
        data = w.readframes(w.getnframes())
    return np.frombuffer(data, dtype=np.int16).astype("float32") / 32768.0


def glossary_prompt(texts: list[str], limit: int = 220) -> str:
    """Proper names from the script (helps Whisper spell 'Artemis', 'Orion', 'Kennedy' correctly)."""
    seen: list[str] = []
    for t in texts:
        for m in re.findall(r"\b[A-ZÇĞİÖŞÜ][\w'’-]{2,}(?:\s+[A-ZÇĞİÖŞÜ][\w'’-]{2,})*", t or ""):
            if m not in seen:
                seen.append(m)
    out = ", ".join(seen)
    return out[:limit].rsplit(",", 1)[0] if len(out) > limit else out


def _no_window() -> int:
    import sys

    return 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: no console flash on Windows


def model_dir(models_root: Path, name: str) -> Path:
    return models_root / name


def model_ready(models_root: Path, name: str) -> bool:
    return (model_dir(models_root, name) / "model.bin").is_file()


def download_model(models_root: Path, name: str) -> Path:
    """Download a faster-whisper model once (from Hugging Face). Raises a readable error when offline."""
    if name not in MODELS:
        raise ValidationError(f"Unknown speech model '{name}'.")
    target = model_dir(models_root, name)
    if model_ready(models_root, name):
        return target
    try:
        from faster_whisper.utils import download_model as fw_download
    except ImportError as exc:  # pragma: no cover - packaging problem
        raise ValidationError("Speech recognition is not installed in this build.") from exc
    target.mkdir(parents=True, exist_ok=True)
    try:
        fw_download(name, output_dir=str(target))
    except Exception as exc:
        raise ValidationError(
            f"Could not download the speech model '{name}' ({MODELS[name][0]}). Check the internet connection "
            f"and try again. Details: {exc}"
        ) from exc
    if not model_ready(models_root, name):
        raise ValidationError(f"The speech model '{name}' was not downloaded completely. Please try again.")
    return target


def cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class FasterWhisperTranscriber:
    """faster-whisper backend. The model is loaded on first use and kept for the next recordings."""

    def __init__(self, models_root: Path, model: str = "small", device: str = "auto") -> None:
        self.models_root = models_root
        self.model_name = model
        self.device_pref = device
        self.name = f"faster-whisper {model}"
        self._model = None
        self._device = ""
        self._lock = threading.Lock()

    def _load(self, progress: ProgressFn | None):
        if self._model is not None:
            return self._model
        if not model_ready(self.models_root, self.model_name):
            if progress:
                size = MODELS.get(self.model_name, ("?", ""))[0]
                progress(0.0, f"Downloading the speech model '{self.model_name}' ({size}, only once)…")
            download_model(self.models_root, self.model_name)
        from faster_whisper import WhisperModel

        path = str(model_dir(self.models_root, self.model_name))
        want_gpu = self.device_pref == "cuda" or (self.device_pref == "auto" and cuda_available())
        if want_gpu:
            try:
                self._model = WhisperModel(path, device="cuda", compute_type="int8_float16")
                self._device = "GPU (CUDA)"
                return self._model
            except Exception as exc:  # missing cuBLAS/cuDNN etc.
                log.warning("CUDA not usable for transcription, using the CPU: %s", exc)
        self._model = WhisperModel(path, device="cpu", compute_type="int8")
        self._device = "CPU"
        return self._model

    def transcribe(
        self,
        audio_wav: Path,
        language: str | None,
        prompt: str,
        progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
    ) -> Transcript:
        with self._lock:
            model = self._load(progress)
            audio = read_wav(audio_wav)
            try:
                return self._run(model, audio, language, prompt, progress, cancel)
            except TranscriptionCancelled:
                raise
            except Exception as exc:
                if self._device.startswith("GPU"):
                    # cuDNN problems often only show up at the first inference: retry once on the CPU
                    log.warning("GPU transcription failed, retrying on the CPU: %s", exc)
                    from faster_whisper import WhisperModel

                    path = str(model_dir(self.models_root, self.model_name))
                    self._model = WhisperModel(path, device="cpu", compute_type="int8")
                    self._device = "CPU"
                    return self._run(self._model, audio, language, prompt, progress, cancel)
                raise

    def _run(self, model, audio, language, prompt, progress, cancel) -> Transcript:
        duration = len(audio) / SAMPLE_RATE
        if progress:
            progress(0.0, f"Transcribing on the {self._device} with '{self.model_name}'…")
        segments, info = model.transcribe(
            audio,
            language=language or None,
            word_timestamps=True,
            vad_filter=True,
            initial_prompt=prompt or None,
            condition_on_previous_text=False,  # avoids repeated-text hallucinations on long recordings
            beam_size=5,
        )
        words: list[Word] = []
        for seg in segments:
            if cancel is not None and cancel.is_set():
                raise TranscriptionCancelled("Transcription stopped.")
            for w in seg.words or []:
                if w.word.strip():
                    words.append(Word(text=w.word.strip(), start=float(w.start), end=float(w.end), prob=w.probability))
            if progress and duration:
                progress(min(0.99, seg.end / duration), f"Transcribing… {int(seg.end)} of {int(duration)} s")
        return Transcript(
            language=info.language or (language or ""),
            duration=duration,
            model=self.model_name,
            device=self._device,
            words=words,
        )
