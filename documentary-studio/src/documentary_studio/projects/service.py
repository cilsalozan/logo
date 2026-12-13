"""Project Manager (spec module B): create, list, open, import, update projects.

This module is Qt-free so it can be used by the GUI, tests and the future MCP server alike.
"""

from __future__ import annotations

import logging
import shutil
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from documentary_studio import APP_NAME, __version__
from documentary_studio.core.errors import ProjectFolderError, ProjectNotFoundError, ValidationError
from documentary_studio.core.fileutil import atomic_write_json
from documentary_studio.core.ids import new_id, utcnow
from documentary_studio.db.app_models import ProjectRegistryEntry
from documentary_studio.db.engine import backup_sqlite, make_engine, make_session_factory, session_scope
from documentary_studio.db.enums import Approval, JobStatus, ProjectStage, SceneStatus
from documentary_studio.db.migrations import PROJECT_MIGRATIONS, PROJECT_SCHEMA_VERSION, migrate
from documentary_studio.db.project_models import (
    Project,
    Recording,
    RenderJob,
    ResearchItem,
    Scene,
    SceneMedia,
    Script,
    Source,
    Timeline,
)
from documentary_studio.projects.folders import ProjectLayout, sanitize_folder_name, unique_folder
from documentary_studio.projects.schemas import (
    ProjectCreate,
    ProjectDetails,
    ProjectStatus,
    ProjectSummary,
    ProjectUpdate,
    SceneCounts,
    StageState,
    StageStatus,
)

log = logging.getLogger(__name__)

MANIFEST_FORMAT = 1
MAX_BACKUPS = 10


@dataclass
class ProjectHandle:
    """An open project: its folder layout plus a session factory for its own database."""

    project_id: str
    layout: ProjectLayout
    engine: Engine
    sessions: sessionmaker[Session]
    _closed: bool = field(default=False, repr=False)

    def session(self):
        return session_scope(self.sessions)

    def close(self) -> None:
        if not self._closed:
            self.engine.dispose()  # releases file handles (important on Windows)
            self._closed = True


