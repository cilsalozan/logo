"""Main window: sidebar navigation (spec §16) + top bar showing the open project and its stage."""

from __future__ import annotations

import logging

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from documentary_studio import APP_NAME, __version__
from documentary_studio.core.logging_setup import set_crash_callback
from documentary_studio.ui.pages.dashboard import DashboardPage
from documentary_studio.ui.pages.planned import PlannedPage
from documentary_studio.ui.pages.projects import ProjectsPage
from documentary_studio.ui.pages.settings import SettingsPage
from documentary_studio.ui.state import AppState

log = logging.getLogger(__name__)

STAGE_LABELS = {
    "research": "Research",
    "script": "Script & Scenes",
    "media": "Media",
    "recording": "Recording",
    "editing": "Editing",
    "render": "Render",
    "done": "Complete",
}


def _planned_pages() -> dict[str, QWidget]:
    return {
        "research": PlannedPage(
            "Research",
            2,
            "Collect and verify facts for the documentary from authoritative online sources.",
            [
                "Wikipedia/Wikidata, URL import, optional web search providers, Claude Desktop via MCP",
                "Every fact linked to a stored source URL and publication date",
                "Contradiction detection and verified / uncertain status",
                "Review and approval before scripting",
            ],
        ),
        "script": PlannedPage(
            "Script & Scenes",
            2,
            "Write or generate the script and divide it into scenes that drive every later stage.",
            [
                "Script editor with versions",
                "Scene splitter with narration duration estimates",
                "Per-scene visuals, keywords, on-screen text, presenter requirement, source references",
                "Scene approval; edits never destroy linked media or recordings",
            ],
        ),
        "media": PlannedPage(
            "Media Library",
            3,
            "Automatically find, preview and license-check footage for every scene.",
            [
                "Pexels, Pixabay, Wikimedia Commons, NASA, Internet Archive (official APIs)",
                "3–5 ranked alternatives per scene with thumbnails and previews",
                "License, attribution and risk badges; nothing unlicensed is used silently",
                "Resumable downloads, local file import, drag-and-drop scene assignment",
            ],
        ),
        "recording": PlannedPage(
            "Recording Studio",
            4,
            "Record presenter video and narration with an integrated teleprompter.",
            [
                "Camera/microphone selection, preview, level meter, timer",
                "Teleprompter: speed, font size, width, mirror mode, scene jumps, hotkeys, near-webcam window",
                "Scene-by-scene mode and continuous mode with automatic scene markers",
                "Retakes; original recordings are never overwritten",
            ],
        ),
        "timeline": PlannedPage(
            "Timeline Editor",
            6,
            "Review and refine the automatically generated edit (generated in Milestone 5).",
            [
                "Presenter, B-roll, graphics, narration, music, SFX and text tracks",
                "Trim, split, move, replace, volume, transitions, text overlays",
                "Preview playback, undo/redo",
                "Approval before rendering",
            ],
        ),
        "render": PlannedPage(
            "Render & Export",
            7,
            "Render the approved timeline to MP4 with FFmpeg.",
            [
                "H.264/AAC 1080p30 48 kHz by default; NVENC on supported NVIDIA GPUs",
                "Subtitles (Whisper) as SRT or burned-in",
                "Progress, ETA, cancel; the project stays editable",
            ],
        ),
    }


NAV = [
    ("dashboard", "Dashboard"),
    ("projects", "Projects"),
    ("research", "Research"),
    ("script", "Script & Scenes"),
    ("media", "Media Library"),
    ("recording", "Recording Studio"),
    ("timeline", "Timeline Editor"),
    ("render", "Render & Export"),
    ("settings", "Settings"),
]


