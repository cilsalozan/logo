"""Settings page: folders, FFmpeg location, defaults."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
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

from documentary_studio.projects.schemas import SUPPORTED_LANGUAGES
from documentary_studio.system.ffmpeg import probe_ffmpeg
from documentary_studio.ui.pages.ai_providers import AIProvidersCard
from documentary_studio.ui.pages.media_settings import MediaSourcesCard
from documentary_studio.ui.state import AppState
from documentary_studio.ui.widgets.common import Card, muted, primary_button
from documentary_studio.ui.workers import run_in_background


def _path_row(edit: QLineEdit, browse: QPushButton) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(edit, 1)
    lay.addWidget(browse)
    return w


class SettingsPage(QWidget):
    settings_saved = Signal()

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        inner = QWidget()
        scroll.setWidget(inner)
        root = QVBoxLayout(inner)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        t = QLabel("Settings")
        t.setObjectName("PageTitle")
        root.addWidget(t)

        storage = Card("Storage")
        form = QFormLayout()
        self.projects_dir = QLineEdit()
        self.projects_dir.setPlaceholderText(str(state.ctx.paths.root / "Projects"))
        b1 = QPushButton("Browse…")
        b1.clicked.connect(self._browse_projects)
        form.addRow("Projects folder", _path_row(self.projects_dir, b1))
        storage.body.addLayout(form)
        storage.body.addWidget(
            muted(
                "Leave empty to use the default. Changing it does not move existing projects; "
                "they stay in the list at their current location."
            )
        )
        links = QHBoxLayout()
        b_data = QPushButton("Open data folder")
        b_data.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(state.ctx.paths.root))))
        b_logs = QPushButton("Open log folder")
        b_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(state.ctx.paths.logs_dir))))
        links.addWidget(b_data)
        links.addWidget(b_logs)
        links.addStretch(1)
        storage.body.addLayout(links)
        root.addWidget(storage)

        video = Card("FFmpeg")
        vform = QFormLayout()
        self.ffmpeg = QLineEdit()
        self.ffmpeg.setPlaceholderText("Auto-detect (bundled or PATH)")
        b2 = QPushButton("Browse…")
        b2.clicked.connect(lambda: self._browse_exe(self.ffmpeg, "ffmpeg"))
        self.ffprobe = QLineEdit()
        self.ffprobe.setPlaceholderText("Auto-detect (bundled or PATH)")
        b3 = QPushButton("Browse…")
        b3.clicked.connect(lambda: self._browse_exe(self.ffprobe, "ffprobe"))
        vform.addRow("ffmpeg executable", _path_row(self.ffmpeg, b2))
        vform.addRow("ffprobe executable", _path_row(self.ffprobe, b3))
        video.body.addLayout(vform)
        self.ffmpeg_result = muted("")
        test_row = QHBoxLayout()
        self.btn_test = QPushButton("Test FFmpeg")
        self.btn_test.clicked.connect(self._test_ffmpeg)
        test_row.addWidget(self.btn_test)
        test_row.addWidget(self.ffmpeg_result, 1)
        video.body.addLayout(test_row)
        root.addWidget(video)

        self.ai_card = AIProvidersCard(state)
        root.addWidget(self.ai_card)
        self.media_card = MediaSourcesCard(state)
        root.addWidget(self.media_card)

        defaults = Card("Defaults for new projects")
        dform = QFormLayout()
        self.language = QComboBox()
        for code, name in SUPPORTED_LANGUAGES.items():
            self.language.addItem(f"{name} ({code})", code)
        self.duration = QSpinBox()
        self.duration.setRange(1, 240)
        self.duration.setSuffix(" min")
        self.wpm_en = QSpinBox()
        self.wpm_en.setRange(80, 250)
        self.wpm_en.setSuffix(" wpm")
        self.wpm_tr = QSpinBox()
        self.wpm_tr.setRange(80, 250)
        self.wpm_tr.setSuffix(" wpm")
        dform.addRow("Language", self.language)
        dform.addRow("Target duration", self.duration)
        dform.addRow("Narration speed (English)", self.wpm_en)
        dform.addRow("Narration speed (Turkish)", self.wpm_tr)
        self.contact = QLineEdit()
        self.contact.setPlaceholderText("Optional, e.g. an e-mail address (sent to Wikipedia and imported sites)")
        dform.addRow("Web research contact", self.contact)
        defaults.body.addLayout(dform)
        defaults.body.addWidget(muted("Narration speed is used to estimate scene durations before recording."))
        root.addWidget(defaults)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self.btn_save = primary_button("Save settings")
        self.btn_save.clicked.connect(self.save)
        save_row.addWidget(self.btn_save)
        root.addLayout(save_row)
        root.addStretch(1)
        self.load()

    def showEvent(self, event) -> None:  # keys may have been changed from the Media Library
        super().showEvent(event)
        self.media_card.refresh()

    def load(self) -> None:
        s = self.state.ctx.settings.settings
        self.projects_dir.setText(s.projects_dir or "")
        self.ffmpeg.setText(s.ffmpeg_path or "")
        self.ffprobe.setText(s.ffprobe_path or "")
        self.language.setCurrentIndex(max(0, self.language.findData(s.default_language)))
        self.duration.setValue(s.default_duration_min)
        self.wpm_en.setValue(s.narration_wpm_en)
        self.wpm_tr.setValue(s.narration_wpm_tr)
        self.contact.setText(s.http_contact or "")

    def save(self) -> None:
        pdir = self.projects_dir.text().strip()
        if pdir and not Path(pdir).is_absolute():
            QMessageBox.warning(self, "Settings", "The projects folder must be an absolute path.")
            return
        for edit, name in ((self.ffmpeg, "ffmpeg"), (self.ffprobe, "ffprobe")):
            v = edit.text().strip()
            if v and not Path(v).is_file():
                QMessageBox.warning(self, "Settings", f"The {name} path does not point to a file:\n{v}")
                return
        self.state.ctx.set_projects_dir(Path(pdir) if pdir else None)
        self.state.ctx.settings.update(
            ffmpeg_path=self.ffmpeg.text().strip() or None,
            ffprobe_path=self.ffprobe.text().strip() or None,
            default_language=self.language.currentData(),
            default_duration_min=self.duration.value(),
            narration_wpm_en=self.wpm_en.value(),
            narration_wpm_tr=self.wpm_tr.value(),
            http_contact=self.contact.text().strip() or None,
        )
        self.settings_saved.emit()
        QMessageBox.information(self, "Settings", "Settings saved.")

    def _browse_projects(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Projects folder", self.projects_dir.text() or str(Path.home()))
        if d:
            self.projects_dir.setText(d)

    def _browse_exe(self, edit: QLineEdit, name: str) -> None:
        f, _ = QFileDialog.getOpenFileName(self, f"Locate {name}", "", f"{name} (*.exe {name});;All files (*)")
        if f:
            edit.setText(f)

    def _test_ffmpeg(self) -> None:
        self.btn_test.setEnabled(False)
        self.ffmpeg_result.setText("Testing…")
        ff, fp = self.ffmpeg.text().strip() or None, self.ffprobe.text().strip() or None

        def done(info):
            self.btn_test.setEnabled(True)
            self.ffmpeg_result.setText("\n".join([info.summary(), *info.problems]))

        def fail(exc, _tb):
            self.btn_test.setEnabled(True)
            self.ffmpeg_result.setText(f"Test failed: {exc}")

        run_in_background(lambda: probe_ffmpeg(ff, fp), done, fail, owner=self)
