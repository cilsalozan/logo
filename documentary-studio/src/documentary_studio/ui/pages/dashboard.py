"""Dashboard: current project production status, recent projects, and system health."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.system.ffmpeg import FFmpegInfo, probe_ffmpeg
from documentary_studio.ui.state import AppState
from documentary_studio.ui.theme import BAD, OK, WARN
from documentary_studio.ui.widgets.common import Card, muted, primary_button, show_error
from documentary_studio.ui.widgets.stage_tracker import StageTracker
from documentary_studio.ui.workers import run_in_background


class DashboardPage(QWidget):
    request_new_project = Signal()
    request_page = Signal(str)

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.ffmpeg_info: FFmpegInfo | None = None

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)

        self.title = QLabel("Dashboard")
        self.title.setObjectName("PageTitle")
        root.addWidget(self.title)
        self.subtitle = muted("")
        root.addWidget(self.subtitle)

        # --- current project
        self.project_card = Card("Production progress")
        self.no_project = QWidget()
        np_lay = QHBoxLayout(self.no_project)
        np_lay.setContentsMargins(0, 0, 0, 0)
        np_lay.addWidget(muted("No project is open. Create a new documentary or open an existing one."), 1)
        self.btn_new = primary_button("New project…")
        self.btn_projects = QPushButton("Browse projects")
        np_lay.addWidget(self.btn_projects)
        np_lay.addWidget(self.btn_new)
        self.project_card.body.addWidget(self.no_project)
        self.tracker = StageTracker()
        self.project_card.body.addWidget(self.tracker)
        self.scene_summary = muted("")
        self.project_card.body.addWidget(self.scene_summary)
        root.addWidget(self.project_card)

        grid = QGridLayout()
        grid.setSpacing(16)
        # --- recent projects
        recent = Card("Recent projects")
        self.recent_list = QListWidget()
        self.recent_list.setMinimumHeight(180)
        self.recent_list.itemActivated.connect(self._open_recent)
        self.recent_list.itemDoubleClicked.connect(self._open_recent)
        recent.body.addWidget(self.recent_list)
        recent.body.addWidget(muted("Double-click to open."))
        grid.addWidget(recent, 0, 0)

        # --- system health
        health = Card("System check")
        self.ffmpeg_label = QLabel("Checking FFmpeg…")
        self.ffmpeg_label.setWordWrap(True)
        self.ffmpeg_detail = muted("")
        self.btn_recheck = QPushButton("Check again")
        self.btn_recheck.clicked.connect(self.check_system)
        health.body.addWidget(self.ffmpeg_label)
        health.body.addWidget(self.ffmpeg_detail)
        health.body.addWidget(muted(f"Data folder: {state.ctx.paths.root}"))
        hb = QHBoxLayout()
        hb.addStretch(1)
        hb.addWidget(self.btn_recheck)
        health.body.addLayout(hb)
        health.body.addStretch(1)
        grid.addWidget(health, 0, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)
        root.addStretch(1)

        self.btn_new.clicked.connect(self.request_new_project)
        self.btn_projects.clicked.connect(lambda: self.request_page.emit("projects"))
        state.project_opened.connect(lambda _p: self.refresh())
        state.project_closed.connect(self.refresh)
        state.project_changed.connect(lambda _p: self.refresh())
        self.refresh()
        self.check_system()

    def refresh(self) -> None:
        pid = self.state.current_project_id
        projects = self.state.ctx.projects.list_projects()
        self.recent_list.clear()
        for p in projects[:12]:
            item = QListWidgetItem(p.title if p.available else f"{p.title}  (folder missing)")
            item.setData(Qt.ItemDataRole.UserRole, p.id)
            item.setToolTip(p.path)
            self.recent_list.addItem(item)
        if not projects:
            self.recent_list.addItem(QListWidgetItem("No projects yet"))

        self.no_project.setVisible(pid is None)
        self.tracker.setVisible(pid is not None)
        self.scene_summary.setVisible(pid is not None)
        if pid is None:
            self.title.setText("Dashboard")
            self.subtitle.setText("Documentary Studio — from topic to finished documentary.")
            return
        try:
            details = self.state.ctx.projects.get_details(pid)
            status = self.state.ctx.projects.get_status(pid)
        except Exception as exc:
            show_error(self, "Cannot read project", exc)
            return
        self.title.setText(details.title)
        self.subtitle.setText(
            f"{details.target_duration_min} min · {details.language} · {details.style or 'no style set'}"
        )
        self.tracker.set_status(status)
        sc = status.scenes
        text = (
            f"Scenes: {sc.total} total · {sc.approved} approved · {sc.with_media} with footage · "
            f"{sc.recorded} recorded · {sc.needs_attention} need attention · "
            f"Ready to render: {'yes' if status.ready_to_render else 'no'}"
        )
        if status.missing_folders:
            text += f"\nMissing folders: {', '.join(status.missing_folders)}"
        self.scene_summary.setText(text)

    def _open_recent(self, item: QListWidgetItem) -> None:
        pid = item.data(Qt.ItemDataRole.UserRole)
        if not pid:
            return
        try:
            self.state.open_project(pid)
        except Exception as exc:
            show_error(self, "Cannot open project", exc)
            self.refresh()

    def check_system(self) -> None:
        s = self.state.ctx.settings.settings
        self.btn_recheck.setEnabled(False)
        self.ffmpeg_label.setText("Checking FFmpeg…")
        run_in_background(
            lambda: probe_ffmpeg(s.ffmpeg_path, s.ffprobe_path), self._ffmpeg_done, self._ffmpeg_err, owner=self
        )

    def _ffmpeg_done(self, info: FFmpegInfo) -> None:
        self.ffmpeg_info = info
        self.btn_recheck.setEnabled(True)
        color = OK if info.ok and not info.problems else (WARN if info.ffmpeg else BAD)
        self.ffmpeg_label.setText(f"<span style='color:{color}'>●</span> {info.summary()}")
        lines = [f"ffmpeg: {info.ffmpeg or '—'}", f"ffprobe: {info.ffprobe or '—'}"]
        lines += info.problems
        self.ffmpeg_detail.setText("\n".join(lines))

    def _ffmpeg_err(self, exc: Exception, _tb: str) -> None:
        self.btn_recheck.setEnabled(True)
        self.ffmpeg_label.setText(f"<span style='color:{BAD}'>●</span> FFmpeg check failed: {exc}")
