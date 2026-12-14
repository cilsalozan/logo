"""Base class for pages that need an open project, with a busy indicator and safe background tasks."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QStackedWidget, QVBoxLayout, QWidget

from documentary_studio.ui.state import AppState
from documentary_studio.ui.widgets.common import muted, set_enabled_why, show_error
from documentary_studio.ui.workers import run_in_background

log = logging.getLogger(__name__)


class ProjectPage(QWidget):
    title_text = ""

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self._busy_widgets: list[QWidget] = []
        self.is_busy = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 18)
        outer.setSpacing(10)
        head = QHBoxLayout()
        title = QLabel(self.title_text)
        title.setObjectName("PageTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.busy_label = muted("", wrap=False)
        self.busy_bar = QProgressBar()
        self.busy_bar.setFixedWidth(160)
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setTextVisible(False)
        self.busy_label.hide()
        self.busy_bar.hide()
        head.addWidget(self.busy_label)
        head.addWidget(self.busy_bar)
        outer.addLayout(head)
        self.summary = muted("")
        outer.addWidget(self.summary)

        self.stack = QStackedWidget()
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addWidget(muted("Open or create a project first (Projects page)."))
        el.addStretch(1)
        self.content = QWidget()
        self.stack.addWidget(empty)
        self.stack.addWidget(self.content)
        outer.addWidget(self.stack, 1)

        state.project_opened.connect(lambda _p: self._on_project())
        state.project_closed.connect(self._on_project)

    @property
    def pid(self) -> str | None:
        return self.state.current_project_id

    def _on_project(self) -> None:
        self.stack.setCurrentIndex(1 if self.pid else 0)
        if self.pid:
            self.reload()

    def reload(self) -> None:  # override
        pass

    def register_busy(self, *widgets: QWidget) -> None:
        self._busy_widgets.extend(widgets)

    def set_busy(self, text: str | None) -> None:
        on = bool(text)
        self.is_busy = on
        self.busy_label.setText(text or "")
        self.busy_label.setVisible(on)
        self.busy_bar.setVisible(on)
        for w in self._busy_widgets:
            set_enabled_why(w, not on, "wait until the current task has finished")
        if not on:
            self.update_actions()

    def update_actions(self) -> None:  # override: re-apply which buttons are usable (and why not)
        pass

    def run_task(
        self,
        text: str,
        fn: Callable[[], Any],
        on_done: Callable[[Any], None] | None = None,
        error_title: str = "Operation failed",
    ) -> None:
        self.set_busy(text)

        def done(result):
            self.set_busy(None)
            if on_done:
                on_done(result)

        def fail(exc, _tb):
            self.set_busy(None)
            show_error(self, error_title, exc)

        run_in_background(fn, done, fail, owner=self)

    def guarded(self, title: str, fn: Callable[[], Any]) -> Any:
        """Run a quick synchronous operation and show its error, if any."""
        try:
            return fn()
        except Exception as exc:
            log.exception(title)
            show_error(self, title, exc)
            return None
