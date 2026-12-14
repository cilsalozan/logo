"""Pixabay API (https://pixabay.com/api/docs/). Free; requires an API key.

Terms: results may be cached up to 24 h; images must be downloaded to your own storage rather than hot-linked;
show where the content comes from. Default rate limit 100 requests/minute. Content: Pixabay Content License.
"""

from __future__ import annotations

from documentary_studio.media.licenses import known
from documentary_studio.media.providers.base import MediaCandidate, MediaProvider, MediaQuery, ext_of

API = "https://pixabay.com/api/"


class PixabayProvider(MediaProvider):
    name = "pixabay"
    display_name = "Pixabay"
    needs_key = True
    key_help = "Free key from https://pixabay.com/api/docs/ (shown after signing in)."
    terms_note = "Pixabay Content License — free to use; no attribution required."

    def search(self, query: MediaQuery) -> list[MediaCandidate]:
        params = {
            "key": self.api_key or "",
            "q": query.text[:100],
            "per_page": max(3, query.per_page),
            "safesearch": "true",
        }
        lic = known("pixabay")
        out: list[MediaCandidate] = []
        if query.kind == "video":
            data = self.http.get_json(f"{API}videos/", params=params)
            for h in data.get("hits", []):
                vids = h.get("videos") or {}
                best = next((vids[k] for k in ("large", "medium", "small") if (vids.get(k) or {}).get("url")), None)
                if not best:
                    continue
                prev = next((vids[k] for k in ("tiny", "small") if (vids.get(k) or {}).get("url")), best)
                out.append(
                    MediaCandidate(
                        provider=self.name,
                        provider_asset_id=str(h["id"]),
                        kind="video",
                        title=(h.get("tags") or f"Pixabay video {h['id']}").capitalize(),
                        tags=[t.strip() for t in (h.get("tags") or "").split(",") if t.strip()],
                        creator=h.get("user"),
                        creator_url=_user_url(h),
                        page_url=h.get("pageURL"),
                        thumbnail_url=best.get("thumbnail") or prev.get("thumbnail"),
                        preview_url=prev.get("url"),
                        download_url=best["url"],
                        width=best.get("width"),
                        height=best.get("height"),
                        duration_s=h.get("duration"),
                        file_format=ext_of(best["url"], "mp4"),
                        license=lic,
                    )
                )
        else:
            params["image_type"] = "photo"
            params["orientation"] = "horizontal"
            data = self.http.get_json(API, params=params)
            for h in data.get("hits", []):
                url = h.get("largeImageURL") or h.get("webformatURL")
                if not url:
                    continue
                out.append(
                    MediaCandidate(
                        provider=self.name,
                        provider_asset_id=str(h["id"]),
                        kind="image",
                        title=(h.get("tags") or f"Pixabay image {h['id']}").capitalize(),
                        tags=[t.strip() for t in (h.get("tags") or "").split(",") if t.strip()],
                        creator=h.get("user"),
                        creator_url=_user_url(h),
                        page_url=h.get("pageURL"),
                        thumbnail_url=h.get("webformatURL") or h.get("previewURL"),
                        preview_url=h.get("webformatURL"),
                        download_url=url,
                        width=h.get("imageWidth"),
                        height=h.get("imageHeight"),
                        file_format=ext_of(url, "jpg"),
                        license=lic,
                    )
                )
        return out


def _user_url(h: dict) -> str | None:
    if h.get("user") and h.get("user_id"):
        return f"https://pixabay.com/users/{h['user']}-{h['user_id']}/"
    return None
