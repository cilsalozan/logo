"""Polite HTTP access for research: identifies itself, respects robots.txt, limits size, never bypasses access
controls (no login walls, no paywall circumvention, no CAPTCHA handling)."""

from __future__ import annotations

import logging
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from documentary_studio import __version__
from documentary_studio.core.errors import DocumentaryStudioError

log = logging.getLogger(__name__)

MAX_BYTES = 8 * 1024 * 1024
BASE_UA = f"DocumentaryStudio/{__version__}"


def user_agent(contact: str | None) -> str:
    """Wikimedia's User-Agent policy: ``name/version (contact) library/version``; contact = e-mail or URL."""
    who = f"{contact}; " if contact else ""
    return f"{BASE_UA} ({who}local documentary research tool) httpx/{httpx.__version__}"


def is_wikipedia_refusal(exc: BaseException) -> bool:
    return "Wikipedia refused the request" in str(exc)


class FetchError(DocumentaryStudioError):
    pass


# Services that need a personal API key; a refusal from them usually means the key is wrong.
KEY_HOSTS = {"api.pexels.com", "pixabay.com"}


def _status_message(host: str, code: int) -> str:
    if (code == 401 or code == 403) and host in KEY_HOSTS:
        return f"{host} refused the request (HTTP {code}). Check the API key in Settings."
    if code == 403 and host.endswith("wikipedia.org"):
        return (
            "Wikipedia refused the request (HTTP 403). Wikipedia needs no API key, but it asks apps to identify "
            "themselves: enter your e-mail address in Settings → 'Web research contact' and try again."
        )
    if code == 401 or code == 403:
        return (
            f"{host} refused automated access (HTTP {code}). This is the website's choice, not an API key problem: "
            "add the source manually and paste the relevant text."
        )
    if code == 429:
        return f"{host} rate limit reached (HTTP 429). Wait a few minutes and try again."
    return f"{host} returned HTTP {code}."


class HttpClient:
    def __init__(self, contact: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        ua = user_agent(contact)
        self.user_agent = ua
        self._client = httpx.Client(
            headers={"User-Agent": ua, "Accept-Language": "en,tr;q=0.8"},
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=True,
            transport=transport,
        )
        self._robots: dict[str, RobotFileParser | None] = {}

    def close(self) -> None:
        self._client.close()

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None) -> dict:
        try:
            r = self._client.get(url, params=params, headers=headers)
            r.raise_for_status()
            return r.json()
        except httpx.HTTPStatusError as exc:
            raise FetchError(_status_message(urlsplit(url).netloc, exc.response.status_code)) from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"Could not reach {urlsplit(url).netloc}: {exc}") from exc
        except ValueError as exc:
            raise FetchError(f"{urlsplit(url).netloc} returned an invalid response.") from exc

    def get_bytes(self, url: str, max_bytes: int = 4 * 1024 * 1024) -> bytes:
        """Small binary download (thumbnails, manifests). Raises FetchError."""
        host = urlsplit(url).netloc
        try:
            with self._client.stream("GET", url) as r:
                if r.status_code >= 400:
                    raise FetchError(_status_message(host, r.status_code))
                data = bytearray()
                for chunk in r.iter_bytes():
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise FetchError(f"Response from {host} is larger than expected.")
                return bytes(data)
        except httpx.HTTPError as exc:
            raise FetchError(f"Could not reach {host}: {exc}") from exc

    def stream(self, url: str, headers: dict | None = None):
        """Raw streaming GET for large downloads (caller handles status codes)."""
        return self._client.stream("GET", url, headers=headers)

    def allowed_by_robots(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser: RobotFileParser | None = RobotFileParser()
            try:
                r = self._client.get(f"{origin}/robots.txt")
                if r.status_code >= 400:
                    parser = None  # no robots.txt → allowed
                else:
                    parser.parse(r.text.splitlines())
            except httpx.HTTPError:
                parser = None
            self._robots[origin] = parser
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(self.user_agent, url)

    def fetch_page(self, url: str) -> tuple[str, str, str]:
        """Return (final_url, content_type, text). Raises FetchError with a readable message."""
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise FetchError("Please enter a full web address starting with http:// or https://")
        if not self.allowed_by_robots(url):
            raise FetchError(
                f"{parts.netloc} does not allow automated access to this page (robots.txt). "
                "Add the source manually and paste the relevant text instead."
            )
        try:
            with self._client.stream("GET", url) as r:
                if r.status_code in (401, 402, 403):
                    raise FetchError(
                        f"{parts.netloc} refused access (HTTP {r.status_code}); the page may require a login or "
                        "subscription. Add it manually instead."
                    )
                r.raise_for_status()
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if ctype not in ("text/html", "application/xhtml+xml", "text/plain", ""):
                    raise FetchError(f"Unsupported content type '{ctype}'. Only web pages can be imported for now.")
                chunks, size = [], 0
                for chunk in r.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise FetchError("The page is too large to import (over 8 MB).")
                    chunks.append(chunk)
                encoding = r.encoding or "utf-8"
                return str(r.url), ctype, b"".join(chunks).decode(encoding, errors="replace")
        except httpx.HTTPStatusError as exc:
            raise FetchError(f"{parts.netloc} returned HTTP {exc.response.status_code}.") from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"Could not reach {parts.netloc}: {exc}") from exc
