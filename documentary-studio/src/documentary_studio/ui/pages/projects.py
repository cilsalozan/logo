"""Projects page: list, create, open, import, remove-from-list, and edit project metadata."""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import ValidationError
from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.projects.schemas import ProjectSummary, ProjectUpdate
from documentary_studio.ui.pages.new_project_dialog import NewProjectDialog
from documentary_studio.ui.state import AppState
from documentary_studio.ui.widgets.common import Card, muted, primary_button, set_enabled_why, show_error
from documentary_studio.ui.widgets.errors import format_validation_error
from documentary_studio.ui.widgets.project_form import ProjectForm

log = logging.getLogger(__name__)


def fmt_dt(dt) -> str:
    if dt is None:
        return "—"
    from datetime import UTC

    return dt.replace(tzinfo=UTC).astimezone().strftime("%Y-%m-%d %H:%M")


class ProjectsPage(QWidget):
    request_new_project = Signal()

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self._rows: list[ProjectSummary] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        title = QLabel("Projects")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        bar = QHBoxLayout()
        self.btn_new = primary_button("New project…")
        self.btn_open = QPushButton("Open")
        self.btn_import = QPushButton("Open project folder…")
        self.btn_reveal = QPushButton("Show in Explorer")
        self.btn_remove = QPushButton("Remove from list")
        self.btn_remove.setToolTip("Removes the project from this list only. No files are deleted.")
        for b in (self.btn_new, self.btn_open, self.btn_import, self.btn_reveal, self.btn_remove):
            bar.addWidget(b)
        bar.addStretch(1)
        root.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Title", "Last opened", "Location"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.doubleClicked.connect(lambda _i: self.open_selected())
        self.table.itemSelectionChanged.connect(self._update_buttons)
        body.addWidget(self.table, 3)

        self.editor = Card("Current project")
        self.editor_hint = muted("Open a project to edit its details.")
        self.editor.body.addWidget(self.editor_hint)
        self.form = ProjectForm()
        self.editor.body.addWidget(self.form)
        self.form_error = QLabel()
        self.form_error.setStyleSheet("color:#E05D5D;")
        self.form_error.setWordWrap(True)
        self.form_error.hide()
        self.editor.body.addWidget(self.form_error)
        eb = QHBoxLayout()
        self.btn_save = primary_button("Save changes")
        self.btn_revert = QPushButton("Revert")
        eb.addStretch(1)
        eb.addWidget(self.btn_revert)
        eb.addWidget(self.btn_save)
        self.editor.body.addLayout(eb)
        self.editor.body.addStretch(1)
        body.addWidget(self.editor, 2)
        root.addLayout(body, 1)

        self.btn_new.clicked.connect(self.request_new_project)
        self.btn_open.clicked.connect(self.open_selected)
        self.btn_import.clicked.connect(self.import_folder)
        self.btn_reveal.clicked.connect(self.reveal_selected)
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_save.clicked.connect(self.save_details)
        self.btn_revert.clicked.connect(self.load_details)
        state.project_opened.connect(lambda _pid: (self.refresh(), self.load_details()))
        state.project_closed.connect(self.load_details)
        self.refresh()
        self.load_details()

    # ------------------------------------------------------------------ list

    def refresh(self) -> None:
        self._rows = self.state.ctx.projects.list_projects()
        self.table.setRowCount(len(self._rows))
        for r, p in enumerate(self._rows):
            title = QTableWidgetItem(p.title + ("" if p.available else "  (folder missing)"))
            if not p.available:
                title.setForeground(Qt.GlobalColor.red)
            if p.id == self.state.current_project_id:
                f = title.font()
                f.setBold(True)
                title.setFont(f)
            self.table.setItem(r, 0, title)
            self.table.setItem(r, 1, QTableWidgetItem(fmt_dt(p.last_opened_at)))
            loc = QTableWidgetItem(p.path)
            loc.setToolTip(p.path)
            self.table.setItem(r, 2, loc)
        self._update_buttons()

    def selected(self) -> ProjectSummary | None:
        rows = self.table.selectionModel().selectedRows()
        return self._rows[rows[0].row()] if rows else None

    def _update_buttons(self) -> None:
        sel = self.selected()
        for b in (self.btn_open, self.btn_reveal, self.btn_remove):
            set_enabled_why(b, sel is not None, "select a project in the table first")

    # ------------------------------------------------------------------ actions

    def open_selected(self) -> None:
        sel = self.selected()
        if sel is None:
            return
        try:
            self.state.open_project(sel.id)
        except Exception as exc:
            log.exception("Opening project failed")
            show_error(self, "Cannot open project", exc)
            self.refresh()

    def import_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Select a Documentary Studio project folder", str(self.state.ctx.projects.projects_dir)
        )
        if not folder:
            return
        try:
            summary = self.state.ctx.projects.import_project_folder(Path(folder))
            self.state.open_project(summary.id)
        except Exception as exc:
            log.exception("Import failed")
            show_error(self, "Cannot open project folder", exc)
        self.refresh()

    def reveal_selected(self) -> None:
        sel = self.selected()
        if sel and Path(sel.path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(sel.path))

    def remove_selected(self) -> None:
        sel = self.selected()
        if sel is None:
            return
        answer = QMessageBox.question(
            self,
            "Remove from list",
            f"Remove “{sel.title}” from the project list?\n\nThe project folder and all its files stay on disk:\n"
            f"{sel.path}\n\nYou can add it back with “Open project folder…”.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if sel.id == self.state.current_project_id:
            self.state.close_project()
        try:
            self.state.ctx.projects.remove_from_registry(sel.id)
        except Exception as exc:
            show_error(self, "Cannot remove project", exc)
        self.refresh()

    def new_project(self) -> None:
        s = self.state.ctx.settings.settings
        dlg = NewProjectDialog(s.default_language, s.default_duration_min, self)
        if dlg.exec() != NewProjectDialog.DialogCode.Accepted or dlg.result_data is None:
            return
        try:
            summary = self.state.ctx.projects.create_project(dlg.result_data)
            self.state.open_project(summary.id)
        except Exception as exc:
            log.exception("Project creation failed")
            show_error(self, "Cannot create project", exc)
        self.refresh()

    # ------------------------------------------------------------------ details editor

    def load_details(self) -> None:
        pid = self.state.current_project_id
        has = pid is not None
        self.form.setVisible(has)
        self.btn_save.setVisible(has)
        self.btn_revert.setVisible(has)
        self.editor_hint.setVisible(not has)
        self.form_error.hide()
        if has:
            try:
                self.form.set_values(self.state.ctx.projects.get_details(pid))
            except Exception as exc:
                show_error(self, "Cannot load project", exc)

    def save_details(self) -> None:
        pid = self.state.current_project_id
        if pid is None:
            return
        try:
            update = ProjectUpdate(**self.form.values())
        except ValidationError as err:
            self.form_error.setText(format_validation_error(err))
            self.form_error.show()
            return
        try:
            self.state.ctx.projects.update_project(pid, update)
        except Exception as exc:
            show_error(self, "Cannot save project", exc)
            return
        self.form_error.hide()
        self.refresh()
        self.state.notify_changed()
