"""Automatic Edit page (Milestone 5): transcribe the recordings, generate the edit, review it on a timeline.

Hand editing of the timeline (trim, move, replace, undo) is Milestone 6; this page shows the generated edit
read-only and explains every choice and every gap.
"""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QVBoxLayout,
)

from documentary_studio.editing.plan import PlannerParams
from documentary_studio.editing.service import TimelineDTO, TimelineItemDTO
from documentary_studio.editing.transcribe import MODELS, cuda_available, model_ready
from documentary_studio.ui.editing.track_view import TrackHeader, TrackView, fmt_time
from documentary_studio.ui.pages.base import ProjectPage
from documentary_studio.ui.theme import BAD, MUTED, OK, WARN
from documentary_studio.ui.widgets.common import Card, HintBar, muted, primary_button, set_enabled_why, show_error
from documentary_studio.ui.workers import run_in_background

log = logging.getLogger(__name__)

POLICIES = [
    ("mixed", "Mixed: presenter intro, then footage"),
    ("pip", "Footage with presenter picture-in-picture"),
    ("presenter_led", "Presenter-led with footage cutaways"),
]


class _Bridge(QObject):
    progress = Signal(float, str)


class EditPage(ProjectPage):
    title_text = "Automatic Edit"

    def __init__(self, state) -> None:
        super().__init__(state)
        self.timeline: TimelineDTO | None = None
        self._cancel: threading.Event | None = None
        self._transcribing = False
        self.bridge = _Bridge()
        self.bridge.progress.connect(self._on_progress)
        root = QVBoxLayout(self.content)
        root.setContentsMargins(0, 0, 0, 0)
        self.hint = HintBar()
        root.addWidget(self.hint)

        top = QHBoxLayout()
        # ---- step 1: transcription
        tc = Card("1 · Transcribe the recordings")
        tc.body.addWidget(
            muted(
                "Runs on this computer; nothing is uploaded. Finds where each sentence starts and ends, so cuts "
                "fall between words and repeated sentences are removed."
            )
        )
        self.tr_status = QLabel("")
        tc.body.addWidget(self.tr_status)
        row = QHBoxLayout()
        row.addWidget(QLabel("Model"))
        self.model = QComboBox()
        for name, (size, what) in MODELS.items():
            self.model.addItem(f"{name} — {size}, {what}", name)
        row.addWidget(self.model, 1)
        tc.body.addLayout(row)
        self.device = muted("")
        tc.body.addWidget(self.device)
        brow = QHBoxLayout()
        self.btn_transcribe = primary_button("Transcribe")
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.hide()
        self.btn_retranscribe = QPushButton("Transcribe again")
        self.btn_retranscribe.setToolTip("Transcribe all used recordings again, e.g. with a larger model.")
        brow.addWidget(self.btn_transcribe)
        brow.addWidget(self.btn_stop)
        brow.addWidget(self.btn_retranscribe)
        brow.addStretch(1)
        tc.body.addLayout(brow)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.hide()
        self.progress_text = muted("")
        tc.body.addWidget(self.progress)
        tc.body.addWidget(self.progress_text)
        top.addWidget(tc, 1)

        # ---- step 2: generate
        gc = Card("2 · Generate the edit")
        form = QFormLayout()
        self.policy = QComboBox()
        for key, label in POLICIES:
            self.policy.addItem(label, key)
        form.addRow("Presenter", self.policy)
        shots = QHBoxLayout()
        self.min_shot = QDoubleSpinBox()
        self.min_shot.setRange(1.0, 10.0)
        self.min_shot.setSingleStep(0.5)
        self.min_shot.setSuffix(" s")
        self.max_shot = QDoubleSpinBox()
        self.max_shot.setRange(2.0, 30.0)
        self.max_shot.setSingleStep(0.5)
        self.max_shot.setSuffix(" s")
        shots.addWidget(self.min_shot)
        shots.addWidget(QLabel("to"))
        shots.addWidget(self.max_shot)
        shots.addStretch(1)
        form.addRow("Footage shot length", shots)
        self.dates = QCheckBox("Suggest date captions when a date is spoken")
        self.fallback = QCheckBox("Show the presenter where footage runs out")
        self.fallback.setToolTip(
            "For scenes recorded on camera. Without it (and in voice-over scenes) such gaps get a NEEDS FOOTAGE slate."
        )
        form.addRow("", self.dates)
        form.addRow("", self.fallback)
        gc.body.addLayout(form)
        grow = QHBoxLayout()
        self.btn_generate = primary_button("Generate automatic edit")
        self.btn_generate.setToolTip("Creates a new timeline version. Earlier versions are kept.")
        grow.addWidget(self.btn_generate)
        grow.addStretch(1)
        gc.body.addLayout(grow)
        vrow = QHBoxLayout()
        vrow.addWidget(QLabel("Version"))
        self.versions = QComboBox()
        self.versions.setMinimumWidth(200)
        vrow.addWidget(self.versions, 1)
        self.btn_current = QPushButton("Use this version")
        vrow.addWidget(self.btn_current)
        gc.body.addLayout(vrow)
        top.addWidget(gc, 1)
        root.addLayout(top)

        # ---- timeline + attention
        split = QSplitter(Qt.Orientation.Horizontal)
        tlc = Card()
        head = QHBoxLayout()
        self.tl_title = QLabel("Timeline")
        self.tl_title.setObjectName("CardTitle")
        head.addWidget(self.tl_title)
        head.addStretch(1)
        legend = QLabel(
            f"<span style='color:#3F7FBF'>■</span> presenter  <span style='color:#2E9E6E'>■</span> video  "
            f"<span style='color:#5FA88F'>■</span> image  <span style='color:{BAD}'>■</span> needs footage  "
            f"<span style='color:#8E6FB5'>■</span> text  <span style='color:#5C6473'>■</span> narration"
        )
        legend.setObjectName("Muted")
        head.addWidget(legend)
        head.addSpacing(12)
        head.addWidget(QLabel("Zoom"))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(2, 120)
        self.zoom.setValue(24)
        self.zoom.setFixedWidth(140)
        head.addWidget(self.zoom)
        tlc.body.addLayout(head)
        area = QHBoxLayout()
        area.setSpacing(0)
        self.header = TrackHeader()
        area.addWidget(self.header, 0, Qt.AlignmentFlag.AlignTop)
        self.view = TrackView()
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.view)
        self.scroll.setWidgetResizable(False)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(self.header.sizeHint().height() + 18)
        area.addWidget(self.scroll, 1)
        tlc.body.addLayout(area)
        self.detail = muted("Click an item on the timeline to see what it is and why it was chosen.")
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setMinimumHeight(86)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        tlc.body.addWidget(self.detail)
        tlc.body.addWidget(
            muted(
                "This is the generated edit, shown read-only. Trimming, moving and replacing clips by hand, with "
                "undo, comes with the Timeline Editor (Milestone 6); rendering to MP4 with Milestone 7."
            )
        )
        tlc.body.addStretch(1)
        split.addWidget(tlc)
        ac = Card("Needs attention")
        self.attention = QListWidget()
        self.attention.setWordWrap(True)
        ac.body.addWidget(self.attention, 1)
        split.addWidget(ac)
        split.setSizes([900, 360])
        split.setStretchFactor(0, 1)
        root.addWidget(split, 1)

        self.register_busy(self.btn_generate, self.btn_current)
        self.btn_transcribe.clicked.connect(lambda: self.transcribe(False))
        self.btn_retranscribe.clicked.connect(lambda: self.transcribe(True))
        self.btn_stop.clicked.connect(self._stop)
        self.btn_generate.clicked.connect(self.generate)
        self.btn_current.clicked.connect(self.use_version)
        self.versions.currentIndexChanged.connect(lambda _i: self._show_version())
        self.zoom.valueChanged.connect(lambda v: self.view.set_zoom(float(v)))
        self.view.item_selected.connect(self._item_selected)
        self.view.scene_selected.connect(self._scene_clicked)
        self.attention.itemClicked.connect(self._attention_clicked)
        self.model.currentIndexChanged.connect(self._model_changed)

    # ------------------------------------------------------------------ loading

    def reload(self) -> None:
        if not self.pid:
            return
        ctx = self.state.ctx
        st = ctx.settings.settings
        self.model.blockSignals(True)
        self.model.setCurrentIndex(max(0, self.model.findData(st.transcription_model)))
        self.model.blockSignals(False)
        params = self.guarded("Could not load the edit settings", lambda: ctx.editing.default_params(self.pid))
        if params is not None:
            self.policy.setCurrentIndex(max(0, self.policy.findData(params.policy)))
            self.min_shot.setValue(params.min_shot_s)
            self.max_shot.setValue(params.max_shot_s)
            self.dates.setChecked(params.date_lower_thirds)
            self.fallback.setChecked(params.presenter_when_no_footage)
        self._load_status()
        self._load_versions()

    def _load_status(self) -> None:
        ctx = self.state.ctx
        rows = self.guarded("Could not read the recordings", lambda: ctx.editing.transcription_status(self.pid)) or []
        done = sum(1 for r in rows if r.transcribed)
        self._status_rows = rows
        if not rows:
            self.tr_status.setText("No recordings yet. The edit can still be generated with estimated timing.")
            self.tr_status.setStyleSheet(f"color:{MUTED}")
        else:
            self.tr_status.setText(f"{done} of {len(rows)} recording(s) used in the edit are transcribed.")
            self.tr_status.setStyleSheet(f"color:{OK if done == len(rows) else WARN}")
            self.tr_status.setToolTip("\n".join(f"{'✓' if r.transcribed else '•'} {r.label}" for r in rows))
        name = self.model.currentData()
        ready = model_ready(ctx.editing.models_root, name)
        gpu = cuda_available()
        self.device.setText(
            ("NVIDIA GPU found: transcription uses it. " if gpu else "Runs on the CPU (no usable NVIDIA GPU found). ")
            + ("Model downloaded." if ready else f"The model downloads once on first use ({MODELS[name][0]}).")
        )
        self._update_buttons()

    def _load_versions(self, select_id: str | None = None) -> None:
        tls = self.guarded("Could not load timelines", lambda: self.state.ctx.editing.list_timelines(self.pid)) or []
        self.versions.blockSignals(True)
        self.versions.clear()
        row = 0
        for i, t in enumerate(tls):
            when = t.created_at.strftime("%d %b %H:%M") if t.created_at else ""
            mark = " ★ current" if t.is_current else ""
            self.versions.addItem(f"v{t.version} · {fmt_time(t.duration_s)} · {when}{mark}", t.id)
            if (select_id and t.id == select_id) or (not select_id and t.is_current):
                row = i
        self.versions.blockSignals(False)
        if tls:
            self.versions.setCurrentIndex(row)
        self._show_version()

    def _show_version(self) -> None:
        tid = self.versions.currentData()
        tl = (
            self.guarded("Could not load the timeline", lambda: self.state.ctx.editing.get_timeline(self.pid, tid))
            if tid
            else None
        )
        self.timeline = tl
        self.view.set_timeline(tl)
        self.view.set_zoom(float(self.zoom.value()))
        self.detail.setText("Click an item on the timeline to see what it is and why it was chosen.")
        self.attention.clear()
        if tl is None:
            self.tl_title.setText("Timeline")
            self.summary.setText("No edit generated yet.")
        else:
            self.tl_title.setText(f"Timeline v{tl.version} · {fmt_time(tl.duration_s)}")
            self.summary.setText(
                f"Version {tl.version}{' (current)' if tl.is_current else ''}: {len(tl.scenes)} scene(s), "
                f"{fmt_time(tl.duration_s)} long, {tl.attention} point(s) need attention."
            )
            for sc in tl.scenes:
                for msg in sc.attention:
                    self._add_note(sc.scene_id, f"⚠ Scene {sc.number} · {sc.title}\n{msg}", BAD)
            for sc in tl.scenes:
                for msg in sc.info:
                    self._add_note(sc.scene_id, f"ⓘ Scene {sc.number} · {sc.title}\n{msg}", MUTED)
            if not self.attention.count():
                self._add_note(None, "✓ Nothing needs attention in this version.", OK)
        self._update_buttons()

    def _add_note(self, scene_id: str | None, text: str, color: str) -> None:
        from PySide6.QtGui import QColor

        it = QListWidgetItem(text)
        it.setData(Qt.ItemDataRole.UserRole, scene_id)
        it.setForeground(QColor(color))
        self.attention.addItem(it)

    # ------------------------------------------------------------------ actions

    def update_actions(self) -> None:
        self._update_buttons()

    def _update_buttons(self) -> None:
        rows = getattr(self, "_status_rows", [])
        pending = [r for r in rows if not r.transcribed and r.file_exists]
        busy = self._transcribing or self.is_busy
        why = "wait until the current task has finished" if busy else ""
        set_enabled_why(
            self.btn_transcribe,
            not busy and bool(pending),
            why or ("all used recordings are transcribed" if rows else "there are no recordings yet"),
        )
        set_enabled_why(self.btn_retranscribe, not busy and bool(rows), why or "there are no recordings yet")
        set_enabled_why(self.model, not busy, why)
        cur = self.versions.currentData()
        set_enabled_why(
            self.btn_current,
            not busy and bool(cur) and not (self.timeline and self.timeline.is_current),
            why or ("this version is already the current one" if cur else "no version generated yet"),
        )
        if not busy and pending:
            self.hint.show_hint(
                f"{len(pending)} recording(s) are not transcribed yet. The edit still works, but cuts are only "
                "exact (and repeated sentences removed) after transcription.",
                [("Transcribe now", lambda: self.transcribe(False))],
            )
        else:
            self.hint.clear()

    def _model_changed(self) -> None:
        self.state.ctx.settings.update(transcription_model=self.model.currentData())
        self._load_status()

    def params(self) -> PlannerParams:
        return PlannerParams(
            policy=self.policy.currentData(),
            min_shot_s=self.min_shot.value(),
            max_shot_s=max(self.max_shot.value(), self.min_shot.value() + 0.5),
            date_lower_thirds=self.dates.isChecked(),
            presenter_when_no_footage=self.fallback.isChecked(),
        )

    def transcribe(self, force: bool) -> None:
        if not self.pid or self._transcribing:
            return
        pid, editing = self.pid, self.state.ctx.editing
        self._cancel = cancel = threading.Event()
        self._transcribing = True
        self.btn_stop.show()
        self.progress.show()
        self.progress.setValue(0)
        self.progress_text.setText("Starting…")
        self._update_buttons()
        bridge = self.bridge

        def done(rep) -> None:
            self._finish_transcription()
            parts = [f"Transcribed {rep.transcribed} recording(s)" + (f" on the {rep.device}." if rep.device else ".")]
            if cancel.is_set():
                parts.append("Stopped before all recordings were done.")
            parts += rep.errors
            self.progress_text.setText(" ".join(parts))
            self.progress_text.setStyleSheet(f"color:{BAD}" if rep.errors else "")

        def fail(exc, _tb) -> None:
            self._finish_transcription()
            self.progress_text.setText("")
            show_error(self, "Transcription failed", exc)

        run_in_background(
            lambda: editing.transcribe(pid, force=force, progress=bridge.progress.emit, cancel=cancel),
            done,
            fail,
            owner=self,
        )

    def _finish_transcription(self) -> None:
        self._transcribing = False
        self.btn_stop.hide()
        self.progress.hide()
        self._load_status()

    def _on_progress(self, frac: float, text: str) -> None:
        self.progress.setValue(int(frac * 1000))
        self.progress_text.setText(text)
        self.progress_text.setStyleSheet("")

    def _stop(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.progress_text.setText("Stopping after the current part…")

    def generate(self) -> None:
        if not self.pid:
            return
        pid, editing, params = self.pid, self.state.ctx.editing, self.params()
        self.run_task(
            "Generating the edit…",
            lambda: editing.generate(pid, params),
            lambda tl: (self._load_versions(tl.id), self.state.project_changed.emit(pid)),
            "Could not generate the edit",
        )

    def use_version(self) -> None:
        tid = self.versions.currentData()
        if not tid:
            return

        def switch() -> bool:
            self.state.ctx.editing.set_current(self.pid, tid)
            return True

        if self.guarded("Could not switch version", switch):
            self._load_versions(tid)

    # ------------------------------------------------------------------ details

    def _item_selected(self, it: TimelineItemDTO | None) -> None:
        if it is None:
            self.detail.setText("Click an item on the timeline to see what it is and why it was chosen.")
            return
        what = {
            "presenter": "Presenter (camera)",
            "broll": "Footage",
            "text": "Text on screen",
            "narration": "Narration (your voice)",
        }.get(it.track, it.track)
        lines = [f"<b>{what}</b> · {it.label or ''}"]
        lines.append(f"At {fmt_time(it.start_us / 1e6)} for {it.duration_us / 1e6:.1f} s")
        if it.ref_type in ("recording", "asset") and it.src_out_us is not None:
            lines.append(
                f"uses {it.src_in_us / 1e6:.1f}–{it.src_out_us / 1e6:.1f} s of the source file (nothing is cut on disk)"
            )
        if it.note:
            lines.append(f"Why: {it.note}")
        if it.transition_in:
            lines.append(f"Crossfade in ({it.transition_in.get('duration_us', 0) / 1e6:.1f} s, new chapter)")
        if "suggested" in it.flags:
            lines.append("<i>Suggestion: keep or delete it in the Timeline Editor.</i>")
        if it.ref_type == "slate":
            lines.append(
                f"<span style='color:{BAD}'>No approved footage for this part. Approve more media for "
                "the scene in the Media Library, then generate again.</span>"
            )
        self.detail.setText("<br>".join(lines))

    def _scene_clicked(self, scene_id: str) -> None:
        for i in range(self.attention.count()):
            if self.attention.item(i).data(Qt.ItemDataRole.UserRole) == scene_id:
                self.attention.setCurrentRow(i)
                return

    def _attention_clicked(self, item: QListWidgetItem) -> None:
        sid = item.data(Qt.ItemDataRole.UserRole)
        if sid:
            self.scroll.horizontalScrollBar().setValue(max(0, self.view.scene_x(sid) - 40))
