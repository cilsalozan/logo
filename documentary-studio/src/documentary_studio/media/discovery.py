"""Query building and candidate ranking (spec §8). Pure functions, no I/O — easy to test and tune.

Ranking is transparent: every candidate gets a score in [0, 1] from
* text relevance — overlap between the scene's keywords/visual description/narration and the candidate's
  title, description and tags (keywords weigh most);
* consensus — found by several different queries;
* technical fit — resolution (≥1080p best) and, for video, clip length (≥ 5 s preferred);
* license — green > amber (red candidates are never suggested; they are counted and reported instead);
* diversity — repeated creators/providers are slightly penalised so the user gets real alternatives.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from documentary_studio.media.providers.base import MediaCandidate, MediaKind
from documentary_studio.script.text import extract_keywords

_STOP = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "over",
    "under",
    "of",
    "a",
    "an",
    "in",
    "on",
    "at",
    "to",
    "by",
    "its",
    "their",
    "his",
    "her",
    "was",
    "were",
    "are",
    "is",
    "be",
    "as",
    "or",
    "shot",
    "footage",
    "video",
    "image",
    "photo",
    "clip",
    "scene",
    "showing",
    "shows",
    "view",
    "close",
    "archival",
    "stock",
    "b-roll",
    "broll",
    "ve",
    "bir",
    "ile",
    "olan",
    "gibi",
    "için",
    "çekim",
    "görüntü",
}

MIN_RELEVANCE = 0.12  # below this a scene is flagged for manual attention


@dataclass
class SceneSearchInput:
    title: str
    narration: str
    visual_description: str
    keywords: list[str]
    footage_types: list[str]
    target_duration_s: float = 0.0


@dataclass
class QueryPlan:
    queries: list[str]
    kinds: list[MediaKind]
    terms: dict[str, float] = field(default_factory=dict)  # weighted relevance vocabulary


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]{3,}", (text or "").casefold()) if w not in _STOP]


def preferred_kinds(footage_types: list[str]) -> list[MediaKind]:
    blob = " ".join(footage_types).lower()
    wants_img = any(w in blob for w in ("photo", "image", "still", "picture", "map", "fotoğraf", "resim"))
    wants_vid = any(
        w in blob
        for w in (
            "video",
            "footage",
            "clip",
            "b-roll",
            "broll",
            "aerial",
            "drone",
            "time-lapse",
            "timelapse",
            "launch",
            "video",
        )
    )
    if wants_img and not wants_vid:
        return ["image", "video"]
    return ["video", "image"]


def build_queries(scene: SceneSearchInput, extra: list[str] | None = None, limit: int = 6) -> QueryPlan:
    """Search phrases in priority order: AI/English suggestions, user keywords, visual-description items,
    keywords extracted from narration. Deduplicated (case- and word-order-insensitive)."""
    candidates: list[str] = []
    candidates += [q for q in (extra or []) if q]
    candidates += scene.keywords
    for part in re.split(r"[;\n•]|,(?![^()]*\))", scene.visual_description or ""):
        part = re.sub(r"\b(archival|stock|b-roll|footage|video|shot|shots|of)\b", " ", part, flags=re.I)
        part = re.sub(r"\s+", " ", part).strip(" .-")
        if len(part) >= 3:
            candidates.append(part)
    candidates += extract_keywords(f"{scene.title}. {scene.narration}", limit=6)
    seen: set[frozenset[str]] = set()
    queries: list[str] = []
    for q in candidates:
        q = re.sub(r"\s+", " ", q).strip()
        sig = frozenset(tokens(q))
        if not sig or sig in seen or len(q) > 80:
            continue
        seen.add(sig)
        queries.append(q)
        if len(queries) >= limit:
            break

    terms: dict[str, float] = defaultdict(float)
    for q in (extra or []) + scene.keywords:
        for t in tokens(q):
            terms[t] = max(terms[t], 3.0)
    for t in tokens(scene.visual_description):
        terms[t] = max(terms[t], 2.0)
    for t in tokens(scene.title):
        terms[t] = max(terms[t], 1.5)
    for t, n in Counter(tokens(scene.narration)).items():
        terms[t] = max(terms[t], min(1.0, 0.5 + 0.25 * n))
    return QueryPlan(queries, preferred_kinds(scene.footage_types), dict(terms))


def relevance(c: MediaCandidate, terms: dict[str, float]) -> float:
    if not terms:
        return 0.0
    words = set(tokens(f"{c.title} {c.description} {' '.join(c.tags)}"))
    if not words:
        return 0.0
    hit = sum(w for t, w in terms.items() if t in words or _stem_hit(t, words))
    # normalise by the strongest ~4 terms: matching a handful of important words is a good result
    top = sum(sorted(terms.values(), reverse=True)[:4])
    return min(1.0, hit / top) if top else 0.0


def _stem_hit(term: str, words: set[str]) -> bool:
    if len(term) < 5:
        return False
    stem = term[:5]
    return any(w.startswith(stem) for w in words)


def technical_fit(c: MediaCandidate, target_duration_s: float) -> float:
    w = c.width or 0
    res = 1.0 if w >= 1920 else 0.8 if w >= 1280 else 0.5 if w >= 640 else 0.3 if w else 0.5
    if c.kind != "video":
        return res
    d = c.duration_s
    if d is None:
        dur = 0.6
    elif d < 3:
        dur = 0.2
    elif d < 5:
        dur = 0.6
    else:
        dur = 1.0 if target_duration_s <= 0 or d >= min(target_duration_s, 10) else 0.8
    return 0.5 * res + 0.5 * dur


_LICENSE_SCORE = {"green": 1.0, "amber": 0.6, "red": 0.0}


@dataclass
class Ranked:
    candidate: MediaCandidate
    score: float
    relevance: float
    queries: list[str]


@dataclass
class RankResult:
    ranked: list[Ranked]
    excluded_red: int = 0


def rank(
    results: list[MediaCandidate],
    plan: QueryPlan,
    target_duration_s: float = 0.0,
    exclude: set[tuple[str, str]] | None = None,
) -> RankResult:
    """Merge results from all queries/providers, drop excluded/red ones and order by score."""
    merged: dict[tuple[str, str], MediaCandidate] = {}
    found_by: dict[tuple[str, str], list[str]] = defaultdict(list)
    by_url: dict[str, tuple[str, str]] = {}
    red = 0
    for c in results:
        if exclude and c.key in exclude:
            continue
        if c.license.risk == "red":
            red += 1
            continue
        key = by_url.get(c.download_url or "", c.key) if c.download_url else c.key
        if key not in merged:
            merged[key] = c
            if c.download_url:
                by_url[c.download_url] = key
        if c.query and c.query not in found_by[key]:
            found_by[key].append(c.query)
    pref = plan.kinds[0] if plan.kinds else "video"
    scored: list[Ranked] = []
    for key, c in merged.items():
        rel = relevance(c, plan.terms)
        consensus = min(1.0, (len(found_by[key]) - 1) / 2)
        kind_bonus = 1.0 if c.kind == pref else 0.6
        score = (
            0.55 * rel
            + 0.10 * consensus
            + 0.15 * technical_fit(c, target_duration_s)
            + 0.10 * _LICENSE_SCORE[c.license.risk]
            + 0.10 * kind_bonus
        )
        scored.append(Ranked(c, score, rel, found_by[key] or [c.query]))
    scored.sort(key=lambda r: r.score, reverse=True)
    # diversity: penalise repeats of the same creator / provider
    seen_creator: Counter[str] = Counter()
    seen_provider: Counter[str] = Counter()
    for r in scored:
        cr = (r.candidate.creator or "").lower()
        if cr:
            r.score *= 0.88 ** seen_creator[cr]
            seen_creator[cr] += 1
        r.score *= 0.97 ** seen_provider[r.candidate.provider]
        seen_provider[r.candidate.provider] += 1
    scored.sort(key=lambda r: r.score, reverse=True)
    return RankResult(scored, red)
