"""Small reusable widgets."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from documentary_studio.core.errors import DocumentaryStudioError


class Card(QFrame):
    def __init__(self, title: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(8)
        if title:
            t = QLabel(title)
            t.setObjectName("CardTitle")
            self.body.addWidget(t)


def muted(text: str = "", wrap: bool = True) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Muted")
    lbl.setWordWrap(wrap)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lbl


def primary_button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setProperty("primary", True)
    return b


def show_error(parent: QWidget | None, title: str, exc: BaseException | str) -> None:
    """Expected errors show their message; unexpected ones a generic text (details are in the log)."""
    if isinstance(exc, DocumentaryStudioError):
        text = str(exc)
    elif isinstance(exc, str):
        text = exc
    else:
        text = f"An unexpected error occurred: {exc}\n\nDetails were written to the log file."
    QMessageBox.critical(parent, title, text)
