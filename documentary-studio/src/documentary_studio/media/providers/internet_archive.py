"""Internet Archive (https://archive.org) via the Advanced Search and Metadata APIs. No key needed.

Only items that declare a license URL are searched; the license is normalised like Creative Commons, so
anything not clearly reusable is RED. Items without license metadata are never offered.
"""

from __future__ import annotations

import re

from documentary_studio.media.licenses import from_creative_commons
from documentary_studio.media.providers.base import MediaCandidate, MediaProvider, MediaQuery, strip_html
from documentary_studio.research.http import FetchError

SEARCH = "https://archive.org/advancedsearch.php"
_VIDEO_EXT = (".mp4", ".m4v", ".mov", ".ogv", ".webm", ".mpeg", ".mpg", ".avi")
_IMAGE_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff")


class InternetArchiveProvider(MediaProvider):
    name = "internet_archive"
    display_name = "Internet Archive"
    terms_note = "Only items with a declared license are shown; verify the uploader had the rights."

    def search(self, query: MediaQuery) -> list[MediaCandidate]:
        mediatype = "movies" if query.kind == "video" else "image"
        q = re.sub(r"[()\":]", " ", query.text).strip()
        params = [
            ("q", f"({q}) AND mediatype:({mediatype}) AND licenseurl:*"),
            ("fl[]", "identifier"),
            ("fl[]", "title"),
            ("fl[]", "creator"),
            ("fl[]", "licenseurl"),
            ("fl[]", "description"),
            ("fl[]", "subject"),
            ("rows", str(query.per_page)),
            ("output", "json"),
        ]
        data = self.http.get_json(SEARCH, params=params)
        docs = (data.get("response") or {}).get("docs") or []
        out: list[MediaCandidate] = []
        for d in docs:
            ident = d.get("identifier")
            if not ident:
                continue
            lic = from_creative_commons(None, d.get("licenseurl"))
            lic.notes = (
                lic.notes + " Internet Archive licenses are declared by the uploader; check the item page."
            ).strip()
            if lic.risk == "green":
                lic.risk = "amber"
            subj = d.get("subject") or []
            out.append(
                MediaCandidate(
                    provider=self.name,
                    provider_asset_id=ident,
                    kind=query.kind,
                    title=_first(d.get("title")) or ident,
                    description=strip_html(_first(d.get("description")))[:2000],
                    tags=[subj] if isinstance(subj, str) else list(subj)[:20],
                    creator=_first(d.get("creator")) or None,
                    page_url=f"https://archive.org/details/{ident}",
                    thumbnail_url=f"https://archive.org/services/img/{ident}",
                    download_url=f"https://archive.org/metadata/{ident}",
                    license=lic,
                )
            )
        return out

    def resolve_download(self, url: str) -> str:
        if "/metadata/" not in url:
            return url
        ident = url.rstrip("/").rsplit("/", 1)[-1]
        data = self.http.get_json(url)
        files = data.get("files") or []
        exts = _VIDEO_EXT if any((f.get("name") or "").lower().endswith(_VIDEO_EXT) for f in files) else _IMAGE_EXT

        def score(f: dict) -> tuple:
            name = (f.get("name") or "").lower()
            return (name.endswith(".mp4"), f.get("source") == "original", -int(f.get("size") or 0) / 1e9)

        usable = [f for f in files if (f.get("name") or "").lower().endswith(exts)]
        if not usable:
            raise FetchError("This Internet Archive item has no downloadable video or image file.")
        best = max(usable, key=score)
        return f"https://archive.org/download/{ident}/{best['name']}"


def _first(v) -> str:
    if isinstance(v, list):
        return str(v[0]) if v else ""
    return str(v or "")
