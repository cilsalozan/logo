"""Thumbnail prompt dialog: builds a ready-to-paste image-generator prompt for the video thumbnail."""

from __future__ import annotations

import logging

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.script.thumbnail import (
    STYLE_LABELS,
    TOOL_LABELS,
    ThumbnailOptions,
    ai_suggestions,
    build_prompt,
    default_headline,
)
from documentary_studio.ui.widgets.common import muted, primary_button, set_enabled_why, show_error
from documentary_studio.ui.workers import run_in_background

log = logging.getLogger(__name__)


class ThumbnailDialog(QDialog):
    def __init__(self, state, project_id: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.pid = project_id
        self.setWindowTitle("Thumbnail prompt")
        self.resize(900, 720)
        ctx = state.ctx
        self.details = ctx.projects.get_details(project_id)
        scenes = [s for s in ctx.scripts.get_script(project_id).scenes if not s.archived]
        self.visuals = [s.visual_description for s in scenes]
        self.keywords = [k for s in scenes for k in s.search_keywords]
        self.summaries = [
            f"{s.title}: {(s.visual_description or s.narration_text)[:200]}"
            for s in scenes
            if s.title or s.narration_text
        ]

        lay = QVBoxLayout(self)
        lay.addWidget(
            muted(
                "Builds a detailed prompt for an image generator such as Gemini or Midjourney. Nothing is generated "
                "or uploaded here: copy the prompt and paste it into the generator you use."
            )
        )
        form = QFormLayout()
        self.headline = QLineEdit(default_headline(self.details.title))
        self.headline.setPlaceholderText("2–4 words, e.g. BACK TO THE MOON (leave empty for no text)")
        self.headline_options = QComboBox()
        self.headline_options.setPlaceholderText("AI headline ideas appear here")
        self.headline_options.setEnabled(False)
        hl = QHBoxLayout()
        hl.addWidget(self.headline, 2)
        hl.addWidget(self.headline_options, 1)
        form.addRow("Text on thumbnail", hl)
        self.subject = QLineEdit()
        self.subject.setPlaceholderText("Automatic (from the first scene's visual description / keywords)")
        form.addRow("Main subject", self.subject)
        self.style = QComboBox()
        for key, label in STYLE_LABELS.items():
            self.style.addItem(label, key)
        self.tool = QComboBox()
        for key, label in TOOL_LABELS.items():
            self.tool.addItem(label, key)
        sl = QHBoxLayout()
        sl.addWidget(self.style, 1)
        sl.addWidget(muted("for", wrap=False))
        sl.addWidget(self.tool, 1)
        form.addRow("Style", sl)
        self.presenter = QCheckBox("Include me (I will attach my photo as a reference image)")
        form.addRow("", self.presenter)
        lay.addLayout(form)

        ai_row = QHBoxLayout()
        self.btn_ai = QPushButton("Suggest subject && headlines with AI")
        self.btn_ai.setToolTip("Uses the default AI provider once (a few hundred tokens). Only your script is used.")
        ai_row.addWidget(self.btn_ai)
        self.ai_status = muted("", wrap=False)
        ai_row.addWidget(self.ai_status, 1)
        lay.addLayout(ai_row)
        provider = self._provider()
        set_enabled_why(
            self.btn_ai,
            provider is not None,
            "no AI provider is set up (Settings → AI providers). The prompt works fine without it.",
        )

        self.output = QPlainTextEdit()
        self.output.setReadOnly(False)
        lay.addWidget(self.output, 1)
        self.notes = muted("")
        lay.addWidget(self.notes)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.btn_copy = primary_button("Copy prompt")
        buttons.addButton(self.btn_copy, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        for w in (self.headline, self.subject):
            w.textChanged.connect(lambda _t: self.rebuild())
        for c in (self.style, self.tool):
            c.currentIndexChanged.connect(lambda _i: self.rebuild())
        self.presenter.toggled.connect(lambda _on: self.rebuild())
        self.headline_options.activated.connect(lambda i: self.headline.setText(self.headline_options.itemText(i)))
        self.btn_copy.clicked.connect(self.copy)
        self.btn_ai.clicked.connect(self.suggest)
        self.rebuild()

    def _provider(self):
        try:
            p = self.state.ctx.ai.default()
            return p if p.available else None
        except Exception:
            log.exception("AI provider unavailable")
            return None

    def options(self) -> ThumbnailOptions:
        return ThumbnailOptions(
            headline=self.headline.text()[:60],
            style=self.style.currentData(),
            tool=self.tool.currentData(),
            presenter=self.presenter.isChecked(),
            subject=self.subject.text(),
        )

    def rebuild(self) -> None:
        d = self.details
        res = build_prompt(d.title, d.topic, d.audience, self.visuals, self.keywords, self.options())
        self.output.setPlainText(res.prompt)
        self.notes.setText("Tips: " + " · ".join(res.notes))

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.output.toPlainText())
        self.btn_copy.setText("Copied ✓")

    def suggest(self) -> None:
        provider = self._provider()
        if provider is None:
            return
        d = self.details
        self.btn_ai.setEnabled(False)
        self.ai_status.setText("Asking the AI provider…")

        def done(result) -> None:
            subject, heads = result
            self.btn_ai.setEnabled(True)
            if subject:
                self.subject.setText(subject)
            self.headline_options.clear()
            self.headline_options.addItems(heads)
            self.headline_options.setEnabled(bool(heads))
            if heads:
                self.headline.setText(heads[0])
            self.ai_status.setText(
                "Suggestions added — pick another headline from the list, or edit the text." if heads else ""
            )

        def fail(exc, _tb) -> None:
            self.btn_ai.setEnabled(True)
            self.ai_status.setText("")
            show_error(self, "AI suggestions failed", exc)

        run_in_background(
            lambda: ai_suggestions(provider, d.title, d.topic, self.summaries, d.language), done, fail, owner=self
        )
