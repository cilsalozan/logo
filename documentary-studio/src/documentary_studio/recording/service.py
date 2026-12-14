"""Recording Studio service (spec §9): sessions, takes, markers, take selection and crash recovery.

Rules enforced here:
* Original recordings are never modified, moved or deleted by the app. After a take is finished its file is
  made read-only. Rejecting a take only changes its status; the file stays.
* A database row is created *before* recording starts (status ``recording``). If the app or PC crashes, the next
  open finds that row and recovers the file that was being written (Matroska files remain readable when cut off).
* Every new take is a new file with a new take number: nothing is ever overwritten.
* Each scene has at most one selected take; the first good take is selected automatically.
* If a scene's narration changes after its take was recorded, the take is flagged "script changed" (not removed).
"""

from __future__ import annotations

import logging
import shutil
import stat
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from documentary_studio.core.errors import ValidationError
from documentary_studio.core.ids import utcnow
from documentary_studio.db.enums import PresenterMode, SceneStatus
from documentary_studio.db.project_models import (
    Project,
    Recording,
    RecordingMarker,
    RecordingSession,
    Scene,
    Script,
)
from documentary_studio.media import probe as mprobe
from documentary_studio.projects.folders import ProjectLayout
from documentary_studio.projects.service import ProjectService
from documentary_studio.recording.teleprompter import PrompterBlock, paragraphs

log = logging.getLogger(__name__)

Mode = Literal["scene", "continuous", "free"]  # free = no script needed; assign the take to a scene later
Kind = Literal["av", "audio_only"]
MarkerKind = Literal["scene_start", "scene_end", "paragraph", "pause", "resume", "retake_flag"]
MIN_FREE_BYTES = 2 * 1024**3  # warn below 2 GB free
BYTES_PER_MINUTE_HD = 120 * 1024**2  # rough size of 1080p H.264 webcam recording


class MarkerDTO(BaseModel):
    id: str
    t_us: int
    kind: str
    scene_id: str | None


class TakeDTO(BaseModel):
    id: str
    session_id: str
    mode: str
    scene_id: str | None
    take_number: int
    kind: str
    file_path: str
    file_exists: bool
    duration_s: float | None
    is_selected: bool
    status: str  # recording|ok|recovered|rejected|corrupt
    created_at: datetime | None
    script_changed: bool
    markers: list[MarkerDTO]
    scene_label: str | None = None  # "Scene 2 · Title" for takes attached to a scene


class SceneRecordingStatus(BaseModel):
    scene_id: str
    stable_key: str
    order_index: int
    title: str
    presenter_mode: str
    narration_text: str
    est_duration_s: float
    takes: int
    selected_take_id: str | None
    selected_duration_s: float | None
    in_continuous: bool  # covered by a scene_start marker in a continuous recording
    script_changed: bool

    @property
    def recorded(self) -> bool:
        return self.selected_take_id is not None or self.in_continuous


class DiskStatus(BaseModel):
    free_bytes: int
    minutes_left_hd: float
    low: bool


class Segment(BaseModel):
    scene_id: str
    start_us: int
    end_us: int | None  # None = until the end of the file


def _now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def make_read_only(path: Path) -> None:
    try:
        mode = path.stat().st_mode
        path.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    except OSError:
        log.warning("Could not make %s read-only", path, exc_info=True)


