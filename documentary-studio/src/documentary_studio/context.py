"""Qt-free composition root: wires paths, settings, databases and services.

Used by the desktop app, by tests, and (Milestone 8) by the MCP server process.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from documentary_studio.config import AppPaths, SettingsStore, default_root
from documentary_studio.db.engine import make_engine, make_session_factory
from documentary_studio.db.migrations import APP_MIGRATIONS, migrate
from documentary_studio.projects.service import ProjectService

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    paths: AppPaths
    settings: SettingsStore
    app_engine: Engine
    app_sessions: sessionmaker[Session]
    projects: ProjectService

    @classmethod
    def create(cls, root: Path | None = None) -> AppContext:
        paths = AppPaths(root or default_root())
        paths.ensure()
        settings = SettingsStore(paths.settings_file)
        engine = make_engine(paths.app_db)
        migrate(engine, APP_MIGRATIONS, "application")
        sessions = make_session_factory(engine)
        projects = ProjectService(sessions, paths.projects_dir(settings.settings))
        log.info("Application data folder: %s", paths.root)
        return cls(paths, settings, engine, sessions, projects)

    def set_projects_dir(self, path: Path | None) -> None:
        self.settings.update(projects_dir=str(path) if path else None)
        self.projects.projects_dir = self.paths.projects_dir(self.settings.settings)

    def shutdown(self) -> None:
        self.projects.close_all()
        self.app_engine.dispose()
