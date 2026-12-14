"""Media source providers. Each one uses an official, documented API and returns license metadata."""

from documentary_studio.media.providers.base import MediaCandidate, MediaProvider, MediaQuery
from documentary_studio.media.providers.internet_archive import InternetArchiveProvider
from documentary_studio.media.providers.nasa import NasaProvider
from documentary_studio.media.providers.pexels import PexelsProvider
from documentary_studio.media.providers.pixabay import PixabayProvider
from documentary_studio.media.providers.wikimedia import WikimediaProvider

ALL_PROVIDERS: dict[str, type[MediaProvider]] = {
    p.name: p for p in (PexelsProvider, PixabayProvider, WikimediaProvider, NasaProvider, InternetArchiveProvider)
}

__all__ = ["ALL_PROVIDERS", "MediaCandidate", "MediaProvider", "MediaQuery"]