class RecordingService:
    def __init__(self, projects: ProjectService, tools: Callable[[], tuple[Path | None, Path | None]]) -> None:
        self.projects = projects
        self.tools = tools  # -> (ffmpeg, ffprobe)

    # ------------------------------------------------------------------ read

    def teleprompter_blocks(self, project_id: str) -> list[PrompterBlock]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            scenes = self._scenes(s)
            return [
                PrompterBlock(
                    scene_id=sc.id,
                    stable_key=sc.stable_key,
                    number=i + 1,
                    title=sc.title,
                    text="\n\n".join(paragraphs(sc.narration_text)),
                    presenter_mode=sc.presenter_mode,
                    on_camera=sc.presenter_mode != PresenterMode.VOICE_OVER,
                )
                for i, sc in enumerate(scenes)
            ]

    def scene_status(self, project_id: str) -> list[SceneRecordingStatus]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            scenes = self._scenes(s)
            takes = s.scalars(select(Recording).where(Recording.scene_id.is_not(None))).all()
            by_scene: dict[str, list[Recording]] = {}
            for r in takes:
                by_scene.setdefault(r.scene_id, []).append(r)
            continuous_scenes = set(
                s.scalars(
                    select(RecordingMarker.scene_id)
                    .join(Recording, Recording.id == RecordingMarker.recording_id)
                    .where(
                        RecordingMarker.kind == "scene_start",
                        Recording.status.in_(("ok", "recovered")),
                        RecordingMarker.scene_id.is_not(None),
                    )
                ).all()
            )
            out = []
            for sc in scenes:
                rs = by_scene.get(sc.id, [])
                sel = next((r for r in rs if r.is_selected_take), None)
                out.append(
                    SceneRecordingStatus(
                        scene_id=sc.id,
                        stable_key=sc.stable_key,
                        order_index=sc.order_index,
                        title=sc.title,
                        presenter_mode=sc.presenter_mode,
                        narration_text=sc.narration_text,
                        est_duration_s=(sc.est_duration_us or 0) / 1e6,
                        takes=sum(1 for r in rs if r.status != "rejected"),
                        selected_take_id=sel.id if sel else None,
                        selected_duration_s=sel.duration_us / 1e6 if sel and sel.duration_us else None,
                        in_continuous=sc.id in continuous_scenes,
                        script_changed=bool(sel and self._script_changed(sel, sc)),
                    )
                )
            return out

    def list_takes(
        self, project_id: str, scene_id: str | None = None, continuous: bool = False, free: bool = False
    ) -> list[TakeDTO]:
        """Takes of one scene, or all continuous recordings, or (``free=True``) all free recordings."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            q = select(Recording).join(RecordingSession)
            if continuous:
                q = q.where(RecordingSession.mode == "continuous")
            elif free:
                q = q.where(RecordingSession.mode == "free")
            elif scene_id is not None:
                q = q.where(Recording.scene_id == scene_id)
            rows = s.scalars(q.order_by(Recording.created_at.desc())).all()
            return [self._dto(h.layout, s, r) for r in rows]

    def get_take(self, project_id: str, recording_id: str) -> TakeDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            return self._dto(h.layout, s, self._rec(s, recording_id))

    def disk_status(self, project_id: str) -> DiskStatus:
        h = self.projects.open_project(project_id)
        free = shutil.disk_usage(h.layout.root).free
        return DiskStatus(free_bytes=free, minutes_left_hd=free / BYTES_PER_MINUTE_HD, low=free < MIN_FREE_BYTES)

    # ------------------------------------------------------------------ sessions & takes

    def start_session(
        self,
        project_id: str,
        mode: Mode,
        camera_id: str | None,
        mic_id: str | None,
        resolution: str | None = None,
        fps: float | None = None,
    ) -> str:
        if mode not in ("scene", "continuous", "free"):
            raise ValidationError("Unknown recording mode.")
        if not camera_id and not mic_id:
            raise ValidationError("Choose a camera or a microphone first.")
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sess = RecordingSession(
                project_id=project_id,
                mode=mode,
                camera_id=camera_id,
                mic_id=mic_id,
                resolution=resolution,
                fps=fps,
                started_at=utcnow(),
            )
            s.add(sess)
            s.flush()
            return sess.id

    def end_session(self, project_id: str, session_id: str) -> None:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sess = s.get(RecordingSession, session_id)
            if sess is not None and sess.ended_at is None:
                sess.ended_at = utcnow()

    def begin_take(self, project_id: str, session_id: str, scene_id: str | None, kind: Kind) -> TakeDTO:
        """Reserve a new, never-used file name and create the take row (status ``recording``).

        Call right before the recorder starts writing to ``file_path``.
        """
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sess = s.get(RecordingSession, session_id)
            if sess is None:
                raise ValidationError("Recording session not found.")
            ext = ".mkv" if kind == "av" else ".mka"
            if sess.mode == "scene":
                sc = s.get(Scene, scene_id) if scene_id else None
                if sc is None:
                    raise ValidationError("Choose the scene to record.")
                n = (s.scalar(select(func.max(Recording.take_number)).where(Recording.scene_id == sc.id)) or 0) + 1
                folder = h.layout.root / "Recording" / sc.stable_key.capitalize()
                stem = f"{sc.stable_key}_take{n:02d}_{_now_stamp()}"
                narration_hash = sc.narration_hash
            elif sess.mode == "free":
                n = (
                    s.scalar(
                        select(func.max(Recording.take_number))
                        .join(RecordingSession)
                        .where(RecordingSession.mode == "free")
                    )
                    or 0
                ) + 1
                folder = h.layout.root / "Recording" / "Free"
                stem = f"free_take{n:02d}_{_now_stamp()}"
                scene_id = None
                narration_hash = None
            else:
                n = (
                    s.scalar(select(func.max(Recording.take_number)).where(Recording.session_id == session_id)) or 0
                ) + 1
                folder = h.layout.root / "Recording" / "Continuous"
                started = (sess.started_at or utcnow()).strftime("%Y%m%d-%H%M%S")
                stem = f"session_{started}_part{n:02d}"
                scene_id = None
                narration_hash = None
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{stem}{ext}"
            i = 2
            while path.exists():  # never overwrite anything, even after clock changes
                path = folder / f"{stem}_{i}{ext}"
                i += 1
            rec = Recording(
                session_id=session_id,
                scene_id=scene_id,
                take_number=n,
                kind=kind,
                file_path=h.layout.relative(path),
                narration_hash_at_record=narration_hash,
                status="recording",
            )
            s.add(rec)
            s.flush()
            return self._dto(h.layout, s, rec)

    def add_marker(
        self, project_id: str, recording_id: str, t_us: int, kind: MarkerKind, scene_id: str | None = None
    ) -> MarkerDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            self._rec(s, recording_id)
            m = RecordingMarker(recording_id=recording_id, t_us=max(0, int(t_us)), kind=kind, scene_id=scene_id)
            s.add(m)
            s.flush()
            return MarkerDTO(id=m.id, t_us=m.t_us, kind=m.kind, scene_id=m.scene_id)

    def finish_take(self, project_id: str, recording_id: str, duration_us: int | None = None) -> TakeDTO:
        """Called after the recorder has finalised the file. Probes it, protects it and selects it if first."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rec = self._rec(s, recording_id)
            self._finalise(h.layout, s, rec, duration_us, recovered=False)
            return self._dto(h.layout, s, rec)

    def abort_take(self, project_id: str, recording_id: str, reason: str) -> TakeDTO | None:
        """The recorder failed. Keeps whatever was written (marked corrupt) or removes an empty reservation."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rec = self._rec(s, recording_id)
            path = h.layout.absolute(rec.file_path)
            if not path.exists() or path.stat().st_size == 0:
                if path.exists():
                    path.unlink()  # zero-byte file: nothing was recorded
                s.delete(rec)
                return None
            rec.status = "corrupt"
            log.warning("Take %s aborted: %s", path, reason)
            make_read_only(path)
            return self._dto(h.layout, s, rec)

    def recover_interrupted(self, project_id: str) -> list[TakeDTO]:
        """Finish takes left in ``recording`` state by a crash or power loss."""
        h = self.projects.open_project(project_id)
        out = []
        with h.session() as s:
            for rec in s.scalars(select(Recording).where(Recording.status == "recording")).all():
                path = h.layout.absolute(rec.file_path)
                if not path.exists() or path.stat().st_size == 0:
                    if path.exists():
                        path.unlink()
                    s.delete(rec)
                    continue
                self._finalise(h.layout, s, rec, None, recovered=True)
                out.append(self._dto(h.layout, s, rec))
        return out

    def _finalise(self, layout: ProjectLayout, s: Session, rec: Recording, duration_us: int | None, recovered: bool):
        path = layout.absolute(rec.file_path)
        if not path.exists() or path.stat().st_size == 0:
            raise ValidationError("The recording file was not written. Check the camera/microphone and disk space.")
        _, ffprobe = self.tools()
        status = "recovered" if recovered else "ok"
        if ffprobe:
            try:
                info = mprobe.probe(ffprobe, path)
                duration_us = info.duration_us or duration_us
            except (ValueError, OSError) as exc:
                log.warning("Take %s could not be probed: %s", path, exc)
                status = "corrupt"
        rec.duration_us = duration_us
        rec.status = status
        make_read_only(path)
        s.flush()
        if rec.scene_id and status != "corrupt":
            has_selected = s.scalar(
                select(Recording.id).where(
                    Recording.scene_id == rec.scene_id, Recording.is_selected_take.is_(True), Recording.id != rec.id
                )
            )
            if not has_selected:
                rec.is_selected_take = True
            self._update_scene_status(s, rec.scene_id)
        elif rec.scene_id is None:
            for sid in {m.scene_id for m in rec.markers if m.kind == "scene_start" and m.scene_id}:
                self._update_scene_status(s, sid)

    def select_take(self, project_id: str, recording_id: str) -> TakeDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rec = self._rec(s, recording_id)
            if rec.scene_id is None:
                if rec.session.mode == "free":
                    raise ValidationError("Assign this free recording to a scene first.")
                raise ValidationError("Continuous recordings are split into scenes automatically.")
            if rec.status == "rejected":
                raise ValidationError("This take was rejected. Restore it first.")
            if rec.status == "recording":
                raise ValidationError("This take is still being recorded.")
            for other in s.scalars(select(Recording).where(Recording.scene_id == rec.scene_id)).all():
                other.is_selected_take = other.id == rec.id
            s.flush()
            self._update_scene_status(s, rec.scene_id)
            return self._dto(h.layout, s, rec)

    def reject_take(self, project_id: str, recording_id: str) -> TakeDTO:
        """Mark a take as not to be used. The file is kept (originals are never deleted by the app)."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rec = self._rec(s, recording_id)
            if rec.status == "recording":
                raise ValidationError("Stop the recording first.")
            rec.status = "rejected"
            was_selected = rec.is_selected_take
            rec.is_selected_take = False
            s.flush()
            if rec.scene_id and was_selected:
                newest = s.scalar(
                    select(Recording)
                    .where(Recording.scene_id == rec.scene_id, Recording.status.in_(("ok", "recovered")))
                    .order_by(Recording.created_at.desc())
                )
                if newest is not None:
                    newest.is_selected_take = True
            if rec.scene_id:
                self._update_scene_status(s, rec.scene_id)
            return self._dto(h.layout, s, rec)

    def restore_take(self, project_id: str, recording_id: str) -> TakeDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rec = self._rec(s, recording_id)
            if rec.status != "rejected":
                return self._dto(h.layout, s, rec)
            rec.status = "ok"
            if rec.scene_id and not s.scalar(
                select(Recording.id).where(Recording.scene_id == rec.scene_id, Recording.is_selected_take.is_(True))
            ):
                rec.is_selected_take = True
            s.flush()
            if rec.scene_id:
                self._update_scene_status(s, rec.scene_id)
            return self._dto(h.layout, s, rec)

    def assign_take(self, project_id: str, recording_id: str, scene_id: str | None) -> TakeDTO:
        """Attach a free recording to a scene (or detach it with ``None``). The file itself stays where it is.

        Assigned, it counts as a take of that scene (and becomes the selected one if the scene has none).
        """
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rec = self._rec(s, recording_id)
            if rec.session.mode != "free":
                raise ValidationError("Only free recordings can be assigned to a scene.")
            if rec.status == "recording":
                raise ValidationError("Stop the recording first.")
            old = rec.scene_id
            if scene_id is not None:
                sc = s.get(Scene, scene_id)
                if sc is None or sc.archived:
                    raise ValidationError("Scene not found.")
                # what the script said when it was assigned: later edits then show "script changed"
                rec.narration_hash_at_record = sc.narration_hash
            else:
                rec.narration_hash_at_record = None
            rec.scene_id = scene_id
            rec.is_selected_take = False
            s.flush()
            if (
                scene_id is not None
                and rec.status in ("ok", "recovered")
                and not s.scalar(
                    select(Recording.id).where(Recording.scene_id == scene_id, Recording.is_selected_take.is_(True))
                )
            ):
                rec.is_selected_take = True
            if old and old != scene_id:
                newest = s.scalar(
                    select(Recording)
                    .where(
                        Recording.scene_id == old,
                        Recording.status.in_(("ok", "recovered")),
                        Recording.is_selected_take.is_(False),
                    )
                    .order_by(Recording.created_at.desc())
                )
                if newest is not None and not s.scalar(
                    select(Recording.id).where(Recording.scene_id == old, Recording.is_selected_take.is_(True))
                ):
                    newest.is_selected_take = True
            s.flush()
            for sid in {old, scene_id} - {None}:
                self._update_scene_status(s, sid)
            return self._dto(h.layout, s, rec)

    def continuous_segments(self, project_id: str, recording_id: str) -> list[Segment]:
        """Coarse scene segments of a continuous recording from its ``scene_start`` markers.

        Milestone 5 refines the boundaries with speech alignment; the file itself is never cut.
        """
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rec = self._rec(s, recording_id)
            starts = [m for m in rec.markers if m.kind == "scene_start" and m.scene_id]
            starts.sort(key=lambda m: m.t_us)
            out: list[Segment] = []
            for i, m in enumerate(starts):
                end = starts[i + 1].t_us if i + 1 < len(starts) else rec.duration_us
                if end is not None and end <= m.t_us:
                    continue
                out.append(Segment(scene_id=m.scene_id, start_us=m.t_us, end_us=end))
            return out

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _scenes(s: Session) -> list[Scene]:
        script = s.scalar(select(Script).where(Script.is_current.is_(True)).order_by(Script.version.desc()))
        if script is None:
            return []
        return list(
            s.scalars(
                select(Scene).where(Scene.script_id == script.id, Scene.archived.is_(False)).order_by(Scene.order_index)
            ).all()
        )

    @staticmethod
    def _rec(s: Session, recording_id: str) -> Recording:
        rec = s.get(Recording, recording_id)
        if rec is None:
            raise ValidationError("Recording not found.")
        return rec

    @staticmethod
    def _script_changed(rec: Recording, sc: Scene | None) -> bool:
        return bool(
            sc is not None
            and rec.narration_hash_at_record
            and sc.narration_hash
            and rec.narration_hash_at_record != sc.narration_hash
        )

    @staticmethod
    def _update_scene_status(s: Session, scene_id: str) -> None:
        sc = s.get(Scene, scene_id)
        if sc is None:
            return
        has_take = s.scalar(
            select(Recording.id).where(Recording.scene_id == scene_id, Recording.is_selected_take.is_(True))
        ) or s.scalar(
            select(RecordingMarker.id)
            .join(Recording, Recording.id == RecordingMarker.recording_id)
            .where(
                RecordingMarker.scene_id == scene_id,
                RecordingMarker.kind == "scene_start",
                Recording.status.in_(("ok", "recovered")),
            )
        )
        if has_take and sc.status in (SceneStatus.DRAFT, SceneStatus.APPROVED, SceneStatus.MEDIA_READY):
            sc.status = SceneStatus.RECORDED
        elif not has_take and sc.status == SceneStatus.RECORDED:
            sc.status = SceneStatus.APPROVED if sc.approved else SceneStatus.DRAFT

    def _dto(self, layout: ProjectLayout, s: Session, r: Recording) -> TakeDTO:
        path = layout.absolute(r.file_path)
        sc = s.get(Scene, r.scene_id) if r.scene_id else None
        return TakeDTO(
            id=r.id,
            session_id=r.session_id,
            mode=r.session.mode,
            scene_id=r.scene_id,
            take_number=r.take_number,
            kind=r.kind,
            file_path=str(path),
            file_exists=path.exists(),
            duration_s=r.duration_us / 1e6 if r.duration_us else None,
            is_selected=r.is_selected_take,
            status=r.status,
            created_at=r.created_at,
            script_changed=self._script_changed(r, sc),
            markers=[MarkerDTO(id=m.id, t_us=m.t_us, kind=m.kind, scene_id=m.scene_id) for m in r.markers],
            scene_label=f"Scene {sc.order_index + 1} · {sc.title or '(untitled)'}" if sc is not None else None,
        )

    def project_language(self, project_id: str) -> str:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            p = s.scalar(select(Project))
            return p.language if p else "en"
