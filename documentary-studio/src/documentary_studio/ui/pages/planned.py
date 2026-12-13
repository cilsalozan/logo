"""Honest placeholder for sections scheduled in later milestones (spec §21.2: no fake functionality)."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from documentary_studio.ui.widgets.common import Card, muted


class PlannedPage(QWidget):
    def __init__(self, title: str, milestone: int, summary: str, bullets: list[str]) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        lay.addWidget(t)
        badge = QLabel(f"Not available yet — planned for Milestone {milestone}")
        badge.setStyleSheet(
            "background:#2A2414; color:#E8A33D; border:1px solid #4A3B18; border-radius:6px; padding:6px 10px;"
        )
        lay.addWidget(badge)
        card = Card("What this section will do")
        card.body.addWidget(muted(summary))
        for b in bullets:
            card.body.addWidget(muted(f"•  {b}"))
        lay.addWidget(card)
        lay.addStretch(1)
