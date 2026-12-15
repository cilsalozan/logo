from documentary_studio.ai.base import LLMProvider, LLMRequest, LLMResponse, ProviderHealth


class FakeProvider(LLMProvider):
    provider_type = "fake"
    model = "fake-model"

    def __init__(self, responder):
        self.responder = responder
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        data = self.responder(request)
        return LLMResponse(text="{}", data=data, model="fake")

    def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, message="ok")


class FakeCaptureBackend:
    """Stand-in for the Qt camera/microphone backend in UI tests: writes a short real clip on stop."""

    @staticmethod
    def create():
        import subprocess
        import time

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLabel

        from documentary_studio.ui.recording.capture import CameraFormat, CaptureBackend, DeviceInfo

        class _Fake(CaptureBackend):
            def __init__(self):
                super().__init__()
                self._rec = False
                self._path = None
                self._t0 = 0.0
                self.configured = None
                self._preview = None

            def cameras(self):
                return [DeviceInfo("cam-1", "Test Camera", True)]

            def microphones(self):
                return [DeviceInfo("mic-1", "Test Microphone", True)]

            def formats(self, camera_id):
                return [CameraFormat(3840, 2160, 30), CameraFormat(1920, 1080, 30), CameraFormat(1280, 720, 30)]

            def preview_widget(self):
                if self._preview is None:
                    self._preview = QLabel("fake preview")
                return self._preview

            def configure(self, camera_id, fmt, mic_id):
                self.configured = (camera_id, fmt, mic_id)

            def start(self, path):
                self._path = path
                self._t0 = time.monotonic()
                self._rec = True
                QTimer.singleShot(0, self.started.emit)

            def stop(self):
                ms = max(1000, self.position_ms())
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-loglevel",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "testsrc=d=1:s=160x90:r=25",
                        "-f",
                        "lavfi",
                        "-i",
                        "sine=d=1",
                        "-c:v",
                        "libx264",
                        "-c:a",
                        "aac",
                        "-shortest",
                        "-f",
                        "matroska",
                        str(self._path),
                    ],
                    check=True,
                )
                self._rec = False
                QTimer.singleShot(0, lambda: self.stopped.emit(ms))

            def position_ms(self):
                return int((time.monotonic() - self._t0) * 1000) if self._rec else 0

            @property
            def recording(self):
                return self._rec

        return _Fake()


class FakeTranscriber:
    """Stand-in for faster-whisper: 'hears' the text registered for a recording, spread evenly over its audio.

    ``spoken[recording_id] = "text"``; words inside ``[pause]`` markers add one second of silence.
    """

    name = "fake"

    def __init__(self) -> None:
        self.spoken: dict[str, str] = {}
        self.calls: list[tuple[str, str | None, str]] = []

    def transcribe(self, audio_wav, language, prompt, progress=None, cancel=None):
        import wave

        from documentary_studio.editing.transcribe import Transcript, Word

        with wave.open(str(audio_wav), "rb") as w:
            duration = w.getnframes() / w.getframerate()
        rid = audio_wav.stem
        self.calls.append((rid, language, prompt))
        tokens = self.spoken.get(rid, "").split()
        n_pauses = tokens.count("[pause]")
        n_words = max(1, len(tokens) - n_pauses)
        lead = 0.2
        step = max(0.05, (duration - lead - 0.2 - n_pauses * 1.0) / n_words)
        t, words = lead, []
        for tok in tokens:
            if tok == "[pause]":
                t += 1.0
                continue
            words.append(Word(text=tok, start=round(t, 3), end=round(t + step * 0.8, 3)))
            t += step
        if progress:
            progress(1.0, "done")
        return Transcript(language=language or "en", duration=duration, model="fake", device="CPU", words=words)
