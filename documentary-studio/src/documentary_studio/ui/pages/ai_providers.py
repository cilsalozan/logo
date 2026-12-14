"""AI provider management (Settings): add/edit/remove providers, API keys in the OS credential store, tests."""

from __future__ import annotations

from PySide6.QtCore import Qt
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
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.ai.manager import PROVIDER_TYPES, ProviderConfigDTO
from documentary_studio.ui.theme import BAD, OK
from documentary_studio.ui.widgets.common import Card, muted, primary_button, set_enabled_why, show_error
from documentary_studio.ui.workers import run_in_background


class ProviderDialog(QDialog):
    def __init__(self, parent: QWidget, dto: ProviderConfigDTO | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit AI provider" if dto else "Add AI provider")
        self.setMinimumWidth(560)
        self.dto = dto
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ptype = QComboBox()
        for key, info in PROVIDER_TYPES.items():
            self.ptype.addItem(info["label"], key)
        self.name = QLineEdit()
        self.model = QLineEdit()
        self.url = QLineEdit()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.remove_key = QCheckBox("Remove the saved key")
        self.enabled = QCheckBox("Enabled")
        self.enabled.setChecked(True)
        self.default = QCheckBox("Use as default provider")
        self.cost = muted("")
        form.addRow("Type", self.ptype)
        form.addRow("Name", self.name)
        form.addRow("Model", self.model)
        form.addRow("Base URL", self.url)
        form.addRow("API key", self.key)
        form.addRow("", self.remove_key)
        form.addRow("", self.enabled)
        form.addRow("", self.default)
        lay.addLayout(form)
        lay.addWidget(self.cost)
        lay.addWidget(muted("API keys are stored in the Windows Credential Manager, never in project files."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.ptype.currentIndexChanged.connect(self._type_changed)
        if dto:
            self.ptype.setCurrentIndex(self.ptype.findData(dto.provider_type))
            self.ptype.setEnabled(False)
            self.name.setText(dto.display_name)
            self.model.setText(dto.model or "")
            self.url.setText(dto.base_url or "")
            self.enabled.setChecked(dto.enabled)
            self.default.setChecked(dto.is_default)
        self._type_changed()

    def _type_changed(self) -> None:
        info = PROVIDER_TYPES[self.ptype.currentData()]
        self.model.setPlaceholderText(info["default_model"])
        self.url.setPlaceholderText(info["default_url"] or "Default")
        if not self.name.text() or self.dto is None:
            self.name.setText(self.dto.display_name if self.dto else info["label"])
        needs = info["needs_key"]
        self.key.setEnabled(needs)
        has_key = bool(self.dto and self.dto.has_key)
        self.key.setPlaceholderText(
            "Saved — leave empty to keep it" if has_key else ("Required" if needs else "Not needed")
        )
        self.remove_key.setVisible(needs and has_key)
        self.cost.setText("Cost: " + info["cost"])

    def result_dto(self) -> tuple[ProviderConfigDTO, str | None]:
        ptype = self.ptype.currentData()
        dto = ProviderConfigDTO(
            id=self.dto.id if self.dto else None,
            provider_type=ptype,
            display_name=self.name.text().strip() or PROVIDER_TYPES[ptype]["label"],
            model=self.model.text().strip() or PROVIDER_TYPES[ptype]["default_model"],
            base_url=self.url.text().strip() or None,
            enabled=self.enabled.isChecked(),
            is_default=self.default.isChecked(),
        )
        key: str | None = None
        if self.remove_key.isChecked():
            key = ""
        elif self.key.text().strip():
            key = self.key.text().strip()
        return dto, key


class AIProvidersCard(Card):
    def __init__(self, state, parent: QWidget | None = None) -> None:
        super().__init__("AI providers", parent)
        self.state = state
        self.body.addWidget(
            muted(
                "Optional. Without a provider, every step works manually or with rule-based helpers. To use a "
                "claude.ai Pro/Max subscription, connect Claude Desktop through MCP (Milestone 8) "
                "instead of an API key."
            )
        )
        self.list = QListWidget()
        self.list.setFixedHeight(120)
        self.body.addWidget(self.list)
        row = QHBoxLayout()
        self.btn_add = primary_button("Add…")
        self.btn_edit = QPushButton("Edit…")
        self.btn_default = QPushButton("Set as default")
        self.btn_test = QPushButton("Test connection")
        self.btn_remove = QPushButton("Remove")
        for b in (self.btn_add, self.btn_edit, self.btn_default, self.btn_test, self.btn_remove):
            row.addWidget(b)
        row.addStretch(1)
        self.body.addLayout(row)
        self.test_result = QLabel("")
        self.test_result.setWordWrap(True)
        self.body.addWidget(self.test_result)
        self.btn_add.clicked.connect(self.add)
        self.btn_edit.clicked.connect(self.edit)
        self.btn_default.clicked.connect(self.make_default)
        self.btn_test.clicked.connect(self.test)
        self.btn_remove.clicked.connect(self.remove)
        self.list.itemSelectionChanged.connect(self._sel)
        self.list.itemDoubleClicked.connect(lambda _i: self.edit())
        self.refresh()

    def refresh(self) -> None:
        self.configs = self.state.ctx.ai.list_configs()
        self.list.clear()
        for c in self.configs:
            flags = []
            if c.is_default:
                flags.append("default")
            if not c.enabled:
                flags.append("disabled")
            if PROVIDER_TYPES[c.provider_type]["needs_key"] and not c.has_key:
                flags.append("no API key")
            item = QListWidgetItem(f"{c.display_name} · {c.model or ''}" + (f"  ({', '.join(flags)})" if flags else ""))
            item.setData(Qt.ItemDataRole.UserRole, c.id)
            self.list.addItem(item)
        if not self.configs:
            self.list.addItem("No AI provider — manual mode")
        self._sel()

    def selected(self) -> ProviderConfigDTO | None:
        r = self.list.currentRow()
        return self.configs[r] if 0 <= r < len(self.configs) else None

    def _sel(self) -> None:
        has = self.selected() is not None
        for b in (self.btn_edit, self.btn_default, self.btn_test, self.btn_remove):
            set_enabled_why(b, has, "add a provider with 'Add…' or select one in the list first")

    def _save(self, dlg: ProviderDialog) -> None:
        dto, key = dlg.result_dto()
        if PROVIDER_TYPES[dto.provider_type]["needs_key"] and key is None and not (dlg.dto and dlg.dto.has_key):
            QMessageBox.warning(self, "AI provider", "Enter the API key for this provider.")
            return
        try:
            self.state.ctx.ai.save_config(dto, api_key=key)
        except Exception as exc:
            show_error(self, "Cannot save provider", exc)
        self.refresh()

    def add(self) -> None:
        dlg = ProviderDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._save(dlg)

    def edit(self) -> None:
        c = self.selected()
        if c:
            dlg = ProviderDialog(self, c)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._save(dlg)

    def make_default(self) -> None:
        c = self.selected()
        if c:
            self.state.ctx.ai.set_default(c.id)
            self.refresh()

    def remove(self) -> None:
        c = self.selected()
        if (
            c
            and QMessageBox.question(self, "Remove provider", f"Remove “{c.display_name}” and its saved key?")
            == QMessageBox.StandardButton.Yes
        ):
            self.state.ctx.ai.delete_config(c.id)
            self.refresh()

    def test(self) -> None:
        c = self.selected()
        if not c:
            return
        self.btn_test.setEnabled(False)
        self.test_result.setText("Testing…")

        def done(h):
            self.btn_test.setEnabled(True)
            self.test_result.setText(f"<span style='color:{OK if h.ok else BAD}'>●</span> {h.message}")

        def fail(exc, _tb):
            self.btn_test.setEnabled(True)
            self.test_result.setText(f"<span style='color:{BAD}'>●</span> {exc}")

        run_in_background(lambda: self.state.ctx.ai.test(c.id), done, fail, owner=self)
