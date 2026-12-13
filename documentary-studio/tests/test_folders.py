from pathlib import Path

import pytest

from documentary_studio.projects.folders import (
    PROJECT_SUBFOLDERS,
    ProjectLayout,
    sanitize_folder_name,
    unique_folder,
)


@pytest.mark.parametrize(
    "title,expected",
    [
        ("The Return of Humanity to the Moon", "The_Return_of_Humanity_to_the_Moon"),
        ("İstanbul'un Fethi: Şehir ve Güç", "Istanbulun_Fethi_Sehir_ve_Guc"),
        ('Bad <>:"/\\|?* chars', "Bad_chars"),
        ("CON", "CON_project"),
        ("   ...   ", "Project"),
        ("a" * 200, "a" * 60),
    ],
)
def test_sanitize(title, expected):
    assert sanitize_folder_name(title) == expected


def test_unique_folder(tmp_path: Path):
    (tmp_path / "X").mkdir()
    (tmp_path / "X_2").mkdir()
    assert unique_folder(tmp_path, "X").name == "X_3"


def test_layout_create_and_relative(tmp_path: Path):
    layout = ProjectLayout(tmp_path / "P")
    assert layout.missing_folders() == list(PROJECT_SUBFOLDERS)
    layout.create_folders()
    assert layout.missing_folders() == []
    f = layout.root / "Media" / "a.mp4"
    assert layout.relative(f) == "Media/a.mp4"
    assert layout.absolute("Media/a.mp4") == f.resolve()
    assert layout.scene_media_dir("scene_001").name == "Scene_001"
