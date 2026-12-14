"""Fake responses for the media provider APIs and a CDN that supports HTTP Range (no network in tests)."""

from __future__ import annotations

import subprocess
from functools import cache
from pathlib import Path

import httpx

VIDEO_URL = "https://cdn.example/moon_aerial.mp4"
SAME_THUMB = "https://thumbs.example/same.jpg"


@cache
def sample_mp4() -> bytes:
    out = Path(__file__).parent / ".cache_sample.mp4"
    if not out.exists():
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=d=6:s=320x180:r=25",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(out),
            ],
            check=True,
        )
    return out.read_bytes()


@cache
def sample_jpg() -> bytes:
    out = Path(__file__).parent / ".cache_sample.jpg"
    if not out.exists():
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=s=320x180",
                "-frames:v",
                "1",
                str(out),
            ],
            check=True,
        )
    return out.read_bytes()


PEXELS_VIDEOS = {
    "videos": [
        {
            "id": 101,
            "width": 1920,
            "height": 1080,
            "duration": 14,
            "url": "https://www.pexels.com/video/aerial-view-of-the-moon-surface-101/",
            "image": "https://thumbs.example/p101.jpg",
            "user": {"name": "Ann Lens", "url": "https://www.pexels.com/@ann"},
            "video_files": [
                {"quality": "hd", "file_type": "video/mp4", "width": 1920, "height": 1080, "link": VIDEO_URL},
                {
                    "quality": "uhd",
                    "file_type": "video/mp4",
                    "width": 3840,
                    "height": 2160,
                    "link": "https://cdn.example/4k.mp4",
                },
                {
                    "quality": "sd",
                    "file_type": "video/mp4",
                    "width": 640,
                    "height": 360,
                    "link": "https://cdn.example/sd.mp4",
                },
            ],
        },
        {
            "id": 102,
            "width": 1280,
            "height": 720,
            "duration": 8,
            "url": "https://www.pexels.com/video/rocket-launch-at-night-102/",
            "image": "https://thumbs.example/p102.jpg",
            "user": {"name": "Ann Lens", "url": "https://www.pexels.com/@ann"},
            "video_files": [
                {
                    "quality": "hd",
                    "file_type": "video/mp4",
                    "width": 1280,
                    "height": 720,
                    "link": "https://cdn.example/rocket.mp4",
                }
            ],
        },
        {
            "id": 103,
            "width": 1920,
            "height": 1080,
            "duration": 20,
            "url": "https://www.pexels.com/video/people-eating-pasta-in-a-restaurant-103/",
            "image": "https://thumbs.example/p103.jpg",
            "user": {"name": "Chef Cam", "url": "https://www.pexels.com/@chef"},
            "video_files": [
                {
                    "quality": "hd",
                    "file_type": "video/mp4",
                    "width": 1920,
                    "height": 1080,
                    "link": "https://cdn.example/pasta.mp4",
                }
            ],
        },
    ]
}

PEXELS_PHOTOS = {
    "photos": [
        {
            "id": 201,
            "width": 4000,
            "height": 3000,
            "url": "https://www.pexels.com/photo/full-moon-201/",
            "photographer": "Night Sky",
            "photographer_url": "https://www.pexels.com/@night",
            "alt": "Full moon over the sea",
            "src": {
                "original": "https://cdn.example/moon.jpeg",
                "large2x": "https://cdn.example/moon_l.jpeg",
                "large": "https://cdn.example/moon_m.jpeg",
                "medium": "https://thumbs.example/p201.jpg",
            },
        }
    ]
}

PIXABAY_VIDEOS = {
    "hits": [
        {
            "id": 301,
            "pageURL": "https://pixabay.com/videos/moon-crater-301/",
            "tags": "moon, crater, lunar surface",
            "duration": 12,
            "user": "spacefan",
            "user_id": 9,
            "videos": {
                "large": {
                    "url": "https://cdn.example/px301.mp4",
                    "width": 1920,
                    "height": 1080,
                    "thumbnail": "https://thumbs.example/px301.jpg",
                },
                "tiny": {
                    "url": "https://cdn.example/px301_tiny.mp4",
                    "width": 640,
                    "height": 360,
                    "thumbnail": "https://thumbs.example/px301t.jpg",
                },
            },
        },
        {
            # same clip re-uploaded: identical thumbnail → perceptual duplicate of 302b
            "id": 302,
            "pageURL": "https://pixabay.com/videos/moon-landing-302/",
            "tags": "moon, landing, apollo",
            "duration": 9,
            "user": "uploaderA",
            "user_id": 10,
            "videos": {
                "large": {
                    "url": "https://cdn.example/px302.mp4",
                    "width": 1920,
                    "height": 1080,
                    "thumbnail": SAME_THUMB,
                }
            },
        },
    ]
}

PIXABAY_IMAGES = {"hits": []}

