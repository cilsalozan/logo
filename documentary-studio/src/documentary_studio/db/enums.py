"""String enums shared by the DB layer and DTOs. Stored as plain strings in SQLite for readability."""

from enum import StrEnum


class ProjectStage(StrEnum):
    RESEARCH = "research"
    SCRIPT = "script"
    MEDIA = "media"
    RECORDING = "recording"
    EDITING = "editing"
    RENDER = "render"
    DONE = "done"


class PresentationStyle(StrEnum):
    MIXED = "mixed"
    PIP = "pip"
    PRESENTER_LED = "presenter_led"


class PresenterMode(StrEnum):
    AUTO = "auto"
    ON_CAMERA = "on_camera"
    VOICE_OVER = "voice_over"
    INTRO_THEN_VO = "intro_then_vo"


class SceneStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    MEDIA_READY = "media_ready"
    RECORDED = "recorded"
    READY_FOR_EDIT = "ready_for_edit"
    NEEDS_ATTENTION = "needs_attention"


class Approval(StrEnum):
    CANDIDATE = "candidate"
    APPROVED = "approved"
    REJECTED = "rejected"


class LicenseRisk(StrEnum):
    GREEN = "green"
    AMBER = "amber"
    RED = "red"


class Verification(StrEnum):
    VERIFIED = "verified"
    SINGLE_SOURCE = "single_source"
    CONTRADICTED = "contradicted"
    UNCERTAIN = "uncertain"


class RecordingMode(StrEnum):
    SCENE = "scene"
    CONTINUOUS = "continuous"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Track(StrEnum):
    MAIN = "main"
    PRESENTER = "presenter"
    BROLL = "broll"
    GRAPHICS = "graphics"
    NARRATION = "narration"
    MUSIC = "music"
    SFX = "sfx"
    TEXT = "text"
