"""Teleprompter view: smooth scrolling script with a reading line, mirror mode and scene navigation.

Speed is set in words per minute, so it matches the narration-speed setting used for duration estimates.
The view can live inside the Recording page or in its own window (placed right under the webcam).
"""

from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAbstractTextDocumentLayout,
    QColor,
    QFont,
    QPainter,
    QPalette,
    QPolygonF,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QWidget

from documentary_studio.recording.teleprompter import PrompterBlock, block_at

READ_LINE = 0.32  # reading line position (fraction of the height from the top)
ACCENT = QColor("#E8A33D")


class TeleprompterView(QWidget):
    scene_changed = Signal(int)  # index into blocks
    playing_changed = Signal(bool)
    finished = Signal()  # reached the end of the script
    wpm_changed = Signal(int)  # speed changed from the view itself (mouse wheel while scrolling)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 180)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor("#000000"))
        self.setPalette(pal)
        self.blocks: list[PrompterBlock] = []
        self.font_pt = 34
        self.width_pct = 70
        self.mirror = False
        self.wpm = 140
        self._doc = QTextDocument(self)
        self._doc.setDocumentMargin(0)
        self._block_numbers: list[int] = []  # first QTextBlock number of each scene
        self._starts: list[float] = []  # y of each scene heading in document coordinates
        self._y = 0.0  # document y at the reading line
        self._current = 0
        self._px_per_word = 10.0
        self._playing = False
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._clock = QElapsedTimer()
        self._osd_text = ""  # short on-screen note, e.g. the new speed
        self._osd_timer = QTimer(self)
        self._osd_timer.setSingleShot(True)
        self._osd_timer.setInterval(1200)
        self._osd_timer.timeout.connect(self._clear_osd)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(
            "Left click: start / pause\nMouse wheel while scrolling: speed\nMouse wheel while paused: scroll by hand"
        )

    # ---------------------------------------------------------------- content

    def set_blocks(self, blocks: list[PrompterBlock]) -> None:
        self.pause()
        self.blocks = blocks
        self._rebuild()
        self.jump_to(0)

    def _rebuild(self) -> None:
        doc = self._doc
        doc.clear()
        self._block_numbers = []
        cur = QTextCursor(doc)
        base = QFont("Segoe UI")
        base.setPointSizeF(self.font_pt)
        head_font = QFont(base)
        head_font.setPointSizeF(max(10.0, self.font_pt * 0.42))
        head_font.setBold(True)
        head_fmt = QTextCharFormat()
        head_fmt.setFont(head_font)
        head_fmt.setForeground(ACCENT)
        vo_fmt = QTextCharFormat(head_fmt)
        vo_fmt.setForeground(QColor("#8B93A1"))
        text_fmt = QTextCharFormat()
        text_fmt.setFont(base)
        text_fmt.setForeground(QColor("#FFFFFF"))
        line = self.font_pt * 0.55
        head_block = QTextBlockFormat()
        head_block.setTopMargin(line * 3)
        head_block.setBottomMargin(line * 0.6)
        para_block = QTextBlockFormat()
        para_block.setBottomMargin(line * 1.2)
        para_block.setLineHeight(118, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        first = True
        words = 0
        for b in self.blocks:
            if not first:
                cur.insertBlock(head_block)
            else:
                cur.setBlockFormat(head_block)
            first = False
            self._block_numbers.append(cur.block().blockNumber())
            mode = "ON CAMERA" if b.on_camera else "VOICE-OVER"
            cur.insertText(f"SCENE {b.number}  ·  {b.title.upper()}  ·  {mode}", head_fmt if b.on_camera else vo_fmt)
            paras = b.text.split("\n\n") if b.text else ["(no narration)"]
            for p in paras:
                cur.insertBlock(para_block)
                cur.insertText(p, text_fmt)
            words += b.words
        cur.insertBlock(head_block)
        cur.insertText("—  END  —", vo_fmt)
        self._relayout()
        self._px_per_word = max(1.0, self._doc.size().height() / max(1, words))

    def _relayout(self) -> None:
        self._doc.setTextWidth(max(200.0, self.width() * self.width_pct / 100))
        layout: QAbstractTextDocumentLayout = self._doc.documentLayout()
        self._starts = [layout.blockBoundingRect(self._doc.findBlockByNumber(n)).top() for n in self._block_numbers]

    # ---------------------------------------------------------------- settings

    def set_font_pt(self, pt: int) -> None:
        self._keep_position(lambda: setattr(self, "font_pt", max(12, min(120, pt))), rebuild=True)

    def set_width_pct(self, pct: int) -> None:
        self._keep_position(lambda: setattr(self, "width_pct", max(30, min(100, pct))), rebuild=False)

    def set_mirror(self, on: bool) -> None:
        self.mirror = on
        self.update()

    def set_wpm(self, wpm: int) -> None:
        self.wpm = max(40, min(400, wpm))

    def change_wpm(self, delta: int) -> None:
        """Speed change made on the prompter itself; shown briefly on screen and reported via ``wpm_changed``."""
        new = max(40, min(400, self.wpm + delta))
        if new != self.wpm:
            self.wpm = new
            self.wpm_changed.emit(new)
        self.show_osd(f"{self.wpm} wpm")

    def show_osd(self, text: str) -> None:
        self._osd_text = text
        self._osd_timer.start()
        self.update()

    def _clear_osd(self) -> None:
        self._osd_text = ""
        self.update()

    def _keep_position(self, change, rebuild: bool) -> None:
        idx = self._current
        rel = self._y - self._starts[idx] if self._starts else 0.0
        h_before = self._doc.size().height() or 1.0
        change()
        if rebuild:
            self._rebuild()
        else:
            self._relayout()
        if self._starts:
            scale = (self._doc.size().height() or 1.0) / h_before
            self._y = self._starts[idx] + rel * scale
        self.update()

    # ---------------------------------------------------------------- navigation

    @property
    def current(self) -> int:
        return self._current

    @property
    def playing(self) -> bool:
        return self._playing

    def jump_to(self, index: int) -> None:
        if not self._starts:
            self._y = 0.0
            self.update()
            return
        index = max(0, min(len(self._starts) - 1, index))
        self._y = self._starts[index]
        self._set_current(index, force=True)
        self.update()

    def next_scene(self) -> None:
        self.jump_to(self._current + 1)

    def prev_scene(self) -> None:
        # first press goes to the start of the current scene, a second press to the previous scene
        if self._starts and self._y - self._starts[self._current] > 30:
            self.jump_to(self._current)
        else:
            self.jump_to(self._current - 1)

    def scroll_by(self, dy: float) -> None:
        self._y = max(0.0, min(self._doc.size().height(), self._y + dy))
        self._update_current()
        self.update()

    def play(self) -> None:
        if self._playing or not self.blocks:
            return
        self._playing = True
        self._clock.start()
        self._timer.start()
        self.playing_changed.emit(True)

    def pause(self) -> None:
        if not self._playing:
            return
        self._playing = False
        self._timer.stop()
        self.playing_changed.emit(False)
        self.update()

    def toggle(self) -> None:
        self.pause() if self._playing else self.play()

    def _tick(self) -> None:
        dt = self._clock.restart() / 1000.0
        self._y += self.wpm / 60.0 * self._px_per_word * min(dt, 0.1)
        end = self._doc.size().height()
        if self._y >= end:
            self._y = end
            self.pause()
            self.finished.emit()
        self._update_current()
        self.update()

    def _update_current(self) -> None:
        if self._starts:
            self._set_current(block_at(self.blocks, self._starts, self._y + 2))

    def _set_current(self, idx: int, force: bool = False) -> None:
        if idx != self._current or force:
            changed = idx != self._current
            self._current = idx
            if changed or force:
                self.scene_changed.emit(idx)

    # ---------------------------------------------------------------- painting & events

    def resizeEvent(self, e) -> None:
        if self.blocks:
            self._keep_position(lambda: None, rebuild=False)
        super().resizeEvent(e)

    def wheelEvent(self, e) -> None:
        notches = e.angleDelta().y() / 120
        if self._playing:
            # while the text runs, the wheel is the speed control: up = faster, 5 wpm per notch
            self._wheel_acc = getattr(self, "_wheel_acc", 0.0) + notches * 5
            step = int(self._wheel_acc)
            if step:
                self._wheel_acc -= step
                self.change_wpm(step)
        else:
            self.scroll_by(-notches * self.font_pt * 1.6)
        e.accept()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.blocks:
            self.toggle()
            self.show_osd("▶ scrolling" if self._playing else "❚❚ paused")
            e.accept()
            return
        super().mousePressEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        w, h = self.width(), self.height()
        read_y = h * READ_LINE
        if self.mirror:
            p.translate(w, 0)
            p.scale(-1, 1)
        x = (w - self._doc.textWidth()) / 2
        p.save()
        p.translate(x, read_y - self._y)
        clip = QRectF(0, self._y - read_y, self._doc.textWidth(), h)
        self._doc.drawContents(p, clip)
        p.restore()
        # reading line + marker
        band = QColor(ACCENT)
        band.setAlpha(28)
        line_h = self.font_pt * 1.6
        p.fillRect(QRectF(0, read_y - line_h * 0.15, w, line_h), band)
        p.setBrush(ACCENT)
        p.setPen(Qt.PenStyle.NoPen)
        tri = QPolygonF([QPointF(6, read_y), QPointF(22, read_y + line_h * 0.35), QPointF(6, read_y + line_h * 0.7)])
        p.drawPolygon(tri)
        # dim the text far below the reading line slightly so the eye stays near the top (near the lens)
        grad_top = read_y + line_h * 3
        if grad_top < h:
            from PySide6.QtGui import QLinearGradient

            g = QLinearGradient(0, grad_top, 0, h)
            g.setColorAt(0, QColor(0, 0, 0, 0))
            g.setColorAt(1, QColor(0, 0, 0, 150))
            p.fillRect(QRectF(0, grad_top, w, h - grad_top), g)
        if not self._playing and self.blocks:
            if self.mirror:
                p.resetTransform()
            p.setPen(QColor("#8B93A1"))
            f = p.font()
            f.setPointSize(9)
            p.setFont(f)
            p.drawText(
                QRectF(0, h - 24, w - 10, 20),
                Qt.AlignmentFlag.AlignRight,
                "paused · click or Space to start · wheel while running = speed",
            )
        if self._osd_text:
            p.resetTransform()
            f = p.font()
            f.setPointSize(16)
            f.setBold(True)
            p.setFont(f)
            box = QRectF(w - 200, 12, 186, 40)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 20, 210))
            p.drawRoundedRect(box, 8, 8)
            p.setPen(ACCENT)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, self._osd_text)
        p.end()
