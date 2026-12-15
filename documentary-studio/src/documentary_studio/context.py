"""Qt-free composition root: wires paths, settings, databases and services.

Used by the desktop app, by tests, and (Milestone 8) by the MCP server process.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from documentary_studio.ai.manager import AIProviderManager
from documentary_studio.ai.secrets import KeyringSecretStore, SecretStore
from documentary_studio.config import AppPaths, SettingsStore, default_root
from documentary_studio.db.engine import make_engine, make_session_factory
from documentary_studio.db.migrations import APP_MIGRATIONS, migrate
from documentary_studio.editing.service import EditingService
from documentary_studio.editing.transcribe import Transcriber
from documentary_studio.media.service import MediaService
from documentary_studio.projects.service import ProjectService
from documentary_studio.recording.service import RecordingService
from documentary_studio.research.http import HttpClient
from documentary_studio.research.service import ResearchService
from documentary_studio.script.service import ScriptService
from documentary_studio.system.ffmpeg import find_executable

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    paths: AppPaths
    settings: SettingsStore
    app_engine: Engine
    app_sessions: sessionmaker[Session]
    projects: ProjectService
    ai: AIProviderManager
    research: ResearchService
    scripts: ScriptService
    media: MediaService
    recording: RecordingService
    editing: EditingService

    @classmethod
    def create(
        cls,
        root: Path | None = None,
        secrets: SecretStore | None = None,
        http_factory: Callable[[], HttpClient] | None = None,
        transcriber_factory: Callable[[str, str], Transcriber] | None = None,
    ) -> AppContext:
        paths = AppPaths(root or default_root())
        paths.ensure()
        settings = SettingsStore(paths.settings_file)
        engine = make_engine(paths.app_db)
        migrate(engine, APP_MIGRATIONS, "application")
        sessions = make_session_factory(engine)
        projects = ProjectService(sessions, paths.projects_dir(settings.settings))
        secret_store = secrets if secrets is not None else KeyringSecretStore()
        ai = AIProviderManager(sessions, secret_store)
        make_http = http_factory or (lambda: HttpClient(contact=settings.settings.http_contact))
        research = ResearchService(projects, make_http)

        def wpm_for(lang: str) -> int:
            st = settings.settings
            return st.narration_wpm_tr if lang == "tr" else st.narration_wpm_en

        scripts = ScriptService(projects, wpm_for)

        def tools() -> tuple[Path | None, Path | None]:
            st = settings.settings
            return find_executable("ffmpeg", st.ffmpeg_path), find_executable("ffprobe", st.ffprobe_path)

        media = MediaService(projects, make_http, secret_store, settings, tools)
        recording = RecordingService(projects, tools)
        editing = EditingService(projects, settings, tools, paths.root / "models" / "whisper", transcriber_factory)
        log.info("Application data folder: %s", paths.root)
        return cls(paths, settings, engine, sessions, projects, ai, research, scripts, media, recording, editing)

    def set_projects_dir(self, path: Path | None) -> None:
        self.settings.update(projects_dir=str(path) if path else None)
        self.projects.projects_dir = self.paths.projects_dir(self.settings.settings)

    def shutdown(self) -> None:
        self.projects.close_all()
        self.app_engine.dispose()
