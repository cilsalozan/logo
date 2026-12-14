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


def run(report_path: str | None = None) -> int:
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
