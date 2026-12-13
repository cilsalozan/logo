import json
import shutil

import pytest
from pydantic import ValidationError as PydValidationError

from documentary_studio.context import AppContext
from documentary_studio.core.errors import ProjectFolderError, ProjectNotFoundError
from documentary_studio.db.enums import ProjectStage
from documentary_studio.db.project_models import Scene, Script
from documentary_studio.projects.folders import PROJECT_SUBFOLDERS
from documentary_studio.projects.schemas import ProjectCreate, ProjectUpdate, StageState


def test_create_project_structure(ctx, moon):
    summary = ctx.projects.create_project(moon)
    root = ctx.paths.root / "Projects" / "The_Return_of_Humanity_to_the_Moon"
    assert summary.path == str(root.resolve())
    for name in PROJECT_SUBFOLDERS:
        assert (root / name).is_dir()
    assert (root / "Project_Data" / "project.db").is_file()
    manifest = json.loads((root / "project.json").read_text(encoding="utf-8"))
    assert manifest["project_id"] == summary.id
    assert not any(p.name.startswith(".creating") for p in root.parent.iterdir())


def test_duplicate_titles_get_unique_folders(ctx, moon):
    a = ctx.projects.create_project(moon)
    b = ctx.projects.create_project(moon)
    assert a.path != b.path and b.path.endswith("_2")
    assert len(ctx.projects.list_projects()) == 2


def test_validation_rejects_bad_input():
    with pytest.raises(PydValidationError):
        ProjectCreate(title="  ", topic="x")
    with pytest.raises(PydValidationError):
        ProjectCreate(title="x", topic="x", target_duration_min=0)
    with pytest.raises(PydValidationError):
        ProjectCreate(title="x", topic="x", language="English")


def test_persists_across_restart_and_update(tmp_path, monkeypatch, moon):
    monkeypatch.setenv("DOCSTUDIO_HOME", str(tmp_path / "home"))
    c1 = AppContext.create()
    pid = c1.projects.create_project(moon).id
    c1.projects.update_project(pid, ProjectUpdate(title="Artemis: Back to the Moon", target_duration_min=20))
    c1.shutdown()

    c2 = AppContext.create()
    [summary] = c2.projects.list_projects()
    assert summary.title == "Artemis: Back to the Moon" and summary.available
    d = c2.projects.get_details(pid)
    assert d.target_duration_min == 20 and d.style == "Cinematic science documentary"
    assert d.stage == ProjectStage.RESEARCH
    manifest = json.loads((tmp_path / "home/Projects/The_Return_of_Humanity_to_the_Moon/project.json").read_text())
    assert manifest["title"] == "Artemis: Back to the Moon"
    c2.shutdown()


def test_open_creates_backups_and_restores_folders(ctx, moon):
    s = ctx.projects.create_project(moon)
    root = ctx.projects.open_project(s.id).layout.root
    ctx.projects.close_project(s.id)
    shutil.rmtree(root / "Graphics")
    handle = ctx.projects.open_project(s.id)
    assert (root / "Graphics").is_dir()
    assert list(handle.layout.backups_dir.glob("project-*.db"))


def test_remove_from_registry_keeps_files_and_import_restores(ctx, moon):
    s = ctx.projects.create_project(moon)
    from pathlib import Path

    root = Path(s.path)
    ctx.projects.remove_from_registry(s.id)
    assert ctx.projects.list_projects() == []
    assert (root / "Project_Data" / "project.db").is_file()
    with pytest.raises(ProjectNotFoundError):
        ctx.projects.open_project(s.id)
    imported = ctx.projects.import_project_folder(root)
    assert imported.id == s.id
    assert ctx.projects.get_details(s.id).title == moon.title


def test_moved_project_is_reimported(ctx, moon, tmp_path):
    from pathlib import Path

    s = ctx.projects.create_project(moon)
    new_root = tmp_path / "external_drive" / "Moon"
    new_root.parent.mkdir()
    shutil.move(s.path, new_root)
    [entry] = ctx.projects.list_projects()
    assert entry.available is False
    with pytest.raises(ProjectFolderError):
        ctx.projects.open_project(s.id)
    ctx.projects.import_project_folder(new_root)
    [entry] = ctx.projects.list_projects()
    assert entry.available and Path(entry.path) == new_root.resolve()


def test_import_rejects_non_project(ctx, tmp_path):
    with pytest.raises(ProjectFolderError):
        ctx.projects.import_project_folder(tmp_path)


def test_status_reflects_scenes(ctx, moon):
    pid = ctx.projects.create_project(moon).id
    st = ctx.projects.get_status(pid)
    assert st.current_stage == ProjectStage.RESEARCH
    assert all(x.state == StageState.NOT_STARTED for x in st.stages)
    handle = ctx.projects.open_project(pid)
    with handle.session() as s:
        script = Script(project_id=pid, version=1)
        s.add(script)
        s.flush()
        for i in range(3):
            s.add(
                Scene(
                    script_id=script.id, project_id=pid, stable_key=f"scene_{i + 1:03}", order_index=i, approved=i < 2
                )
            )
    st = ctx.projects.get_status(pid)
    script_stage = next(x for x in st.stages if x.stage == ProjectStage.SCRIPT)
    assert script_stage.state == StageState.IN_PROGRESS and script_stage.done == 2 and script_stage.total == 3
    assert st.scenes.total == 3 and not st.ready_to_render
