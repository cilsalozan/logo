"""Settings card: media sources (enable/disable providers, API keys in the OS keyring, search options)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from documentary_studio.ui.widgets.common import Card, muted, show_error


class MediaSourcesCard(Card):
    def __init__(self, state, parent: QWidget | None = None) -> None:
        super().__init__("Media sources", parent)
        self.state = state
        self.body.addWidget(
            muted(
                "Footage and images are searched only through the official APIs of these services. Pexels and "
                "Pixabay need a free personal API key; keys are stored in the Windows Credential Manager, never in "
                "project files. Every result keeps its license; anything without a usable license is never offered."
            )
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        self.rows: dict[str, tuple[QCheckBox, QLineEdit | None, QLabel | None]] = {}
        for r, st in enumerate(self.state.ctx.media.provider_status()):
            cb = QCheckBox(st.display_name)
            cb.setChecked(st.enabled)
            cb.setToolTip(st.terms_note)
            cb.toggled.connect(lambda on, name=st.name: self._toggle(name, on))
            grid.addWidget(cb, r, 0)
            key_edit = status = None
            if st.needs_key:
                key_edit = QLineEdit()
                key_edit.setEchoMode(QLineEdit.EchoMode.Password)
                key_edit.setPlaceholderText("Key saved — type to replace" if st.has_key else "Paste API key")
                save = QPushButton("Save key")
                save.clicked.connect(lambda _=False, name=st.name: self._save_key(name))
                remove = QPushButton("Remove")
                remove.clicked.connect(lambda _=False, name=st.name: self._remove_key(name))
                w = QWidget()
                h = QHBoxLayout(w)
                h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(key_edit, 1)
                h.addWidget(save)
                h.addWidget(remove)
                grid.addWidget(w, r, 1)
                status = muted("")
                grid.addWidget(status, r, 2)
                help_lbl = QLabel(_linkify(st.key_help))
                help_lbl.setObjectName("Muted")
                help_lbl.setOpenExternalLinks(True)
                help_lbl.setWordWrap(True)
                grid.addWidget(help_lbl, r, 3)
            else:
                grid.addWidget(muted("No key needed · " + st.terms_note), r, 1, 1, 3)
            self.rows[st.name] = (cb, key_edit, status)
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
        self._refresh_status()

    def _toggle(self, name: str, on: bool) -> None:
        self.state.ctx.media.set_provider_enabled(name, on)
        self._refresh_status()

    def _save_key(self, name: str) -> None:
        edit = self.rows[name][1]
        if edit is None or not edit.text().strip():
            return
        try:
            self.state.ctx.media.set_provider_key(name, edit.text())
        except Exception as exc:
            show_error(self, "Could not save the key", exc)
            return
        edit.clear()
        edit.setPlaceholderText("Key saved — type to replace")
        self._refresh_status()

    def _remove_key(self, name: str) -> None:
        try:
            self.state.ctx.media.set_provider_key(name, None)
        except Exception as exc:
            show_error(self, "Could not remove the key", exc)
            return
        edit = self.rows[name][1]
        if edit is not None:
            edit.setPlaceholderText("Paste API key")
        self._refresh_status()

    def _refresh_status(self) -> None:
        for st in self.state.ctx.media.provider_status():
            _cb, _edit, status = self.rows[st.name]
            if status is None:
                continue
            if not st.enabled:
                status.setText("disabled")
            elif st.has_key:
                status.setText("✓ ready")
            else:
                status.setText("needs a key")


def _linkify(text: str) -> str:
    import re

    return re.sub(r"(https?://[^\s)]+)", r'<a href="\1" style="color:#E8A33D">\1</a>', text)
