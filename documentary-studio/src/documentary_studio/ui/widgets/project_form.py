"""Project metadata form, shared by the New Project dialog and the project editor (spec §5)."""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QFormLayout, QLineEdit, QPlainTextEdit, QSpinBox, QWidget

from documentary_studio.db.enums import PresentationStyle
from documentary_studio.projects.schemas import SUPPORTED_LANGUAGES, ProjectDetails

STYLE_PRESETS = [
    "Cinematic science documentary",
    "Historical documentary",
    "Investigative documentary",
    "Nature documentary",
    "Explainer / educational",
    "Biographical documentary",
]

PRESENTATION_LABELS = {
    PresentationStyle.MIXED: "Mixed — presenter at intros, chapters and ending; voice-over elsewhere",
    PresentationStyle.PIP: "Presenter always visible (picture-in-picture)",
    PresentationStyle.PRESENTER_LED: "Presenter-led with frequent B-roll",
}


class ProjectForm(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(10)
        self.title = QLineEdit()
        self.title.setPlaceholderText("e.g. The Return of Humanity to the Moon")
        self.title.setMaxLength(200)
        self.topic = QPlainTextEdit()
        self.topic.setPlaceholderText("What is the documentary about? Key questions, events, people…")
        self.topic.setFixedHeight(80)
        self.duration = QSpinBox()
        self.duration.setRange(1, 240)
        self.duration.setValue(15)
        self.duration.setSuffix(" min")
        self.language = QComboBox()
        for code, name in SUPPORTED_LANGUAGES.items():
            self.language.addItem(f"{name} ({code})", code)
        self.style = QComboBox()
        self.style.setEditable(True)
        self.style.addItems(STYLE_PRESETS)
        self.audience = QLineEdit()
        self.audience.setPlaceholderText("e.g. General audience, high-school students, space enthusiasts")
        self.presentation = QComboBox()
        for value, label in PRESENTATION_LABELS.items():
            self.presentation.addItem(label, value.value)
        self.instructions = QPlainTextEdit()
        self.instructions.setPlaceholderText("Optional: tone, sources to prefer, things to avoid…")
        self.instructions.setFixedHeight(80)

        form.addRow("Title *", self.title)
        form.addRow("Topic *", self.topic)
        form.addRow("Target duration", self.duration)
        form.addRow("Language", self.language)
        form.addRow("Style", self.style)
        form.addRow("Target audience", self.audience)
        form.addRow("Presentation", self.presentation)
        form.addRow("Instructions", self.instructions)

    def values(self) -> dict:
        return {
            "title": self.title.text(),
            "topic": self.topic.toPlainText(),
            "target_duration_min": self.duration.value(),
            "language": self.language.currentData(),
            "style": self.style.currentText(),
            "audience": self.audience.text(),
            "instructions": self.instructions.toPlainText(),
            "presentation_style": self.presentation.currentData(),
        }

    def set_values(self, d: ProjectDetails) -> None:
        self.title.setText(d.title)
        self.topic.setPlainText(d.topic)
        self.duration.setValue(d.target_duration_min)
        i = self.language.findData(d.language)
        if i < 0:
            self.language.addItem(d.language, d.language)
            i = self.language.count() - 1
        self.language.setCurrentIndex(i)
        self.style.setCurrentText(d.style)
        self.audience.setText(d.audience)
        self.presentation.setCurrentIndex(max(0, self.presentation.findData(str(d.presentation_style))))
        self.instructions.setPlainText(d.instructions)

    def set_default_language(self, code: str) -> None:
        i = self.language.findData(code)
        if i >= 0:
            self.language.setCurrentIndex(i)
