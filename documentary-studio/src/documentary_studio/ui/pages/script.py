"""Script & Scenes page: scene list, scene editor, full-script editing, AI generation, outline and versions."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.script.service import MergeReport, SceneDTO, SceneUpdate, ScriptDTO
from documentary_studio.script.text import estimate_duration_us, word_count
from documentary_studio.ui.pages.base import ProjectPage
from documentary_studio.ui.theme import MUTED, OK, WARN
from documentary_studio.ui.widgets.common import Card, muted, primary_button, set_enabled_why

PRESENTER_OPTIONS = [
    ("auto", "Automatic (decided by presentation style)"),
    ("on_camera", "On camera"),
    ("intro_then_vo", "On camera intro, then voice-over"),
    ("voice_over", "Voice-over only"),
]


def fmt_us(us: int) -> str:
    s = round(us / 1_000_000)
    return f"{s // 60}:{s % 60:02d}"


def _split(text: str) -> list[str]:
    return [x.strip() for x in text.replace(";", ",").split(",") if x.strip()]


def merge_summary(rep: MergeReport) -> str:
    parts = [f"{rep.added} added", f"{rep.updated} updated", f"{rep.unchanged} unchanged"]
    if rep.deleted:
        parts.append(f"{rep.deleted} removed")
    if rep.archived:
        parts.append(f"{rep.archived} archived (they have linked media or recordings, so they were kept)")
    text = "Scenes: " + ", ".join(parts) + "."
    if rep.reapproval_needed:
        text += f"\n{rep.reapproval_needed} approved scene(s) changed and need approval again."
    return text + "\nThe previous script text was saved as a version (Versions…)."


class FullScriptDialog(QDialog):
    def __init__(self, parent: QWidget, text: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Full script")
        self.resize(900, 720)
        lay = QVBoxLayout(self)
        lay.addWidget(
            muted(
                "Each scene starts with '## Title'. Optional lines in [brackets] under the title set scene details: "
                "[presenter: on camera | voice-over | intro then voice-over], [chapter], [visuals: …], "
                "[keywords: a, b], [footage: …], [on-screen: …], [graphics: …]. Text without '##' headings is split "
                "into scenes automatically. Applying keeps existing scenes "
                "(and their media/recordings) where they match."
            )
        )
        self.editor = QPlainTextEdit(text)
        f = self.editor.font()
        f.setPointSize(11)
        self.editor.setFont(f)
        lay.addWidget(self.editor, 1)
        self.count = muted("")
        lay.addWidget(self.count)
        self.editor.textChanged.connect(self._count)
        self._count()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        apply = bb.addButton("Apply to scenes", QDialogButtonBox.ButtonRole.AcceptRole)
        apply.setProperty("primary", True)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _count(self) -> None:
        self.count.setText(f"{word_count(self.editor.toPlainText())} words")


class GenerateDialog(QDialog):
    def __init__(
        self, parent: QWidget, provider_name: str, model: str, paid: bool, n_facts: int, has_scenes: bool
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Generate script with AI")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{provider_name}</b> · {model}"))
        notes = [f"The script is written only from your {n_facts} approved research fact(s)."]
        if paid:
            notes.append("This uses paid API tokens (a full script is typically tens of thousands of tokens).")
        if has_scenes:
            notes.append(
                "Existing scenes are merged: matching scenes keep their media and recordings; others with "
                "linked material are archived, not deleted. The current text is saved as a version."
            )
        for n in notes:
            lay.addWidget(muted("• " + n))
        lay.addWidget(QLabel("Additional instructions (optional)"))
        self.instructions = QPlainTextEdit()
        self.instructions.setPlaceholderText("e.g. Start with a cold open at the launch pad. Keep a hopeful tone.")
        self.instructions.setFixedHeight(110)
        lay.addWidget(self.instructions)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        go = bb.addButton("Generate", QDialogButtonBox.ButtonRole.AcceptRole)
        go.setProperty("primary", True)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class VersionsDialog(QDialog):
    def __init__(self, page: ScriptPage) -> None:
        super().__init__(page)
        self.page = page
        self.setWindowTitle("Script versions")
        self.resize(900, 600)
        lay = QHBoxLayout(self)
        self.list = QListWidget()
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        left = QVBoxLayout()
        left.addWidget(muted("Saved automatically before every bulk change."))
        left.addWidget(self.list, 1)
        self.btn_restore = primary_button("Restore this version")
        left.addWidget(self.btn_restore)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(280)
        lay.addWidget(lw)
        lay.addWidget(self.preview, 1)
        ctx, pid = page.state.ctx, page.pid
        self.snapshots = ctx.scripts.list_snapshots(pid)
        for snap in self.snapshots:
            self.list.addItem(f"Version {snap.version} · {snap.created_at}\n{snap.words} words · {snap.generated_by}")
        self.list.currentRowChanged.connect(
            lambda r: self.preview.setPlainText(ctx.scripts.snapshot_text(pid, self.snapshots[r].id) if r >= 0 else "")
        )
        set_enabled_why(self.btn_restore, bool(self.snapshots), "no earlier versions are saved yet")
        self.btn_restore.clicked.connect(self.accept)
        if self.snapshots:
            self.list.setCurrentRow(0)

    def selected_id(self) -> str | None:
        r = self.list.currentRow()
        return self.snapshots[r].id if r >= 0 else None


class FactPickerDialog(QDialog):
    def __init__(self, parent: QWidget, facts, selected: list[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Facts used in this scene")
        self.resize(720, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(muted("Tick the approved research facts this scene's narration relies on."))
        self.list = QListWidget()
        for f in facts:
            it = QListWidgetItem(f"{f.text}   — {f.source_title[:50]}")
            it.setData(Qt.ItemDataRole.UserRole, f.id)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if f.id in selected else Qt.CheckState.Unchecked)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def ids(self) -> list[str]:
        return [
            self.list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).checkState() == Qt.CheckState.Checked
        ]


class ScriptPage(ProjectPage):
    title_text = "Script & Scenes"

    def __init__(self, state) -> None:
        super().__init__(state)
        self.script: ScriptDTO | None = None
        self.current: SceneDTO | None = None
        self._fact_refs: list[str] = []
        self._loading = False
        self._dirty = False

        lay = QVBoxLayout(self.content)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.btn_generate = primary_button("Generate with AI…")
        self.btn_outline = QPushButton("Create outline")
        self.btn_outline.setToolTip("Build an opening/chapters/closing outline from approved facts, without AI.")
        self.btn_full = QPushButton("Edit full script…")
        self.btn_versions = QPushButton("Versions…")
        self.btn_thumb = QPushButton("Thumbnail prompt…")
        self.btn_thumb.setToolTip("Build a ready-to-paste prompt for Gemini / Midjourney to make the video thumbnail.")
        for b in (self.btn_generate, self.btn_outline, self.btn_full, self.btn_versions):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(self.btn_thumb)
        lay.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        self.scene_list = QListWidget()
        self.scene_list.currentRowChanged.connect(self._scene_selected)
        ll.addWidget(self.scene_list, 1)
        self.show_archived = QCheckBox("Show archived scenes")
        self.show_archived.toggled.connect(lambda _v: self.reload())
        ll.addWidget(self.show_archived)
        r1 = QHBoxLayout()
        self.btn_add = QPushButton("+ Add")
        self.btn_up = QPushButton("↑")
        self.btn_down = QPushButton("↓")
        self.btn_remove = QPushButton("Remove")
        for b in (self.btn_add, self.btn_up, self.btn_down, self.btn_remove):
            r1.addWidget(b)
        ll.addLayout(r1)
        r2 = QHBoxLayout()
        self.btn_approve = primary_button("Approve scene")
        self.btn_unapprove = QPushButton("Unapprove")
        self.btn_approve_all = QPushButton("Approve all")
        r2.addWidget(self.btn_approve)
        r2.addWidget(self.btn_unapprove)
        r2.addWidget(self.btn_approve_all)
        ll.addLayout(r2)
        split.addWidget(left)

        # scene editor
        editor_scroll = QScrollArea()
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor = Card()
        editor_scroll.setWidget(self.editor)
        self.scene_header = QLabel()
        self.scene_header.setStyleSheet("font-size:12pt; font-weight:600;")
        self.editor.body.addWidget(self.scene_header)
        form = QFormLayout()
        self.f_title = QLineEdit()
        self.f_presenter = QComboBox()
        for key, label in PRESENTER_OPTIONS:
            self.f_presenter.addItem(label, key)
        self.f_chapter = QCheckBox("Starts a new chapter")
        self.f_narration = QPlainTextEdit()
        self.f_narration.setMinimumHeight(220)
        f = self.f_narration.font()
        f.setPointSize(11)
        self.f_narration.setFont(f)
        self.narr_info = muted("")
        self.f_visual = QPlainTextEdit()
        self.f_visual.setFixedHeight(70)
        kw_row = QHBoxLayout()
        self.f_keywords = QLineEdit()
        self.f_keywords.setPlaceholderText("Comma-separated stock footage search phrases")
        self.btn_suggest = QPushButton("Suggest")
        kw_row.addWidget(self.f_keywords, 1)
        kw_row.addWidget(self.btn_suggest)
        kw_w = QWidget()
        kw_w.setLayout(kw_row)
        kw_row.setContentsMargins(0, 0, 0, 0)
        self.f_footage = QLineEdit()
        self.f_footage.setPlaceholderText("e.g. archival video, photograph, animation, map")
        self.f_onscreen = QLineEdit()
        self.f_graphics = QLineEdit()
        self.f_graphics.setPlaceholderText("e.g. timeline 1969–2022; map of launch site")
        facts_row = QHBoxLayout()
        self.facts_label = muted("")
        self.btn_facts = QPushButton("Choose facts…")
        facts_row.addWidget(self.facts_label, 1)
        facts_row.addWidget(self.btn_facts)
        facts_w = QWidget()
        facts_w.setLayout(facts_row)
        facts_row.setContentsMargins(0, 0, 0, 0)
        form.addRow("Title", self.f_title)
        form.addRow("Presenter", self.f_presenter)
        form.addRow("", self.f_chapter)
        form.addRow("Narration", self.f_narration)
        form.addRow("", self.narr_info)
        form.addRow("Visuals", self.f_visual)
        form.addRow("Search keywords", kw_w)
        form.addRow("Footage types", self.f_footage)
        form.addRow("On-screen text", self.f_onscreen)
        form.addRow("Graphics", self.f_graphics)
        form.addRow("Facts cited", facts_w)
        self.editor.body.addLayout(form)
        eb = QHBoxLayout()
        self.save_state = muted("", wrap=False)
        self.btn_revert = QPushButton("Revert")
        self.btn_save = primary_button("Save scene")
        self.btn_restore = QPushButton("Restore scene")
        eb.addWidget(self.save_state)
        eb.addStretch(1)
        eb.addWidget(self.btn_restore)
        eb.addWidget(self.btn_revert)
        eb.addWidget(self.btn_save)
        self.editor.body.addLayout(eb)
        split.addWidget(editor_scroll)
        split.setSizes([330, 700])
        lay.addWidget(split, 1)

        self.register_busy(self.btn_generate, self.btn_outline, self.btn_full, self.btn_versions)
        for w in (self.f_title, self.f_keywords, self.f_footage, self.f_onscreen, self.f_graphics):
            w.textEdited.connect(self._mark_dirty)
        for w in (self.f_narration, self.f_visual):
            w.textChanged.connect(self._mark_dirty)
        self.f_presenter.currentIndexChanged.connect(self._mark_dirty)
        self.f_chapter.toggled.connect(self._mark_dirty)
        self.f_narration.textChanged.connect(self._update_narr_info)
        self.btn_save.clicked.connect(self.save_scene)
        self.btn_revert.clicked.connect(lambda: self._load_scene(self.current))
        self.btn_restore.clicked.connect(self.restore_scene)
        self.btn_suggest.clicked.connect(self.suggest_keywords)
        self.btn_facts.clicked.connect(self.choose_facts)
        self.btn_add.clicked.connect(self.add_scene)
        self.btn_up.clicked.connect(lambda: self.move(-1))
        self.btn_down.clicked.connect(lambda: self.move(+1))
        self.btn_remove.clicked.connect(self.remove_scene)
        self.btn_approve.clicked.connect(lambda: self.approve([self.current.id] if self.current else [], True))
        self.btn_unapprove.clicked.connect(lambda: self.approve([self.current.id] if self.current else [], False))
        self.btn_approve_all.clicked.connect(self.approve_all)
        self.btn_generate.clicked.connect(self.generate)
        self.btn_outline.clicked.connect(self.outline)
        self.btn_full.clicked.connect(self.edit_full)
        self.btn_versions.clicked.connect(self.versions)
        self.btn_thumb.clicked.connect(self.thumbnail_prompt)
        self._load_scene(None)

    # ---------------------------------------------------------------- loading

    def reload(self, select_id: str | None = None) -> None:
        if not self.pid:
            return
        keep = select_id or (self.current.id if self.current else None)
        self.script = self.state.ctx.scripts.get_script(self.pid, include_archived=self.show_archived.isChecked())
        sc = self.script
        total, target = sc.total_duration_us, sc.target_duration_us
        diff = (total - target) / target if target else 0
        color = OK if abs(diff) <= 0.1 else WARN
        active = [s for s in sc.scenes if not s.archived]
        self.summary.setText(
            f"{len(active)} scenes · <span style='color:{color}'>{fmt_us(total)} estimated</span> / "
            f"{fmt_us(target)} target · {sc.approved_scenes}/{len(active)} approved"
            + (" · <span style='color:#3FB27F'>script approved</span>" if sc.all_approved else "")
        )
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self._loading = True
        self.scene_list.clear()
        row_to_select = 0 if sc.scenes else -1
        for i, s in enumerate(sc.scenes):
            mark = "✓ " if s.approved else ("⌫ " if s.archived else "")
            num = s.stable_key.split("_")[-1]
            item = QListWidgetItem(
                f"{mark}{num} · {s.title or 'Untitled'}\n      {fmt_us(s.est_duration_us)}"
                f"{' · chapter' if s.chapter_start else ''}"
                f"{' · archived' if s.archived else ''}"
            )
            if s.archived:
                item.setForeground(QColor(MUTED))
            elif s.approved:
                item.setForeground(QColor(OK))
            self.scene_list.addItem(item)
            if s.id == keep:
                row_to_select = i
        self._loading = False
        if row_to_select >= 0:
            self.scene_list.setCurrentRow(row_to_select)
            self._scene_selected(row_to_select)
        else:
            self._load_scene(None)
        provider = self.state.ctx.ai.default()
        set_enabled_why(
            self.btn_generate,
            provider.available,
            "no AI provider is set up (Settings → AI providers, optional). You can also write or paste the "
            "script yourself with 'Edit full script…', or start from 'Create outline'.",
        )

    def _scene_selected(self, row: int) -> None:
        if self._loading:
            return
        if self._dirty and self.current is not None:
            self.save_scene(quiet=True)  # incremental save when moving to another scene
            return
        scene = self.script.scenes[row] if self.script and 0 <= row < len(self.script.scenes) else None
        self._load_scene(scene)

    def _load_scene(self, scene: SceneDTO | None) -> None:
        self._loading = True
        self.current = scene
        has = scene is not None
        for w in (
            self.f_title,
            self.f_presenter,
            self.f_chapter,
            self.f_narration,
            self.f_visual,
            self.f_keywords,
            self.btn_suggest,
            self.f_footage,
            self.f_onscreen,
            self.f_graphics,
            self.btn_facts,
            self.btn_save,
            self.btn_revert,
        ):
            w.setEnabled(has and not scene.archived)
        why = "select a scene in the list first" if not has else "this scene is removed; press 'Restore scene' first"
        for b in (self.btn_up, self.btn_down, self.btn_remove, self.btn_approve, self.btn_unapprove):
            set_enabled_why(b, has and not scene.archived, why)
        for b in (self.btn_suggest, self.btn_facts, self.btn_save, self.btn_revert):
            set_enabled_why(b, has and not scene.archived, why)
        self.btn_restore.setVisible(has and scene.archived)
        if scene is None:
            self.scene_header.setText(
                "No scene selected"
                if self.script and self.script.scenes
                else "No scenes yet — write the script, create an outline or generate it with AI."
            )
            for w in (self.f_title, self.f_keywords, self.f_footage, self.f_onscreen, self.f_graphics):
                w.setText("")
            self.f_narration.setPlainText("")
            self.f_visual.setPlainText("")
            self.facts_label.setText("")
        else:
            state = "approved" if scene.approved else ("archived" if scene.archived else "draft")
            self.scene_header.setText(f"Scene {scene.stable_key.split('_')[-1]} · {state}")
            self.f_title.setText(scene.title)
            self.f_presenter.setCurrentIndex(max(0, self.f_presenter.findData(scene.presenter_mode)))
            self.f_chapter.setChecked(scene.chapter_start)
            self.f_narration.setPlainText(scene.narration_text)
            self.f_visual.setPlainText(scene.visual_description)
            self.f_keywords.setText(", ".join(scene.search_keywords))
            self.f_footage.setText(", ".join(scene.footage_types))
            self.f_onscreen.setText(scene.on_screen_text)
            self.f_graphics.setText("; ".join(scene.graphics))
            self._fact_refs = list(scene.fact_refs)
            self._update_facts_label()
        self._loading = False
        self._dirty = False
        self.save_state.setText("")
        self._update_narr_info()

    def _mark_dirty(self, *_a) -> None:
        if not self._loading and self.current is not None:
            self._dirty = True
            self.save_state.setText("Unsaved changes")

    def _update_narr_info(self) -> None:
        if not self.pid:
            return
        text = self.f_narration.toPlainText()
        lang = self.state.ctx.projects.get_details(self.pid).language
        s = self.state.ctx.settings.settings
        wpm = s.narration_wpm_tr if lang == "tr" else s.narration_wpm_en
        self.narr_info.setText(f"{word_count(text)} words · ≈ {fmt_us(estimate_duration_us(text, wpm))} at {wpm} wpm")

    def _update_facts_label(self) -> None:
        if not self._fact_refs:
            self.facts_label.setText("No facts linked")
            return
        facts = {f.id: f for f in self.state.ctx.research.list_items(self.pid)}
        names = [facts[i].text[:60] for i in self._fact_refs if i in facts]
        self.facts_label.setText(f"{len(names)} fact(s): " + " | ".join(names[:3]) + (" …" if len(names) > 3 else ""))
        self.facts_label.setToolTip("\n".join(facts[i].text for i in self._fact_refs if i in facts))

    # ---------------------------------------------------------------- scene actions

    def _changes(self) -> SceneUpdate:
        return SceneUpdate(
            title=self.f_title.text().strip(),
            narration_text=self.f_narration.toPlainText().strip(),
            visual_description=self.f_visual.toPlainText().strip(),
            search_keywords=_split(self.f_keywords.text()),
            footage_types=_split(self.f_footage.text()),
            on_screen_text=self.f_onscreen.text().strip(),
            graphics=[g.strip() for g in self.f_graphics.text().split(";") if g.strip()],
            presenter_mode=self.f_presenter.currentData(),
            chapter_start=self.f_chapter.isChecked(),
            fact_refs=self._fact_refs,
        )

    def save_scene(self, quiet: bool = False) -> None:
        if self.current is None:
            return
        target_row = self.scene_list.currentRow()
        sid = self.current.id
        was_approved = self.current.approved
        res = self.guarded(
            "Cannot save scene", lambda: self.state.ctx.scripts.update_scene(self.pid, sid, self._changes())
        )
        if res is None:
            return
        self._dirty = False
        select = sid
        if quiet and self.script and 0 <= target_row < len(self.script.scenes):
            select = self.script.scenes[target_row].id
        self.reload(select)
        self.state.notify_changed()
        if not quiet:
            self.save_state.setText(
                "Saved" + (" · narration changed, approve again" if was_approved and not res.approved else "")
            )

    def suggest_keywords(self) -> None:
        if self.current is None:
            return
        if self._dirty:
            self.save_scene(quiet=True)
        kws = self.guarded(
            "Cannot suggest keywords", lambda: self.state.ctx.scripts.suggest_keywords(self.pid, self.current.id)
        )
        if kws:
            existing = _split(self.f_keywords.text())
            merged = existing + [k for k in kws if k.lower() not in {e.lower() for e in existing}]
            self.f_keywords.setText(", ".join(merged))
            self._mark_dirty()

    def choose_facts(self) -> None:
        facts = self.state.ctx.research.list_items(self.pid, approved_only=True)
        if not facts:
            QMessageBox.information(self, "Facts", "There are no approved research facts yet (Research page).")
            return
        dlg = FactPickerDialog(self, facts, self._fact_refs)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._fact_refs = dlg.ids()
            self._update_facts_label()
            self._mark_dirty()

    def add_scene(self) -> None:
        if self._dirty:
            self.save_scene(quiet=True)
        res = self.guarded(
            "Cannot add scene",
            lambda: self.state.ctx.scripts.add_scene(self.pid, self.current.id if self.current else None),
        )
        if res:
            self.reload(res.id)
            self.f_title.setFocus()
            self.f_title.selectAll()

    def move(self, delta: int) -> None:
        if self.current is None:
            return
        if self._dirty:
            self.save_scene(quiet=True)
        sid = self.current.id
        self.guarded("Cannot move scene", lambda: self.state.ctx.scripts.move_scene(self.pid, sid, delta))
        self.reload(sid)

    def remove_scene(self) -> None:
        if self.current is None:
            return
        sc = self.current
        msg = f"Remove scene “{sc.title}”?"
        if sc.has_links:
            msg += (
                "\n\nIt has linked media or recordings, so it will be archived "
                "(kept, and restorable) instead of deleted."
            )
        if QMessageBox.question(self, "Remove scene", msg) != QMessageBox.StandardButton.Yes:
            return
        self._dirty = False
        self.guarded("Cannot remove scene", lambda: self.state.ctx.scripts.remove_scene(self.pid, sc.id))
        self.current = None
        self.reload()
        self.state.notify_changed()

    def restore_scene(self) -> None:
        if self.current is None:
            return
        sid = self.current.id
        self.guarded("Cannot restore scene", lambda: self.state.ctx.scripts.restore_scene(self.pid, sid))
        self.reload(sid)

    def approve(self, ids: list[str], approved: bool) -> None:
        if not ids:
            return
        if self._dirty:
            self.save_scene(quiet=True)
        self.guarded("Cannot change approval", lambda: self.state.ctx.scripts.set_approved(self.pid, ids, approved))
        self.reload()
        self.state.notify_changed()

    def approve_all(self) -> None:
        if not self.script:
            return
        ids = [s.id for s in self.script.scenes if not s.archived and not s.approved]
        if (
            ids
            and QMessageBox.question(self, "Approve all", f"Approve {len(ids)} scene(s)?")
            == QMessageBox.StandardButton.Yes
        ):
            self.approve(ids, True)

    # ---------------------------------------------------------------- script-level actions

    def _done_merge(self, rep: MergeReport) -> None:
        self.reload()
        self.state.notify_changed()
        QMessageBox.information(self, "Script updated", merge_summary(rep))

    def generate(self) -> None:
        provider = self.state.ctx.ai.default()
        if not provider.available:
            return
        n_facts = len(self.state.ctx.research.list_items(self.pid, approved_only=True))
        if n_facts == 0:
            QMessageBox.information(
                self,
                "Generate script",
                "Approve research facts first (Research page). The script is written only from approved facts.",
            )
            return
        has_scenes = bool(self.script and any(not s.archived for s in self.script.scenes))
        dlg = GenerateDialog(
            self, provider.display_name, getattr(provider, "model", ""), provider.is_paid, n_facts, has_scenes
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if self._dirty:
            self.save_scene(quiet=True)
        pid, extra = self.pid, dlg.instructions.toPlainText().strip()
        self.run_task(
            "Writing script… (this can take a few minutes)",
            lambda: self.state.ctx.scripts.generate_with_ai(pid, provider, extra),
            self._done_merge,
            "Script generation failed",
        )

    def outline(self) -> None:
        rep = self.guarded("Cannot create outline", lambda: self.state.ctx.scripts.create_outline(self.pid))
        if rep:
            self._done_merge(rep)

    def edit_full(self) -> None:
        if self._dirty:
            self.save_scene(quiet=True)
        text = self.script.full_text if self.script else ""
        dlg = FullScriptDialog(self, text)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new = dlg.editor.toPlainText()
        if new.strip() == text.strip():
            return
        rep = self.guarded("Cannot apply script", lambda: self.state.ctx.scripts.apply_text(self.pid, new))
        if rep:
            self._done_merge(rep)

    def thumbnail_prompt(self) -> None:
        if not self.pid:
            return
        from documentary_studio.ui.pages.thumbnail import ThumbnailDialog

        dlg = self.guarded("Could not open the thumbnail prompt", lambda: ThumbnailDialog(self.state, self.pid, self))
        if dlg is not None:
            dlg.exec()

    def versions(self) -> None:
        dlg = VersionsDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.selected_id():
            return
        sid = dlg.selected_id()
        rep = self.guarded("Cannot restore version", lambda: self.state.ctx.scripts.restore_snapshot(self.pid, sid))
        if rep:
            self._done_merge(rep)
