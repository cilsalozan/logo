"""Teleprompter model: the text shown to the presenter, split into scene blocks, plus timing helpers.

The widget (``ui/recording/teleprompter.py``) only renders and scrolls; deciding *what* is shown and which scene
the reader is in lives here, so it can be tested without Qt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_WORD = re.compile(r"\b[\w'’-]+\b", re.UNICODE)


@dataclass(frozen=True)
class PrompterBlock:
    scene_id: str
    stable_key: str
    number: int  # 1-based scene number shown to the presenter
    title: str
    text: str
    presenter_mode: str
    on_camera: bool  # False when the scene is voice-over only (presenter can look at the script)

    @property
    def words(self) -> int:
        return len(_WORD.findall(self.text))


def reading_seconds(text: str, wpm: int) -> float:
    words = len(_WORD.findall(text))
    return words * 60.0 / max(40, wpm)


def paragraphs(text: str) -> list[str]:
    """Paragraphs as the presenter should see them (blank-line separated, whitespace normalised)."""
    return [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]


def block_at(blocks: list[PrompterBlock], starts: list[float], position: float) -> int:
    """Index of the block whose start offset is the last one <= ``position`` (offsets in any unit)."""
    idx = 0
    for i, s in enumerate(starts):
        if s <= position:
            idx = i
        else:
            break
    return min(idx, max(0, len(blocks) - 1))
