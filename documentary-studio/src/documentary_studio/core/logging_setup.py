"""Application logging: rotating file log + console, and an excepthook that never loses a crash."""

from __future__ import annotations

import logging
import logging.handlers
import sys
import traceback
from collections.abc import Callable
from pathlib import Path

LOG_FORMAT = "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"
_crash_callback: Callable[[str], None] | None = None


def setup_logging(log_dir: Path, level: int = logging.INFO) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "documentary_studio.log"
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        if getattr(h, "_docstudio", False):
            root.removeHandler(h)
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    file_handler._docstudio = True  # type: ignore[attr-defined]
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter(LOG_FORMAT))
    console._docstudio = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)
    root.addHandler(console)
    sys.excepthook = _excepthook
    return log_file


def set_crash_callback(cb: Callable[[str], None] | None) -> None:
    """The UI registers a callback to show unexpected errors in a dialog instead of dying silently."""
    global _crash_callback
    _crash_callback = cb


def _excepthook(exc_type, exc, tb) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    logging.getLogger("documentary_studio.crash").critical("Unhandled exception:\n%s", text)
    if _crash_callback is not None:
        try:
            _crash_callback(text)
        except Exception:  # pragma: no cover - last line of defence
            pass
