"""Media sources: enable/disable providers, API keys in the OS keyring (with a live test), search options.

Used as a card on the Settings page and, wrapped in :class:`MediaSourcesDialog`, straight from the Media Library.
"""

from __future__ import annotations

import re

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.media.service import ProviderStatus
from documentary_studio.ui.theme import BAD, OK, WARN
from documentary_studio.ui.widgets.common import Card, muted, set_enabled_why, show_error
from documentary_studio.ui.workers import run_in_background


def sources_summary(statuses: list[ProviderStatus]) -> tuple[str, list[str]]:
    """One line for the Media Library ("Searching: …") and the names of sources that still need a key."""
    active = [s.display_name for s in statuses if s.usable]
    need_key = [s.display_name for s in statuses if s.enabled and s.needs_key and not s.has_key]
    text = "Searching: " + (", ".join(active) if active else "no source (all are switched off)")
    if need_key:
        text += f" · not used yet: {', '.join(need_key)} (free key needed)"
    return text, need_key


class _KeyRow:
    def __init__(self, card: MediaSourcesCard, st: ProviderStatus, grid: QGridLayout, r: int) -> None:
        self.card = card
        self.name = st.name
        self.display_name = st.display_name
        self.cb = QCheckBox(st.display_name)
        self.cb.setToolTip(st.terms_note)
        self.cb.toggled.connect(lambda on: card._toggle(self.name, on))
        grid.addWidget(self.cb, r, 0)
        self.edit: QLineEdit | None = None
        self.status: QLabel | None = None
        if not st.needs_key:
            grid.addWidget(muted("No key needed · " + st.terms_note), r, 1, 1, 3)
            return
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setMinimumWidth(200)
        self.edit.returnPressed.connect(self.save)
        self.edit.textChanged.connect(lambda _t: self._buttons())
        self.btn_save = QPushButton("Save && test")
        self.btn_save.setToolTip("Stores the key in the Windows Credential Manager and checks it with one tiny search.")
        self.btn_save.clicked.connect(self.save)
        self.btn_test = QPushButton("Test")
        self.btn_test.setToolTip("Checks the saved key with one tiny search.")
        self.btn_test.clicked.connect(lambda: self.test(show_ok=True))
        self.btn_remove = QPushButton("Remove")
        self.btn_remove.setToolTip("Deletes the saved key from this computer.")
        self.btn_remove.clicked.connect(self.remove)
        w = QWidget()
        w.setObjectName("KeyRow")
        w.setStyleSheet("#KeyRow{background:transparent;}")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.edit, 1)
        for b in (self.btn_save, self.btn_test, self.btn_remove):
            h.addWidget(b)
        grid.addWidget(w, r, 1)
        self.status = QLabel("")
        self.status.setMinimumWidth(110)
        grid.addWidget(self.status, r, 2)
        help_lbl = QLabel(_linkify(st.key_help))
        help_lbl.setObjectName("Muted")
        help_lbl.setOpenExternalLinks(True)
        help_lbl.setWordWrap(True)
        grid.addWidget(help_lbl, r, 3)

    def apply(self, st: ProviderStatus) -> None:
        self.cb.blockSignals(True)
        self.cb.setChecked(st.enabled)
        self.cb.blockSignals(False)
        self.has_key = st.has_key
        if self.edit is None or self.status is None:
            return
        self.edit.setPlaceholderText(
            "Key saved — paste a new one to replace it" if st.has_key else f"Paste your {st.display_name} API key here"
        )
        if not st.enabled:
            self._set_status("switched off", WARN)
        elif st.has_key:
            if self.status.property("tested") != "ok":
                self._set_status("✓ key saved", OK)
        else:
            self._set_status("needs a key", WARN)
        self._buttons()

    def _buttons(self) -> None:
        if self.edit is None:
            return
        typed = bool(self.edit.text().strip())
        set_enabled_why(self.btn_save, typed, "paste the key into the field first")
        set_enabled_why(self.btn_test, typed or self.has_key, "paste a key first (or save one)")
        set_enabled_why(self.btn_remove, self.has_key, "no key is saved")

    def _set_status(self, text: str, color: str, tip: str = "", tested: str = "") -> None:
        if self.status is not None:
            self.status.setText(text)
            self.status.setStyleSheet(f"color:{color}")
            self.status.setToolTip(tip)
            self.status.setProperty("tested", tested)

    def save(self) -> None:
        if self.edit is None or not self.edit.text().strip():
            return
        key = self.edit.text()
        try:
            self.card.state.ctx.media.set_provider_key(self.name, key)
        except Exception as exc:
            show_error(self.card, "Could not save the key", exc)
            return
        self.edit.clear()
        self.card.refresh()
        self.test(show_ok=False)
        self.card.changed()

    def remove(self) -> None:
        try:
            self.card.state.ctx.media.set_provider_key(self.name, None)
        except Exception as exc:
            show_error(self.card, "Could not remove the key", exc)
            return
        self._set_status("", WARN)
        self.card.refresh()
        self.card.changed()

    def test(self, show_ok: bool) -> None:
        typed = self.edit.text() if self.edit is not None else ""
        self._set_status("testing…", WARN)
        self.btn_test.setEnabled(False)
        media = self.card.state.ctx.media

        def done(msg: str) -> None:
            self._set_status("✓ key works", OK, msg, tested="ok")
            self._buttons()
            if show_ok:
                QMessageBox.information(self.card, f"{self.display_name} key", msg)

        def fail(exc, _tb) -> None:
            self._set_status("✗ key refused" if "refused" in str(exc) else "✗ test failed", BAD, str(exc))
            self._buttons()
            show_error(self.card, f"{self.display_name} key", exc)

        run_in_background(lambda: media.test_provider(self.name, typed or None), done, fail, owner=self.card)


