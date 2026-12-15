"""Recording Studio page (spec §9-§10): devices, preview, level meter, teleprompter, scene/continuous recording,
markers, retakes and take management.

The camera and microphone are opened only while this page is visible and released when you leave it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.recording.service import SceneRecordingStatus, TakeDTO
from documentary_studio.ui.pages.base import ProjectPage
from documentary_studio.ui.recording.capture import CameraFormat, CaptureBackend, QtCaptureBackend
from documentary_studio.ui.recording.meter import LevelMeter
from documentary_studio.ui.recording.teleprompter import TeleprompterView
from documentary_studio.ui.theme import BAD, MUTED, OK, WARN
from documentary_studio.ui.widgets.common import Card, HintBar, muted, primary_button, set_enabled_why, show_error
from documentary_studio.ui.workers import run_in_background

log = logging.getLogger(__name__)

NO_CAMERA = "__none__"


def fmt_ms(ms: int) -> str:
    s = ms // 1000
    return f"{s // 3600:d}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def fmt_s(sec: float | None) -> str:
    return "—" if sec is None else fmt_ms(int(sec * 1000))


class TeleprompterWindow(QWidget):
    """Separate, freely resizable window for the teleprompter, e.g. placed directly under the webcam."""

    def __init__(self, on_close: Callable[[], None]) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle("Teleprompter — Documentary Studio")
        self.setMinimumSize(360, 220)
        self.resize(900, 420)
        self._on_close = on_close
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("PrompterBar")
        bar.setStyleSheet("#PrompterBar{background:#15181E;}")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 4, 8, 4)
        self.on_top = QCheckBox("Keep on top")
        self.on_top.setToolTip("Keep this window above other windows (e.g. above the recording preview).")
        self.on_top.toggled.connect(self._set_on_top)
        self.btn_full = QPushButton("Full screen  (F11)")
        self.btn_full.clicked.connect(self.toggle_full_screen)
        self.btn_dock = QPushButton("Dock back")
        self.btn_dock.clicked.connect(self.close)
        bl.addWidget(muted("Drag the window edges to resize · click the text to start/pause", wrap=False))
        bl.addStretch(1)
        for w in (self.on_top, self.btn_full, self.btn_dock):
            bl.addWidget(w)
        outer.addWidget(bar)
        self.bar = bar
        self.lay = QVBoxLayout()
        self.lay.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(self.lay, 1)
        QShortcut(QKeySequence("F11"), self, activated=self.toggle_full_screen)

    def _set_on_top(self, on: bool) -> None:
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.show()  # changing window flags hides the window

    def toggle_full_screen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
            self.btn_full.setText("Full screen  (F11)")
        else:
            self.showFullScreen()
            self.btn_full.setText("Exit full screen  (F11)")

    def closeEvent(self, e) -> None:
        self._on_close()
        super().closeEvent(e)


class RecordingPage(ProjectPage):
    title_text = "Recording Studio"

    def __init__(self, state, backend_factory: Callable[[], CaptureBackend] | None = None) -> None:
        super().__init__(state)
        self._backend_factory = backend_factory or QtCaptureBackend
        self.backend: CaptureBackend | None = None
        self.scenes: list[SceneRecordingStatus] = []
        self.session_id: str | None = None
        self.session_key: tuple | None = None
        self.take: TakeDTO | None = None  # take being recorded
        self.phase = "idle"  # idle|countdown|recording|stopping|paused
        self._countdown_left = 0
        self._recovered_for: str | None = None
        self._loading = False
        self._pausing = False
        self._preview_widget: QWidget | None = None
        self.prompter_window: TeleprompterWindow | None = None
        st = state.ctx.settings.settings

        root = QVBoxLayout(self.content)
        root.setContentsMargins(0, 0, 0, 0)

        # ---- devices row
        dev = Card()
        row = QHBoxLayout()
        dev.body.addLayout(row)
        self.mode = QComboBox()
        self.mode.addItem("Scene by scene", "scene")
        self.mode.addItem("Continuous (whole script)", "continuous")
        self.mode.addItem("Free recording (no script needed)", "free")
        self.mode.setToolTip(
            "Scene by scene: one file per take, retakes are easy.\n"
            "Continuous: one long recording; scene changes are marked as you scroll the teleprompter.\n"
            "Free recording: record right away without a script; assign the take to a scene later."
        )
        self.camera = QComboBox()
        self.camera.setMinimumWidth(180)
        self.fmt = QComboBox()
        self.fmt.setMinimumWidth(150)
        self.mic = QComboBox()
        self.mic.setMinimumWidth(180)
        self.meter = LevelMeter()
        self.btn_devices = QPushButton("Refresh devices")
        for label, w in (("Mode", self.mode), ("Camera", self.camera), ("Format", self.fmt)):
            row.addWidget(QLabel(label))
            row.addWidget(w, 1 if w is self.camera else 0)
        row2 = QHBoxLayout()
        dev.body.addLayout(row2)
        row2.addWidget(QLabel("Microphone"))
        row2.addWidget(self.mic, 1)
        row2.addWidget(QLabel("Level"))
        row2.addWidget(self.meter, 1)
        row.addWidget(self.btn_devices)
        self.device_msg = muted("")
        self.device_msg.hide()
        self.device_msg.setStyleSheet(f"color:{WARN}")
        dev.body.addWidget(self.device_msg)
        root.addWidget(dev)

        # ---- main area
        split = QSplitter(Qt.Orientation.Horizontal)
        left = Card("Scenes")
        left.setMinimumWidth(210)
        self.scene_list = QListWidget()
        self.scene_list.setWordWrap(True)
        self.scene_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left.body.addWidget(self.scene_list, 1)
        split.addWidget(left)

        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        vsplit = QSplitter(Qt.Orientation.Vertical)
        prev_card = Card()
        self.hint = HintBar()
        prev_card.body.addWidget(self.hint)
        self.preview_stack = QStackedWidget()
        self.preview_msg = QLabel("Camera preview appears here.")
        self.preview_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_msg.setWordWrap(True)
        self.preview_msg.setStyleSheet("background:#0F1115;border-radius:8px;color:#8B93A1;")
        self.preview_stack.addWidget(self.preview_msg)
        self.countdown = QLabel("")
        self.countdown.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.countdown.setStyleSheet("background:#0F1115;color:#E8A33D;font-size:96pt;font-weight:700;")
        self.preview_stack.addWidget(self.countdown)
        prev_card.body.addWidget(self.preview_stack, 1)
        ctrl = QHBoxLayout()
        self.btn_record = primary_button("●  Record  (F9)")
        self.btn_pause = QPushButton("Pause")
        self.btn_retake = QPushButton("Mark retake  (F8)")
        self.btn_retake.setToolTip(
            "Continuous mode: marks that you are repeating a sentence; the editor keeps the last reading."
        )
        self.rec_label = QLabel("")
        self.rec_label.setStyleSheet("font-size:14pt;font-weight:600;")
        self.disk = muted("", wrap=False)
        ctrl.addWidget(self.btn_record)
        ctrl.addWidget(self.btn_pause)
        ctrl.addWidget(self.btn_retake)
        ctrl.addSpacing(10)
        ctrl.addWidget(self.rec_label)
        ctrl.addStretch(1)
        ctrl.addWidget(self.disk)
        prev_card.body.addLayout(ctrl)
        vsplit.addWidget(prev_card)

        tp_card = Card()
        tctl = QHBoxLayout()
        self.btn_scroll = QPushButton("▶ Scroll")
        self.wpm = QSpinBox()
        self.wpm.setRange(60, 260)
        self.wpm.setSuffix(" wpm")
        self.wpm.setToolTip("Scroll speed in words per minute (Up/Down arrows while recording).")
        self.font_pt = QSpinBox()
        self.font_pt.setRange(14, 96)
        self.font_pt.setSuffix(" pt")
        self.font_pt.setValue(st.prompter_font_pt)
        self.width_pct = QSpinBox()
        self.width_pct.setRange(30, 100)
        self.width_pct.setSuffix(" %")
        self.width_pct.setPrefix("width ")
        self.width_pct.setValue(st.prompter_width_pct)
        self.width_pct.setToolTip("Narrow text keeps your eyes close to the camera lens.")
        self.mirror = QCheckBox("Mirror")
        self.mirror.setChecked(st.prompter_mirror)
        self.mirror.setToolTip("Flip the text for a beam-splitter (glass) teleprompter.")
        self.auto_scroll = QCheckBox("Auto-scroll")
        self.auto_scroll.setToolTip("Start scrolling when the recording starts.")
        self.auto_scroll.setChecked(True)
        self.btn_detach = QPushButton("Pop out")
        self.btn_detach.setToolTip(
            "Open the teleprompter in its own window: resize it freely, keep it on top, or make it full screen "
            "(e.g. on a second monitor or right under the webcam)."
        )
        self.wpm.setFixedWidth(100)
        self.font_pt.setFixedWidth(76)
        self.width_pct.setFixedWidth(104)
        for w in (self.btn_scroll, self.wpm, self.font_pt, self.width_pct, self.mirror, self.auto_scroll):
            tctl.addWidget(w)
        tctl.addStretch(1)
        tctl.addWidget(self.btn_detach)
        tp_card.body.addLayout(tctl)
        self.prompter_holder = QVBoxLayout()
        self.prompter = TeleprompterView()
        self.prompter.set_font_pt(st.prompter_font_pt)
        self.prompter.set_width_pct(st.prompter_width_pct)
        self.prompter.set_mirror(st.prompter_mirror)
        self.prompter_holder.addWidget(self.prompter)
        self.detached_note = muted("The teleprompter is open in its own window.")
        self.detached_note.hide()
        self.prompter_holder.addWidget(self.detached_note)
        tp_card.body.addLayout(self.prompter_holder, 1)
        keys = (
            "Keys: F9 record/stop · Space scroll · ↑/↓ speed · PgDn/PgUp next/previous scene · "
            "Home start of scene · F8 mark retake · Esc stop scrolling · Ctrl +/− text size"
        )
        self.keys_label = QLabel("⌨ Keys")
        self.keys_label.setToolTip(keys)
        self.keys_label.setStyleSheet(f"color:{MUTED}")
        tctl.insertWidget(tctl.count() - 1, self.keys_label)
        self.prompter.setToolTip(keys)
        vsplit.addWidget(tp_card)
        vsplit.setSizes([300, 520])
        self.prompter.setMinimumHeight(240)
        cl.addWidget(vsplit)
        split.addWidget(center)

        right = Card("Takes")
        right.setMinimumWidth(230)
        self.takes_title = muted("")
        right.body.addWidget(self.takes_title)
        self.take_list = QListWidget()
        self.take_list.setWordWrap(True)
        right.body.addWidget(self.take_list, 1)
        tb = QHBoxLayout()
        self.btn_use = primary_button("Use this take")
        self.btn_reject = QPushButton("Reject")
        tb.addWidget(self.btn_use)
        tb.addWidget(self.btn_reject)
        right.body.addLayout(tb)
        self.btn_assign = primary_button("Assign to scene…")
        self.btn_assign.setToolTip("Attach this free recording to a scene so the editor can use it.")
        right.body.addWidget(self.btn_assign)
        tb2 = QHBoxLayout()
        self.btn_play = QPushButton("Play")
        self.btn_show = QPushButton("Show file")
        tb2.addWidget(self.btn_play)
        tb2.addWidget(self.btn_show)
        right.body.addLayout(tb2)
        right.body.addWidget(
            muted(
                "Original recordings are kept read-only and are never deleted by the app. Rejected takes stay on disk."
            )
        )
        split.addWidget(right)
        split.setSizes([210, 800, 230])
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)

        # ---- wiring
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.camera.currentIndexChanged.connect(self._camera_changed)
        self.fmt.currentIndexChanged.connect(lambda _i: self._apply_devices())
        self.mic.currentIndexChanged.connect(lambda _i: self._apply_devices())
        self.btn_devices.clicked.connect(self._fill_devices)
        self.scene_list.currentRowChanged.connect(self._scene_selected)
        self.prompter.scene_changed.connect(self._prompter_scene)
        self.prompter.playing_changed.connect(lambda on: self.btn_scroll.setText("❚❚ Pause" if on else "▶ Scroll"))
        self.prompter.wpm_changed.connect(self.wpm.setValue)  # wheel on the prompter → spin box (and saved)
        self.btn_scroll.clicked.connect(self.prompter.toggle)
        self.wpm.valueChanged.connect(self._wpm_changed)
        self.font_pt.valueChanged.connect(self._font_changed)
        self.width_pct.valueChanged.connect(self._width_changed)
        self.mirror.toggled.connect(self._mirror_changed)
        self.btn_detach.clicked.connect(self.toggle_detached)
        self.btn_record.clicked.connect(self.toggle_record)
        self.btn_pause.clicked.connect(self.toggle_pause)
        self.btn_retake.clicked.connect(self.mark_retake)
        self.take_list.currentRowChanged.connect(lambda _r: self._update_take_buttons())
        self.take_list.itemDoubleClicked.connect(lambda _i: self.play_take())
        self.btn_use.clicked.connect(self.use_take)
        self.btn_reject.clicked.connect(self.reject_take)
        self.btn_play.clicked.connect(self.play_take)
        self.btn_show.clicked.connect(self.show_take)
        self.btn_assign.clicked.connect(self.assign_take)
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._countdown_tick)
        self.shortcuts: list[QShortcut] = []
        self._install_shortcuts(self)
        self._update_controls()

    # ------------------------------------------------------------------ shortcuts

    def _install_shortcuts(self, host: QWidget) -> None:
        keys: list[tuple[str, Callable[[], None]]] = [
            ("F9", self.toggle_record),
            ("Ctrl+R", self.toggle_record),
            ("Space", self.prompter.toggle),
            ("Up", lambda: self.wpm.setValue(self.wpm.value() + 10)),
            ("Down", lambda: self.wpm.setValue(self.wpm.value() - 10)),
            ("PgDown", self.prompter.next_scene),
            ("PgUp", self.prompter.prev_scene),
            ("Home", lambda: self.prompter.jump_to(self.prompter.current)),
            ("F8", self.mark_retake),
            ("Esc", self._escape),
            ("Ctrl++", lambda: self.font_pt.setValue(self.font_pt.value() + 2)),
            ("Ctrl+=", lambda: self.font_pt.setValue(self.font_pt.value() + 2)),
            ("Ctrl+-", lambda: self.font_pt.setValue(self.font_pt.value() - 2)),
        ]
        for key, fn in keys:
            sc = QShortcut(QKeySequence(key), host)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(fn)
            self.shortcuts.append(sc)

    def _escape(self) -> None:
        if self.phase == "countdown":
            self._countdown_timer.stop()
            self.phase = "idle"
            self.preview_stack.setCurrentIndex(self._preview_index())
            self._update_controls()
        else:
            self.prompter.pause()

    # ------------------------------------------------------------------ page lifecycle

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if self.pid:
            self._ensure_backend()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        if self.phase in ("recording", "countdown", "stopping"):
            return  # never interrupt a recording because the user looked at another page
        self.prompter.pause()
        self._release_devices()

    def _device_message(self, text: str) -> None:
        self.device_msg.setText(text)
        self.device_msg.setVisible(bool(text))

    def _ensure_backend(self) -> None:
        if self.backend is not None:
            return
        try:
            self.backend = self._backend_factory()
        except Exception as exc:
            log.exception("Capture backend unavailable")
            self._device_message(f"Camera/microphone access is not available on this system: {exc}")
            return
        self.backend.started.connect(self._on_started)
        self.backend.stopped.connect(self._on_stopped)
        self.backend.failed.connect(self._on_failed)
        self.backend.duration_changed.connect(self._on_duration)
        self.backend.level.connect(self.meter.set_level)
        self.backend.preview_error.connect(self._device_message)
        w = self.backend.preview_widget()
        self.preview_stack.addWidget(w)
        self._preview_widget = w
        self._fill_devices()

    def _release_devices(self) -> None:
        if self.backend is None:
            return
        self._end_session()
        self.backend.shutdown()
        self.preview_stack.removeWidget(self._preview_widget)
        self._preview_widget.deleteLater()
        self.backend.deleteLater()
        self.backend = None
        self.preview_stack.setCurrentIndex(0)
        self.preview_msg.setText("The camera is released while you are on other pages.")

    def _preview_index(self) -> int:
        if self.backend is None or self.camera.currentData() in (None, NO_CAMERA):
            return 0
        return self.preview_stack.indexOf(self._preview_widget)

    # ------------------------------------------------------------------ devices

    def _fill_devices(self) -> None:
        if self.backend is None:
            return
        st = self.state.ctx.settings.settings
        self._loading = True
        self.camera.clear()
        self.mic.clear()
        cams = self.backend.cameras()
        mics = self.backend.microphones()
        for d in cams:
            self.camera.addItem(d.name, d.id)
        self.camera.addItem("No camera (voice only)", NO_CAMERA)
        for d in mics:
            self.mic.addItem(d.name, d.id)
        self.mic.addItem("No microphone", None)
        self._select(self.camera, st.last_camera_id, next((d.id for d in cams if d.is_default), None))
        self._select(self.mic, st.last_mic_id, next((d.id for d in mics if d.is_default), None))
        self._loading = False
        msgs = []
        if not cams:
            msgs.append("No camera found — you can still record voice-over.")
        if not mics:
            msgs.append("No microphone found. Connect one and press Refresh devices.")
        self._device_message(" ".join(msgs))
        self._camera_changed()

    @staticmethod
    def _select(combo: QComboBox, wanted, fallback) -> None:
        for value in (wanted, fallback):
            if value is None:
                continue
            i = combo.findData(value)
            if i >= 0:
                combo.setCurrentIndex(i)
                return
        combo.setCurrentIndex(0)

    def _camera_changed(self) -> None:
        if self._loading or self.backend is None:
            return
        self._loading = True
        self.fmt.clear()
        cam = self.camera.currentData()
        if cam and cam != NO_CAMERA:
            fmts = self.backend.formats(cam)
            for f in fmts:
                self.fmt.addItem(f.label, f)
            # prefer 1920x1080 at 30 fps (spec default), else the saved choice, else the best
            saved = self.state.ctx.settings.settings.last_camera_format
            pick = next((i for i, f in enumerate(fmts) if f.key == saved), None)
            if pick is None:
                pick = next(
                    (i for i, f in enumerate(fmts) if (f.width, f.height) == (1920, 1080) and 29 <= f.fps <= 31), 0
                )
            if fmts:
                self.fmt.setCurrentIndex(pick)
        self.fmt.setEnabled(self.fmt.count() > 0)
        self._loading = False
        self._apply_devices()

    def _apply_devices(self) -> None:
        if self._loading or self.backend is None or self.phase != "idle":
            return
        cam = self.camera.currentData()
        cam = None if cam == NO_CAMERA else cam
        fmt: CameraFormat | None = self.fmt.currentData() if cam else None
        mic = self.mic.currentData()
        try:
            self.backend.configure(cam, fmt, mic)
        except Exception as exc:
            show_error(self, "Device error", str(exc))
        self.state.ctx.settings.update(
            last_camera_id=self.camera.currentData(), last_mic_id=mic, last_camera_format=fmt.key if fmt else None
        )
        self._end_session()  # device change = new session
        self.preview_stack.setCurrentIndex(self._preview_index())
        if not cam:
            self.preview_msg.setText("Voice-only recording (no camera)." if mic else "Choose a camera or microphone.")
        self._update_controls()

    # ------------------------------------------------------------------ data

    def reload(self) -> None:
        if not self.pid:
            return
        if self._recovered_for != self.pid:
            self._recovered_for = self.pid
            self._recover()
        lang = self.guarded("Could not load", lambda: self.state.ctx.recording.project_language(self.pid)) or "en"
        st = self.state.ctx.settings.settings
        default_wpm = st.narration_wpm_tr if lang == "tr" else st.narration_wpm_en
        self.wpm.blockSignals(True)
        self.wpm.setValue(st.prompter_wpm or default_wpm)
        self.wpm.blockSignals(False)
        self.prompter.set_wpm(self.wpm.value())
        blocks = self.guarded(
            "Could not load the script", lambda: self.state.ctx.recording.teleprompter_blocks(self.pid)
        )
        keep = self.prompter.current
        self.prompter.set_blocks(blocks or [])
        if blocks:
            self.prompter.jump_to(min(keep, len(blocks) - 1))
        self._load_scenes()
        self._update_disk()
        if self.isVisible():
            self._ensure_backend()

    def _recover(self) -> None:
        recovered = self.guarded("Recovery failed", lambda: self.state.ctx.recording.recover_interrupted(self.pid))
        if recovered:
            QMessageBox.information(
                self,
                "Recordings recovered",
                f"{len(recovered)} recording(s) were interrupted last time (crash or power loss). They have been "
                "recovered and are listed with their scene as 'recovered'.",
            )

    def _load_scenes(self) -> None:
        self.scenes = (
            self.guarded("Could not load scenes", lambda: self.state.ctx.recording.scene_status(self.pid)) or []
        )
        cur = self.prompter.current
        self.scene_list.blockSignals(True)
        self.scene_list.clear()
        for s in self.scenes:
            if s.selected_take_id:
                state = f"✓ take selected · {fmt_s(s.selected_duration_s)}"
            elif s.in_continuous:
                state = "✓ in continuous recording"
            else:
                state = f"not recorded · ≈ {fmt_s(s.est_duration_s)}"
            if s.takes > 1:
                state += f" · {s.takes} takes"
            mode = "voice-over" if s.presenter_mode == "voice_over" else "on camera"
            text = f"{s.order_index + 1:03d} · {s.title or '(untitled)'}\n{state} · {mode}"
            if s.script_changed:
                text += "\n⚠ script changed since recording"
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, s.scene_id)
            it.setForeground(QColor(WARN if s.script_changed else OK if s.recorded else "#E6E8EC"))
            self.scene_list.addItem(it)
        self.scene_list.blockSignals(False)
        if self.scenes:
            self.scene_list.setCurrentRow(max(0, min(cur, len(self.scenes) - 1)))
        done = sum(1 for s in self.scenes if s.recorded)
        self.summary.setText(
            f"{done} of {len(self.scenes)} scene(s) recorded."
            if self.scenes
            else "Write the script first (Script & Scenes) — the teleprompter shows it here."
        )
        self._load_takes()
        self._update_controls()

    def _update_disk(self) -> None:
        d = self.guarded("Disk check failed", lambda: self.state.ctx.recording.disk_status(self.pid))
        if d is None:
            return
        self.disk.setText(f"{d.free_bytes / 1024**3:.1f} GB free ≈ {int(d.minutes_left_hd)} min of HD video")
        self.disk.setStyleSheet(f"color:{BAD}" if d.low else f"color:{MUTED}")

    @property
    def scene_id(self) -> str | None:
        it = self.scene_list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _scene_selected(self, row: int) -> None:
        if row >= 0 and row != self.prompter.current:
            if self.phase == "recording" and self.mode.currentData() == "scene":
                pass  # moving the list while recording a scene take does not move the prompter
            else:
                self.prompter.jump_to(row)
        self._load_takes()
        self._update_controls()

    def _prompter_scene(self, idx: int) -> None:
        if 0 <= idx < self.scene_list.count() and self.scene_list.currentRow() != idx:
            self.scene_list.blockSignals(True)
            self.scene_list.setCurrentRow(idx)
            self.scene_list.blockSignals(False)
            self._load_takes()
        if self.phase == "recording" and self.mode.currentData() == "continuous" and self.take and self.backend:
            sid = self.prompter.blocks[idx].scene_id
            self.guarded(
                "Could not add marker",
                lambda: self.state.ctx.recording.add_marker(
                    self.pid, self.take.id, self.backend.position_ms() * 1000, "scene_start", sid
                ),
            )
            self.rec_label.setToolTip(f"Scene {idx + 1} marked")

    def _load_takes(self) -> None:
        self.take_list.clear()
        if not self.pid:
            return
        continuous = self.mode.currentData() == "continuous"
        free = self.mode.currentData() == "free"
        sid = self.scene_id
        if free:
            takes = self.guarded(
                "Could not load takes", lambda: self.state.ctx.recording.list_takes(self.pid, free=True)
            )
            self.takes_title.setText("Free recordings (assign each to a scene)")
        elif continuous:
            takes = self.guarded(
                "Could not load takes", lambda: self.state.ctx.recording.list_takes(self.pid, continuous=True)
            )
            self.takes_title.setText("Continuous recordings (all scenes)")
        elif sid:
            takes = self.guarded("Could not load takes", lambda: self.state.ctx.recording.list_takes(self.pid, sid))
            idx = self.scene_list.currentRow()
            self.takes_title.setText(f"Scene {idx + 1}")
        else:
            takes = []
        for t in takes or []:
            if free:
                if t.mode != "free":
                    continue
            elif t.mode != ("continuous" if continuous else "scene") and not (not continuous and t.mode == "free"):
                continue
            star = "★ " if t.is_selected else ""
            when = t.created_at.strftime("%d %b %H:%M") if t.created_at else ""
            label = f"Part {t.take_number}" if continuous else f"Take {t.take_number}"
            if free:
                label = f"Free take {t.take_number}"
            extra = []
            if t.status not in ("ok",):
                extra.append(t.status)
            if t.kind == "audio_only":
                extra.append("voice only")
            if t.script_changed:
                extra.append("⚠ script changed")
            if continuous:
                extra.append(f"{sum(1 for m in t.markers if m.kind == 'scene_start')} scene marks")
            if free:
                extra.append(f"→ {t.scene_label}" if t.scene_label else "not assigned to a scene yet")
            elif t.mode == "free":
                extra.append("free recording")
            if not t.file_exists:
                extra.append("FILE MISSING")
            text = f"{star}{label} · {fmt_s(t.duration_s)} · {when}" + (f"\n{' · '.join(extra)}" if extra else "")
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, t)
            if t.status == "rejected":
                it.setForeground(QColor(MUTED))
            elif t.is_selected:
                it.setForeground(QColor(OK))
            elif t.status in ("corrupt",) or not t.file_exists:
                it.setForeground(QColor(BAD))
            self.take_list.addItem(it)
        self._update_take_buttons()

    @property
    def selected_take(self) -> TakeDTO | None:
        it = self.take_list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _update_take_buttons(self) -> None:
        t = self.selected_take
        busy = self.phase != "idle"
        free = self.mode.currentData() == "free"
        if busy:
            why = "not while recording"
        elif t is None:
            why = "select a take in the list first"
        else:
            why = ""
        if why:
            use_why = why
        elif t.mode == "continuous":
            use_why = "continuous recordings are split into scenes automatically"
        elif t.scene_id is None:
            use_why = "assign this free recording to a scene first"
        elif t.is_selected:
            use_why = "it is already the take used for this scene"
        elif t.status == "rejected":
            use_why = "it was rejected; press Restore first"
        elif t.status not in ("ok", "recovered"):
            use_why = "this take is damaged and cannot be used"
        else:
            use_why = ""
        self.btn_use.setVisible(not free)
        set_enabled_why(self.btn_use, not use_why, use_why)
        set_enabled_why(self.btn_reject, not why, why)
        self.btn_reject.setText("Restore" if t and t.status == "rejected" else "Reject")
        file_why = why or ("" if t and t.file_exists else "the file is missing")
        set_enabled_why(self.btn_play, not file_why, file_why)
        set_enabled_why(self.btn_show, not file_why, file_why)
        self.btn_assign.setVisible(free)
        assign_why = why or ("" if self.scenes else "there are no scenes yet; write the script first (Script & Scenes)")
        set_enabled_why(self.btn_assign, not assign_why, assign_why)

    # ------------------------------------------------------------------ prompter settings

    def _wpm_changed(self, v: int) -> None:
        self.prompter.set_wpm(v)
        self.state.ctx.settings.update(prompter_wpm=v)

    def _font_changed(self, v: int) -> None:
        self.prompter.set_font_pt(v)
        self.state.ctx.settings.update(prompter_font_pt=v)

    def _width_changed(self, v: int) -> None:
        self.prompter.set_width_pct(v)
        self.state.ctx.settings.update(prompter_width_pct=v)

    def _mirror_changed(self, on: bool) -> None:
        self.prompter.set_mirror(on)
        self.state.ctx.settings.update(prompter_mirror=on)

    def toggle_detached(self) -> None:
        if self.prompter_window is None:
            win = TeleprompterWindow(self._redock)
            geo = self.state.ctx.settings.settings.prompter_geometry
            if geo:
                win.restoreGeometry(QByteArray.fromBase64(geo.encode()))
            self.prompter_holder.removeWidget(self.prompter)
            win.lay.addWidget(self.prompter)
            self._install_shortcuts(win)
            self.prompter_window = win
            self.detached_note.show()
            self.btn_detach.setText("Dock here")
            win.show()
        else:
            self.prompter_window.close()

    def _redock(self) -> None:
        win = self.prompter_window
        if win is None:
            return
        self.state.ctx.settings.update(prompter_geometry=bytes(win.saveGeometry().toBase64()).decode())
        win.lay.removeWidget(self.prompter)
        self.prompter.setParent(None)
        self.prompter_holder.insertWidget(0, self.prompter)
        self.prompter.show()
        self.shortcuts = [s for s in self.shortcuts if s.parent() is not win]
        self.prompter_window = None
        self.detached_note.hide()
        self.btn_detach.setText("Pop out")

    # ------------------------------------------------------------------ recording

    def _update_controls(self) -> None:
        has_dev = self.backend is not None and (
            self.camera.currentData() not in (None, NO_CAMERA) or self.mic.currentData() is not None
        )
        has_scenes = bool(self.scenes)
        idle = self.phase == "idle"
        mode = self.mode.currentData()
        continuous = mode == "continuous"
        if self.phase == "recording":
            self.btn_record.setText("■  Stop  (F9)")
        elif self.phase == "paused":
            self.btn_record.setText("■  Finish  (F9)")
        else:
            self.btn_record.setText("●  Record  (F9)")
        if not idle:
            rec_why = ""
        elif self.backend is None:
            rec_why = "the camera/microphone system is not ready; open this page again"
        elif not has_dev:
            rec_why = "choose a camera or a microphone above"
        elif mode != "free" and not has_scenes:
            rec_why = "there is no script yet; write one in Script & Scenes, or switch Mode to 'Free recording'"
        elif mode == "scene" and not self.scene_id:
            rec_why = "select the scene to record in the list on the left"
        else:
            rec_why = ""
        set_enabled_why(self.btn_record, not rec_why, rec_why)
        self.btn_pause.setVisible(continuous)
        set_enabled_why(self.btn_pause, self.phase in ("recording", "paused"), "only while recording")
        self.btn_pause.setText("Resume" if self.phase == "paused" else "Pause")
        self.btn_retake.setVisible(continuous)
        set_enabled_why(self.btn_retake, self.phase == "recording", "only while recording")
        for w in (self.mode, self.camera, self.mic, self.btn_devices):
            set_enabled_why(w, idle, "not while recording; stop first")
        set_enabled_why(
            self.fmt,
            idle and self.fmt.count() > 0,
            "not while recording; stop first" if not idle else "no camera is selected",
        )
        self._update_hint(idle, has_dev, has_scenes, mode)
        self._update_take_buttons()

    def _update_hint(self, idle: bool, has_dev: bool, has_scenes: bool, mode: str) -> None:
        if not idle:
            self.hint.clear()
        elif mode != "free" and not has_scenes:
            self.hint.show_hint(
                "No script yet, so there is nothing for the teleprompter. Write or paste the script first, or "
                "record right away and assign the take to a scene later.",
                [
                    ("Write the script", lambda: self.state.request_page.emit("script")),
                    ("Record without script", self.use_free_mode),
                ],
            )
        elif self.backend is not None and not has_dev:
            self.hint.show_hint("Choose a camera or a microphone above to record.")
        elif mode == "free" and has_scenes:
            self.hint.show_hint(
                "Free recording: the take is not linked to a scene. Use 'Assign to scene…' afterwards so the "
                "editor can use it."
            )
        else:
            self.hint.clear()

    def use_free_mode(self) -> None:
        self.mode.setCurrentIndex(self.mode.findData("free"))

    def _mode_changed(self) -> None:
        self._end_session()
        self._load_takes()
        self._update_controls()

    def _ensure_session(self) -> str:
        cam = self.camera.currentData()
        cam = None if cam == NO_CAMERA else cam
        fmt: CameraFormat | None = self.fmt.currentData() if cam else None
        key = (self.pid, self.mode.currentData(), cam, self.mic.currentData(), fmt.key if fmt else None)
        if self.session_id is None or self.session_key != key:
            self._end_session()
            self.session_id = self.state.ctx.recording.start_session(
                self.pid,
                self.mode.currentData(),
                cam,
                self.mic.currentData(),
                f"{fmt.width}x{fmt.height}" if fmt else None,
                fmt.fps if fmt else None,
            )
            self.session_key = key
        return self.session_id

    def _end_session(self) -> None:
        if self.session_id and self.pid and self.phase in ("idle",):
            sid = self.session_id
            self.guarded("Could not close the session", lambda: self.state.ctx.recording.end_session(self.pid, sid))
            self.session_id = None
            self.session_key = None

    def toggle_record(self) -> None:
        if self.phase == "idle":
            self.start_recording()
        elif self.phase == "countdown":
            self._escape()
        elif self.phase in ("recording", "paused"):
            self.stop_recording()

    def start_recording(self) -> None:
        if self.backend is None or self.phase != "idle" or not self.btn_record.isEnabled():
            return
        d = self.guarded("Disk check failed", lambda: self.state.ctx.recording.disk_status(self.pid))
        if d is not None and d.low:
            ans = QMessageBox.warning(
                self,
                "Low disk space",
                f"Only {d.free_bytes / 1024**3:.1f} GB free (about {int(d.minutes_left_hd)} minutes of HD video). "
                "Record anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self.prompter.pause()
        if self.mode.currentData() == "scene":
            self.prompter.jump_to(max(0, self.scene_list.currentRow()))
        n = self.state.ctx.settings.settings.record_countdown_s
        if n > 0:
            self.phase = "countdown"
            self._countdown_left = n
            self.countdown.setText(str(n))
            self.preview_stack.setCurrentWidget(self.countdown)
            self._countdown_timer.start()
            self._update_controls()
        else:
            self._begin()

    def _countdown_tick(self) -> None:
        self._countdown_left -= 1
        if self._countdown_left > 0:
            self.countdown.setText(str(self._countdown_left))
            return
        self._countdown_timer.stop()
        self.preview_stack.setCurrentIndex(self._preview_index())
        self._begin()

    def _begin(self) -> None:
        kind = "audio_only" if self.camera.currentData() in (None, NO_CAMERA) else "av"
        try:
            session = self._ensure_session()
            sid = self.scene_id if self.mode.currentData() == "scene" else None
            self.take = self.state.ctx.recording.begin_take(self.pid, session, sid, kind)
            self.phase = "recording"
            self.rec_label.setText("● starting…")
            self.backend.start(Path(self.take.file_path))
        except Exception as exc:
            log.exception("Could not start recording")
            if self.take is not None:
                t, reason = self.take, str(exc)
                self.guarded("Cleanup failed", lambda: self.state.ctx.recording.abort_take(self.pid, t.id, reason))
                self.take = None
            self.phase = "idle"
            self.rec_label.setText("")
            show_error(self, "Could not start recording", exc)
        self._update_controls()

    def _on_started(self) -> None:
        self.rec_label.setText("● REC 00:00")
        self.rec_label.setStyleSheet(f"font-size:14pt;font-weight:600;color:{BAD};")
        if self.mode.currentData() == "continuous" and self.take is not None:
            sid = self.prompter.blocks[self.prompter.current].scene_id
            t = self.take
            self.guarded(
                "Marker failed", lambda: self.state.ctx.recording.add_marker(self.pid, t.id, 0, "scene_start", sid)
            )
        if self.auto_scroll.isChecked():
            self.prompter.play()

    def _on_duration(self, ms: int) -> None:
        if self.phase == "recording":
            self.rec_label.setText(f"● REC {fmt_ms(ms)}")

    def stop_recording(self) -> None:
        if self.phase == "paused":
            self.phase = "idle"
            self.rec_label.setText("")
            self._after_take()
            return
        if self.phase != "recording" or self.backend is None:
            return
        self.phase = "stopping"
        self.rec_label.setText("■ finishing file…")
        self.prompter.pause()
        self._update_controls()
        self.backend.stop()

    def toggle_pause(self) -> None:
        """Continuous mode: pause finishes the current part; resume starts the next part of the same session."""
        if self.phase == "recording":
            self._pausing = True
            self.stop_recording()
        elif self.phase == "paused":
            self.phase = "idle"
            self._begin()

    def _on_stopped(self, duration_ms: int) -> None:
        take = self.take
        self.take = None
        pausing = self._pausing
        self._pausing = False
        self.rec_label.setStyleSheet("font-size:14pt;font-weight:600;")
        if take is None:
            self.phase = "idle"
            self._update_controls()
            return
        pid = self.pid
        svc = self.state.ctx.recording

        def done(t: TakeDTO) -> None:
            self.phase = "paused" if pausing else "idle"
            self.rec_label.setText(
                "❚❚ paused — Resume continues in a new part" if pausing else f"Saved take · {fmt_s(t.duration_s)}"
            )
            self._after_take()

        def failed(exc, _tb) -> None:
            self.phase = "idle"
            self.rec_label.setText("")
            self._after_take()
            show_error(self, "The take could not be saved", exc)

        run_in_background(lambda: svc.finish_take(pid, take.id, duration_ms * 1000), done, failed, owner=self)

    def _on_failed(self, msg: str) -> None:
        take = self.take
        self.take = None
        was = self.phase
        self.phase = "idle"
        self.prompter.pause()
        self.rec_label.setText("")
        self.rec_label.setStyleSheet("font-size:14pt;font-weight:600;")
        if take is not None:
            self.guarded("Cleanup failed", lambda: self.state.ctx.recording.abort_take(self.pid, take.id, msg))
        self._after_take()
        if was in ("recording", "stopping"):
            show_error(self, "Recording stopped", f"{msg}\n\nAnything recorded until the error was kept.")
        else:
            self._device_message(msg)

    def _after_take(self) -> None:
        self._load_scenes()
        self._update_disk()
        self.state.project_changed.emit(self.pid)
        self._update_controls()

    def mark_retake(self) -> None:
        if self.phase != "recording" or self.mode.currentData() != "continuous" or not self.take or not self.backend:
            return
        sid = self.prompter.blocks[self.prompter.current].scene_id
        t = self.take
        pos = self.backend.position_ms() * 1000
        if self.guarded(
            "Marker failed", lambda: self.state.ctx.recording.add_marker(self.pid, t.id, pos, "retake_flag", sid)
        ):
            self.rec_label.setToolTip("Retake marked")

    # ------------------------------------------------------------------ takes

    def use_take(self) -> None:
        t = self.selected_take
        if t and self.guarded(
            "Could not select the take", lambda: self.state.ctx.recording.select_take(self.pid, t.id)
        ):
            self._after_take()

    def assign_take(self) -> None:
        t = self.selected_take
        if t is None or t.mode != "free" or not self.scenes:
            return
        labels = [f"Scene {s.order_index + 1} · {s.title or '(untitled)'}" for s in self.scenes]
        options = [*labels, "(not assigned)"]
        current = next((i for i, s in enumerate(self.scenes) if s.scene_id == t.scene_id), len(labels))
        choice, ok = QInputDialog.getItem(
            self, "Assign to scene", f"Use free take {t.take_number} for:", options, current, False
        )
        if not ok:
            return
        idx = options.index(choice)
        sid = self.scenes[idx].scene_id if idx < len(self.scenes) else None
        if self.guarded("Could not assign the take", lambda: self.state.ctx.recording.assign_take(self.pid, t.id, sid)):
            self._after_take()

    def reject_take(self) -> None:
        t = self.selected_take
        if t is None:
            return
        svc = self.state.ctx.recording
        fn = svc.restore_take if t.status == "rejected" else svc.reject_take
        if self.guarded("Could not update the take", lambda: fn(self.pid, t.id)):
            self._after_take()

    def play_take(self) -> None:
        t = self.selected_take
        if t and t.file_exists:
            QDesktopServices.openUrl(QUrl.fromLocalFile(t.file_path))

    def show_take(self) -> None:
        t = self.selected_take
        if t and t.file_exists:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(t.file_path).parent)))

    def closeEvent(self, e) -> None:
        if self.prompter_window is not None:
            self.prompter_window.close()
        super().closeEvent(e)
