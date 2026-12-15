"""Read-only timeline view: scenes, presenter, B-roll, text and narration tracks of a generated edit.

Click an item to see why it is there. Editing items by hand (trim, move, replace) comes with the Timeline Editor.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from documentary_studio.editing.service import TimelineDTO, TimelineItemDTO

TRACKS = [("presenter", "Presenter"), ("broll", "B-roll"), ("text", "Text"), ("narration", "Narration")]
RULER_H = 22
SCENE_H = 26
TRACK_H = 44
GAP = 4
COLORS = {
    "presenter": QColor("#3F7FBF"),
    "video": QColor("#2E9E6E"),
    "image": QColor("#5FA88F"),
    "slate": QColor("#C24C4C"),
    "text": QColor("#8E6FB5"),
    "narration": QColor("#5C6473"),
}


def fmt_time(s: float) -> str:
    s = max(0, round(s))
    return f"{s // 60}:{s % 60:02d}"


class TrackHeader(QWidget):
    """Fixed track names left of the scrolling timeline."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(84)

    def sizeHint(self) -> QSize:
        return QSize(84, RULER_H + SCENE_H + len(TRACKS) * (TRACK_H + GAP) + 8)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setPen(QColor("#8B93A1"))
        f = p.font()
        f.setPointSize(9)
        p.setFont(f)
        p.drawText(QRectF(0, RULER_H, 80, SCENE_H), Qt.AlignmentFlag.AlignVCenter, "Scenes")
        for i, (_k, label) in enumerate(TRACKS):
            y = RULER_H + SCENE_H + GAP + i * (TRACK_H + GAP)
            p.drawText(QRectF(0, y, 80, TRACK_H), Qt.AlignmentFlag.AlignVCenter, label)
        p.end()


class TrackView(QWidget):
    item_selected = Signal(object)  # TimelineItemDTO | None
    scene_selected = Signal(str)  # scene id

    def __init__(self) -> None:
        super().__init__()
        self.timeline: TimelineDTO | None = None
        self.px_per_s = 24.0
        self.selected_id: str | None = None
        self._rects: list[tuple[QRectF, TimelineItemDTO]] = []
        self._scene_rects: list[tuple[QRectF, str]] = []
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)

    def set_timeline(self, tl: TimelineDTO | None) -> None:
        self.timeline = tl
        self.selected_id = None
        self._resize()
        self.update()

    def set_zoom(self, px_per_s: float) -> None:
        self.px_per_s = max(2.0, min(200.0, px_per_s))
        self._resize()
        self.update()

    def _resize(self) -> None:
        dur = self.timeline.duration_s if self.timeline else 0.0
        width = int(dur * self.px_per_s) + 40 if self.timeline else 640
        self.setFixedSize(QSize(width, RULER_H + SCENE_H + len(TRACKS) * (TRACK_H + GAP) + 8))

    def x_of(self, us: int) -> float:
        return 8 + us / 1e6 * self.px_per_s

    def select_item(self, item_id: str | None) -> None:
        self.selected_id = item_id
        self.update()

    def scene_x(self, scene_id: str) -> int:
        if self.timeline:
            for sc in self.timeline.scenes:
                if sc.scene_id == scene_id:
                    return int(self.x_of(sc.start_us))
        return 0

    def mousePressEvent(self, e) -> None:
        pos = e.position()
        for r, it in reversed(self._rects):
            if r.contains(pos):
                self.selected_id = it.id
                self.item_selected.emit(it)
                self.update()
                return
        for r, sid in self._scene_rects:
            if r.contains(pos):
                self.scene_selected.emit(sid)
                return
        self.selected_id = None
        self.item_selected.emit(None)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#12151B"))
        tl = self.timeline
        self._rects = []
        self._scene_rects = []
        if tl is None:
            p.setPen(QColor("#8B93A1"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No edit generated yet.")
            p.end()
            return
        small = QFont(p.font())
        small.setPointSize(8)
        p.setFont(small)
        fm = QFontMetrics(small)
        # ruler
        step = next(s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s * self.px_per_s >= 60)
        t = 0
        while t <= tl.duration_s + step:
            x = self.x_of(int(t * 1e6))
            p.setPen(QColor("#3A404C"))
            p.drawLine(int(x), RULER_H - 6, int(x), self.height())
            p.setPen(QColor("#8B93A1"))
            p.drawText(QRectF(x + 3, 2, 60, RULER_H - 4), Qt.AlignmentFlag.AlignLeft, fmt_time(t))
            t += step
        # scenes
        for i, sc in enumerate(tl.scenes):
            r = QRectF(self.x_of(sc.start_us), RULER_H, sc.duration_us / 1e6 * self.px_per_s, SCENE_H - 2)
            p.setPen(QPen(QColor("#E05D5D"), 1.5) if sc.attention else Qt.PenStyle.NoPen)
            p.setBrush(QColor("#232833") if i % 2 == 0 else QColor("#1C212A"))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            p.setPen(QColor("#E6E8EC"))
            label = f"{sc.number} · {sc.title}" + ("  ⚠" if sc.attention else "")
            p.drawText(
                r.adjusted(6, 0, -4, 0),
                Qt.AlignmentFlag.AlignVCenter,
                fm.elidedText(label, Qt.TextElideMode.ElideRight, int(r.width()) - 10),
            )
            self._scene_rects.append((r, sc.scene_id))
        # items
        rows = {k: i for i, (k, _l) in enumerate(TRACKS)}
        for it in tl.items:
            row = rows.get(it.track)
            if row is None:
                continue
            y = RULER_H + SCENE_H + GAP + row * (TRACK_H + GAP)
            h = TRACK_H
            if it.track == "presenter" and "pip" in it.effects:
                y += TRACK_H / 2
                h = TRACK_H / 2
            r = QRectF(self.x_of(it.start_us), y, max(2.0, it.duration_us / 1e6 * self.px_per_s), h)
            if it.ref_type == "slate":
                col = COLORS["slate"]
            elif it.track == "broll":
                col = COLORS["image" if it.media_kind == "image" else "video"]
            else:
                col = COLORS.get(it.track, QColor("#5C6473"))
            p.setBrush(QBrush(col))
            if it.id == self.selected_id:
                p.setPen(QPen(QColor("#E8A33D"), 2.5))
            elif "needs_attention" in it.flags:
                p.setPen(QPen(QColor("#FFB4B4"), 1.5, Qt.PenStyle.DashLine))
            elif "suggested" in it.flags:
                p.setPen(QPen(QColor("#D9C8F0"), 1, Qt.PenStyle.DotLine))
            else:
                p.setPen(QPen(col.darker(140), 1))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
            if it.ref_type == "slate":
                p.setBrush(QBrush(QColor(255, 255, 255, 40), Qt.BrushStyle.BDiagPattern))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 3, 3)
            if it.transition_in:
                d = it.transition_in.get("duration_us", 0) / 1e6 * self.px_per_s
                p.setBrush(QColor(255, 255, 255, 90))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawPolygon([r.topLeft(), r.bottomLeft(), r.bottomLeft() + _pt(d, 0)])
            if r.width() > 24:
                p.setPen(QColor("#FFFFFF"))
                text = "NEEDS FOOTAGE" if it.ref_type == "slate" else it.label
                if "ken_burns" in it.effects:
                    text = "🖼 " + text
                p.drawText(
                    r.adjusted(5, 2, -3, -2),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                    fm.elidedText(text, Qt.TextElideMode.ElideRight, int(r.width()) - 8),
                )
            self._rects.append((r, it))
        p.end()


def _pt(x: float, y: float):
    from PySide6.QtCore import QPointF

    return QPointF(x, y)
