"""NASA Image and Video Library (https://images.nasa.gov, API: https://images-api.nasa.gov). No key needed.

NASA material is generally not subject to copyright in the US, but it is classified AMBER: NASA's media usage
guidelines forbid using the NASA insignia/logo or implying endorsement, and some items contain third-party
material. The user must acknowledge this before approval.
"""

from __future__ import annotations

from documentary_studio.media.licenses import known
from documentary_studio.media.providers.base import MediaCandidate, MediaProvider, MediaQuery, strip_html
from documentary_studio.research.http import FetchError

API = "https://images-api.nasa.gov/search"

_VIDEO_PREF = ("~large.mp4", "~medium.mp4", "~orig.mp4", "~mobile.mp4", "~small.mp4", "~preview.mp4")
_IMAGE_PREF = ("~large.jpg", "~orig.jpg", "~medium.jpg", "~orig.png", "~large.png", "~orig.tif")


class NasaProvider(MediaProvider):
    name = "nasa"
    display_name = "NASA Image and Video Library"
    terms_note = "Generally public domain; follow NASA media usage guidelines (no logo/endorsement)."

    def search(self, query: MediaQuery) -> list[MediaCandidate]:
        params = {"q": query.text, "media_type": query.kind, "page_size": str(query.per_page)}
        data = self.http.get_json(API, params=params)
        items = ((data.get("collection") or {}).get("items")) or []
        out: list[MediaCandidate] = []
        for item in items[: query.per_page]:
            d = (item.get("data") or [{}])[0]
            nasa_id = d.get("nasa_id")
            if not nasa_id or not item.get("href"):
                continue
            thumb = next((lk.get("href") for lk in item.get("links") or [] if lk.get("render") == "image"), None)
            lic = known("nasa")
            desc = strip_html(d.get("description") or d.get("description_508"))
            credit = d.get("photographer") or d.get("secondary_creator")
            if credit and "nasa" not in credit.lower():
                lic.notes += f" Credited to {credit}: check that this is not third-party copyrighted material."
            out.append(
                MediaCandidate(
                    provider=self.name,
                    provider_asset_id=nasa_id,
                    kind=query.kind,
                    title=d.get("title") or nasa_id,
                    description=desc[:2000],
                    tags=list(d.get("keywords") or [])[:20],
                    creator=credit or (f"NASA {d['center']}" if d.get("center") else "NASA"),
                    page_url=f"https://images.nasa.gov/details/{nasa_id}",
                    thumbnail_url=thumb,
                    preview_url=thumb if query.kind == "image" else None,
                    download_url=item["href"],  # asset manifest; resolved at download time
                    file_format="mp4" if query.kind == "video" else "jpg",
                    license=lic,
                )
            )
        return out

    def resolve_download(self, url: str) -> str:
        if not url.endswith(".json"):
            return url
        data = self.http.get_json(url)
        files = data if isinstance(data, list) else []
        files = [f.replace("http://", "https://", 1) for f in files if isinstance(f, str)]
        for pref in (*_VIDEO_PREF, *_IMAGE_PREF):
            for f in files:
                if f.lower().endswith(pref):
                    return f
        raise FetchError("NASA lists no downloadable file for this item.")

    def resolve_preview(self, url: str) -> str | None:
        """Small mp4 for previews (resolved on demand because it needs an extra request)."""
        if not url.endswith(".json"):
            return url
        data = self.http.get_json(url)
        files = [f.replace("http://", "https://", 1) for f in (data if isinstance(data, list) else [])]
        for pref in ("~preview.mp4", "~mobile.mp4", "~small.mp4", "~medium.mp4"):
            for f in files:
                if f.lower().endswith(pref):
                    return f
        return None
