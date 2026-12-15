"""Script & Scene Generator (spec §7).

Scenes are the contract for every later stage (media, recordings, timeline all reference ``scene.id``).
Therefore:
* Re-applying edited script text *merges* into existing scenes (matched by title/narration similarity) instead of
  recreating them, so approved media and recordings stay linked.
* A scene removed from the script is deleted only if nothing references it; otherwise it is archived.
* ``stable_key`` values (scene_001, …) are never reused within a project.
* Before every bulk change, the previous script text is kept as a snapshot version that can be restored.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from documentary_studio.ai.base import AIError, ChatMessage, LLMProvider, LLMRequest
from documentary_studio.core.errors import ValidationError
from documentary_studio.db.enums import PresenterMode, SceneStatus
from documentary_studio.db.project_models import (
    Project,
    Recording,
    RecordingMarker,
    ResearchItem,
    Scene,
    SceneMedia,
    Script,
    Source,
    TimelineItem,
)
from documentary_studio.projects.service import ProjectService
from documentary_studio.script.text import (
    SceneSpec,
    estimate_duration_us,
    extract_keywords,
    narration_hash,
    parse_script,
    render_script,
    word_count,
)

log = logging.getLogger(__name__)

PresenterModeLit = Literal["auto", "on_camera", "voice_over", "intro_then_vo"]


# ----------------------------------------------------------------------------------------------- DTOs


class SceneDTO(BaseModel):
    id: str
    stable_key: str
    order_index: int
    title: str
    narration_text: str
    est_duration_us: int
    visual_description: str
    search_keywords: list[str]
    footage_types: list[str]
    on_screen_text: str
    graphics: list[str]
    presenter_mode: str
    chapter_start: bool
    fact_refs: list[str]
    status: str
    approved: bool
    archived: bool
    word_count: int
    has_links: bool = False


class SceneUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    narration_text: str | None = None
    visual_description: str | None = None
    search_keywords: list[str] | None = None
    footage_types: list[str] | None = None
    on_screen_text: str | None = None
    graphics: list[str] | None = None
    presenter_mode: PresenterModeLit | None = None
    chapter_start: bool | None = None
    fact_refs: list[str] | None = None


class ScriptDTO(BaseModel):
    id: str
    version: int
    title: str
    full_text: str
    generated_by: str
    scenes: list[SceneDTO]
    total_duration_us: int
    target_duration_us: int
    approved_scenes: int
    all_approved: bool


class SnapshotDTO(BaseModel):
    id: str
    version: int
    created_at: str
    generated_by: str
    words: int


class MergeReport(BaseModel):
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    archived: int = 0
    deleted: int = 0
    reapproval_needed: int = 0


# AI script schema --------------------------------------------------------------------------------------

_SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "narration": {"type": "string"},
                    "presenter": {"type": "string", "enum": ["on_camera", "voice_over", "intro_then_vo"]},
                    "chapter_start": {"type": "boolean"},
                    "visual_description": {"type": "string"},
                    "search_keywords": {"type": "array", "items": {"type": "string"}},
                    "footage_types": {"type": "array", "items": {"type": "string"}},
                    "on_screen_text": {"type": "string"},
                    "graphics": {"type": "array", "items": {"type": "string"}},
                    "fact_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "title",
                    "narration",
                    "presenter",
                    "chapter_start",
                    "visual_description",
                    "search_keywords",
                    "footage_types",
                    "on_screen_text",
                    "graphics",
                    "fact_ids",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["title", "scenes"],
    "additionalProperties": False,
}

_SCRIPT_SYSTEM = """You are a documentary scriptwriter. You write narration that a presenter reads aloud, plus
production notes for each scene.

Accuracy rules (strict):
- Use only the RESEARCH FACTS provided. Do not add facts, dates, numbers, names or quotations that are not in them.
- Do not invent quotations. Quote a person only if the quote is one of the facts, word for word.
- For each scene, list in "fact_ids" the IDs of every fact its narration relies on. A scene with factual
  content must cite at least one fact. Framing sentences (questions, transitions) need no citation.
- Where facts are marked CONTRADICTED or UNCERTAIN, either leave them out or present them as uncertain.

