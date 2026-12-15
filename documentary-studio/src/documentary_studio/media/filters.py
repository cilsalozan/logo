"""User filters for which footage may be suggested and used: type, definition, clip length, license, orientation.

The same filter is applied when searching (non-matching results are never suggested) and in the Media Library
gallery (non-matching suggestions are hidden). Approved items are never hidden: a decision you made stays visible.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

QUALITY_STEPS: list[tuple[int, str]] = [(0, "Any"), (720, "HD 720p+"), (1080, "Full HD 1080p+"), (2160, "4K")]


class MediaFilter(BaseModel):
    kind: Literal["any", "video", "image"] = "any"
    min_height: int = 0  # 0 = any; otherwise 720 / 1080 / 2160 (the "p" of the definition)
    min_duration_s: float = 0  # videos only
    max_duration_s: float = 0  # videos only; 0 = no upper limit
    green_only: bool = False  # only licences with no conditions ("OK to use")
    landscape_only: bool = False
    exclude_unknown: bool = False  # hide items whose size or length the source did not report

    @property
    def active(self) -> bool:
        return self != MediaFilter()

    def describe(self) -> str:
        parts = []
        if self.kind != "any":
            parts.append("videos only" if self.kind == "video" else "images only")
        if self.min_height:
            parts.append(dict(QUALITY_STEPS).get(self.min_height, f"{self.min_height}p+"))
        if self.min_duration_s or self.max_duration_s:
            hi = f"{self.max_duration_s:g}" if self.max_duration_s else "∞"
            parts.append(f"clips {self.min_duration_s:g}–{hi} s")
        if self.landscape_only:
            parts.append("landscape")
        if self.green_only:
            parts.append("no-condition licences")
        if self.exclude_unknown:
            parts.append("known size/length")
        return ", ".join(parts) if parts else "none"

    def rejects(
        self, kind: str, width: int | None, height: int | None, duration_s: float | None, risk: str
    ) -> str | None:
        """Why an item does not pass (short text), or None if it passes. Unknown values pass unless excluded."""
        if self.kind != "any" and kind != self.kind:
            return "type"
        if self.green_only and risk != "green":
            return "licence"
        known_size = bool(width and height)
        if self.exclude_unknown and not known_size:
            return "unknown size"
        if known_size:
            # "1080p" also for wide formats (1920×800) and portrait clips: compare against a 16:9 frame
            if self.min_height and max(width * 9 / 16, height) < self.min_height * 0.97:
                return "definition"
            if self.landscape_only and width < height:
                return "orientation"
        if kind == "video" and (self.min_duration_s or self.max_duration_s):
            if duration_s is None:
                if self.exclude_unknown:
                    return "unknown length"
            elif duration_s < self.min_duration_s or (self.max_duration_s and duration_s > self.max_duration_s):
                return "length"
        return None