class ProjectService:
    def __init__(self, app_sessions: sessionmaker[Session], projects_dir: Path) -> None:
        self._app_sessions = app_sessions
        self.projects_dir = projects_dir
        self._handles: dict[str, ProjectHandle] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ create

    def create_project(self, data: ProjectCreate) -> ProjectSummary:
        """Create folders, database, manifest and registry entry.

        The project is assembled in a hidden temporary folder and renamed into place only when
        everything succeeded, so a failure never leaves a half-created project behind.
        """
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        folder_name = sanitize_folder_name(data.title)
        final_root = unique_folder(self.projects_dir, folder_name)
        project_id = new_id()
        tmp_root = self.projects_dir / f".creating-{project_id}"
        engine = None
        try:
            layout = ProjectLayout(tmp_root)
            layout.create_folders()
            engine = make_engine(layout.db_path)
            migrate(engine, PROJECT_MIGRATIONS, "project")
            factory = make_session_factory(engine)
            with session_scope(factory) as s:
                s.add(
                    Project(
                        id=project_id,
                        title=data.title,
                        topic=data.topic,
                        target_duration_s=data.target_duration_min * 60,
                        language=data.language,
                        style=data.style,
                        audience=data.audience,
                        instructions=data.instructions,
                        presentation_style=data.presentation_style,
                        stage=ProjectStage.RESEARCH,
                        folder_name=final_root.name,
                    )
                )
            engine.dispose()
            engine = None
            self._write_manifest(layout, project_id, data.title)
            tmp_root.rename(final_root)
        except Exception:
            if engine is not None:
                engine.dispose()
            shutil.rmtree(tmp_root, ignore_errors=True)
            log.exception("Project creation failed for %r", data.title)
            raise

        now = utcnow()
        with session_scope(self._app_sessions) as s:
            s.add(
                ProjectRegistryEntry(
                    id=project_id, title=data.title, path=str(final_root.resolve()), last_opened_at=now
                )
            )
        log.info("Created project %s at %s", project_id, final_root)
        return ProjectSummary(id=project_id, title=data.title, path=str(final_root.resolve()), last_opened_at=now)

    # ------------------------------------------------------------------ list / registry

    def list_projects(self) -> list[ProjectSummary]:
        with session_scope(self._app_sessions) as s:
            rows = s.scalars(
                select(ProjectRegistryEntry).order_by(
                    ProjectRegistryEntry.last_opened_at.desc().nulls_last(), ProjectRegistryEntry.title
                )
            ).all()
            return [
                ProjectSummary(
                    id=r.id,
                    title=r.title,
                    path=r.path,
                    last_opened_at=r.last_opened_at,
                    available=ProjectLayout(Path(r.path)).db_path.is_file(),
                )
                for r in rows
            ]

    def remove_from_registry(self, project_id: str) -> None:
        """Forget a project in the list. Files on disk are intentionally left untouched."""
        self.close_project(project_id)
        with session_scope(self._app_sessions) as s:
            entry = s.get(ProjectRegistryEntry, project_id)
            if entry is None:
                raise ProjectNotFoundError("This project is not in the project list.")
            s.delete(entry)
        log.info("Removed project %s from registry (files kept)", project_id)

    def import_project_folder(self, folder: Path) -> ProjectSummary:
        """Register an existing project folder (e.g. copied from another PC or external drive)."""
        folder = folder.resolve()
        layout = ProjectLayout(folder)
        if not layout.db_path.is_file():
            if layout.manifest_path.is_file():
                raise ProjectFolderError(
                    f"'{folder}' has a project.json but its database (Project_Data/project.db) is missing. "
                    "Check Project_Data/backups for a backup copy."
                )
            raise ProjectFolderError(f"'{folder}' is not a Documentary Studio project folder.")
        engine = make_engine(layout.db_path)
        try:
            self._backup(layout)
            migrate(engine, PROJECT_MIGRATIONS, "project")
            with session_scope(make_session_factory(engine)) as s:
                projects = s.scalars(select(Project)).all()
                if len(projects) != 1:
                    raise ProjectFolderError("The project database is invalid (expected exactly one project).")
                pid, title = projects[0].id, projects[0].title
        finally:
            engine.dispose()

        with session_scope(self._app_sessions) as s:
            entry = s.get(ProjectRegistryEntry, pid)
            clash = s.scalar(select(ProjectRegistryEntry).where(ProjectRegistryEntry.path == str(folder)))
            if clash is not None and clash.id != pid:
                s.delete(clash)
                s.flush()
            if entry is None:
                entry = ProjectRegistryEntry(id=pid, title=title, path=str(folder))
                s.add(entry)
            else:
                if entry.path != str(folder):
                    log.info("Project %s moved: %s -> %s", pid, entry.path, folder)
                entry.path = str(folder)
                entry.title = title
            entry.last_opened_at = utcnow()
            return ProjectSummary(id=pid, title=title, path=str(folder), last_opened_at=entry.last_opened_at)

    # ------------------------------------------------------------------ open / close

    def open_project(self, project_id: str) -> ProjectHandle:
        with self._lock:
            handle = self._handles.get(project_id)
            if handle is not None:
                return handle
            with session_scope(self._app_sessions) as s:
                entry = s.get(ProjectRegistryEntry, project_id)
                if entry is None:
                    raise ProjectNotFoundError("Project not found in the project list.")
                path = Path(entry.path)
            layout = ProjectLayout(path)
            if not layout.db_path.is_file():
                raise ProjectFolderError(
                    f"The project folder or its database is missing:\n{path}\n"
                    "If you moved the project, use 'Open project folder…' to locate it."
                )
            self._backup(layout)
            engine = make_engine(layout.db_path)
            try:
                migrate(engine, PROJECT_MIGRATIONS, "project")
                factory = make_session_factory(engine)
                with session_scope(factory) as s:
                    if s.get(Project, project_id) is None:
                        raise ProjectFolderError("The folder registered for this project contains a different project.")
            except Exception:
                engine.dispose()
                raise
            layout.create_folders()  # restore any missing standard folder (non-destructive)
            handle = ProjectHandle(project_id, layout, engine, factory)
            self._handles[project_id] = handle
            with session_scope(self._app_sessions) as s:
                entry = s.get(ProjectRegistryEntry, project_id)
                if entry is not None:
                    entry.last_opened_at = utcnow()
            log.info("Opened project %s", project_id)
            return handle

    def close_project(self, project_id: str) -> None:
        with self._lock:
            handle = self._handles.pop(project_id, None)
        if handle is not None:
            handle.close()

    def close_all(self) -> None:
        for pid in list(self._handles):
            self.close_project(pid)

    # ------------------------------------------------------------------ details / update

    def get_details(self, project_id: str) -> ProjectDetails:
        handle = self.open_project(project_id)
        with handle.session() as s:
            p = s.get(Project, project_id)
            assert p is not None
            return self._details(p, handle.layout)

    def update_project(self, project_id: str, changes: ProjectUpdate) -> ProjectDetails:
        handle = self.open_project(project_id)
        fields = changes.model_dump(exclude_none=True)
        if not fields:
            return self.get_details(project_id)
        with handle.session() as s:
            p = s.get(Project, project_id)
            assert p is not None
            if "target_duration_min" in fields:
                p.target_duration_s = fields.pop("target_duration_min") * 60
            for key, value in fields.items():
                setattr(p, key, value)
            details = self._details(p, handle.layout)
        if "title" in fields:
            with session_scope(self._app_sessions) as s:
                entry = s.get(ProjectRegistryEntry, project_id)
                if entry is not None:
                    entry.title = fields["title"]
            self._write_manifest(handle.layout, project_id, fields["title"])
        log.info("Updated project %s: %s", project_id, sorted(changes.model_dump(exclude_none=True)))
        return details

    # ------------------------------------------------------------------ status

    def get_status(self, project_id: str) -> ProjectStatus:
        """Compute production progress from real database contents (spec §16)."""
        handle = self.open_project(project_id)
        with handle.session() as s:
            n_sources = s.scalar(select(func.count()).select_from(Source)) or 0
            n_items = s.scalar(select(func.count()).select_from(ResearchItem)) or 0
            n_items_ok = s.scalar(select(func.count()).where(ResearchItem.approved.is_(True))) or 0
            script = s.scalar(select(Script).where(Script.is_current.is_(True)).order_by(Script.version.desc()))
            scene_ids: list[str] = []
            n_approved = n_attention = 0
            if script is not None:
                scenes = s.scalars(select(Scene).where(Scene.script_id == script.id)).all()
                scene_ids = [sc.id for sc in scenes]
                n_approved = sum(1 for sc in scenes if sc.approved)
                n_attention = sum(1 for sc in scenes if sc.status == SceneStatus.NEEDS_ATTENTION)
            with_media = recorded = 0
            if scene_ids:
                with_media = (
                    s.scalar(
                        select(func.count(func.distinct(SceneMedia.scene_id))).where(
                            SceneMedia.scene_id.in_(scene_ids), SceneMedia.approval == Approval.APPROVED
                        )
                    )
                    or 0
                )
                recorded = (
                    s.scalar(
                        select(func.count(func.distinct(Recording.scene_id))).where(
                            Recording.scene_id.in_(scene_ids), Recording.is_selected_take.is_(True)
                        )
                    )
                    or 0
                )
            timeline = s.scalar(select(Timeline).where(Timeline.is_current.is_(True)))
            n_renders_ok = s.scalar(select(func.count()).where(RenderJob.status == JobStatus.SUCCEEDED)) or 0

        total = len(scene_ids)

        def frac_state(done: int, tot: int) -> StageState:
            if tot == 0 or done == 0:
                return StageState.NOT_STARTED
            return StageState.DONE if done >= tot else StageState.IN_PROGRESS

        stages = [
            StageStatus(
                stage=ProjectStage.RESEARCH,
                label="Research",
                state=(
                    StageState.NOT_STARTED
                    if n_sources == 0
                    else StageState.DONE
                    if n_items and n_items_ok == n_items
                    else StageState.IN_PROGRESS
                ),
                detail=f"{n_sources} sources · {n_items_ok}/{n_items} facts approved",
                done=n_items_ok,
                total=n_items,
            ),
            StageStatus(
                stage=ProjectStage.SCRIPT,
                label="Script & Scenes",
                state=StageState.NOT_STARTED
                if script is None
                else frac_state(n_approved, total)
                if total
                else StageState.IN_PROGRESS,
                detail="No script yet" if script is None else f"{n_approved}/{total} scenes approved",
                done=n_approved,
                total=total,
            ),
            StageStatus(
                stage=ProjectStage.MEDIA,
                label="Media",
                state=frac_state(with_media, total),
                detail=f"{with_media}/{total} scenes have approved footage",
                done=with_media,
                total=total,
            ),
            StageStatus(
                stage=ProjectStage.RECORDING,
                label="Recording",
                state=frac_state(recorded, total),
                detail=f"{recorded}/{total} scenes recorded",
                done=recorded,
                total=total,
            ),
            StageStatus(
                stage=ProjectStage.EDITING,
                label="Editing",
                state=(
                    StageState.NOT_STARTED
                    if timeline is None
                    else StageState.DONE
                    if timeline.approved_for_render
                    else StageState.IN_PROGRESS
                ),
                detail="No timeline yet"
                if timeline is None
                else ("Timeline approved" if timeline.approved_for_render else f"Timeline v{timeline.version}"),
            ),
            StageStatus(
                stage=ProjectStage.RENDER,
                label="Render",
                state=StageState.DONE if n_renders_ok else StageState.NOT_STARTED,
                detail=f"{n_renders_ok} successful render(s)",
                done=n_renders_ok,
            ),
        ]
        current = next((st.stage for st in stages if st.state != StageState.DONE), ProjectStage.DONE)
        ready = bool(timeline is not None and timeline.approved_for_render and n_attention == 0)
        return ProjectStatus(
            project_id=project_id,
            current_stage=current,
            stages=stages,
            scenes=SceneCounts(
                total=total,
                approved=n_approved,
                with_media=with_media,
                recorded=recorded,
                needs_attention=n_attention,
            ),
            ready_to_render=ready,
            missing_folders=handle.layout.missing_folders(),
        )

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _details(p: Project, layout: ProjectLayout) -> ProjectDetails:
        return ProjectDetails(
            id=p.id,
            title=p.title,
            topic=p.topic,
            target_duration_min=max(1, round(p.target_duration_s / 60)),
            language=p.language,
            style=p.style,
            audience=p.audience,
            instructions=p.instructions,
            presentation_style=p.presentation_style,
            stage=p.stage,
            path=str(layout.root),
            created_at=p.created_at,
            updated_at=p.updated_at,
        )

    @staticmethod
    def _write_manifest(layout: ProjectLayout, project_id: str, title: str) -> None:
        atomic_write_json(
            layout.manifest_path,
            {
                "app": APP_NAME,
                "app_version": __version__,
                "format": MANIFEST_FORMAT,
                "project_id": project_id,
                "title": title,
                "schema_version": PROJECT_SCHEMA_VERSION,
                "database": "Project_Data/project.db",
                "written_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            },
        )

    @staticmethod
    def _backup(layout: ProjectLayout) -> Path | None:
        """Rotating backup of project.db taken on every open (crash/migration safety net)."""
        if not layout.db_path.is_file():
            return None
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        dest = layout.backups_dir / f"project-{stamp}.db"
        try:
            backup_sqlite(layout.db_path, dest)
        except Exception:
            log.exception("Could not back up %s", layout.db_path)
            return None
        backups = sorted(layout.backups_dir.glob("project-*.db"))
        for old in backups[:-MAX_BACKUPS]:
            try:
                old.unlink()
            except OSError:
                log.warning("Could not remove old backup %s", old)
        return dest


def validate_projects_dir(path: Path) -> None:
    if not path.is_absolute():
        raise ValidationError("The projects folder must be an absolute path.")
