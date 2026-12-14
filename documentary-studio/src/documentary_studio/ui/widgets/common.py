"""Small reusable widgets."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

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


def set_enabled_why(widget: QWidget, enabled: bool, why: str = "") -> None:
    """Enable or disable a control; a disabled one explains in its tooltip why (and what to do).

    Qt shows tooltips on disabled widgets, so hovering a greyed-out button answers "why can't I click this?".
    The widget's own tooltip (set before the first call) is kept and shown above the reason.
    """
    base = widget.property("_base_tooltip")
    if base is None:
        base = widget.toolTip()
        widget.setProperty("_base_tooltip", base)
    widget.setEnabled(enabled)
    if enabled or not why:
        widget.setToolTip(base)
    else:
        widget.setToolTip((f"{base}\n\n" if base else "") + f"Not available now: {why}")


def set_base_tooltip(widget: QWidget, text: str) -> None:
    """Change a control's normal tooltip when it is also managed by :func:`set_enabled_why`."""
    widget.setProperty("_base_tooltip", text)
    widget.setToolTip(text)


class HintBar(QFrame):
    """A visible, amber "what to do next" line with optional action buttons. Hidden while it has no text."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HintBar")
        self.setStyleSheet(
            "#HintBar{background:#2A2418;border:1px solid #5A4520;border-radius:8px;}"
            "#HintBar QLabel{color:#F0C27A;background:transparent;}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 8, 6)
        self.label = QLabel("")
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        self._buttons = lay
        self._actions: list[QPushButton] = []
        self.hide()

    def show_hint(self, text: str, actions: list[tuple[str, object]] | None = None) -> None:
        for b in self._actions:
            self._buttons.removeWidget(b)
            b.hide()
            b.deleteLater()
        self._actions = []
        self.label.setText(text)
        for label, fn in actions or []:
            b = QPushButton(label.replace("&", "&&"))  # a plain "&", not a keyboard mnemonic
            b.setProperty("label", label)
            b.clicked.connect(fn)
            self._buttons.addWidget(b)
            b.show()  # children added to an already visible bar are not shown automatically
            self._actions.append(b)
        self.setVisible(bool(text))

    def clear(self) -> None:
        self.show_hint("")

    def action_button(self, label: str) -> QPushButton | None:
        return next((b for b in self._actions if b.property("label") == label), None)
