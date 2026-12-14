"""Wikimedia Commons via the MediaWiki API. No key needed.

Every file carries its own license in ``extmetadata``; it is normalised with :func:`from_creative_commons`.
Files under non-commercial/no-derivative or unrecognised licenses become RED and are never approvable.
Restrictions such as personality rights or trademarks downgrade a green license to amber.
"""

from __future__ import annotations

from documentary_studio.media.licenses import from_creative_commons
from documentary_studio.media.providers.base import MediaCandidate, MediaProvider, MediaQuery, ext_of, strip_html

API = "https://commons.wikimedia.org/w/api.php"


class WikimediaProvider(MediaProvider):
    name = "wikimedia"
    display_name = "Wikimedia Commons"
    terms_note = "Each file has its own license (often CC BY / CC BY-SA) — attribution usually required."

    def search(self, query: MediaQuery) -> list[MediaCandidate]:
        ftype = "filetype:video" if query.kind == "video" else "filetype:bitmap"
        params = {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "generator": "search",
            "gsrsearch": f"{ftype} {query.text}",
            "gsrnamespace": "6",
            "gsrlimit": str(query.per_page),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata|mediatype",
            "iiurlwidth": "640",
            "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|ImageDescription|Restrictions|UsageTerms"
            "|AttributionRequired|ObjectName",
        }
        data = self.http.get_json(API, params=params)
        pages = (data.get("query") or {}).get("pages") or []
        if isinstance(pages, dict):
            pages = list(pages.values())
        pages = sorted(pages, key=lambda p: p.get("index", 0))
        out: list[MediaCandidate] = []
        for page in pages:
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            ii = infos[0]
            meta = ii.get("extmetadata") or {}

            def mv(key: str, meta=meta) -> str:
                return strip_html((meta.get(key) or {}).get("value"))

            mime = ii.get("mime") or ""
            kind = "video" if mime.startswith("video/") or ii.get("mediatype") == "VIDEO" else "image"
            if kind != query.kind:
                continue
            lic = from_creative_commons(mv("LicenseShortName") or mv("UsageTerms"), mv("LicenseUrl") or None)
            restrictions = mv("Restrictions")
            if restrictions:
                lic.notes = (lic.notes + f" Restrictions noted on the file page: {restrictions}.").strip()
                if lic.risk == "green":
                    lic.risk = "amber"
            title = page.get("title", "").removeprefix("File:")
            url = ii.get("url")
            out.append(
                MediaCandidate(
                    provider=self.name,
                    provider_asset_id=str(page.get("pageid") or title),
                    kind=kind,
                    title=mv("ObjectName") or title.rsplit(".", 1)[0],
                    description=mv("ImageDescription")[:2000],
                    creator=mv("Artist")[:300] or None,
                    page_url=ii.get("descriptionurl"),
                    thumbnail_url=ii.get("thumburl"),
                    preview_url=url if kind == "video" else ii.get("thumburl"),
                    download_url=url,
                    width=ii.get("width"),
                    height=ii.get("height"),
                    duration_s=ii.get("duration"),
                    file_format=ext_of(url),
                    license=lic,
                )
            )
        return out
