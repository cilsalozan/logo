"""Desktop entry point: ``python -m documentary_studio`` or the ``documentary-studio`` script."""

from __future__ import annotations

import logging
import sys

from documentary_studio import APP_NAME, __version__
from documentary_studio.config import AppPaths, default_root
from documentary_studio.core.logging_setup import setup_logging

log = logging.getLogger("documentary_studio")


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv)
    if "--self-check" in args:
        from documentary_studio.selfcheck import run

        def opt(name: str) -> str | None:
            if name in args and args.index(name) + 1 < len(args):
                return args[args.index(name) + 1]
            return None

        report = opt("--self-check")
        speech = opt("--speech-test")  # WAV/MP3 of a known text, for testing speech recognition end to end
        return run(
            report if report and not report.startswith("--") else None,
            speech_file=speech,
            speech_text=opt("--speech-text"),
            speech_model=opt("--speech-model") or "tiny",
        )
    if "--version" in args:
        print(f"{APP_NAME} {__version__}")
        return 0
    paths = AppPaths(default_root())
    paths.ensure()
    log_file = setup_logging(paths.logs_dir)
    log.info("Starting %s %s (Python %s)", APP_NAME, __version__, sys.version.split()[0])

    from PySide6.QtWidgets import QApplication, QMessageBox

    from documentary_studio.context import AppContext
    from documentary_studio.ui.main_window import MainWindow
    from documentary_studio.ui.state import AppState
    from documentary_studio.ui.theme import STYLESHEET

    app = QApplication(args)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)

    try:
        ctx = AppContext.create(paths.root)
    except Exception as exc:
        log.exception("Startup failed")
        QMessageBox.critical(None, APP_NAME, f"Documentary Studio could not start:\n{exc}\n\nLog: {log_file}")
        return 1

    state = AppState(ctx)
    window = MainWindow(state)
    window.show()

    last = ctx.settings.settings.last_project_id
    if last:
        try:
            state.open_project(last)
        except Exception:
            log.warning("Could not reopen last project %s", last, exc_info=True)

    code = app.exec()
    ctx.shutdown()
    log.info("Exited with code %s", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