class MainWindow(QMainWindow):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 860)
        self.setMinimumSize(1024, 680)

        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(220)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(0, 0, 0, 12)
        brand = QLabel("Documentary Studio")
        brand.setObjectName("Brand")
        sub = QLabel(f"v{__version__} · local")
        sub.setObjectName("BrandSub")
        sl.addWidget(brand)
        sl.addWidget(sub)
        self.nav = QListWidget()
        sl.addWidget(self.nav, 1)
        h.addWidget(sidebar)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        topbar = QWidget()
        topbar.setObjectName("TopBar")
        tl = QHBoxLayout(topbar)
        tl.setContentsMargins(20, 10, 20, 10)
        self.project_label = QLabel()
        self.stage_label = QLabel()
        self.stage_label.setObjectName("Muted")
        tl.addWidget(self.project_label)
        tl.addStretch(1)
        tl.addWidget(self.stage_label)
        rl.addWidget(topbar)
        self.stack = QStackedWidget()
        rl.addWidget(self.stack, 1)
        h.addWidget(right, 1)
        self.setCentralWidget(central)

        self.dashboard = DashboardPage(state)
        self.projects_page = ProjectsPage(state)
        self.settings_page = SettingsPage(state)
        pages: dict[str, QWidget] = {
            "dashboard": self.dashboard,
            "projects": self.projects_page,
            "settings": self.settings_page,
            **_planned_pages(),
        }
        self._index: dict[str, int] = {}
        for key, label in NAV:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(item)
            self._index[key] = self.stack.addWidget(pages[key])
        self.nav.currentRowChanged.connect(self._on_nav)
        self.nav.setCurrentRow(0)

        self.dashboard.request_new_project.connect(self.projects_page.new_project)
        self.dashboard.request_page.connect(self.go_to)
        self.projects_page.request_new_project.connect(self.projects_page.new_project)
        self.settings_page.settings_saved.connect(self.dashboard.check_system)
        state.project_opened.connect(lambda _p: (self._update_topbar(), self.go_to("dashboard")))
        state.project_closed.connect(self._update_topbar)
        state.project_changed.connect(lambda _p: self._update_topbar())
        QShortcut(QKeySequence.StandardKey.New, self, activated=self.projects_page.new_project)
        for i in range(len(NAV)):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda i=i: self.nav.setCurrentRow(i))

        set_crash_callback(self._show_crash)
        self._restore_geometry()
        self._update_topbar()

    def go_to(self, key: str) -> None:
        keys = [k for k, _ in NAV]
        if key in keys:
            self.nav.setCurrentRow(keys.index(key))

    def _on_nav(self, row: int) -> None:
        key = NAV[row][0]
        self.stack.setCurrentIndex(self._index[key])
        if key == "projects":
            self.projects_page.refresh()

    def _update_topbar(self) -> None:
        pid = self.state.current_project_id
        if pid is None:
            self.project_label.setText("<b>No project open</b>")
            self.stage_label.setText("")
            self.setWindowTitle(APP_NAME)
            return
        try:
            d = self.state.ctx.projects.get_details(pid)
            st = self.state.ctx.projects.get_status(pid)
        except Exception:
            log.exception("Top bar update failed")
            return
        self.project_label.setText(f"<b>{d.title}</b>")
        self.stage_label.setText(f"Current stage: {STAGE_LABELS.get(str(st.current_stage), st.current_stage)}")
        self.setWindowTitle(f"{d.title} — {APP_NAME}")

    def _show_crash(self, text: str) -> None:
        QMessageBox.critical(
            self,
            "Unexpected error",
            "An unexpected error occurred. Your project data is saved after each change.\n\n"
            f"Details were written to the log:\n{self.state.ctx.paths.logs_dir}\n\n{text.strip().splitlines()[-1]}",
        )

    def _restore_geometry(self) -> None:
        geo = self.state.ctx.settings.settings.window_geometry
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))

    def closeEvent(self, event: QCloseEvent) -> None:
        geo = bytes(self.saveGeometry().toBase64()).decode()
        self.state.ctx.settings.update(window_geometry=geo)
        super().closeEvent(event)
