"""Research assistant panel (top of the Research page): topic → research (automatic, Claude, or by hand) →
approve → "Next: write the narration"."""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.projects.schemas import ProjectUpdate
from documentary_studio.research.assistant import (
    approve_confirmed,
    auto_research,
    claude_prompt,
    import_claude_answer,
    narration_options,
    parse_claude_answer,
    write_narration,
)
from documentary_studio.ui.theme import MUTED, OK
from documentary_studio.ui.widgets.common import Card, muted, primary_button, set_enabled_why, show_error

log = logging.getLogger(__name__)
CLAUDE_URL = "https://claude.ai/new"


class _Bridge(QObject):
    progress = Signal(float, str)


class PasteAnswerDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Paste Claude's answer")
        self.resize(820, 620)
        lay = QVBoxLayout(self)
        lay.addWidget(
            muted(
                "In Claude, use the copy button under its answer, then paste the whole answer here. The app reads "
                "the sources, facts and narration, opens each source page and checks that the quoted words are "
                "really there. Nothing is approved automatically."
            )
        )
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("===SOURCES===\n[1] …\n\n===FACTS===\n- …\n\n===SCRIPT===\n## …")
        lay.addWidget(self.text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.btn_import = buttons.addButton("Import", QDialogButtonBox.ButtonRole.AcceptRole)
        self.btn_import.setProperty("primary", True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


class ResearchAssistant(Card):
    """Calls back into the Research page (``page``) to reload tables and show busy state."""

    def __init__(self, page) -> None:
        super().__init__("Research assistant")
        self.page = page
        self.state = page.state
        self._cancel: threading.Event | None = None
        self.bridge = _Bridge()
        self.bridge.progress.connect(lambda f, t: self.page.busy_label.setText(t))

        top = QGridLayout()
        top.setHorizontalSpacing(10)
        top.addWidget(QLabel("Topic"), 0, 0)
        self.topic = QLineEdit()
        self.topic.setPlaceholderText(
            "What is the video about? e.g. NASA's Artemis programme and the return to the Moon"
        )
        top.addWidget(self.topic, 0, 1)
        top.addWidget(QLabel("Focus"), 1, 0)
        self.focus = QLineEdit()
        self.focus.setPlaceholderText(
            "Optional: questions or angles, separated by commas, e.g. why go back now, the SLS rocket, the risks"
        )
        top.addWidget(self.focus, 1, 1)
        top.setColumnStretch(1, 1)
        self.body.addLayout(top)

        ways = QHBoxLayout()
        # A. automatic
        a = QVBoxLayout()
        arow = QHBoxLayout()
        self.btn_auto = primary_button("🔎  Research automatically")
        self.articles = QSpinBox()
        self.articles.setRange(1, 10)
        self.articles.setValue(4)
        self.articles.setSuffix(" articles")
        self.articles.setToolTip("How many encyclopedia articles to read.")
        arow.addWidget(self.btn_auto)
        arow.addWidget(self.articles)
        arow.addStretch(1)
        a.addLayout(arow)
        self.auto_note = muted("")
        a.addWidget(self.auto_note)
        ways.addLayout(a, 1)
        # B. Claude
        b = QVBoxLayout()
        brow = QHBoxLayout()
        self.btn_prompt = QPushButton("1 · Copy prompt && open Claude")
        self.btn_prompt.setToolTip(
            "Copies a detailed research prompt and opens claude.ai in your browser. Paste it there (Ctrl+V)."
        )
        self.btn_paste = QPushButton("2 · Paste Claude's answer…")
        brow.addWidget(self.btn_prompt)
        brow.addWidget(self.btn_paste)
        brow.addStretch(1)
        b.addLayout(brow)
        b.addWidget(
            muted(
                "Uses your normal Claude subscription in the browser (no API key). Claude searches the web and "
                "writes facts with sources plus a narration draft."
            )
        )
        ways.addLayout(b, 1)
        self.body.addLayout(ways)

        nxt = QHBoxLayout()
        self.status = QLabel("")
        nxt.addWidget(self.status, 1)
        self.btn_approve = QPushButton("Approve confirmed facts")
        self.btn_approve.setToolTip(
            "Approves the facts whose wording was found in their source. Read them first: 'confirmed' means the "
            "quoted words are on the source page, not that the sentence is perfect."
        )
        self.btn_next = primary_button("Next: write the narration  →")
        nxt.addWidget(self.btn_approve)
        nxt.addWidget(self.btn_next)
        self.body.addLayout(nxt)

        self.btn_auto.clicked.connect(self.research_automatically)
        self.btn_prompt.clicked.connect(self.copy_prompt)
        self.btn_paste.clicked.connect(self.paste_answer)
        self.btn_approve.clicked.connect(self.approve)
        self.btn_next.clicked.connect(self.next_step)
        self.topic.editingFinished.connect(self._save_topic)
        self.focus.editingFinished.connect(self._save_focus)

    # ------------------------------------------------------------------ state

    @property
    def pid(self) -> str | None:
        return self.page.pid

    def _provider(self):
        try:
            p = self.state.ctx.ai.default()
            return p if p.available else None
        except Exception:
            log.exception("AI provider unavailable")
            return None

    def reload(self) -> None:
        if not self.pid:
            return
        ctx = self.state.ctx
        d = ctx.projects.get_details(self.pid)
        if not self.topic.hasFocus():
            self.topic.setText(d.topic or "")
        if not self.focus.hasFocus():
            self.focus.setText((ctx.settings.settings.research_focus or {}).get(self.pid, ""))
        provider = self._provider()
        self.auto_note.setText(
            "Free, no key: searches Wikipedia and pulls out the facts"
            + (f" with {provider.display_name}." if provider else " (rule-based: sentences with dates and numbers).")
        )
        self.update_actions()

    def update_actions(self) -> None:
        if not self.pid:
            return
        items = self.page.items
        busy = self.page.is_busy
        confirmable = [
            i for i in items if not i.approved and i.verification in ("verified", "single_source") and i.excerpt
        ]
        approved = sum(1 for i in items if i.approved)
        opts = narration_options(self.state.ctx.research, self.pid, self._provider())
        if not items and not opts["claude_draft"]:
            self.status.setText("Start with one of the two ways above (or add sources by hand below).")
            self.status.setStyleSheet(f"color:{MUTED}")
        else:
            parts = [f"{len(items)} facts", f"{approved} approved"]
            if confirmable:
                parts.append(f"{len(confirmable)} confirmed, waiting for approval")
            if opts["claude_draft"]:
                parts.append("Claude's narration draft is ready")
            self.status.setText(" · ".join(parts))
            self.status.setStyleSheet(f"color:{OK if approved or opts['claude_draft'] else MUTED}")
        why = "wait until the current task has finished" if busy else ""
        set_enabled_why(self.btn_auto, not busy, why)
        set_enabled_why(self.btn_prompt, not busy, why)
        set_enabled_why(self.btn_paste, not busy, why)
        self.btn_approve.setText(
            f"Approve confirmed facts ({len(confirmable)})" if confirmable else "Approve confirmed facts"
        )
        set_enabled_why(self.btn_approve, not busy and bool(confirmable), why or "no unapproved confirmed facts")
        if opts["claude_draft"]:
            how = "uses Claude's narration draft"
        elif opts["ai"]:
            how = "the AI provider writes it from the approved facts"
        else:
            how = "builds a draft from the approved facts (no AI)"
        self.btn_next.setToolTip(f"Goes to Script & Scenes and {how}. Earlier script versions are kept.")
        can = opts["claude_draft"] or approved > 0
        set_enabled_why(
            self.btn_next,
            not busy and can,
            why or "approve at least one fact first (or paste Claude's answer, which includes a narration draft)",
        )

    def _save_topic(self) -> None:
        text = self.topic.text().strip()
        if self.pid and text and text != self.state.ctx.projects.get_details(self.pid).topic:
            self.page.guarded(
                "Could not save the topic",
                lambda: self.state.ctx.projects.update_project(self.pid, ProjectUpdate(topic=text)),
            )
            self.state.notify_changed()

    def _save_focus(self) -> None:
        if self.pid:
            focus = dict(self.state.ctx.settings.settings.research_focus or {})
            focus[self.pid] = self.focus.text().strip()
            self.state.ctx.settings.update(research_focus=focus)

    # ------------------------------------------------------------------ actions

    def research_automatically(self) -> None:
        self._save_topic()
        self._save_focus()
        pid, ctx = self.pid, self.state.ctx
        if not self.topic.text().strip():
            QMessageBox.information(self, "Topic needed", "Enter what the video is about first.")
            return
        details = ctx.projects.get_details(pid)
        focus, n, provider = self.focus.text(), self.articles.value(), self._provider()
        cancel = self._cancel = threading.Event()
        emit = self.bridge.progress.emit

        def done(rep) -> None:
            self.page.reload()
            self.state.notify_changed()
            lines = [
                f"Added {len(rep.sources_added)} article(s) and found {rep.facts_added} fact candidate(s)"
                + (" with AI." if rep.method == "ai" else "."),
            ]
            if rep.sources_added:
                lines.append("Articles: " + "; ".join(rep.sources_added))
            if not rep.sources_added:
                lines.append("No new articles were found. Try another wording of the topic, or add a focus.")
            lines.append(
                "\nNext: read the facts below, approve the ones you want in the video (or use “Approve confirmed "
                "facts”), then press “Next: write the narration”."
            )
            if rep.errors:
                lines.append("\nProblems:\n" + "\n".join(rep.errors[:6]))
            QMessageBox.information(self, "Research finished", "\n".join(lines))

        self.page.run_web_task(
            "Researching…",
            lambda: auto_research(ctx.research, pid, details, focus, n, provider, emit, cancel),
            done,
            "Automatic research failed",
            retry=self.research_automatically,
        )

    def copy_prompt(self) -> None:
        self._save_topic()
        self._save_focus()
        ctx = self.state.ctx
        details = ctx.projects.get_details(self.pid)
        st = ctx.settings.settings
        wpm = st.narration_wpm_tr if details.language.startswith("tr") else st.narration_wpm_en
        urls = [s.url for s in ctx.research.list_sources(self.pid) if s.url.startswith("http")]
        QGuiApplication.clipboard().setText(claude_prompt(details, self.focus.text(), wpm, urls))
        QDesktopServices.openUrl(QUrl(CLAUDE_URL))
        QMessageBox.information(
            self,
            "Prompt copied",
            "The research prompt is on the clipboard and claude.ai is opening in your browser.\n\n"
            "1. Paste the prompt into a new chat (Ctrl+V) and send it. Make sure web search is on in Claude.\n"
            "2. When Claude has finished, copy its whole answer (copy button under the answer).\n"
            "3. Come back and press “2 · Paste Claude's answer…”.",
        )

    def paste_answer(self) -> None:
        dlg = PasteAnswerDialog(self)
        clip = QGuiApplication.clipboard().text()
        if "===SOURCES===" in clip or "===SCRIPT===" in clip:
            dlg.text.setPlainText(clip)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            answer = parse_claude_answer(dlg.text.toPlainText())
        except Exception as exc:
            show_error(self, "Could not read the answer", exc)
            return
        pid, research, emit = self.pid, self.state.ctx.research, self.bridge.progress.emit

        def done(rep) -> None:
            self.page.reload()
            self.state.notify_changed()
            lines = [
                f"Imported {rep.facts_added} fact(s) from {rep.sources_added} new source(s).",
                f"{rep.facts_confirmed} fact(s) confirmed: the quoted words were found on the source page.",
            ]
            if rep.facts_unconfirmed:
                lines.append(
                    f"{rep.facts_unconfirmed} fact(s) could not be confirmed (page not readable or quote not found); "
                    "they are marked uncertain. Check them before approving."
                )
            if rep.script_saved:
                lines.append("Claude's narration draft is saved; “Next: write the narration” will use it.")
            if rep.problems:
                lines.append("\n" + "\n".join(rep.problems[:6]))
            QMessageBox.information(self, "Claude's answer imported", "\n".join(lines))

        self.page.run_task(
            "Importing Claude's answer and checking the sources…",
            lambda: import_claude_answer(research, pid, answer, True, emit),
            done,
            "Import failed",
        )

    def approve(self) -> None:
        n = self.page.guarded("Could not approve", lambda: approve_confirmed(self.state.ctx.research, self.pid))
        if n is not None:
            self.page.reload()
            self.state.notify_changed()

    def next_step(self) -> None:
        pid, ctx, provider = self.pid, self.state.ctx, self._provider()
        scenes = [s for s in ctx.scripts.get_script(pid).scenes if not s.archived]
        if scenes:
            ans = QMessageBox.question(
                self,
                "Script already exists",
                f"The project already has {len(scenes)} scene(s). Write the narration again from the research?\n\n"
                "Scenes with recordings or media are kept, and the current script stays available under "
                "Script & Scenes → Versions.",
            )
            if ans != QMessageBox.StandardButton.Yes:
                self.state.request_page.emit("script")
                return

        def done(res) -> None:
            self.state.notify_changed()
            self.state.request_page.emit("script")
            QMessageBox.information(
                self.window(),
                "Narration ready",
                f"{res.message}\n\n{res.scenes_added} scene(s) added, {res.scenes_updated} updated. "
                "Read it through and adjust the wording; then continue with the Media Library.",
            )

        self.page.run_task(
            "Writing the narration…",
            lambda: write_narration(ctx.scripts, ctx.research, pid, provider),
            done,
            "Could not write the narration",
        )
