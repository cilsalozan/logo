"""Wikipedia via the official MediaWiki Action API (no key needed). Content is CC BY-SA; we store the URL
and revision date for citation. Wikipedia is treated as a starting point (encyclopedia), not a primary source."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from documentary_studio.research.http import FetchError, HttpClient


@dataclass
class WikiSearchResult:
    title: str
    snippet: str
    url: str


@dataclass
class WikiArticle:
    title: str
    url: str
    text: str
    last_revised: datetime | None
    lang: str


def _api(lang: str) -> str:
    if not re.fullmatch(r"[a-z]{2,3}", lang):
        raise FetchError(f"Unsupported Wikipedia language code: {lang}")
    return f"https://{lang}.wikipedia.org/w/api.php"


def search(http: HttpClient, query: str, lang: str = "en", limit: int = 10) -> list[WikiSearchResult]:
    data = http.get_json(
        _api(lang),
        {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "format": "json",
            "formatversion": 2,
        },
    )
    results = []
    for item in data.get("query", {}).get("search", []):
        title = item["title"]
        snippet = re.sub(r"<[^>]+>", "", item.get("snippet", ""))
        results.append(WikiSearchResult(title, snippet, f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}"))
    return results


def fetch_article(http: HttpClient, title: str, lang: str = "en") -> WikiArticle:
    data = http.get_json(
        _api(lang),
        {
            "action": "query",
            "prop": "extracts|revisions|info",
            "explaintext": 1,
            "exsectionformat": "plain",
            "rvprop": "timestamp",
            "inprop": "url",
            "titles": title,
            "redirects": 1,
            "format": "json",
            "formatversion": 2,
        },
    )
    pages = data.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing"):
        raise FetchError(f"Wikipedia article '{title}' was not found.")
    page = pages[0]
    revised = None
    revs = page.get("revisions") or []
    if revs and revs[0].get("timestamp"):
        revised = datetime.strptime(revs[0]["timestamp"], "%Y-%m-%dT%H:%M:%SZ")
    text = page.get("extract", "")
    # Drop trailing reference-only sections.
    text = re.split(r"\n\s*(References|See also|External links|Kaynakça|Ayrıca bakınız|Dış bağlantılar)\s*\n", text)[0]
    return WikiArticle(
        page["title"],
        page.get("fullurl") or f"https://{lang}.wikipedia.org/wiki/{page['title']}",
        text.strip(),
        revised,
        lang,
    )
