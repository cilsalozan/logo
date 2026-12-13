"""Project folder naming and layout (spec §5)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

PROJECT_SUBFOLDERS: tuple[str, ...] = (
    "Research",
    "Sources",
    "Script",
    "Media",
    "Recording",
    "Audio",
    "Subtitles",
    "Graphics",
    "Timeline",
    "Exports",
    "Project_Data",
)

_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
_TURKISH = str.maketrans({"ı": "i", "İ": "I", "ş": "s", "Ş": "S", "ğ": "g", "Ğ": "G"})
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_FOLDER_LEN = 60


def sanitize_folder_name(title: str) -> str:
    """Turn a documentary title into a safe, ASCII, Windows-compatible folder name.

    ASCII keeps paths safe for FFmpeg concat lists and older tools; Turkish letters are transliterated.
    """
    s = title.translate(_TURKISH)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = _INVALID.sub(" ", s)
    s = re.sub(r"[^A-Za-z0-9 _\-.]", "", s)
    s = re.sub(r"\s+", "_", s.strip())
    s = re.sub(r"_+", "_", s)
    s = s[:MAX_FOLDER_LEN].strip(" ._-")
    if not s:
        s = "Project"
    if s.split(".")[0].upper() in _WINDOWS_RESERVED:
        s = f"{s}_project"
    return s


def unique_folder(parent: Path, base: str) -> Path:
    candidate = parent / base
    n = 2
    while candidate.exists():
        candidate = parent / f"{base}_{n}"
        n += 1
    return candidate


@dataclass(frozen=True)
class ProjectLayout:
    root: Path

    @property
    def data_dir(self) -> Path:
        return self.root / "Project_Data"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "project.db"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def manifest_path(self) -> Path:
        return self.root / "project.json"

    def scene_media_dir(self, stable_key: str) -> Path:
        # scene_001 -> Media/Scene_001
        return self.root / "Media" / stable_key.capitalize()

    def missing_folders(self) -> list[str]:
        return [name for name in PROJECT_SUBFOLDERS if not (self.root / name).is_dir()]

    def create_folders(self) -> None:
        """Create any missing folders. Never deletes or renames anything."""
        for name in PROJECT_SUBFOLDERS:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    def relative(self, path: Path) -> str:
        """Path relative to the project root, POSIX style, for storage in the DB."""
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    def absolute(self, stored: str) -> Path:
        return (self.root / stored).resolve()