WIKI_MEDIA = {
    "query": {
        "pages": [
            {
                "pageid": 401,
                "index": 1,
                "title": "File:Apollo 11 lunar module ascent.webm",
                "imageinfo": [
                    {
                        "url": "https://upload.example/Apollo11.webm",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Apollo_11.webm",
                        "thumburl": SAME_THUMB,
                        "width": 1280,
                        "height": 720,
                        "mime": "video/webm",
                        "mediatype": "VIDEO",
                        "extmetadata": {
                            "LicenseShortName": {"value": "CC BY-SA 4.0"},
                            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"},
                            "Artist": {"value": "<a href='//x'>Jane Doe</a>"},
                            "ImageDescription": {"value": "Apollo 11 lunar module on the Moon"},
                        },
                    }
                ],
            },
            {
                "pageid": 402,
                "index": 2,
                "title": "File:Moon rocket documentary clip.webm",
                "imageinfo": [
                    {
                        "url": "https://upload.example/nc.webm",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:nc.webm",
                        "thumburl": "https://thumbs.example/w402.jpg",
                        "width": 1920,
                        "height": 1080,
                        "mime": "video/webm",
                        "mediatype": "VIDEO",
                        "extmetadata": {"LicenseShortName": {"value": "CC BY-NC 2.0"}},
                    }
                ],
            },
        ]
    }
}

NASA_SEARCH = {
    "collection": {
        "items": [
            {
                "href": "https://images-assets.nasa.gov/video/A11/collection.json",
                "data": [
                    {
                        "nasa_id": "A11",
                        "title": "Apollo 11 Moon landing",
                        "description": "Apollo 11 lunar module lands on the Moon surface.",
                        "keywords": ["Apollo", "Moon"],
                        "center": "JSC",
                    }
                ],
                "links": [{"href": "https://thumbs.example/nasa.jpg", "render": "image"}],
            }
        ]
    }
}

NASA_MANIFEST = [
    "http://images-assets.nasa.gov/video/A11/A11~orig.mp4",
    "http://images-assets.nasa.gov/video/A11/A11~medium.mp4",
    "http://images-assets.nasa.gov/video/A11/A11~preview.mp4",
    "http://images-assets.nasa.gov/video/A11/metadata.json",
]

IA_SEARCH = {
    "response": {
        "docs": [
            {
                "identifier": "moon_film_1969",
                "title": "Moon landing newsreel",
                "creator": "Universal Newsreel",
                "licenseurl": "http://creativecommons.org/publicdomain/mark/1.0/",
                "description": "Newsreel about the Apollo Moon landing",
            },
            {"identifier": "nolicense_moon", "title": "Moon footage", "licenseurl": "http://example.com/whatever"},
        ]
    }
}

IA_META = {
    "files": [
        {"name": "moon.ogv", "source": "derivative", "size": "100"},
        {"name": "moon.mp4", "source": "derivative", "size": "200"},
        {"name": "moon_meta.xml", "source": "original"},
    ]
}


def _range_response(request: httpx.Request, body: bytes, ctype: str) -> httpx.Response:
    rng = request.headers.get("range")
    if rng and rng.startswith("bytes="):
        start = int(rng[6:].split("-")[0])
        if start >= len(body):
            return httpx.Response(416)
        return httpx.Response(
            206,
            content=body[start:],
            headers={"content-type": ctype, "content-range": f"bytes {start}-{len(body) - 1}/{len(body)}"},
        )
    return httpx.Response(200, content=body, headers={"content-type": ctype})


def media_handler(request: httpx.Request) -> httpx.Response | None:
    url = str(request.url)
    host = request.url.host
    if host == "api.pexels.com":
        if request.headers.get("authorization") != "pexels-key":
            return httpx.Response(401)
        return httpx.Response(200, json=PEXELS_VIDEOS if "/videos/" in url else PEXELS_PHOTOS)
    if host == "pixabay.com":
        if request.url.params.get("key") != "pixabay-key":
            return httpx.Response(400, text="[ERROR 400] Invalid or missing API key")
        return httpx.Response(200, json=PIXABAY_VIDEOS if "/videos/" in url else PIXABAY_IMAGES)
    if host == "commons.wikimedia.org":
        return httpx.Response(
            200, json=WIKI_MEDIA if "filetype%3Avideo" in url or "filetype:video" in url else {"query": {"pages": []}}
        )
    if host == "images-api.nasa.gov":
        return httpx.Response(200, json=NASA_SEARCH)
    if host == "images-assets.nasa.gov":
        if url.endswith("collection.json"):
            return httpx.Response(200, json=NASA_MANIFEST)
        return _range_response(request, sample_mp4(), "video/mp4")
    if host == "archive.org":
        if "advancedsearch" in url:
            return httpx.Response(200, json=IA_SEARCH)
        if "/metadata/" in url:
            return httpx.Response(200, json=IA_META)
    if host == "thumbs.example":
        if url == SAME_THUMB:
            return httpx.Response(200, content=sample_jpg(), headers={"content-type": "image/jpeg"})
        return httpx.Response(200, content=b"not-a-real-jpeg", headers={"content-type": "image/jpeg"})
    if host == "cdn.example":
        if url.endswith("login.mp4"):
            return httpx.Response(200, html="<html>Please sign in</html>")
        if url.endswith((".jpeg", ".jpg")):
            return _range_response(request, sample_jpg(), "image/jpeg")
        return _range_response(request, sample_mp4(), "video/mp4")
    return None
