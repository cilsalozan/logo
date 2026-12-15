"""Application paths and persisted user settings.

Root folder resolution order:
1. ``DOCSTUDIO_HOME`` environment variable (used by tests and portable installs)
2. ``%USERPROFILE%\\Documents\\DocumentaryStudio`` on Windows, ``~/DocumentaryStudio`` elsewhere

The projects folder defaults to ``<root>/Projects`` and can be changed in Settings.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from documentary_studio.core.fileutil import atomic_write_json
from documentary_studio.media.filters import MediaFilter

log = logging.getLogger(__name__)

ENV_HOME = "DOCSTUDIO_HOME"


def default_root() -> Path:
    env = os.environ.get(ENV_HOME)
    if env:
        return Path(env).expanduser().resolve()
    home = Path.home()
    if sys.platform == "win32":
        docs = home / "Documents"
        return (docs if docs.is_dir() else home) / "DocumentaryStudio"
    return home / "DocumentaryStudio"


class AppSettings(BaseModel):
    """User-editable settings stored in ``settings.json``."""

    projects_dir: str | None = Field(default=None, description="Override for the Projects folder")
    ffmpeg_path: str | None = Field(default=None, description="Explicit ffmpeg executable")
    ffprobe_path: str | None = Field(default=None, description="Explicit ffprobe executable")
    default_language: str = "en"
    default_duration_min: int = 15
    narration_wpm_en: int = 150
    narration_wpm_tr: int = 130
    http_contact: str | None = Field(default=None, description="Optional contact added to the web User-Agent")
    media_providers: dict[str, bool] = Field(default_factory=dict, description="Provider enabled flags")
    media_results_per_scene: int = 6
    media_use_ai_queries: bool = True
    transcription_model: str = "small"  # faster-whisper model name, downloaded once
    transcription_device: str = "auto"  # auto | cpu | cuda
    research_focus: dict = Field(default_factory=dict, description="Research focus text per project id")
    edit_params: dict = Field(default_factory=dict, description="Last automatic-edit settings")
    media_filter: MediaFilter = Field(default_factory=MediaFilter, description="Which footage may be suggested")
    prompter_font_pt: int = 34
    prompter_width_pct: int = 70
    prompter_mirror: bool = False
    prompter_wpm: int | None = None  # None = use the project language's narration speed
    prompter_geometry: str | None = None  # detached teleprompter window (base64 Qt geometry)
    record_countdown_s: int = 3
    last_camera_id: str | None = None
    last_mic_id: str | None = None
    last_camera_format: str | None = None  # "1920x1080@30"
    window_geometry: str | None = None  # base64 Qt geometry
    last_project_id: str | None = None


@dataclass(frozen=True)
class AppPaths:
    root: Path

    @property
    def app_db(self) -> Path:
        return self.root / "app.db"

    @property
    def settings_file(self) -> Path:
        return self.root / "settings.json"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    def projects_dir(self, settings: AppSettings) -> Path:
        if settings.projects_dir:
            return Path(settings.projects_dir).expanduser()
        return self.root / "Projects"

    def ensure(self) -> None:
        for p in (self.root, self.logs_dir, self.cache_dir):
            p.mkdir(parents=True, exist_ok=True)


class SettingsStore:
    """Loads/saves :class:`AppSettings`. A corrupt file is preserved (renamed), never silently dropped."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.settings = self._load()

    def _load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            return AppSettings.model_validate(json.loads(self.path.read_text(encoding="utf-8")))
        except Exception:
            backup = self.path.with_suffix(".corrupt.json")
            log.exception("settings.json is unreadable; preserving it as %s and using defaults", backup)
            try:
                self.path.replace(backup)
            except OSError:
                pass
            return AppSettings()

    def save(self) -> None:
        atomic_write_json(self.path, self.settings.model_dump())

    def update(self, **changes) -> AppSettings:
        self.settings = self.settings.model_copy(update=changes)
        self.save()
        return self.settings
