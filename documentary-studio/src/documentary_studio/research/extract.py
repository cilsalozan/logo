"""Turn HTML into readable text + citation metadata, and find fact candidates without AI."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit

_SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "button", "iframe"}
_BLOCK = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "figcaption", "td", "dd", "pre", "div", "section", "br"}


@dataclass
class ExtractedPage:
    url: str
    title: str = ""
    text: str = ""
    author: str | None = None
    publisher: str | None = None
    published_at: datetime | None = None
    description: str | None = None
    meta: dict[str, str] = field(default_factory=dict)


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_title = False
        self.title = ""
        self.meta: dict[str, str] = {}
        self.blocks: list[str] = []
        self.current: list[str] = []

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.current)).strip()
        if text:
            self.blocks.append(text)
        self.current = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"].strip())
            return
        if tag == "title":
            self.in_title = True
        if tag in _SKIP:
            self.skip_depth += 1
        if tag in _BLOCK:
            self._flush()

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in _SKIP and self.skip_depth:
            self.skip_depth -= 1
        if tag in _BLOCK:
            self._flush()

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip_depth:
            self.current.append(data)


def parse_date(value: str | None) -> datetime | None:
    """Parse common metadata date formats; returns naive UTC-less datetime or None."""
    if not value:
        return None
    v = value.strip()
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None)
    except ValueError:
        pass
    m = re.match(r"(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?", v)
    if m:
        try:
            return datetime(int(m[1]), int(m[2]), int(m[3] or 1))
        except ValueError:
            return None
    return None


def extract_html(url: str, html: str) -> ExtractedPage:
    p = _Parser()
    p.feed(html)
    p.close()
    p._flush()
    meta = p.meta
    # Keep blocks that look like prose; drop short menu-like fragments.
    blocks = [b for b in p.blocks if len(b) >= 40 or b.endswith((".", "?", "!", ":"))]
    seen: set[str] = set()
    unique = []
    for b in blocks:
        if b not in seen:
            seen.add(b)
            unique.append(b)
    title = meta.get("og:title") or meta.get("citation_title") or re.sub(r"\s+", " ", p.title).strip()
    published = None
    for key in (
        "article:published_time",
        "citation_publication_date",
        "citation_date",
        "dc.date",
        "datepublished",
        "date",
        "pubdate",
        "article:modified_time",
    ):
        published = parse_date(meta.get(key))
        if published:
            break
    return ExtractedPage(
        url=url,
        title=title,
        text="\n\n".join(unique),
        author=meta.get("author") or meta.get("citation_author") or meta.get("article:author"),
        publisher=meta.get("og:site_name") or meta.get("citation_publisher") or urlsplit(url).netloc,
        published_at=published,
        description=meta.get("description") or meta.get("og:description"),
        meta=meta,
    )


# ------------------------------------------------------------------------------------- source classification

_NEWS = {
    "reuters.com",
    "apnews.com",
    "bbc.co.uk",
    "bbc.com",
    "nytimes.com",
    "theguardian.com",
    "washingtonpost.com",
    "npr.org",
    "aljazeera.com",
    "dw.com",
    "trthaber.com",
    "aa.com.tr",
    "spiegel.de",
    "lemonde.fr",
    "elpais.com",
    "economist.com",
    "ft.com",
    "wsj.com",
    "bloomberg.com",
    "cnn.com",
}
_SCIENCE = {
    "nature.com",
    "science.org",
    "sciencedirect.com",
    "springer.com",
    "arxiv.org",
    "pubmed.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov",
    "plos.org",
    "wiley.com",
    "jstor.org",
    "doi.org",
    "agu.org",
    "iop.org",
}
_OFFICIAL = {
    "nasa.gov",
    "esa.int",
    "who.int",
    "un.org",
    "europa.eu",
    "noaa.gov",
    "jaxa.jp",
    "cern.ch",
    "tubitak.gov.tr",
    "tuik.gov.tr",
}
_MUSEUM = {"si.edu", "britishmuseum.org", "metmuseum.org", "louvre.fr", "smithsonianmag.com", "nhm.ac.uk"}
_ENCYCLOPEDIA = {"wikipedia.org", "britannica.com", "wikidata.org"}

SOURCE_TYPE_RELIABILITY = {
    "official": 5,
    "scientific": 5,
    "government": 5,
    "museum": 4,
    "news": 4,
    "encyclopedia": 3,
    "other": 2,
}


def _matches(host: str, domains: set[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify_source(url: str) -> str:
    host = urlsplit(url).netloc.lower().split(":")[0].removeprefix("www.")
    if _matches(host, _OFFICIAL):
        return "official"
    if _matches(host, _SCIENCE):
        return "scientific"
    if host.endswith((".gov", ".mil", ".gov.tr", ".gov.uk", ".gouv.fr", ".bund.de")) or ".gov." in host:
        return "government"
    if _matches(host, _MUSEUM) or "museum" in host:
        return "museum"
    if _matches(host, _NEWS):
        return "news"
    if _matches(host, _ENCYCLOPEDIA):
        return "encyclopedia"
    if host.endswith((".edu", ".ac.uk", ".edu.tr")):
        return "scientific"
    return "other"


# ------------------------------------------------------------------------------------- fact candidates

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÇĞİÖŞÜ0-9\"“(])")
_MONTHS = (
    "january|february|march|april|may|june|july|august|september|october|november|december|"
    "ocak|şubat|mart|nisan|mayıs|haziran|temmuz|ağustos|eylül|ekim|kasım|aralık"
)
_DATE_RE = re.compile(rf"\b(1[0-9]{{3}}|20[0-9]{{2}})\b|\b\d{{1,2}}\s+({_MONTHS})\b|\b({_MONTHS})\s+\d{{1,2}}\b", re.I)
_NUM_RE = re.compile(
    r"\b\d[\d,.]*\s*(%|percent|km|kilometers|miles|meters|m|kg|tons|tonnes|million|billion|"
    r"thousand|people|astronauts|days|years|hours|minutes|seconds|kişi|milyon|milyar|yıl|gün)\b",
    re.I,
)


def split_sentences(text: str) -> list[str]:
    out = []
    for para in re.split(r"\n\s*\n", text):
        para = re.sub(r"\s+", " ", para).strip()
        if para:
            out.extend(s.strip() for s in _SENT_SPLIT.split(para) if s.strip())
    return out


def heuristic_fact_candidates(text: str, limit: int = 40) -> list[dict]:
    """Sentences that contain dates or quantities: likely factual statements worth reviewing.

    These are *candidates*, never auto-approved. The excerpt is the sentence itself, so provenance is exact.
    """
    out: list[dict] = []
    for s in split_sentences(text):
        if not 40 <= len(s) <= 400 or s.endswith("?"):
            continue
        has_date = bool(_DATE_RE.search(s))
        has_num = bool(_NUM_RE.search(s))
        if not (has_date or has_num):
            continue
        year = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", s)
        out.append(
            {
                "kind": "date" if has_date else "figure",
                "text": s,
                "excerpt": s,
                "event_date": year.group(1) if year else None,
            }
        )
        if len(out) >= limit:
            break
    return out


def normalize_for_match(s: str) -> str:
    s = s.replace("’", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().casefold()


def excerpt_in_text(excerpt: str, text: str) -> bool:
    e = normalize_for_match(excerpt)
    return len(e) >= 15 and e in normalize_for_match(text)
