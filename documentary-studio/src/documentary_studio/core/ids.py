import uuid
from datetime import UTC, datetime


def new_id() -> str:
    """Stable 32-char hex identifier used for every entity."""
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)  # stored naive-UTC in SQLite
