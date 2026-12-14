"""Pexels API (https://www.pexels.com/api/documentation/). Free; requires a personal API key.

Terms: show a prominent link to Pexels and credit photographers where possible; requests are rate limited
(by default 200/hour, 20 000/month). Content is under the Pexels License.
"""

from __future__ import annotations

from documentary_studio.media.licenses import known
from documentary_studio.media.providers.base import MediaCandidate, MediaProvider, MediaQuery, ext_of

API = "https://api.pexels.com"


def _pick_video_file(files: list[dict]) -> dict | None:
    """Best file up to 1920 wide (4K originals are rarely needed and very large), mp4 preferred."""
    mp4 = [f for f in files if (f.get("file_type") or "").endswith("mp4") and f.get("link")] or [
        f for f in files if f.get("link")
    ]
    if not mp4:
        return None
    fitting = [f for f in mp4 if (f.get("width") or 0) <= 1920]
    pool = fitting or mp4
    return max(pool, key=lambda f: f.get("width") or 0) if fitting else min(pool, key=lambda f: f.get("width") or 0)


def _pick_preview(files: list[dict]) -> str | None:
    small = sorted((f for f in files if f.get("link") and (f.get("width") or 0) > 0), key=lambda f: f["width"])
    for f in small:
        if f["width"] >= 480:
            return f["link"]
    return small[-1]["link"] if small else None


class PexelsProvider(MediaProvider):
    name = "pexels"
    display_name = "Pexels"
    needs_key = True
    key_help = "Free key from https://www.pexels.com/api/ (sign in, then 'Your API key')."
    terms_note = "Pexels License — free to use; credit appreciated."

    def search(self, query: MediaQuery) -> list[MediaCandidate]:
        headers = {"Authorization": self.api_key or ""}
        params = {"query": query.text, "per_page": query.per_page, "orientation": "landscape"}
        lic = known("pexels")
        out: list[MediaCandidate] = []
        if query.kind == "video":
            data = self.http.get_json(f"{API}/videos/search", params=params, headers=headers)
            for v in data.get("videos", []):
                files = v.get("video_files") or []
                best = _pick_video_file(files)
                if not best:
                    continue
                user = v.get("user") or {}
                out.append(
                    MediaCandidate(
                        provider=self.name,
                        provider_asset_id=str(v["id"]),
                        kind="video",
                        title=_title_from_url(v.get("url")) or f"Pexels video {v['id']}",
                        creator=user.get("name"),
                        creator_url=user.get("url"),
                        page_url=v.get("url"),
                        thumbnail_url=v.get("image"),
                        preview_url=_pick_preview(files),
                        download_url=best["link"],
                        width=best.get("width") or v.get("width"),
                        height=best.get("height") or v.get("height"),
                        duration_s=v.get("duration"),
                        file_format=ext_of(best.get("file_type", "").replace("video/", "x."), "mp4"),
                        license=lic,
                    )
                )
        else:
            data = self.http.get_json(f"{API}/v1/search", params=params, headers=headers)
            for p in data.get("photos", []):
                src = p.get("src") or {}
                out.append(
                    MediaCandidate(
                        provider=self.name,
                        provider_asset_id=str(p["id"]),
                        kind="image",
                        title=p.get("alt") or _title_from_url(p.get("url")) or f"Pexels photo {p['id']}",
                        description=p.get("alt") or "",
                        creator=p.get("photographer"),
                        creator_url=p.get("photographer_url"),
                        page_url=p.get("url"),
                        thumbnail_url=src.get("medium") or src.get("small"),
                        preview_url=src.get("large"),
                        download_url=src.get("large2x") or src.get("original"),
                        width=p.get("width"),
                        height=p.get("height"),
                        file_format=ext_of(src.get("original"), "jpg"),
                        license=lic,
                    )
                )
        return out


def _title_from_url(url: str | None) -> str:
    """Pexels page URLs carry a descriptive slug: /video/aerial-view-of-the-moon-123/ → 'aerial view of the moon'."""
    if not url:
        return ""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    words = [w for w in slug.split("-") if not w.isdigit()]
    return " ".join(words).strip().capitalize()
