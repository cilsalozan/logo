"""``DocumentaryStudio --self-check [report.json]``: verifies that an installed/packaged build works.

Runs without touching the user's data: everything happens in a temporary folder. Checks that all modules
import, the database layer works, the UI can be built (offscreen), FFmpeg is found and can encode, the media
pipeline can probe and thumbnail a generated clip, and a secure credential store is available.
Exit code 0 = all required checks passed. Used by the Windows CI build and available for support.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import traceback
from pathlib import Path


def run(
    report_path: str | None = None,
    speech_file: str | None = None,
    speech_text: str | None = None,
    speech_model: str = "tiny",
) -> int:
    results: dict[str, dict] = {}

    def check(name: str, required: bool = True):
        def deco(fn):
            try:
                detail = fn()
                results[name] = {"ok": True, "required": required, "detail": detail}
            except Exception as exc:
                results[name] = {
                    "ok": False,
                    "required": required,
                    "detail": f"{type(exc).__name__}: {exc}",
                    "trace": traceback.format_exc()[-2000:],
                }
            return fn

        return deco

    tmp = Path(tempfile.mkdtemp(prefix="docstudio-selfcheck-"))
    os.environ["DOCSTUDIO_HOME"] = str(tmp / "home")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from documentary_studio import __version__

    @check("imports")
    def _imports():
        import documentary_studio.media.providers
        import documentary_studio.media.service
        import documentary_studio.research.service
        import documentary_studio.script.service
        import documentary_studio.ui.main_window  # noqa: F401

        return "ok"

    @check("ffmpeg")
    def _ffmpeg():
        from documentary_studio.system.ffmpeg import probe_ffmpeg

        info = probe_ffmpeg()
        if not info.ok:
            raise RuntimeError("; ".join(info.problems) or "FFmpeg not usable")
        return {"ffmpeg": str(info.ffmpeg), "version": info.version, "nvenc": info.nvenc_h264}

    @check("keyring", required=False)
    def _keyring():
        import keyring

        backend = keyring.get_keyring()
        name = f"{type(backend).__module__}.{type(backend).__name__}"
        if "fail" in name.lower() or "null" in name.lower():
            raise RuntimeError(f"No secure credential store ({name})")
        return name

    @check("project_and_media")
    def _project():
        import subprocess

        from documentary_studio.ai.secrets import MemorySecretStore
        from documentary_studio.context import AppContext
        from documentary_studio.projects.schemas import ProjectCreate
        from documentary_studio.system.ffmpeg import find_executable

        ctx = AppContext.create(secrets=MemorySecretStore())
        try:
            pid = ctx.projects.create_project(ProjectCreate(title="Self check", topic="Self check")).id
            ctx.scripts.apply_text(pid, "## One\nA short test scene about the Moon.\n")
            ffmpeg = find_executable("ffmpeg")
            clip = tmp / "clip.mp4"
            subprocess.run(
                [
                    str(ffmpeg),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=d=2:s=320x180:r=25",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(clip),
                ],
                check=True,
                capture_output=True,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
            scene = ctx.scripts.get_script(pid).scenes[0]
            asset = ctx.media.import_local(pid, [clip], "own", scene_id=scene.id)[0]
            if asset.kind != "video" or not asset.thumbnail or not asset.duration_s:
                raise RuntimeError(f"media probe incomplete: {asset.kind} {asset.thumbnail} {asset.duration_s}")
            return {"scenes": 1, "asset_duration_s": asset.duration_s}
        finally:
            ctx.shutdown()

    @check("research_online", required=False)
    def _research_online():
        # Real requests to Wikipedia (no API key involved): with the app's default identification, and with a
        # contact address as Wikimedia's User-Agent policy asks.
        from documentary_studio.research import wikipedia
        from documentary_studio.research.http import HttpClient

        out = {}
        for label, contact in (("default", None), ("with_contact", "selfcheck@example.com")):
            http = HttpClient(contact=contact)
            try:
                found = wikipedia.search(http, "Artemis program", "en", limit=3)
                art = wikipedia.fetch_article(http, found[0].title, "en") if found else None
                out[label] = f"ok ({len(art.text) if art else 0} chars)"
            except Exception as exc:
                out[label] = f"failed: {exc}"
            finally:
                http.close()
            out[f"{label}_user_agent"] = http.user_agent
        if not any(v.startswith("ok") for k, v in out.items() if not k.endswith("user_agent")):
            raise RuntimeError(str(out))
        return out

    @check("speech_runtime")
    def _speech_runtime():
        import ctranslate2
        import faster_whisper
        from faster_whisper.vad import get_vad_model

        get_vad_model()  # loads the bundled Silero VAD with onnxruntime
        return {
            "faster_whisper": faster_whisper.__version__,
            "ctranslate2": ctranslate2.__version__,
            "cpu_compute_types": sorted(ctranslate2.get_supported_compute_types("cpu")),
            "cuda_devices": ctranslate2.get_cuda_device_count(),
        }

    if speech_file:

        @check("speech_recognition")
        def _speech():
            import time

            from documentary_studio.editing.align import align_sentences, scene_sentences
            from documentary_studio.editing.transcribe import FasterWhisperTranscriber, extract_audio
            from documentary_studio.system.ffmpeg import find_executable

            models = tmp / "models"
            tr = FasterWhisperTranscriber(models, speech_model, "auto")
            wav = extract_audio(find_executable("ffmpeg"), Path(speech_file), tmp / "speech.wav")
            t0 = time.perf_counter()
            transcript = tr.transcribe(wav, "en", "")
            secs = time.perf_counter() - t0
            out = {
                "model": speech_model,
                "device": transcript.device,
                "audio_s": round(transcript.duration, 1),
                "seconds": round(secs, 1),
                "words": len(transcript.words),
                "text": transcript.text[:400],
            }
            if speech_text:
                timings = align_sentences(transcript.words, scene_sentences("x", speech_text))
                found = sum(1 for t in timings if t.status != "missing")
                out["sentences_aligned"] = f"{found}/{len(timings)}"
                out["timings"] = [(t.start, t.end, t.status) for t in timings]
                if found < max(1, round(len(timings) * 0.6)):
                    raise RuntimeError(f"only {found} of {len(timings)} sentences were recognised: {out}")
            elif not transcript.words:
                raise RuntimeError("no words recognised")
            return out

    @check("ui")
    def _ui():
        from PySide6.QtWidgets import QApplication

        from documentary_studio.ai.secrets import MemorySecretStore
        from documentary_studio.context import AppContext
        from documentary_studio.ui.main_window import NAV, MainWindow
        from documentary_studio.ui.state import AppState
        from documentary_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(STYLESHEET)
        ctx = AppContext.create(secrets=MemorySecretStore())
        try:
            w = MainWindow(AppState(ctx))
            w.show()
            for i in range(len(NAV)):
                w.nav.setCurrentRow(i)
                app.processEvents()
            w.close()
            return {"platform": app.platformName(), "pages": len(NAV)}
        finally:
            ctx.shutdown()

    ok = all(r["ok"] for r in results.values() if r["required"])
    report = {
        "version": __version__,
        "python": sys.version.split()[0],
        "os": platform.platform(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "passed": ok,
        "checks": results,
    }
    text = json.dumps(report, indent=2)
    if report_path:
        Path(report_path).write_text(text, encoding="utf-8")
    try:
        print(text)
    except (OSError, AttributeError):  # windowed builds have no console
        pass
    return 0 if ok else 1
