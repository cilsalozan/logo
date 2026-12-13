"""Horizontal production pipeline indicator: Research → Script → Media → Recording → Editing → Render."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from documentary_studio.projects.schemas import ProjectStatus, StageState
from documentary_studio.ui.theme import MUTED, STATE_COLORS

STATE_TEXT = {StageState.DONE: "Done", StageState.IN_PROGRESS: "In progress", StageState.NOT_STARTED: "Not started"}


class _StageBox(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)
        self.title = QLabel()
        self.title.setStyleSheet("font-weight:600;")
        self.state = QLabel()
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet(f"color:{MUTED}; font-size:8.5pt;")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        for w in (self.title, self.state, self.bar, self.detail):
            lay.addWidget(w)

    def set(self, label: str, state: StageState, detail: str, done: int, total: int, current: bool) -> None:
        color = STATE_COLORS[state]
        self.title.setText(("▶ " if current else "") + label)
        self.state.setText(STATE_TEXT[state])
        self.state.setStyleSheet(f"color:{color}; font-size:9pt;")
        self.detail.setText(detail)
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(total if state == StageState.DONE and total == 0 else min(done, max(total, 1)))
        border = color if current else "#262B36"
        self.setStyleSheet(f"#Card {{ border: 1px solid {border}; }}")


class StageTracker(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.boxes: list[_StageBox] = []
        for _ in range(6):
            box = _StageBox()
            self.boxes.append(box)
            lay.addWidget(box, 1)

    def set_status(self, status: ProjectStatus) -> None:
        for box, st in zip(self.boxes, status.stages, strict=False):
            box.set(st.label, st.state, st.detail, st.done, st.total, st.stage == status.current_stage)