Writing:
- Write in the requested language, in the requested style, for the requested audience.
- Spoken language: clear sentences that are easy to read from a teleprompter. No stage directions in narration.
- Aim for the target word count overall (it sets the documentary length). Scenes of roughly 45–120 seconds.
- Presentation: the presenter appears on camera at the opening, at chapter introductions and at the ending; the
  other scenes are voice-over over footage. Use "on_camera" for scenes spoken fully to camera, "intro_then_vo"
  for scenes that start on camera and continue as voice-over, otherwise "voice_over". Set chapter_start true for
  the first scene of each chapter.
- "visual_description": concrete footage the editor should look for (archival film, locations, objects,
  animations). "search_keywords": 4–8 short stock-footage search phrases in English. "footage_types": e.g.
  "archival video", "photograph", "animation", "map", "interview". "on_screen_text": short lower-third or title
  text, or "". "graphics": needed graphics such as maps, timelines or charts (may be empty)."""


def _scene_has_links(s: Session, scene_id: str) -> bool:
    for model, col in (
        (SceneMedia, SceneMedia.scene_id),
        (Recording, Recording.scene_id),
        (TimelineItem, TimelineItem.scene_id),
        (RecordingMarker, RecordingMarker.scene_id),
    ):
        if s.scalar(select(func.count()).select_from(model).where(col == scene_id)):
            return True
    return False


class ScriptService:
    def __init__(self, projects: ProjectService, wpm_for: Callable[[str], int]) -> None:
        self.projects = projects
        self._wpm_for = wpm_for  # language code -> narration words per minute (from settings)

    # ---------------------------------------------------------------- read

    def get_script(self, project_id: str, include_archived: bool = False) -> ScriptDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            script = self._current(s, project_id, create=True)
            project = s.get(Project, project_id)
            q = select(Scene).where(Scene.script_id == script.id)
            if not include_archived:
                q = q.where(Scene.archived.is_(False))
            scenes = s.scalars(q.order_by(Scene.archived, Scene.order_index)).all()
            dtos = [self._dto(sc, _scene_has_links(s, sc.id)) for sc in scenes]
            active = [d for d in dtos if not d.archived]
            return ScriptDTO(
                id=script.id,
                version=script.version,
                title=script.title or project.title,
                full_text=script.full_text,
                generated_by=script.generated_by,
                scenes=dtos,
                total_duration_us=sum(d.est_duration_us for d in active),
                target_duration_us=project.target_duration_s * 1_000_000,
                approved_scenes=sum(d.approved for d in active),
                all_approved=bool(active) and all(d.approved for d in active),
            )

    def get_scene(self, project_id: str, scene_id: str) -> SceneDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sc = s.get(Scene, scene_id)
            if sc is None:
                raise ValidationError("Scene not found.")
            return self._dto(sc, _scene_has_links(s, sc.id))

    # ---------------------------------------------------------------- text-level operations

    def apply_text(self, project_id: str, text: str, generated_by: str = "manual") -> MergeReport:
        """Parse script text and merge it into the scene list, preserving linked data."""
        lang = self.projects.get_details(project_id).language
        specs = parse_script(text, wpm=self._wpm_for(lang))
        if not specs:
            raise ValidationError("The script text contains no narration. Add text or '## Scene title' headings.")
        title = None
        m = re.match(r"^#\s+(.+)$", text.strip().split("\n", 1)[0])
        if m and not text.strip().startswith("## "):
            title = m.group(1).strip()
        return self._merge(project_id, specs, generated_by=generated_by, title=title)

    def list_snapshots(self, project_id: str) -> list[SnapshotDTO]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rows = s.scalars(select(Script).where(Script.is_current.is_(False)).order_by(Script.version.desc())).all()
            return [
                SnapshotDTO(
                    id=r.id,
                    version=r.version,
                    created_at=f"{r.created_at:%Y-%m-%d %H:%M}",
                    generated_by=r.generated_by,
                    words=word_count(r.full_text),
                )
                for r in rows
            ]

    def snapshot_text(self, project_id: str, snapshot_id: str) -> str:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            r = s.get(Script, snapshot_id)
            if r is None:
                raise ValidationError("Snapshot not found.")
            return r.full_text

    def restore_snapshot(self, project_id: str, snapshot_id: str) -> MergeReport:
        return self.apply_text(project_id, self.snapshot_text(project_id, snapshot_id), generated_by="restored")

    # ---------------------------------------------------------------- scene operations

    def update_scene(self, project_id: str, scene_id: str, changes: SceneUpdate) -> SceneDTO:
        h = self.projects.open_project(project_id)
        lang = self.projects.get_details(project_id).language
        with h.session() as s:
            sc = s.get(Scene, scene_id)
            if sc is None:
                raise ValidationError("Scene not found.")
            data = changes.model_dump(exclude_unset=True)
            if "fact_refs" in data:
                data["fact_refs"] = self._valid_fact_ids(s, data["fact_refs"])
            spec = self._spec(sc)
            for key, attr in (
                ("title", "title"),
                ("narration_text", "narration"),
                ("visual_description", "visual_description"),
                ("search_keywords", "keywords"),
                ("footage_types", "footage_types"),
                ("on_screen_text", "on_screen_text"),
                ("graphics", "graphics"),
                ("presenter_mode", "presenter_mode"),
                ("chapter_start", "chapter_start"),
                ("fact_refs", "fact_refs"),
            ):
                if key in data and data[key] is not None:
                    setattr(spec, attr, data[key])
            self._write(sc, spec, lang)
            s.flush()
            self._rerender(s, sc.script_id)
            return self._dto(sc, _scene_has_links(s, sc.id))

    def add_scene(self, project_id: str, after_scene_id: str | None = None, title: str = "New scene") -> SceneDTO:
        h = self.projects.open_project(project_id)
        lang = self.projects.get_details(project_id).language
        with h.session() as s:
            script = self._current(s, project_id, create=True)
            scenes = self._active(s, script.id)
            idx = len(scenes)
            if after_scene_id:
                idx = next((i + 1 for i, x in enumerate(scenes) if x.id == after_scene_id), idx)
            sc = Scene(
                script_id=script.id, project_id=project_id, stable_key=self._next_key(s, project_id), order_index=0
            )
            self._write(sc, SceneSpec(title=title), lang)
            s.add(sc)
            scenes.insert(idx, sc)
            for i, x in enumerate(scenes):
                x.order_index = i
            s.flush()
            self._rerender(s, script.id)
            return self._dto(sc, False)

    def move_scene(self, project_id: str, scene_id: str, delta: int) -> None:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sc = s.get(Scene, scene_id)
            if sc is None:
                raise ValidationError("Scene not found.")
            scenes = self._active(s, sc.script_id)
            i = next(i for i, x in enumerate(scenes) if x.id == scene_id)
            j = max(0, min(len(scenes) - 1, i + delta))
            scenes.insert(j, scenes.pop(i))
            for k, x in enumerate(scenes):
                x.order_index = k
            self._rerender(s, sc.script_id)

    def remove_scene(self, project_id: str, scene_id: str) -> Literal["deleted", "archived"]:
        """Delete an unused scene, or archive it if media/recordings/timeline items reference it."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sc = s.get(Scene, scene_id)
            if sc is None:
                raise ValidationError("Scene not found.")
            script_id = sc.script_id
            if _scene_has_links(s, scene_id):
                sc.archived = True
                sc.approved = False
                result: Literal["deleted", "archived"] = "archived"
            else:
                s.delete(sc)
                result = "deleted"
            s.flush()
            for k, x in enumerate(self._active(s, script_id)):
                x.order_index = k
            self._rerender(s, script_id)
            return result

    def restore_scene(self, project_id: str, scene_id: str) -> SceneDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sc = s.get(Scene, scene_id)
            if sc is None:
                raise ValidationError("Scene not found.")
            sc.archived = False
            sc.order_index = len(self._active(s, sc.script_id))
            s.flush()
            self._rerender(s, sc.script_id)
            return self._dto(sc, True)

    def set_approved(self, project_id: str, scene_ids: list[str], approved: bool) -> int:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            n = 0
            for sc in s.scalars(select(Scene).where(Scene.id.in_(scene_ids))).all():
                if approved and not sc.narration_text.strip():
                    raise ValidationError(f"Scene '{sc.title}' has no narration and cannot be approved.")
                sc.approved = approved
                sc.status = SceneStatus.APPROVED if approved else SceneStatus.DRAFT
                n += 1
            return n

    def suggest_keywords(self, project_id: str, scene_id: str) -> list[str]:
        sc = self.get_scene(project_id, scene_id)
        return extract_keywords(f"{sc.title}. {sc.narration_text} {sc.visual_description}")

    # ---------------------------------------------------------------- generation

    def create_outline(self, project_id: str) -> MergeReport:
        """No-AI outline: opening, chapters grouping approved facts chronologically, and closing.
        Narration is left for the user to write; each scene lists the facts it should cover."""
        details = self.projects.get_details(project_id)
        h = self.projects.open_project(project_id)
        with h.session() as s:
            if self._active(s, self._current(s, project_id, create=True).id):
                raise ValidationError("This project already has scenes. The outline is only for an empty script.")
            facts = s.scalars(select(ResearchItem).where(ResearchItem.approved.is_(True))).all()
            facts = sorted(facts, key=lambda f: (f.event_date or "9999", f.created_at))
        n_chapters = max(2, min(8, details.target_duration_min // 3))
        per = max(1, -(-len(facts) // n_chapters)) if facts else 0
        specs = [SceneSpec(title="Opening", presenter_mode=PresenterMode.ON_CAMERA, chapter_start=True)]
        for c in range(n_chapters):
            group = facts[c * per : (c + 1) * per] if per else []
            if facts and not group:
                break
            years = sorted({f.event_date[:4] for f in group if f.event_date and f.event_date[:4].isdigit()})
            span = f" ({years[0]}–{years[-1]})" if len(years) > 1 else (f" ({years[0]})" if years else "")
            specs.append(
                SceneSpec(
                    title=f"Chapter {c + 1}{span}",
                    chapter_start=True,
                    presenter_mode=PresenterMode.INTRO_THEN_VO,
                    fact_refs=[f.id for f in group],
                    keywords=extract_keywords(" ".join(f.text for f in group)),
                )
            )
        specs.append(SceneSpec(title="Closing", presenter_mode=PresenterMode.ON_CAMERA))
        return self._merge(project_id, specs, generated_by="outline", allow_empty=True)

    def draft_from_facts(self, project_id: str) -> MergeReport:
        """No-AI narration draft: the approved facts, in time order, become the narration of chapter scenes.

        Only the facts' own sentences are used (nothing is added), framed by a short opening and closing that you
        rewrite in your own words. Existing scenes with recordings or media are kept by the merge.
        """
        details = self.projects.get_details(project_id)
        h = self.projects.open_project(project_id)
        with h.session() as s:
            facts = s.scalars(select(ResearchItem).where(ResearchItem.approved.is_(True))).all()
            facts = sorted(facts, key=lambda f: (f.event_date or "9999", f.created_at))
            facts = [(f.id, f.text.strip(), f.event_date, f.verification) for f in facts]
        if not facts:
            raise ValidationError("Approve at least one research fact first: the draft is built from approved facts.")
        topic = (details.topic or details.title).strip()
        tr = details.language.startswith("tr")
        n_chapters = max(1, min(8, details.target_duration_min // 2, -(-len(facts) // 3)))
        per = -(-len(facts) // n_chapters)
        specs = [
            SceneSpec(
                title="Opening",
                narration=(f"Bu videoda {topic} konusunu anlatıyoruz." if tr else f"This is the story of {topic}."),
                presenter_mode=PresenterMode.ON_CAMERA,
                chapter_start=True,
            )
        ]
        for c in range(n_chapters):
            group = facts[c * per : (c + 1) * per]
            if not group:
                break
            sentences = []
            for _fid, text, _d, ver in group:
                t = text if text.endswith((".", "!", "?")) else text + "."
                if ver in ("uncertain", "contradicted"):
                    t = ("Kaynaklara göre, " if tr else "According to some sources, ") + t[0].lower() + t[1:]
                sentences.append(t)
            paras = [" ".join(sentences[i : i + 3]) for i in range(0, len(sentences), 3)]
            years = sorted({d[:4] for _f, _t, d, _v in group if d and d[:4].isdigit()})
            span = f" ({years[0]}–{years[-1]})" if len(years) > 1 else (f" ({years[0]})" if years else "")
            specs.append(
                SceneSpec(
                    title=f"{'Bölüm' if tr else 'Chapter'} {c + 1}{span}",
                    narration="\n\n".join(paras),
                    chapter_start=True,
                    presenter_mode=PresenterMode.INTRO_THEN_VO if c == 0 else PresenterMode.VOICE_OVER,
                    fact_refs=[f for f, _t, _d, _v in group],
                    keywords=extract_keywords(" ".join(t for _f, t, _d, _v in group)),
                )
            )
        specs.append(
            SceneSpec(
                title="Closing",
                narration=("İzlediğiniz için teşekkürler." if tr else "Thank you for watching."),
                presenter_mode=PresenterMode.ON_CAMERA,
            )
        )
        return self._merge(project_id, specs, generated_by="facts-draft")

    def generate_with_ai(self, project_id: str, provider: LLMProvider, extra_instructions: str = "") -> MergeReport:
        """Write the script from approved research facts. The result is merged like a manual text edit,
        so existing scenes with media/recordings are preserved."""
        details = self.projects.get_details(project_id)
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rows = s.execute(
                select(ResearchItem, Source.title, Source.url)
                .join(Source, Source.id == ResearchItem.source_id)
                .where(ResearchItem.approved.is_(True))
                .order_by(ResearchItem.event_date, ResearchItem.created_at)
            ).all()
        if not rows:
            raise ValidationError(
                "Approve at least one research fact first. The script is written only from approved facts."
            )
        wpm = self._wpm_for(details.language)
        target_words = details.target_duration_min * wpm
        facts_txt = "\n".join(
            f"[{it.id}] ({it.kind}{', ' + it.event_date if it.event_date else ''}"
            f"{', ' + it.verification.upper() if it.verification in ('contradicted', 'uncertain') else ''}) "
            f"{it.text}  — source: {title}"
            for it, title, _url in rows
        )
        prompt = (
            f"DOCUMENTARY TITLE: {details.title}\nTOPIC: {details.topic}\nLANGUAGE: {details.language}\n"
            f"STYLE: {details.style or 'documentary'}\nAUDIENCE: {details.audience or 'general audience'}\n"
            f"TARGET LENGTH: {details.target_duration_min} minutes ≈ {target_words} words of narration in total\n"
            f"PROJECT INSTRUCTIONS: {details.instructions or '-'}\n"
            f"ADDITIONAL INSTRUCTIONS: {extra_instructions or '-'}\n\n"
            f"RESEARCH FACTS (ID in brackets):\n{facts_txt}"
        )
        resp = provider.complete(
            LLMRequest(
                system=_SCRIPT_SYSTEM,
                messages=[ChatMessage(role="user", content=prompt)],
                json_schema=_SCRIPT_SCHEMA,
                max_tokens=32000,
                effort="high",
                purpose="script",
            )
        )
        data = resp.data or {}
        raw_scenes = data.get("scenes") or []
        if not raw_scenes:
            raise AIError("The AI returned no scenes.")
        valid_ids = {it.id for it, _t, _u in rows}
        specs = []
        for r in raw_scenes:
            specs.append(
                SceneSpec(
                    title=str(r.get("title", "")).strip()[:300],
                    narration=str(r.get("narration", "")).strip(),
                    presenter_mode={
                        "on_camera": PresenterMode.ON_CAMERA,
                        "voice_over": PresenterMode.VOICE_OVER,
                        "intro_then_vo": PresenterMode.INTRO_THEN_VO,
                    }.get(r.get("presenter"), PresenterMode.AUTO),
                    chapter_start=bool(r.get("chapter_start")),
                    visual_description=str(r.get("visual_description", "")),
                    keywords=[str(k) for k in r.get("search_keywords", [])][:10],
                    footage_types=[str(k) for k in r.get("footage_types", [])][:10],
                    on_screen_text=str(r.get("on_screen_text", "")),
                    graphics=[str(k) for k in r.get("graphics", [])][:10],
                    fact_refs=[i for i in r.get("fact_ids", []) if i in valid_ids],  # drop invented IDs
                )
            )
        return self._merge(
            project_id,
            specs,
            generated_by=f"ai:{getattr(provider, 'model', provider.provider_type)}",
            title=str(data.get("title") or "").strip() or None,
        )

    # ---------------------------------------------------------------- merge core

    def _merge(
        self,
        project_id: str,
        specs: list[SceneSpec],
        generated_by: str,
        title: str | None = None,
        allow_empty: bool = False,
    ) -> MergeReport:
        lang = self.projects.get_details(project_id).language
        h = self.projects.open_project(project_id)
        report = MergeReport()
        with h.session() as s:
            script = self._current(s, project_id, create=True)
            self._snapshot(s, script)
            existing = self._active(s, script.id)
            unmatched = list(existing)
            result: list[Scene] = []
            for spec in specs:
                match = self._best_match(spec, unmatched)
                if match is not None:
                    unmatched.remove(match)
                    before = self._spec(match)
                    # Keep fields the new text doesn't specify (e.g. plain text has no directives).
                    if not spec.keywords:
                        spec.keywords = before.keywords
                    if not spec.fact_refs:
                        spec.fact_refs = before.fact_refs
                    if not spec.visual_description:
                        spec.visual_description = before.visual_description
                    if not spec.footage_types:
                        spec.footage_types = before.footage_types
                    if not spec.graphics:
                        spec.graphics = before.graphics
                    if spec.presenter_mode == PresenterMode.AUTO:
                        spec.presenter_mode = before.presenter_mode
                    if spec == before:
                        report.unchanged += 1
                    else:
                        was_approved = match.approved
                        self._write(match, spec, lang)
                        report.updated += 1
                        if was_approved and not match.approved:
                            report.reapproval_needed += 1
                    result.append(match)
                else:
                    sc = Scene(
                        script_id=script.id,
                        project_id=project_id,
                        stable_key=self._next_key(s, project_id),
                        order_index=0,
                    )
                    self._write(sc, spec, lang)
                    s.add(sc)
                    s.flush()
                    result.append(sc)
                    report.added += 1
            for old in unmatched:
                if _scene_has_links(s, old.id):
                    old.archived = True
                    old.approved = False
                    report.archived += 1
                else:
                    s.delete(old)
                    report.deleted += 1
            for i, sc in enumerate(result):
                sc.order_index = i
            if title:
                script.title = title
            script.generated_by = generated_by
            s.flush()
            if not result and not allow_empty:
                raise ValidationError("No scenes were produced.")
            self._rerender(s, script.id)
        log.info("Script merge for %s: %s", project_id, report.model_dump())
        return report

    @staticmethod
    def _best_match(spec: SceneSpec, candidates: list[Scene]) -> Scene | None:
        best, best_score = None, 0.0
        for c in candidates:
            score = 0.0
            if spec.title and c.title and spec.title.strip().casefold() == c.title.strip().casefold():
                score = 0.9
            if spec.narration and c.narration_text:
                ratio = difflib.SequenceMatcher(None, spec.narration, c.narration_text, autojunk=False).ratio()
                score = max(score, ratio)
            elif not spec.narration and not c.narration_text and score:
                score = 0.9
            if score > best_score:
                best, best_score = c, score
        return best if best_score >= 0.55 else None

    # ---------------------------------------------------------------- helpers

    def _current(self, s: Session, project_id: str, create: bool = False) -> Script:
        script = s.scalar(select(Script).where(Script.is_current.is_(True)).order_by(Script.version.desc()))
        if script is None:
            if not create:
                raise ValidationError("This project has no script yet.")
            script = Script(project_id=project_id, version=1, is_current=True)
            s.add(script)
            s.flush()
        return script

    @staticmethod
    def _active(s: Session, script_id: str) -> list[Scene]:
        return list(
            s.scalars(
                select(Scene).where(Scene.script_id == script_id, Scene.archived.is_(False)).order_by(Scene.order_index)
            ).all()
        )

    @staticmethod
    def _snapshot(s: Session, script: Script) -> None:
        """Keep the current text as a read-only snapshot version before a bulk change."""
        if not script.full_text.strip():
            return
        last = s.scalar(select(Script).where(Script.is_current.is_(False)).order_by(Script.version.desc()))
        if last is not None and last.full_text == script.full_text:
            return
        max_v = s.scalar(select(func.max(Script.version))) or 1
        s.add(
            Script(
                project_id=script.project_id,
                version=max_v + 1,
                title=script.title,
                status="snapshot",
                full_text=script.full_text,
                generated_by=script.generated_by,
                is_current=False,
            )
        )
        s.flush()

    @staticmethod
    def _next_key(s: Session, project_id: str) -> str:
        keys = s.scalars(select(Scene.stable_key).where(Scene.project_id == project_id)).all()
        nums = [int(k.split("_")[1]) for k in keys if re.fullmatch(r"scene_\d+", k)]
        return f"scene_{(max(nums) + 1) if nums else 1:03d}"

    @staticmethod
    def _valid_fact_ids(s: Session, ids: list[str]) -> list[str]:
        if not ids:
            return []
        found = set(s.scalars(select(ResearchItem.id).where(ResearchItem.id.in_(ids))).all())
        return [i for i in ids if i in found]

    def _write(self, sc: Scene, spec: SceneSpec, lang: str) -> None:
        new_hash = narration_hash(spec.narration)
        narration_changed = sc.narration_hash is not None and sc.narration_hash != new_hash
        sc.title = spec.title[:300]
        sc.narration_text = spec.narration
        sc.narration_hash = new_hash
        sc.est_duration_us = estimate_duration_us(spec.narration, self._wpm_for(lang))
        sc.visual_description = spec.visual_description
        sc.search_keywords_json = json.dumps(spec.keywords, ensure_ascii=False)
        sc.footage_types_json = json.dumps(spec.footage_types, ensure_ascii=False)
        sc.on_screen_text = spec.on_screen_text
        sc.graphics_json = json.dumps(spec.graphics, ensure_ascii=False)
        sc.presenter_mode = str(spec.presenter_mode)
        sc.chapter_start = spec.chapter_start
        sc.source_refs_json = json.dumps(spec.fact_refs)
        if narration_changed and sc.approved:
            sc.approved = False  # changed narration must be re-approved
            sc.status = SceneStatus.DRAFT
        if sc.status is None:
            sc.status = SceneStatus.DRAFT

    @staticmethod
    def _spec(sc: Scene) -> SceneSpec:
        return SceneSpec(
            title=sc.title,
            narration=sc.narration_text,
            presenter_mode=sc.presenter_mode,
            chapter_start=sc.chapter_start,
            visual_description=sc.visual_description,
            keywords=json.loads(sc.search_keywords_json or "[]"),
            footage_types=json.loads(sc.footage_types_json or "[]"),
            on_screen_text=sc.on_screen_text,
            graphics=json.loads(sc.graphics_json or "[]"),
            fact_refs=json.loads(sc.source_refs_json or "[]"),
        )

    def _rerender(self, s: Session, script_id: str) -> None:
        script = s.get(Script, script_id)
        specs = [self._spec(x) for x in self._active(s, script_id)]
        script.full_text = render_script(script.title, specs) if specs else ""

    def _dto(self, sc: Scene, has_links: bool) -> SceneDTO:
        spec = self._spec(sc)
        return SceneDTO(
            id=sc.id,
            stable_key=sc.stable_key,
            order_index=sc.order_index,
            title=sc.title,
            narration_text=sc.narration_text,
            est_duration_us=sc.est_duration_us,
            visual_description=sc.visual_description,
            search_keywords=spec.keywords,
            footage_types=spec.footage_types,
            on_screen_text=sc.on_screen_text,
            graphics=spec.graphics,
            presenter_mode=sc.presenter_mode,
            chapter_start=sc.chapter_start,
            fact_refs=spec.fact_refs,
            status=sc.status,
            approved=sc.approved,
            archived=sc.archived,
            word_count=word_count(sc.narration_text),
            has_links=has_links,
        )
