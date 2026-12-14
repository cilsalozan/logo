"""Provider contract.

A provider turns a text query into :class:`MediaCandidate` objects with complete license metadata. It never
downloads full media during search (only the caller fetches small thumbnails), and it only uses the official
API of the service, within its documented limits.
"""

from __future__ import annotations

import html
import re
from abc import ABC, abstractmethod
from typing import ClassVar, Literal

from pydantic import BaseModel, Field

from documentary_studio.media.licenses import LicenseInfo
from documentary_studio.research.http import HttpClient

MediaKind = Literal["video", "image"]


class MediaQuery(BaseModel):
    text: str
    kind: MediaKind = "video"
    per_page: int = Field(default=10, ge=1, le=50)


class MediaCandidate(BaseModel):
    provider: str
    provider_asset_id: str
    kind: MediaKind
    title: str = ""
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    creator: str | None = None
    creator_url: str | None = None
    page_url: str | None = None
    thumbnail_url: str | None = None
    preview_url: str | None = None  # small streamable version for previewing (no download)
    download_url: str | None = None  # may need :meth:`MediaProvider.resolve_download` first
    width: int | None = None
    height: int | None = None
    duration_s: float | None = None
    file_format: str | None = None
    license: LicenseInfo
    query: str = ""  # filled by the discovery engine

    @property
    def key(self) -> tuple[str, str]:
        return (self.provider, self.provider_asset_id)


class MediaProvider(ABC):
    name: ClassVar[str]
    display_name: ClassVar[str]
    needs_key: ClassVar[bool] = False
    key_help: ClassVar[str] = ""
    kinds: ClassVar[tuple[MediaKind, ...]] = ("video", "image")
    terms_note: ClassVar[str] = ""

    def __init__(self, http: HttpClient, api_key: str | None = None) -> None:
        self.http = http
        self.api_key = api_key

    @property
    def available(self) -> bool:
        return not self.needs_key or bool(self.api_key)

    @abstractmethod
    def search(self, query: MediaQuery) -> list[MediaCandidate]: ...

    def resolve_download(self, url: str) -> str:
        """Turn the stored ``download_url`` into a direct file URL. Default: already direct."""
        return url


_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", value))).strip()


def ext_of(url: str | None, default: str | None = None) -> str | None:
    if not url:
        return default
    m = re.search(r"\.([A-Za-z0-9]{2,5})(?:$|[?#])", url)
    return m.group(1).lower() if m else default
