import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    from documentary_studio.context import AppContext

    monkeypatch.setenv("DOCSTUDIO_HOME", str(tmp_path / "home"))
    c = AppContext.create()
    yield c
    c.shutdown()


@pytest.fixture
def moon():
    from documentary_studio.projects.schemas import ProjectCreate

    return ProjectCreate(
        title="The Return of Humanity to the Moon",
        topic="NASA Artemis program and the history of lunar exploration",
        target_duration_min=15,
        language="en",
        style="Cinematic science documentary",
        audience="General audience",
    )
