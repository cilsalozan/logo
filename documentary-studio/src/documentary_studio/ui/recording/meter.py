"""Microphone level meter with peak hold (green → yellow → red)."""

from __future__ import annotations

import math

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget


def to_db(level: float) -> float:
    return 20 * math.log10(level) if level > 1e-5 else -100.0


class LevelMeter(QWidget):
    """Shows dBFS from -60 to 0. Good speech peaks sit around -12…-6 dB; red means clipping risk."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(14)
        self.setMinimumWidth(140)
        self._level = 0.0
        self._peak = 0.0
        self._decay = QTimer(self)
        self._decay.setInterval(50)
        self._decay.timeout.connect(self._fall)
        self._decay.start()
        self.setToolTip("Microphone level. Speak normally: peaks should reach the yellow zone, not red.")

    def set_level(self, level: float) -> None:
        self._level = max(self._level, level)
        self._peak = max(self._peak, level)
        self.update()

    def _fall(self) -> None:
        self._level *= 0.75
        self._peak = max(self._level, self._peak * 0.97)
        self.update()

    @staticmethod
    def _x(db: float, w: float) -> float:
        return max(0.0, min(1.0, (db + 60) / 60)) * w

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0F1115"))
        x = self._x(to_db(self._level), w)
        for start, end, col in ((-60, -12, "#3FB27F"), (-12, -3, "#E8A33D"), (-3, 0, "#E05D5D")):
            x0, x1 = self._x(start, w), self._x(end, w)
            if x > x0:
                p.fillRect(QRectF(x0, 2, min(x, x1) - x0, h - 4), QColor(col))
        px = self._x(to_db(self._peak), w)
        p.fillRect(QRectF(max(0, px - 2), 1, 2, h - 2), QColor("#FFFFFF"))
        p.setPen(QColor("#2C3240"))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()
