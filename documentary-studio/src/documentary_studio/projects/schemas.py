"""DTOs exchanged between the project service, UI and (later) MCP tools."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from documentary_studio.db.enums import PresentationStyle, ProjectStage

SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "English",
    "tr": "Turkish",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
}

_LANG_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")


class _ProjectFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("language", check_fields=False)
    @classmethod
    def _lang(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not _LANG_RE.match(v):
            raise ValueError("Language must be a code such as 'en' or 'tr'")
        return v


class ProjectCreate(_ProjectFields):
    title: str = Field(min_length=1, max_length=200)
    topic: str = Field(min_length=1, max_length=5000)
    target_duration_min: int = Field(default=15, ge=1, le=240)
    language: str = "en"
    style: str = Field(default="", max_length=200)
    audience: str = Field(default="", max_length=200)
    instructions: str = Field(default="", max_length=20000)
    presentation_style: PresentationStyle = PresentationStyle.MIXED


class ProjectUpdate(_ProjectFields):
    """Partial update; ``None`` means unchanged."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    topic: str | None = Field(default=None, min_length=1, max_length=5000)
    target_duration_min: int | None = Field(default=None, ge=1, le=240)
    language: str | None = None
    style: str | None = Field(default=None, max_length=200)
    audience: str | None = Field(default=None, max_length=200)
    instructions: str | None = Field(default=None, max_length=20000)
    presentation_style: PresentationStyle | None = None


class ProjectSummary(BaseModel):
    id: str
    title: str
    path: str
    last_opened_at: datetime | None = None
    available: bool = True  # False when the folder/DB is missing on disk


class ProjectDetails(BaseModel):
    id: str
    title: str
    topic: str
    target_duration_min: int
    language: str
    style: str
    audience: str
    instructions: str
    presentation_style: PresentationStyle
    stage: ProjectStage
    path: str
    created_at: datetime
    updated_at: datetime


class StageState(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class StageStatus(BaseModel):
    stage: ProjectStage
    label: str
    state: StageState
    detail: str
    done: int = 0
    total: int = 0


class SceneCounts(BaseModel):
    total: int = 0
    approved: int = 0
    with_media: int = 0
    recorded: int = 0
    needs_attention: int = 0


class ProjectStatus(BaseModel):
    project_id: str
    current_stage: ProjectStage
    stages: list[StageStatus]
    scenes: SceneCounts
    ready_to_render: bool
    missing_folders: list[str] = []
