"""Tables of the application-wide database (``app.db``)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from documentary_studio.db.base import AppBase, IdMixin, TimestampMixin
from documentary_studio.db.enums import JobStatus


class AppSchemaMeta(AppBase):
    __tablename__ = "schema_meta"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(256))


class ProjectRegistryEntry(TimestampMixin, AppBase):
    """Known projects. The id equals the project's own id inside its project.db."""

    __tablename__ = "project_registry"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    path: Mapped[str] = mapped_column(Text, unique=True)
    last_opened_at: Mapped[datetime | None] = mapped_column(DateTime)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)


class AIProviderConfiguration(IdMixin, TimestampMixin, AppBase):
    """AI provider settings. ``secret_ref`` names a keyring entry; API keys are never stored here."""

    __tablename__ = "ai_provider_configs"
    provider_type: Mapped[str] = mapped_column(String(32))  # null | claude_api | openai | ollama
    display_name: Mapped[str] = mapped_column(String(120))
    model: Mapped[str | None] = mapped_column(String(120))
    base_url: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    secret_ref: Mapped[str | None] = mapped_column(String(200))
    options_json: Mapped[str] = mapped_column(Text, default="{}")


class Job(IdMixin, TimestampMixin, AppBase):
    """Persistent background job queue shared by the GUI and the MCP server process."""

    __tablename__ = "jobs"
    kind: Mapped[str] = mapped_column(String(40), index=True)
    project_id: Mapped[str | None] = mapped_column(String(32), index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED, index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str | None] = mapped_column(Text)
    claimed_by: Mapped[str | None] = mapped_column(String(80))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class MCPTask(IdMixin, TimestampMixin, AppBase):
    __tablename__ = "mcp_tasks"
    tool_name: Mapped[str] = mapped_column(String(80))
    project_id: Mapped[str | None] = mapped_column(String(32), index=True)
    input_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED)
    result_json: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[str | None] = mapped_column(String(32))
