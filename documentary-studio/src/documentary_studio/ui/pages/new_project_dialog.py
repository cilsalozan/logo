from __future__ import annotations

from pydantic import ValidationError
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from documentary_studio.projects.schemas import ProjectCreate
from documentary_studio.ui.widgets.common import muted
from documentary_studio.ui.widgets.errors import format_validation_error
from documentary_studio.ui.widgets.project_form import ProjectForm


class NewProjectDialog(QDialog):
    """Collects and validates project data. The caller performs the actual creation."""

    def __init__(self, default_language: str = "en", default_duration: int = 15, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("New documentary project")
        self.setMinimumWidth(620)
        self.result_data: ProjectCreate | None = None
        lay = QVBoxLayout(self)
        heading = QLabel("New documentary")
        heading.setObjectName("PageTitle")
        lay.addWidget(heading)
        lay.addWidget(muted("A project folder with Research, Script, Media, Recording, … subfolders will be created."))
        self.form = ProjectForm()
        self.form.set_default_language(default_language)
        self.form.duration.setValue(default_duration)
        lay.addWidget(self.form)
        self.error = QLabel()
        self.error.setStyleSheet("color:#E05D5D;")
        self.error.setWordWrap(True)
        self.error.hide()
        lay.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("Create project")
        ok.setProperty("primary", True)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _accept(self) -> None:
        try:
            self.result_data = ProjectCreate(**self.form.values())
        except ValidationError as err:
            self.error.setText(format_validation_error(err))
            self.error.show()
            return
        self.accept()
