"""Run blocking functions off the UI thread and deliver results via Qt signals (spec §18: never freeze).

Milestone 1 uses this for FFmpeg probing and project I/O. Later milestones add the persistent JobManager
(downloads, renders, transcription) and bridge its events through the same mechanism.
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

log = logging.getLogger(__name__)


class _Signals(QObject):
    finished = Signal(object)
    failed = Signal(object, str)  # exception, traceback text


class FunctionWorker(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self) -> None:  # executed in a pool thread
        try:
            result = self.fn()
        except Exception as exc:
            tb = traceback.format_exc()
            log.error("Background task failed: %s", tb)
            self._emit(self.signals.failed, exc, tb)
        else:
            self._emit(self.signals.finished, result)

    @staticmethod
    def _emit(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:  # the application is shutting down and the receiver is gone
            log.debug("Background task finished after shutdown; result dropped")


_active: set[FunctionWorker] = set()


def run_in_background(
    fn: Callable[[], Any],
    on_done: Callable[[Any], None] | None = None,
    on_error: Callable[[Exception, str], None] | None = None,
    owner: QObject | None = None,
) -> FunctionWorker:
    """Run ``fn`` in the thread pool; callbacks run on the UI thread.

    If ``owner`` (usually the calling widget) has been destroyed when the result arrives, the callbacks
    are skipped instead of touching deleted Qt objects.
    """
    worker = FunctionWorker(fn)
    worker.setAutoDelete(False)
    _active.add(worker)

    def _alive() -> bool:
        return owner is None or shiboken6.isValid(owner)

    def _done(result):
        _active.discard(worker)
        if on_done and _alive():
            on_done(result)

    def _fail(exc, tb):
        _active.discard(worker)
        if on_error and _alive():
            on_error(exc, tb)

    worker.signals.finished.connect(_done)
    worker.signals.failed.connect(_fail)
    QThreadPool.globalInstance().start(worker)
    return worker
