"""Editing service: transcription jobs, gathering planner inputs from the project, and versioned timelines.

Nothing here edits a recording or a media file: timelines only *reference* source files with in/out points.
Every generation creates a new timeline version; earlier versions (and later manual edits) are kept.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from documentary_studio.config import SettingsStore
from documentary_studio.core.errors import ValidationError
from documentary_studio.db.enums import Approval
from documentary_studio.db.project_models import (
    MediaAsset,
    Project,
    Recording,
    RecordingSession,
    Scene,
    SceneMedia,
    Script,
    Timeline,
    TimelineItem,
)
from documentary_studio.editing.align import (
    SentenceTiming,
    align_sentences,
    keep_ranges,
    proportional_timings,
    scene_sentences,
)
from documentary_studio.editing.plan import (
    AssetInput,
    EditPlan,
    EditPlanner,
    NarrationInput,
    PlannerParams,
    SceneInput,
    SceneReport,
    SentenceSpan,
)
from documentary_studio.editing.transcribe import (
    FasterWhisperTranscriber,
    ProgressFn,
    Transcriber,
    Transcript,
    extract_audio,
    glossary_prompt,
)
from documentary_studio.projects.folders import ProjectLayout
from documentary_studio.projects.service import ProjectService

log = logging.getLogger(__name__)
OK_STATUSES = ("ok", "recovered")


class RecordingTranscriptStatus(BaseModel):
    recording_id: str
    label: str
    mode: str
    duration_s: float | None
    file_exists: bool
    transcribed: bool
    model: str = ""
    words: int = 0


class TimelineItemDTO(BaseModel):
    id: str
    track: str
    start_us: int
    duration_us: int
    ref_type: str
    ref_id: str | None
    label: str
    src_in_us: int
    src_out_us: int | None
    scene_id: str | None
    flags: list[str]
    text: dict | None
    effects: dict
    transition_in: dict | None
    note: str
    media_kind: str | None = None  # video|image for B-roll assets


class TimelineSummary(BaseModel):
    id: str
    version: int
    name: str
    created_at: datetime | None
    is_current: bool
    duration_s: float
    attention: int
    policy: str


class TimelineDTO(TimelineSummary):
    items: list[TimelineItemDTO]
    scenes: list[SceneReport]


class TranscribeReport(BaseModel):
    transcribed: int
    skipped: int
    errors: list[str]
    device: str = ""


def speech_bounds(ffmpeg: Path | None, path: Path, duration: float) -> tuple[float, float]:
    """Where speech starts and ends in a take (silence at the start and end is ignored)."""
    if ffmpeg is None or duration <= 0:
        return 0.0, duration
    cmd = [str(ffmpeg), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af"]
    cmd += ["silencedetect=noise=-35dB:d=0.4", "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=600, creationflags=_no_window())
    except (OSError, subprocess.SubprocessError):
        return 0.0, duration
    log_text = r.stderr.decode("utf-8", "replace")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log_text)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log_text)]
    lo, hi = 0.0, duration
    if starts and starts[0] <= 0.05 and ends:
        lo = ends[0]
    if len(starts) > len(ends) or (starts and ends and starts[-1] > ends[-1]):
        hi = starts[-1]
    if hi - lo < 0.5:
        return 0.0, duration
    return max(0.0, lo - 0.15), min(duration, hi + 0.25)


def _no_window() -> int:
    import sys

    return 0x08000000 if sys.platform == "win32" else 0


class EditingService:
    def __init__(
        self,
        projects: ProjectService,
        settings: SettingsStore,
        tools: Callable[[], tuple[Path | None, Path | None]],
        models_root: Path,
        transcriber_factory: Callable[[str, str], Transcriber] | None = None,
    ) -> None:
        self.projects = projects
        self.settings = settings
        self.tools = tools
        self.models_root = models_root
        self._factory = transcriber_factory or (lambda m, d: FasterWhisperTranscriber(models_root, m, d))
        self._transcribers: dict[tuple[str, str], Transcriber] = {}

    # ------------------------------------------------------------------ transcription

    def transcriber(self) -> Transcriber:
        st = self.settings.settings
        key = (st.transcription_model, st.transcription_device)
        if key not in self._transcribers:
            self._transcribers[key] = self._factory(*key)
        return self._transcribers[key]

    def transcription_status(self, project_id: str) -> list[RecordingTranscriptStatus]:
        """Recordings the edit uses: the selected take of each scene and every continuous recording."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            return [self._status(h.layout, s, r) for r in self._used_recordings(s)]

    def transcribe(
        self,
        project_id: str,
        force: bool = False,
        progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
        recording_ids: list[str] | None = None,
    ) -> TranscribeReport:
        ffmpeg, _ = self.tools()
        if ffmpeg is None:
            raise ValidationError("FFmpeg is needed to read the recordings' audio (Settings → FFmpeg).")
        h = self.projects.open_project(project_id)
        with h.session() as s:
            lang = (s.scalar(select(Project.language)) or "").split("-")[0] or None
            prompt = glossary_prompt([sc.narration_text for sc in self._scenes(s)])
            todo = [
                (r.id, h.layout.absolute(r.file_path), self._label(s, r))
                for r in self._used_recordings(s)
                if (force or not r.transcript_json)
                and (recording_ids is None or r.id in recording_ids)
                and h.layout.absolute(r.file_path).exists()
            ]
            skipped = len(self._used_recordings(s)) - len(todo)
        report = TranscribeReport(transcribed=0, skipped=skipped, errors=[])
        if not todo:
            return report
        transcriber = self.transcriber()
        cache = h.layout.data_dir / "cache" / "audio"
        for i, (rid, path, label) in enumerate(todo):
            if cancel is not None and cancel.is_set():
                break

            def sub(frac: float, text: str, i=i, label=label) -> None:
                if progress:
                    progress((i + frac) / len(todo), f"{label}: {text}")

            wav = cache / f"{rid}.wav"
            try:
                sub(0.0, "reading the audio…")
                extract_audio(ffmpeg, path, wav)
                tr = transcriber.transcribe(wav, lang, prompt, sub, cancel)
            except Exception as exc:
                if cancel is not None and cancel.is_set():
                    break
                log.exception("Transcription of %s failed", path)
                report.errors.append(f"{label}: {exc}")
                continue
            finally:
                wav.unlink(missing_ok=True)  # derived copy; the original recording is untouched
            with h.session() as s:
                rec = s.get(Recording, rid)
                if rec is not None:
                    rec.transcript_json = tr.model_dump_json()
            report.transcribed += 1
            report.device = tr.device
        if progress:
            progress(1.0, "Transcription finished.")
        return report

    # ------------------------------------------------------------------ planning

    def scene_inputs(self, project_id: str) -> list[SceneInput]:
        h = self.projects.open_project(project_id)
        ffmpeg, _ = self.tools()
        wpm = self._wpm(h)
        with h.session() as s:
            scenes = self._scenes(s)
            continuous = self._continuous_coverage(h.layout, s, scenes, ffmpeg)
            out = []
            for sc in scenes:
                take = s.scalar(
                    select(Recording).where(
                        Recording.scene_id == sc.id,
                        Recording.is_selected_take.is_(True),
                        Recording.status.in_(OK_STATUSES),
                    )
                )
                if take is not None and h.layout.absolute(take.file_path).exists():
                    narration = self._take_narration(h.layout, sc, take, ffmpeg)
                elif sc.id in continuous:
                    narration = continuous[sc.id]
                else:
                    narration = self._estimated(sc, wpm)
                    if take is not None:
                        narration.attention.append("The selected take's file is missing on disk.")
                assets, not_dl = self._assets(h.layout, s, sc)
                out.append(
                    SceneInput(
                        id=sc.id,
                        number=sc.order_index + 1,
                        title=sc.title,
                        presenter_mode=sc.presenter_mode or "auto",
                        chapter_start=bool(sc.chapter_start),
                        on_screen_text=sc.on_screen_text or "",
                        graphics=json.loads(sc.graphics_json or "[]"),
                        narration=narration,
                        assets=assets,
                        approved_not_downloaded=not_dl,
                    )
                )
            return out

    def default_params(self, project_id: str) -> PlannerParams:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            style = s.scalar(select(Project.presentation_style)) or "mixed"
        saved = self.settings.settings.edit_params or {}
        return PlannerParams.model_validate({**saved, "policy": saved.get("policy") or style})

    def plan(self, project_id: str, params: PlannerParams | None = None) -> EditPlan:
        inputs = self.scene_inputs(project_id)
        if not inputs:
            raise ValidationError("There are no scenes yet. Write the script first (Script & Scenes).")
        return EditPlanner(params or self.default_params(project_id)).plan(inputs)

    def generate(self, project_id: str, params: PlannerParams | None = None, name: str = "") -> TimelineDTO:
        params = params or self.default_params(project_id)
        plan = self.plan(project_id, params)
        self.settings.update(edit_params=params.model_dump(exclude={"policy"}) | {"policy": params.policy})
        return self.save_plan(project_id, plan, name)

    def save_plan(self, project_id: str, plan: EditPlan, name: str = "") -> TimelineDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            version = (s.scalar(select(func.max(Timeline.version)).where(Timeline.project_id == project_id)) or 0) + 1
            for old in s.scalars(select(Timeline).where(Timeline.is_current.is_(True))).all():
                old.is_current = False
            tl = Timeline(
                project_id=project_id,
                version=version,
                name=name or f"Automatic edit {version}",
                generated_by="planner",
                planner_params_json=json.dumps(
                    {
                        "params": plan.params.model_dump(),
                        "report": [r.model_dump() for r in plan.scenes],
                        "duration_us": plan.duration_us,
                    }
                ),
                is_current=True,
            )
            s.add(tl)
            s.flush()
            for it in plan.items:
                effects = dict(it.effects)
                if it.note:
                    effects["note"] = it.note
                s.add(
                    TimelineItem(
                        timeline_id=tl.id,
                        track=it.track,
                        start_us=it.start_us,
                        duration_us=it.duration_us,
                        ref_type=it.ref_type,
                        ref_id=it.ref_id,
                        src_in_us=it.src_in_us,
                        src_out_us=it.src_out_us,
                        scene_id=it.scene_id,
                        volume_db=it.volume_db,
                        transition_in_json=json.dumps(it.transition_in) if it.transition_in else None,
                        effects_json=json.dumps(effects),
                        text_json=json.dumps(it.text) if it.text else None,
                        flags_json=json.dumps(it.flags),
                    )
                )
            s.flush()
            return self._timeline_dto(s, tl)

    def list_timelines(self, project_id: str) -> list[TimelineSummary]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rows = s.scalars(select(Timeline).order_by(Timeline.version.desc())).all()
            return [self._summary(t) for t in rows]

    def get_timeline(self, project_id: str, timeline_id: str | None = None) -> TimelineDTO | None:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            if timeline_id:
                tl = s.get(Timeline, timeline_id)
            else:
                tl = s.scalar(select(Timeline).where(Timeline.is_current.is_(True)).order_by(Timeline.version.desc()))
            return self._timeline_dto(s, tl) if tl is not None else None

    def set_current(self, project_id: str, timeline_id: str) -> None:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            if s.get(Timeline, timeline_id) is None:
                raise ValidationError("Timeline not found.")
            for t in s.scalars(select(Timeline)).all():
                t.is_current = t.id == timeline_id

    # ------------------------------------------------------------------ narration inputs

    def _take_narration(self, layout: ProjectLayout, sc: Scene, rec: Recording, ffmpeg) -> NarrationInput:
        path = layout.absolute(rec.file_path)
        dur = (rec.duration_us or 0) / 1e6
        sentences = scene_sentences(sc.id, sc.narration_text)
        n = NarrationInput(recording_id=rec.id, kind="av" if rec.kind == "av" else "audio_only")
        if rec.narration_hash_at_record and sc.narration_hash and rec.narration_hash_at_record != sc.narration_hash:
            n.attention.append("The script changed after this take was recorded; consider recording it again.")
        tr = _transcript(rec)
        if tr is not None and tr.words and sentences:
            timings = align_sentences(tr.words, sentences)
            n.timing = "aligned"
            n.ranges = keep_ranges(timings, tr.words, 0.0, dur or tr.duration)
            n.sentences = _spans(timings)
            _alignment_notes(n, timings)
        else:
            lo, hi = speech_bounds(ffmpeg, path, dur)
            n.timing = "recorded"
            n.ranges = [(lo, hi)] if hi > lo else []
            n.sentences = _spans(proportional_timings(sentences, lo, hi))
            if sentences:
                n.info.append(
                    "Not transcribed yet: sentence timing is estimated within the take (Transcribe for exact cuts)."
                )
        return n

    def _continuous_coverage(self, layout: ProjectLayout, s: Session, scenes: list[Scene], ffmpeg):
        """Scene → narration from continuous recordings (newer recordings win)."""
        out: dict[str, NarrationInput] = {}
        recs = s.scalars(
            select(Recording)
            .join(RecordingSession)
            .where(RecordingSession.mode == "continuous", Recording.status.in_(OK_STATUSES))
            .order_by(Recording.created_at)
        ).all()
        for rec in recs:
            if not layout.absolute(rec.file_path).exists():
                continue
            dur = (rec.duration_us or 0) / 1e6
            kind = "av" if rec.kind == "av" else "audio_only"
            tr = _transcript(rec)
            if tr is not None and tr.words:
                all_sent = [x for sc in scenes for x in scene_sentences(sc.id, sc.narration_text)]
                timings = align_sentences(tr.words, all_sent)
                found = [t for t in timings if t.start is not None]
                for sc in scenes:
                    mine = [t for t in timings if t.scene_id == sc.id]
                    if not any(t.start is not None for t in mine):
                        continue
                    before = [
                        t.end
                        for t in found
                        if t.scene_id != sc.id and t.end <= min(x.start for x in mine if x.start is not None)
                    ]
                    last_end = max(x.end for x in mine if x.end is not None)
                    after = [t.start for t in found if t.scene_id != sc.id and t.start >= last_end]
                    lo = max(before) if before else 0.0
                    hi = min(after) if after else (dur or tr.duration)
                    n = NarrationInput(recording_id=rec.id, kind=kind, timing="aligned")
                    n.ranges = keep_ranges(mine, tr.words, lo, hi)
                    n.sentences = _spans(mine)
                    n.info.append("From a continuous recording.")
                    _alignment_notes(n, mine)
                    out[sc.id] = n
            else:
                markers = sorted(
                    (m for m in rec.markers if m.kind == "scene_start" and m.scene_id), key=lambda m: m.t_us
                )
                for i, m in enumerate(markers):
                    end = markers[i + 1].t_us / 1e6 if i + 1 < len(markers) else dur
                    a = m.t_us / 1e6
                    if end - a < 0.3:
                        continue
                    sc = next((x for x in scenes if x.id == m.scene_id), None)
                    if sc is None:
                        continue
                    n = NarrationInput(recording_id=rec.id, kind=kind, timing="recorded", ranges=[(a, end)])
                    n.sentences = _spans(proportional_timings(scene_sentences(sc.id, sc.narration_text), a, end))
                    n.info.append(
                        "From a continuous recording, cut at the teleprompter's scene marks. Transcribe it for "
                        "word-exact cuts and automatic removal of repeated sentences."
                    )
                    out[sc.id] = n
        return out

    @staticmethod
    def _estimated(sc: Scene, wpm: int) -> NarrationInput:
        est = (sc.est_duration_us or 0) / 1e6
        sentences = scene_sentences(sc.id, sc.narration_text)
        if not est and sentences:
            words = len((sc.narration_text or "").split())
            est = words / max(60, wpm) * 60
        n = NarrationInput(timing="estimated", estimated_s=est)
        n.sentences = _spans(proportional_timings(sentences, 0.0, est))
        n.attention.append("Not recorded yet: timing is estimated and there is no narration audio.")
        return n

    def _assets(self, layout: ProjectLayout, s: Session, sc: Scene) -> tuple[list[AssetInput], int]:
        out, not_dl = [], 0
        links = s.scalars(
            select(SceneMedia).where(SceneMedia.scene_id == sc.id, SceneMedia.approval == Approval.APPROVED)
        ).all()
        for ln in links:
            a: MediaAsset = ln.asset
            if a.kind not in ("video", "image"):
                continue
            if not a.local_path or not layout.absolute(a.local_path).exists():
                not_dl += 1
                continue
            tags = " ".join(json.loads(a.tags_json or "[]"))
            out.append(
                AssetInput(
                    id=a.id,
                    kind=a.kind,
                    title=a.title or "",
                    text=" ".join(x for x in (a.title, tags, ln.query_used, (a.description or "")[:300]) if x),
                    duration_s=(a.duration_us or 0) / 1e6 or None,
                    relevance=ln.relevance or 0.0,
                    pin_in_s=ln.in_us / 1e6 if ln.in_us is not None else None,
                    pin_out_s=ln.out_us / 1e6 if ln.out_us is not None else None,
                )
            )
        return out, not_dl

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

    def _used_recordings(self, s: Session) -> list[Recording]:
        sel = s.scalars(
            select(Recording)
            .where(Recording.is_selected_take.is_(True), Recording.status.in_(OK_STATUSES))
            .order_by(Recording.created_at)
        ).all()
        cont = s.scalars(
            select(Recording)
            .join(RecordingSession)
            .where(RecordingSession.mode == "continuous", Recording.status.in_(OK_STATUSES))
            .order_by(Recording.created_at)
        ).all()
        return [*sel, *cont]

    def _label(self, s: Session, r: Recording) -> str:
        if r.session.mode == "continuous":
            return f"Continuous recording part {r.take_number}"
        sc = s.get(Scene, r.scene_id) if r.scene_id else None
        what = f"Scene {sc.order_index + 1}" if sc else "Take"
        return f"{what} · take {r.take_number}" if r.session.mode == "scene" else f"{what} · free take {r.take_number}"

    def _status(self, layout: ProjectLayout, s: Session, r: Recording) -> RecordingTranscriptStatus:
        tr = _transcript(r)
        return RecordingTranscriptStatus(
            recording_id=r.id,
            label=self._label(s, r),
            mode=r.session.mode,
            duration_s=(r.duration_us or 0) / 1e6 or None,
            file_exists=layout.absolute(r.file_path).exists(),
            transcribed=tr is not None,
            model=tr.model if tr else "",
            words=len(tr.words) if tr else 0,
        )

    def _wpm(self, h) -> int:
        with h.session() as s:
            lang = s.scalar(select(Project.language)) or "en"
        st = self.settings.settings
        return st.narration_wpm_tr if lang.startswith("tr") else st.narration_wpm_en

    @staticmethod
    def _summary(t: Timeline) -> TimelineSummary:
        meta = json.loads(t.planner_params_json or "{}")
        report = meta.get("report", [])
        return TimelineSummary(
            id=t.id,
            version=t.version,
            name=t.name,
            created_at=t.created_at,
            is_current=t.is_current,
            duration_s=meta.get("duration_us", 0) / 1e6,
            attention=sum(len(r.get("attention", [])) for r in report),
            policy=meta.get("params", {}).get("policy", ""),
        )

    def _timeline_dto(self, s: Session, t: Timeline) -> TimelineDTO:
        meta = json.loads(t.planner_params_json or "{}")
        labels: dict[str, str] = {}
        kinds: dict[str, str] = {}
        items = []
        for it in t.items:
            effects = json.loads(it.effects_json or "{}")
            note = effects.pop("note", "")
            if it.ref_id and it.ref_id not in labels:
                if it.ref_type == "asset":
                    a = s.get(MediaAsset, it.ref_id)
                    labels[it.ref_id] = (a.title or a.kind) if a else "(missing media)"
                    kinds[it.ref_id] = a.kind if a else "video"
                elif it.ref_type == "recording":
                    r = s.get(Recording, it.ref_id)
                    labels[it.ref_id] = self._label(s, r) if r else "(missing recording)"
            text = json.loads(it.text_json) if it.text_json else None
            label = labels.get(it.ref_id or "", "")
            if it.ref_type == "slate":
                label = "NEEDS FOOTAGE"
            elif it.ref_type == "text" and text:
                label = text.get("text", "")
            items.append(
                TimelineItemDTO(
                    id=it.id,
                    track=it.track,
                    start_us=it.start_us,
                    duration_us=it.duration_us,
                    ref_type=it.ref_type,
                    ref_id=it.ref_id,
                    label=label,
                    src_in_us=it.src_in_us,
                    src_out_us=it.src_out_us,
                    scene_id=it.scene_id,
                    flags=json.loads(it.flags_json or "[]"),
                    text=text,
                    effects=effects,
                    transition_in=json.loads(it.transition_in_json) if it.transition_in_json else None,
                    note=note,
                    media_kind=kinds.get(it.ref_id or ""),
                )
            )
        summary = self._summary(t)
        return TimelineDTO(
            **summary.model_dump(),
            items=items,
            scenes=[SceneReport.model_validate(r) for r in meta.get("report", [])],
        )


def _transcript(rec: Recording) -> Transcript | None:
    if not rec.transcript_json:
        return None
    try:
        return Transcript.model_validate_json(rec.transcript_json)
    except ValueError:
        log.warning("Ignoring an unreadable transcript of recording %s", rec.id)
        return None


def _spans(timings: list[SentenceTiming]) -> list[SentenceSpan]:
    return [SentenceSpan(index=t.index, text=t.text, start=t.start, end=t.end, status=t.status) for t in timings]


def _alignment_notes(n: NarrationInput, timings: list[SentenceTiming]) -> None:
    missing = [t for t in timings if t.status == "missing"]
    if missing and len(missing) == len(timings):
        n.attention.append("The recording does not match this scene's script (no sentence was recognised).")
    elif missing:
        nums = ", ".join(str(t.index + 1) for t in missing[:6])
        n.attention.append(
            f"{len(missing)} sentence(s) not found in the recording (sentence {nums}): not read, or not recognised. "
            "That part of the recording is kept as it is."
        )
