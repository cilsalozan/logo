"""Minimal ordered migration runner for the app DB and project DBs.

Each database stores its schema version in ``schema_meta``. Migrations are ``(version, fn)`` pairs
applied in order inside a transaction. Before migrating an existing project DB, the caller takes a
backup (see ``ProjectService``). Opening a DB created by a *newer* app version is refused rather than
risking data loss.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import Connection, Engine, MetaData, inspect, text

from documentary_studio.core.errors import DatabaseVersionError
from documentary_studio.db.base import AppBase, ProjectBase

log = logging.getLogger(__name__)

Migration = tuple[int, Callable[[Connection], None]]


def _create_all(metadata: MetaData) -> Callable[[Connection], None]:
    def run(conn: Connection) -> None:
        metadata.create_all(conn)

    return run


def _add_columns(table: str, columns: list[tuple[str, str]]) -> Callable[[Connection], None]:
    """Add columns if missing (a fresh v1 create_all already contains them via the current models)."""

    def run(conn: Connection) -> None:
        existing = {c["name"] for c in inspect(conn).get_columns(table)}
        for name, ddl in columns:
            if name not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))

    return run


def _project_v2(conn: Connection) -> None:
    _add_columns("scenes", [("archived", "BOOLEAN NOT NULL DEFAULT 0")])(conn)
    _add_columns("research_items", [("excerpt", "TEXT")])(conn)
    _add_columns("sources", [("origin", "VARCHAR(16) NOT NULL DEFAULT 'manual'")])(conn)


def _project_v3(conn: Connection) -> None:
    _add_columns("media_assets", [("download_error", "TEXT"), ("preview_url", "TEXT")])(conn)


# Version 1 = initial full schema. Each later version is an additive, idempotent change.
APP_MIGRATIONS: list[Migration] = [(1, _create_all(AppBase.metadata))]
PROJECT_MIGRATIONS: list[Migration] = [
    (1, _create_all(ProjectBase.metadata)),
    (2, _project_v2),
    (3, _project_v3),
]

APP_SCHEMA_VERSION = APP_MIGRATIONS[-1][0]
PROJECT_SCHEMA_VERSION = PROJECT_MIGRATIONS[-1][0]


def current_version(conn: Connection) -> int:
    if not inspect(conn).has_table("schema_meta"):
        return 0
    row = conn.execute(text("SELECT value FROM schema_meta WHERE key='schema_version'")).first()
    return int(row[0]) if row else 0


def needs_migration(engine: Engine, migrations: list[Migration]) -> bool:
    with engine.connect() as conn:
        return current_version(conn) < migrations[-1][0]


def migrate(engine: Engine, migrations: list[Migration], label: str) -> int:
    """Apply pending migrations; returns the resulting version."""
    target = migrations[-1][0]
    with engine.begin() as conn:
        version = current_version(conn)
        if version > target:
            raise DatabaseVersionError(
                f"The {label} database was created by a newer version of Documentary Studio "
                f"(schema {version}, this app supports {target}). Please update the application."
            )
        for v, fn in migrations:
            if v > version:
                log.info("Migrating %s database to schema version %s", label, v)
                fn(conn)
                version = v
        conn.execute(
            text(
                "INSERT INTO schema_meta(key, value) VALUES('schema_version', :v) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            ),
            {"v": str(version)},
        )
    return version
