"""Tables of a project database (``Project_Data/project.db``).

All file paths are stored relative to the project root folder so projects can be moved.
All times are integer microseconds (``*_us``).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from documentary_studio.db.base import IdMixin, ProjectBase, TimestampMixin
from documentary_studio.db.enums import (
    Approval,
    JobStatus,
    LicenseRisk,
    PresentationStyle,
    PresenterMode,
    ProjectStage,
    SceneStatus,
    Verification,
)

FK_PROJECT = "projects.id"


class ProjectSchemaMeta(ProjectBase):
    __tablename__ = "schema_meta"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(256))


class Project(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "projects"
    title: Mapped[str] = mapped_column(String(300))
    topic: Mapped[str] = mapped_column(Text)
    target_duration_s: Mapped[int] = mapped_column(Integer)
    language: Mapped[str] = mapped_column(String(16))
    style: Mapped[str] = mapped_column(String(200), default="")
    audience: Mapped[str] = mapped_column(String(200), default="")
    instructions: Mapped[str] = mapped_column(Text, default="")
    presentation_style: Mapped[str] = mapped_column(String(32), default=PresentationStyle.MIXED)
    stage: Mapped[str] = mapped_column(String(16), default=ProjectStage.RESEARCH)
    folder_name: Mapped[str] = mapped_column(String(200))

    sources: Mapped[list[Source]] = relationship(back_populates="project", cascade="all, delete-orphan")
    scripts: Mapped[list[Script]] = relationship(back_populates="project", cascade="all, delete-orphan")


# --- Research -----------------------------------------------------------------------------------------


class Source(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "sources"
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="")
    publisher: Mapped[str | None] = mapped_column(String(300))
    author: Mapped[str | None] = mapped_column(String(300))
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    accessed_at: Mapped[datetime | None] = mapped_column(DateTime)
    source_type: Mapped[str] = mapped_column(String(32), default="other")
    reliability: Mapped[int] = mapped_column(Integer, default=3)
    snapshot_path: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(16), default="manual")  # manual|url|wikipedia|mcp (v2)

    project: Mapped[Project] = relationship(back_populates="sources")
    items: Mapped[list[ResearchItem]] = relationship(back_populates="source")


class ResearchItem(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "research_items"
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    # A research item must cite a source: facts without provenance are not stored.
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="RESTRICT"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="fact")  # fact|date|quote|claim|figure
    text: Mapped[str] = mapped_column(Text)
    event_date: Mapped[str | None] = mapped_column(String(32))  # ISO or partial ("1969-07")
    verification: Mapped[str] = mapped_column(String(16), default=Verification.UNCERTAIN)
    contradicts_item_id: Mapped[str | None] = mapped_column(ForeignKey("research_items.id"))
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    # Verbatim passage from the source that supports ``text`` (schema v2). AI-extracted facts are only
    # kept when this excerpt is actually found in the stored source text.
    excerpt: Mapped[str | None] = mapped_column(Text)

    source: Mapped[Source] = relationship(back_populates="items")


# --- Script & scenes ----------------------------------------------------------------------------------


class Script(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "scripts"
    __table_args__ = (UniqueConstraint("project_id", "version"),)
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")
    full_text: Mapped[str] = mapped_column(Text, default="")
    generated_by: Mapped[str] = mapped_column(String(64), default="manual")
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)

    project: Mapped[Project] = relationship(back_populates="scripts")
    scenes: Mapped[list[Scene]] = relationship(
        back_populates="script", cascade="all, delete-orphan", order_by="Scene.order_index"
    )


class Scene(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "scenes"
    __table_args__ = (UniqueConstraint("project_id", "stable_key"),)
    script_id: Mapped[str] = mapped_column(ForeignKey("scripts.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    stable_key: Mapped[str] = mapped_column(String(32))  # scene_001 — never reused within a project
    order_index: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300), default="")
    narration_text: Mapped[str] = mapped_column(Text, default="")
    narration_hash: Mapped[str | None] = mapped_column(String(64))
    est_duration_us: Mapped[int] = mapped_column(BigInteger, default=0)
    visual_description: Mapped[str] = mapped_column(Text, default="")
    search_keywords_json: Mapped[str] = mapped_column(Text, default="[]")
    footage_types_json: Mapped[str] = mapped_column(Text, default="[]")
    on_screen_text: Mapped[str] = mapped_column(Text, default="")
    graphics_json: Mapped[str] = mapped_column(Text, default="[]")
    presenter_mode: Mapped[str] = mapped_column(String(16), default=PresenterMode.AUTO)
    chapter_start: Mapped[bool] = mapped_column(Boolean, default=False)
    source_refs_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(20), default=SceneStatus.DRAFT)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    # Scenes removed from the script but still referenced by media/recordings are archived, never deleted (v2).
    archived: Mapped[bool] = mapped_column(Boolean, default=False)

    script: Mapped[Script] = relationship(back_populates="scenes")
    media_links: Mapped[list[SceneMedia]] = relationship(back_populates="scene", cascade="all, delete-orphan")


# --- Media --------------------------------------------------------------------------------------------


class MediaLicense(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "media_licenses"
    code: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str | None] = mapped_column(Text)
    commercial_ok: Mapped[bool | None] = mapped_column(Boolean)
    modifications_ok: Mapped[bool | None] = mapped_column(Boolean)
    attribution_required: Mapped[bool] = mapped_column(Boolean, default=True)
    share_alike: Mapped[bool] = mapped_column(Boolean, default=False)
    risk: Mapped[str] = mapped_column(String(8), default=LicenseRisk.AMBER)
    notes: Mapped[str] = mapped_column(Text, default="")


class MediaAsset(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "media_assets"
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # video|image|audio|graphic
    origin: Mapped[str] = mapped_column(String(16), default="provider")  # provider|local|generated
    provider: Mapped[str | None] = mapped_column(String(40))
    provider_asset_id: Mapped[str | None] = mapped_column(String(200))
    original_url: Mapped[str | None] = mapped_column(Text)
    page_url: Mapped[str | None] = mapped_column(Text)
    creator: Mapped[str | None] = mapped_column(String(300))
    creator_url: Mapped[str | None] = mapped_column(Text)
    license_id: Mapped[str | None] = mapped_column(ForeignKey("media_licenses.id"))
    attribution_text: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    duration_us: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    fps: Mapped[float | None] = mapped_column(Float)
    codec: Mapped[str | None] = mapped_column(String(40))
    file_format: Mapped[str | None] = mapped_column(String(20))
    local_path: Mapped[str | None] = mapped_column(Text)
    thumbnail_path: Mapped[str | None] = mapped_column(Text)
    preview_path: Mapped[str | None] = mapped_column(Text)
    phash: Mapped[str | None] = mapped_column(String(32))
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    download_status: Mapped[str] = mapped_column(String(16), default="not_downloaded")
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval: Mapped[str] = mapped_column(String(16), default=Approval.CANDIDATE)
    license_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    download_error: Mapped[str | None] = mapped_column(Text)  # v3
    preview_url: Mapped[str | None] = mapped_column(Text)  # v3: streamable preview at the provider

    license: Mapped[MediaLicense | None] = relationship()
    scene_links: Mapped[list[SceneMedia]] = relationship(back_populates="asset", cascade="all, delete-orphan")


class SceneMedia(TimestampMixin, ProjectBase):
    __tablename__ = "scene_media"
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("media_assets.id", ondelete="CASCADE"), primary_key=True)
    relevance: Mapped[float] = mapped_column(Float, default=0.0)
    rank: Mapped[int] = mapped_column(Integer, default=0)
    query_used: Mapped[str | None] = mapped_column(Text)
    approval: Mapped[str] = mapped_column(String(16), default=Approval.CANDIDATE)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    in_us: Mapped[int | None] = mapped_column(BigInteger)
    out_us: Mapped[int | None] = mapped_column(BigInteger)

    scene: Mapped[Scene] = relationship(back_populates="media_links")
    asset: Mapped[MediaAsset] = relationship(back_populates="scene_links")


# --- Recording ----------------------------------------------------------------------------------------


class RecordingSession(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "recording_sessions"
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(16))  # scene|continuous
    camera_id: Mapped[str | None] = mapped_column(Text)
    mic_id: Mapped[str | None] = mapped_column(Text)
    resolution: Mapped[str | None] = mapped_column(String(16))
    fps: Mapped[float | None] = mapped_column(Float)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str] = mapped_column(Text, default="")

    recordings: Mapped[list[Recording]] = relationship(back_populates="session", cascade="all, delete-orphan")


class Recording(IdMixin, TimestampMixin, ProjectBase):
    """An original take. ``file_path`` is never modified; derivatives go to Audio/ or cache."""

    __tablename__ = "recordings"
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), index=True)
    take_number: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(16), default="av")  # av|audio_only
    file_path: Mapped[str] = mapped_column(Text)
    wav_path: Mapped[str | None] = mapped_column(Text)
    duration_us: Mapped[int | None] = mapped_column(BigInteger)
    narration_hash_at_record: Mapped[str | None] = mapped_column(String(64))
    is_selected_take: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    transcript_json: Mapped[str | None] = mapped_column(Text)
    alignment_json: Mapped[str | None] = mapped_column(Text)

    session: Mapped[RecordingSession] = relationship(back_populates="recordings")
    markers: Mapped[list[RecordingMarker]] = relationship(
        back_populates="recording", cascade="all, delete-orphan", order_by="RecordingMarker.t_us"
    )


class RecordingMarker(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "recording_markers"
    recording_id: Mapped[str] = mapped_column(ForeignKey("recordings.id", ondelete="CASCADE"), index=True)
    t_us: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(20))
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")

    recording: Mapped[Recording] = relationship(back_populates="markers")


# --- Audio, timeline, subtitles, render ---------------------------------------------------------------


class AudioAsset(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "audio_assets"
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # narration_processed|music|sfx
    source_recording_id: Mapped[str | None] = mapped_column(ForeignKey("recordings.id", ondelete="SET NULL"))
    path: Mapped[str] = mapped_column(Text)
    duration_us: Mapped[int | None] = mapped_column(BigInteger)
    lufs: Mapped[float | None] = mapped_column(Float)
    peak_db: Mapped[float | None] = mapped_column(Float)
    license_id: Mapped[str | None] = mapped_column(ForeignKey("media_licenses.id"))


class Timeline(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "timelines"
    __table_args__ = (UniqueConstraint("project_id", "version"),)
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200), default="")
    generated_by: Mapped[str] = mapped_column(String(16), default="planner")
    planner_params_json: Mapped[str] = mapped_column(Text, default="{}")
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    approved_for_render: Mapped[bool] = mapped_column(Boolean, default=False)

    items: Mapped[list[TimelineItem]] = relationship(
        back_populates="timeline", cascade="all, delete-orphan", order_by="TimelineItem.start_us"
    )


class TimelineItem(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "timeline_items"
    timeline_id: Mapped[str] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    track: Mapped[str] = mapped_column(String(16))
    start_us: Mapped[int] = mapped_column(BigInteger)
    duration_us: Mapped[int] = mapped_column(BigInteger)
    ref_type: Mapped[str] = mapped_column(String(16))  # asset|recording|audio|text|slate
    ref_id: Mapped[str | None] = mapped_column(String(32))
    src_in_us: Mapped[int] = mapped_column(BigInteger, default=0)
    src_out_us: Mapped[int | None] = mapped_column(BigInteger)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), index=True)
    volume_db: Mapped[float] = mapped_column(Float, default=0.0)
    transition_in_json: Mapped[str | None] = mapped_column(Text)
    transition_out_json: Mapped[str | None] = mapped_column(Text)
    effects_json: Mapped[str] = mapped_column(Text, default="{}")
    text_json: Mapped[str | None] = mapped_column(Text)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    flags_json: Mapped[str] = mapped_column(Text, default="[]")

    timeline: Mapped[Timeline] = relationship(back_populates="items")


class SubtitleFile(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "subtitle_files"
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str | None] = mapped_column(ForeignKey("timelines.id", ondelete="SET NULL"))
    language: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(Text)
    style_json: Mapped[str] = mapped_column(Text, default="{}")
    is_corrected: Mapped[bool] = mapped_column(Boolean, default=False)


class RenderJob(IdMixin, TimestampMixin, ProjectBase):
    __tablename__ = "render_jobs"
    project_id: Mapped[str] = mapped_column(ForeignKey(FK_PROJECT, ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str] = mapped_column(ForeignKey("timelines.id", ondelete="RESTRICT"))
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    output_path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    eta_s: Mapped[float | None] = mapped_column(Float)
    log_path: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
