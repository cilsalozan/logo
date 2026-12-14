import pytest
from sqlalchemy import inspect, select

from documentary_studio.core.errors import DatabaseVersionError
from documentary_studio.db.engine import make_engine, make_session_factory, session_scope
from documentary_studio.db.migrations import PROJECT_MIGRATIONS, migrate
from documentary_studio.db.project_models import (
    MediaAsset,
    MediaLicense,
    Project,
    Recording,
    RecordingMarker,
    RecordingSession,
    ResearchItem,
    Scene,
    SceneMedia,
    Script,
    Source,
    Timeline,
    TimelineItem,
)

EXPECTED_TABLES = {
    "projects",
    "sources",
    "research_items",
    "scripts",
    "scenes",
    "media_licenses",
    "media_assets",
    "scene_media",
    "recording_sessions",
    "recordings",
    "recording_markers",
    "audio_assets",
    "timelines",
    "timeline_items",
    "subtitle_files",
    "render_jobs",
    "schema_meta",
}


@pytest.fixture
def factory(tmp_path):
    engine = make_engine(tmp_path / "p.db")
    migrate(engine, PROJECT_MIGRATIONS, "project")
    yield make_session_factory(engine)
    engine.dispose()


def test_schema_created(factory):
    engine = factory.kw["bind"]
    assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
    with engine.connect() as c:
        assert c.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert c.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_migrate_idempotent_and_refuses_newer(tmp_path):
    engine = make_engine(tmp_path / "p.db")
    assert migrate(engine, PROJECT_MIGRATIONS, "project") == PROJECT_MIGRATIONS[-1][0]
    assert migrate(engine, PROJECT_MIGRATIONS, "project") == PROJECT_MIGRATIONS[-1][0]
    with engine.begin() as c:
        c.exec_driver_sql("UPDATE schema_meta SET value='99' WHERE key='schema_version'")
    with pytest.raises(DatabaseVersionError):
        migrate(engine, PROJECT_MIGRATIONS, "project")
    engine.dispose()


def test_full_graph_relationships(factory):
    with session_scope(factory) as s:
        p = Project(title="T", topic="x", target_duration_s=900, language="en", folder_name="T")
        src = Source(project=p, url="https://www.nasa.gov/artemis", title="Artemis")
        s.add_all([p, src])
        s.flush()
        s.add(ResearchItem(project_id=p.id, source_id=src.id, text="Artemis I launched 2022-11-16"))
        script = Script(project=p, version=1)
        scene = Scene(script=script, project_id=p.id, stable_key="scene_001", order_index=0, title="Intro")
        lic = MediaLicense(code="pexels", name="Pexels License", attribution_required=False, risk="green")
        asset = MediaAsset(project_id=p.id, kind="video", license=lic, provider="pexels")
        s.add_all([script, scene, lic, asset])
        s.flush()
        s.add(SceneMedia(scene_id=scene.id, asset_id=asset.id, relevance=0.8))
        sess = RecordingSession(project_id=p.id, mode="continuous")
        rec = Recording(session=sess, file_path="Recording/take.mp4")
        rec.markers.append(RecordingMarker(t_us=0, kind="scene_start", scene_id=scene.id))
        tl = Timeline(project_id=p.id, version=1)
        tl.items.append(
            TimelineItem(
                track="broll", start_us=0, duration_us=4_000_000, ref_type="asset", ref_id=asset.id, scene_id=scene.id
            )
        )
        s.add_all([sess, tl])
    with session_scope(factory) as s:
        scene = s.scalar(select(Scene))
        assert scene.media_links[0].asset.license.code == "pexels"
        assert s.scalar(select(Recording)).markers[0].scene_id == scene.id
        assert s.scalar(select(Timeline)).items[0].duration_us == 4_000_000


def test_research_item_requires_source(factory):
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError), session_scope(factory) as s:
        p = Project(title="T", topic="x", target_duration_s=60, language="en", folder_name="T")
        s.add(p)
        s.flush()
        s.add(ResearchItem(project_id=p.id, source_id="doesnotexist", text="unsourced claim"))


def test_upgrade_v1_database_to_current(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    migrate(engine, PROJECT_MIGRATIONS, "project")
    with engine.begin() as c:  # simulate a database created by Milestone 1 (schema v1)
        c.exec_driver_sql("ALTER TABLE scenes DROP COLUMN archived")
        c.exec_driver_sql("ALTER TABLE research_items DROP COLUMN excerpt")
        c.exec_driver_sql("ALTER TABLE sources DROP COLUMN origin")
        c.exec_driver_sql("ALTER TABLE media_assets DROP COLUMN download_error")
        c.exec_driver_sql("ALTER TABLE media_assets DROP COLUMN preview_url")
        c.exec_driver_sql("UPDATE schema_meta SET value='1'")
    assert migrate(engine, PROJECT_MIGRATIONS, "project") == PROJECT_MIGRATIONS[-1][0]
    cols = {c["name"] for c in inspect(engine).get_columns("scenes")}
    assert "archived" in cols
    assert {"download_error", "preview_url"} <= {c["name"] for c in inspect(engine).get_columns("media_assets")}
    engine.dispose()
