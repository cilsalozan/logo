"""Shared UI state: which project is open. Pages observe it instead of talking to each other."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from documentary_studio.context import AppContext


class AppState(QObject):
    project_opened = Signal(str)  # project id
    project_closed = Signal()
    project_changed = Signal(str)  # metadata/status changed
    request_page = Signal(str)  # a page asks the main window to show another page (nav key)

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.current_project_id: str | None = None

    def open_project(self, project_id: str) -> None:
        self.ctx.projects.open_project(project_id)  # raises user-facing errors
        if self.current_project_id and self.current_project_id != project_id:
            self.ctx.projects.close_project(self.current_project_id)
        self.current_project_id = project_id
        self.ctx.settings.update(last_project_id=project_id)
        self.project_opened.emit(project_id)

    def close_project(self) -> None:
        if self.current_project_id:
            self.ctx.projects.close_project(self.current_project_id)
        self.current_project_id = None
        self.project_closed.emit()

    def notify_changed(self) -> None:
        if self.current_project_id:
            self.project_changed.emit(self.current_project_id)
