"""Resumable downloads (spec §8: "resume interrupted downloads").

Data is written to ``<dest>.part``; an interrupted transfer continues with an HTTP Range request. The final
file only appears (atomic rename) when complete, and its SHA-256 is returned. Responses that look like a web
page (login walls, error pages) are rejected instead of being saved as media.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from documentary_studio.research.http import FetchError, HttpClient

log = logging.getLogger(__name__)

MAX_DOWNLOAD = 8 * 1024**3
CHUNK = 256 * 1024


class DownloadCancelled(Exception):
    pass


Progress = Callable[[int, int | None], None]


def download_file(
    http: HttpClient,
    url: str,
    dest: Path,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
    retries: int = 4,
    backoff: float = 1.5,
) -> tuple[int, str]:
    """Download ``url`` to ``dest``. Returns (size, sha256). Keeps ``.part`` on failure so it can resume."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    attempt = 0
    while True:
        try:
            _transfer(http, url, part, progress, cancel)
            break
        except DownloadCancelled:
            raise
        except FetchError:
            raise
        except (httpx.HTTPError, OSError) as exc:
            attempt += 1
            if attempt > retries:
                raise FetchError(f"Download failed after {retries} retries: {exc}") from exc
            wait = backoff * (2 ** (attempt - 1))
            log.info("Download interrupted (%s); retry %d in %.1fs", exc, attempt, wait)
            if cancel is not None and cancel.wait(wait):
                raise DownloadCancelled() from exc
            if cancel is None:
                time.sleep(wait)
    sha = hashlib.sha256()
    with part.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            sha.update(block)
    size = part.stat().st_size
    os.replace(part, dest)
    return size, sha.hexdigest()


def _transfer(http: HttpClient, url: str, part: Path, progress: Progress | None, cancel) -> None:
    have = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else None
    with http.stream(url, headers=headers) as r:
        if r.status_code == 416 and have:
            return  # already complete
        if r.status_code in (401, 402, 403):
            raise FetchError(f"The server refused the download (HTTP {r.status_code}).")
        if r.status_code == 404:
            raise FetchError("The file is no longer available at the source (HTTP 404).")
        if r.status_code >= 500:
            raise httpx.HTTPError(f"server error {r.status_code}")
        if r.status_code >= 400:
            raise FetchError(f"Download failed (HTTP {r.status_code}).")
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype in ("text/html", "application/xhtml+xml"):
            raise FetchError("The server returned a web page instead of a media file; download it manually.")
        if r.status_code == 206 and have:
            mode, done = "ab", have
            total = _total_from_range(r.headers.get("content-range"))
        else:
            mode, done = "wb", 0  # server ignored the range: start over
            cl = r.headers.get("content-length")
            total = int(cl) if cl and cl.isdigit() else None
        if total and total > MAX_DOWNLOAD:
            raise FetchError("The file is larger than 8 GB; download it manually if you really need it.")
        with part.open(mode) as fh:
            for chunk in r.iter_bytes(CHUNK):
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled()
                fh.write(chunk)
                done += len(chunk)
                if done > MAX_DOWNLOAD:
                    raise FetchError("The file is larger than 8 GB.")
                if progress:
                    progress(done, total)
        if total and done < total:
            raise httpx.HTTPError(f"connection closed early ({done}/{total} bytes)")


def _total_from_range(value: str | None) -> int | None:
    # "bytes 100-199/200"
    if value and "/" in value:
        tail = value.rsplit("/", 1)[1]
        return int(tail) if tail.isdigit() else None
    return None