class MediaSourcesCard(Card):
    def __init__(self, state, parent: QWidget | None = None, on_change=None) -> None:
        super().__init__("Media sources", parent)
        self.state = state
        self._on_change = on_change
        self.body.addWidget(
            muted(
                "Footage and images are searched only through the official APIs of these services. Wikimedia "
                "Commons, NASA and Internet Archive work without a key. Pexels and Pixabay need a free personal API "
                "key: open the link on the right, sign in, copy the key, paste it here and press Save & test. Keys "
                "are stored in the Windows Credential Manager, never in project files. Every result keeps its "
                "license; anything without a usable license is never offered."
            )
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        self.rows: dict[str, _KeyRow] = {}
        for r, st in enumerate(self.state.ctx.media.provider_status()):
            self.rows[st.name] = _KeyRow(self, st, grid, r)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(3, 2)
        self.body.addLayout(grid)

        opts = QHBoxLayout()
        opts.addWidget(QLabel("Results kept per scene"))
        self.per_scene = QSpinBox()
        self.per_scene.setRange(2, 12)
        self.per_scene.setValue(self.state.ctx.settings.settings.media_results_per_scene)
        self.per_scene.valueChanged.connect(lambda v: self.state.ctx.settings.update(media_results_per_scene=v))
        opts.addWidget(self.per_scene)
        opts.addSpacing(20)
        self.ai_queries = QCheckBox("Let the default AI provider suggest English search phrases (if configured)")
        self.ai_queries.setChecked(self.state.ctx.settings.settings.media_use_ai_queries)
        self.ai_queries.toggled.connect(lambda on: self.state.ctx.settings.update(media_use_ai_queries=on))
        opts.addWidget(self.ai_queries)
        opts.addStretch(1)
        self.body.addLayout(opts)
        self.refresh()

    def refresh(self) -> None:
        for st in self.state.ctx.media.provider_status():
            self.rows[st.name].apply(st)

    def changed(self) -> None:
        if self._on_change:
            self._on_change()

    def _toggle(self, name: str, on: bool) -> None:
        self.state.ctx.media.set_provider_enabled(name, on)
        self.refresh()
        self.changed()


class MediaSourcesDialog(QDialog):
    """The same settings, opened from the Media Library ("Media sources & keys…")."""

    def __init__(self, state, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Media sources & API keys")
        self.resize(1150, 380)
        lay = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        self.card = MediaSourcesCard(state)
        hl.addWidget(self.card)
        hl.addStretch(1)
        scroll.setWidget(holder)
        lay.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


def _linkify(text: str) -> str:
    return re.sub(r"(https?://[^\s)]+)", r'<a href="\1" style="color:#E8A33D">\1</a>', text)
