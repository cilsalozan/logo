"""Declarative bases and common column mixins."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from documentary_studio.core.ids import new_id, utcnow


class AppBase(DeclarativeBase):
    """Tables stored in the application-wide ``app.db``."""


class ProjectBase(DeclarativeBase):
    """Tables stored in each project's ``Project_Data/project.db``."""


class IdMixin:
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)
