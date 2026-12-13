"""Research Engine (spec §6): sources, facts with provenance, verification and contradiction checks.

Principles enforced here:
* Every fact references a stored source (DB constraint) and, when extracted automatically, a verbatim excerpt
  that is verified to exist in the stored source text. AI output that cannot be traced to the text is discarded.
* Nothing is auto-approved. The user reviews facts before they feed the script.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from documentary_studio.ai.base import ChatMessage, LLMProvider, LLMRequest
from documentary_studio.core.errors import ValidationError
from documentary_studio.core.fileutil import atomic_write_text
from documentary_studio.core.ids import utcnow
from documentary_studio.db.enums import Verification
from documentary_studio.db.project_models import ResearchItem, Source
from documentary_studio.projects.service import ProjectService
from documentary_studio.research import wikipedia
from documentary_studio.research.extract import (
    SOURCE_TYPE_RELIABILITY,
    classify_source,
    excerpt_in_text,
    extract_html,
    heuristic_fact_candidates,
)
from documentary_studio.research.http import HttpClient

log = logging.getLogger(__name__)

ItemKind = Literal["fact", "date", "quote", "claim", "figure"]
SOURCE_TYPES = ["official", "scientific", "government", "museum", "news", "encyclopedia", "other"]
CHUNK_CHARS = 24000


# ----------------------------------------------------------------------------------------------- DTOs


class SourceDTO(BaseModel):
    id: str
    url: str
    title: str
    publisher: str | None
    author: str | None
    published_at: datetime | None
    accessed_at: datetime | None
    source_type: str
    reliability: int
    origin: str
    notes: str
    has_text: bool
    item_count: int = 0


class SourceCreate(BaseModel):
    url: str = Field(min_length=4, max_length=2000)
    title: str = Field(default="", max_length=1000)
    publisher: str | None = None
    author: str | None = None
    published_at: datetime | None = None
    source_type: str | None = None
    notes: str = ""
    text: str | None = None  # pasted or fetched content to keep as the source snapshot


class ItemDTO(BaseModel):
    id: str
    source_id: str
    source_title: str = ""
    kind: str
    text: str
    excerpt: str | None
    event_date: str | None
    verification: str
    contradicts_item_id: str | None
    approved: bool


class ItemCreate(BaseModel):
    source_id: str
    kind: ItemKind = "fact"
    text: str = Field(min_length=3, max_length=5000)
    excerpt: str | None = None
    event_date: str | None = Field(default=None, max_length=32)
    verification: Verification = Verification.SINGLE_SOURCE
    approved: bool = False


class ItemUpdate(BaseModel):
    kind: ItemKind | None = None
    text: str | None = Field(default=None, min_length=3, max_length=5000)
    event_date: str | None = None
    verification: Verification | None = None
    approved: bool | None = None


class ExtractionResult(BaseModel):
    added: int
    discarded_unverifiable: int = 0
    duplicates: int = 0
    method: Literal["ai", "heuristic"]


class ConsistencyFinding(BaseModel):
    kind: Literal["contradiction", "corroboration"]
    item_a: str
    item_b: str
    reason: str


class ConsistencyReport(BaseModel):
    findings: list[ConsistencyFinding]
    contradictions: int
    corroborations: int


# ----------------------------------------------------------------------------------------------- service

_FACT_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["fact", "date", "quote", "claim", "figure"]},
                    "text": {"type": "string"},
                    "excerpt": {"type": "string"},
                    "event_date": {"type": ["string", "null"]},
                },
                "required": ["kind", "text", "excerpt", "event_date"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["facts"],
    "additionalProperties": False,
}

_FACT_SYSTEM = """You extract facts for a documentary research database. Work only from the SOURCE TEXT given.

For each fact relevant to the documentary topic:
- "text": one self-contained statement, in the language of the source, faithful to the source (no added detail).
- "excerpt": a passage copied character-for-character from the SOURCE TEXT that supports the statement
  (one or two sentences). Facts whose excerpt is not found verbatim in the source are rejected automatically.
- "kind": "date" for dated events, "figure" for numbers/measurements, "quote" only for words the source
  attributes to a named person (the excerpt must contain the quotation), "claim" for opinions, predictions or
  contested statements, otherwise "fact".
- "event_date": ISO date or year of the event if the statement is about a dated event, else null.

Prefer specific, verifiable statements (who, what, when, how many). Skip navigation text, captions without
content and statements unrelated to the topic. Return at most 40 facts."""


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[^\W\d_]{4,}", text.casefold())
    stop = {
        "that",
        "this",
        "with",
        "from",
        "were",
        "have",
        "been",
        "which",
        "their",
        "would",
        "about",
        "into",
        "also",
        "after",
        "before",
        "when",
        "where",
        "there",
        "they",
        "will",
        "than",
        "then",
        "more",
        "most",
        "over",
        "under",
        "between",
        "during",
        "olan",
        "olarak",
        "için",
        "daha",
        "ile",
        "gibi",
        "kadar",
    }
    return {w for w in words if w not in stop}


def _years(text: str) -> set[str]:
    return set(re.findall(r"\b(1[0-9]{3}|20[0-9]{2})\b", text))


def _chunks(text: str, size: int = CHUNK_CHARS) -> list[str]:
    paras = re.split(r"(\n\s*\n)", text)
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) > size and cur.strip():
            chunks.append(cur)
            cur = ""
        cur += p
        while len(cur) > size:  # a single huge paragraph
            chunks.append(cur[:size])
            cur = cur[size:]
    if cur.strip():
        chunks.append(cur)
    return chunks


class ResearchService:
    def __init__(self, projects: ProjectService, http_factory: Callable[[], HttpClient]) -> None:
        self.projects = projects
        self._http_factory = http_factory

    # ---------------------------------------------------------------- sources

    def list_sources(self, project_id: str) -> list[SourceDTO]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            counts = dict(
                s.execute(select(ResearchItem.source_id, func.count()).group_by(ResearchItem.source_id)).all()
            )
            rows = s.scalars(select(Source).order_by(Source.created_at)).all()
            return [self._source_dto(r, counts.get(r.id, 0)) for r in rows]

    def get_source(self, project_id: str, source_id: str) -> SourceDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            src = s.get(Source, source_id)
            if src is None:
                raise ValidationError("Source not found.")
            n = s.scalar(select(func.count()).where(ResearchItem.source_id == source_id)) or 0
            return self._source_dto(src, n)

    def add_source(self, project_id: str, data: SourceCreate, origin: str = "manual") -> SourceDTO:
        h = self.projects.open_project(project_id)
        stype = data.source_type or classify_source(data.url)
        if stype not in SOURCE_TYPES:
            raise ValidationError(f"Unknown source type '{stype}'.")
        with h.session() as s:
            dup = s.scalar(select(Source).where(Source.url == data.url.strip()))
            if dup is not None:
                raise ValidationError(f"This source is already in the project: {dup.title or dup.url}")
            src = Source(
                project_id=project_id,
                url=data.url.strip(),
                title=data.title.strip() or data.url.strip(),
                publisher=data.publisher,
                author=data.author,
                published_at=data.published_at,
                accessed_at=utcnow(),
                source_type=stype,
                reliability=SOURCE_TYPE_RELIABILITY[stype],
                notes=data.notes,
                origin=origin,
            )
            s.add(src)
            s.flush()
            if data.text and data.text.strip():
                rel = f"Sources/{src.id}.txt"
                atomic_write_text(h.layout.root / rel, self._snapshot_header(src) + data.text.strip() + "\n")
                src.snapshot_path = rel
            log.info("Added source %s (%s, %s)", src.id, stype, origin)
            return self._source_dto(src, 0)

    def update_source(self, project_id: str, source_id: str, **changes) -> SourceDTO:
        allowed = {"title", "publisher", "author", "published_at", "source_type", "reliability", "notes"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValidationError(f"Cannot change: {', '.join(sorted(unknown))}")
        if "source_type" in changes and changes["source_type"] not in SOURCE_TYPES:
            raise ValidationError("Unknown source type.")
        if "reliability" in changes and not 1 <= int(changes["reliability"]) <= 5:
            raise ValidationError("Reliability must be between 1 and 5.")
        h = self.projects.open_project(project_id)
        with h.session() as s:
            src = s.get(Source, source_id)
            if src is None:
                raise ValidationError("Source not found.")
            for k, v in changes.items():
                setattr(src, k, v)
            n = s.scalar(select(func.count()).where(ResearchItem.source_id == source_id)) or 0
            return self._source_dto(src, n)

    def delete_source(self, project_id: str, source_id: str, delete_items: bool = False) -> None:
        """Delete a source. Refused while facts reference it unless ``delete_items`` is given.
        The text snapshot file is kept on disk (renamed *.deleted.txt) so nothing is silently lost."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            src = s.get(Source, source_id)
            if src is None:
                return
            items = s.scalars(select(ResearchItem).where(ResearchItem.source_id == source_id)).all()
            if items and not delete_items:
                raise ValidationError(f"{len(items)} fact(s) cite this source. Delete them too, or keep the source.")
            for it in items:
                s.delete(it)
            if src.snapshot_path:
                p = h.layout.root / src.snapshot_path
                if p.exists():
                    p.rename(p.with_suffix(".deleted.txt"))
            s.delete(src)

    def get_source_text(self, project_id: str, source_id: str) -> str:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            src = s.get(Source, source_id)
            if src is None or not src.snapshot_path:
                return ""
            path = h.layout.root / src.snapshot_path
        if not path.is_file():
            return ""
        text = path.read_text(encoding="utf-8")
        return text.split("\n---\n", 1)[1].strip() if "\n---\n" in text else text

    def set_source_text(self, project_id: str, source_id: str, text: str) -> SourceDTO:
        """Store pasted text for a source that has none. Existing snapshots are never overwritten."""
        if not text.strip():
            raise ValidationError("The text is empty.")
        h = self.projects.open_project(project_id)
        with h.session() as s:
            src = s.get(Source, source_id)
            if src is None:
                raise ValidationError("Source not found.")
            if src.snapshot_path and (h.layout.root / src.snapshot_path).is_file():
                raise ValidationError("This source already has stored text.")
            rel = f"Sources/{src.id}.txt"
            atomic_write_text(h.layout.root / rel, self._snapshot_header(src) + text.strip() + "\n")
            src.snapshot_path = rel
            n = s.scalar(select(func.count()).where(ResearchItem.source_id == source_id)) or 0
            return self._source_dto(src, n)

    def import_url(self, project_id: str, url: str) -> SourceDTO:
        """Fetch a web page (robots.txt respected) and store its readable text as the source snapshot."""
        http = self._http_factory()
        try:
            final_url, ctype, body = http.fetch_page(url.strip())
        finally:
            http.close()
        if ctype == "text/plain":
            page_title, text, author, publisher, published = final_url, body, None, None, None
        else:
            page = extract_html(final_url, body)
            page_title, text = page.title, page.text
            author, publisher, published = page.author, page.publisher, page.published_at
        if len(text) < 200:
            raise ValidationError(
                "Very little readable text was found on this page (it may require JavaScript or a login). "
                "Add the source manually and paste the relevant text."
            )
        return self.add_source(
            project_id,
            SourceCreate(
                url=final_url, title=page_title, author=author, publisher=publisher, published_at=published, text=text
            ),
            origin="url",
        )

    def search_wikipedia(self, query: str, lang: str = "en") -> list[wikipedia.WikiSearchResult]:
        http = self._http_factory()
        try:
            return wikipedia.search(http, query, lang)
        finally:
            http.close()

    def add_wikipedia_article(self, project_id: str, title: str, lang: str = "en") -> SourceDTO:
        http = self._http_factory()
        try:
            art = wikipedia.fetch_article(http, title, lang)
        finally:
            http.close()
        return self.add_source(
            project_id,
            SourceCreate(
                url=art.url,
                title=f"{art.title} — Wikipedia",
                publisher=f"Wikipedia ({lang})",
                published_at=art.last_revised,
                source_type="encyclopedia",
                notes="Encyclopedia article (CC BY-SA). Verify key facts against primary sources it cites.",
                text=art.text,
            ),
            origin="wikipedia",
        )

    # ---------------------------------------------------------------- items

    def list_items(self, project_id: str, approved_only: bool = False) -> list[ItemDTO]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            q = select(ResearchItem, Source.title).join(Source, Source.id == ResearchItem.source_id)
            if approved_only:
                q = q.where(ResearchItem.approved.is_(True))
            rows = s.execute(q.order_by(ResearchItem.created_at)).all()
            return [self._item_dto(it, title) for it, title in rows]

    def add_item(self, project_id: str, data: ItemCreate) -> ItemDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            src = s.get(Source, data.source_id)
            if src is None:
                raise ValidationError("A fact must cite an existing source.")
            it = ResearchItem(project_id=project_id, **data.model_dump())
            s.add(it)
            s.flush()
            return self._item_dto(it, src.title)

    def update_item(self, project_id: str, item_id: str, changes: ItemUpdate) -> ItemDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            it = s.get(ResearchItem, item_id)
            if it is None:
                raise ValidationError("Fact not found.")
            for k, v in changes.model_dump(exclude_unset=True).items():
                setattr(it, k, v)
            src = s.get(Source, it.source_id)
            return self._item_dto(it, src.title if src else "")

    def set_approved(self, project_id: str, item_ids: list[str], approved: bool) -> int:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            n = 0
            for it in s.scalars(select(ResearchItem).where(ResearchItem.id.in_(item_ids))).all():
                it.approved = approved
                n += 1
            return n

    def delete_items(self, project_id: str, item_ids: list[str]) -> None:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            for it in s.scalars(select(ResearchItem).where(ResearchItem.contradicts_item_id.in_(item_ids))).all():
                it.contradicts_item_id = None
            for it in s.scalars(select(ResearchItem).where(ResearchItem.id.in_(item_ids))).all():
                s.delete(it)

    # ---------------------------------------------------------------- extraction

    def extract_facts(
        self,
        project_id: str,
        source_id: str,
        provider: LLMProvider | None = None,
        progress: Callable[[float, str], None] | None = None,
    ) -> ExtractionResult:
        """Create unapproved fact candidates from a source's stored text.

        With an AI provider: AI extraction, keeping only facts whose excerpt is verbatim in the source.
        Without one: rule-based candidates (sentences with dates or quantities).
        """
        text = self.get_source_text(project_id, source_id)
        if not text:
            raise ValidationError("This source has no stored text. Add text to the source first.")
        existing = {re.sub(r"\s+", " ", i.text).casefold() for i in self.list_items(project_id)}
        topic = self.projects.get_details(project_id).topic
        discarded = 0
        if provider is not None and provider.available:
            method = "ai"
            candidates = []
            chunks = _chunks(text)
            for n, chunk in enumerate(chunks):
                if progress:
                    progress(n / len(chunks), f"Reading part {n + 1} of {len(chunks)}…")
                resp = provider.complete(
                    LLMRequest(
                        system=_FACT_SYSTEM,
                        messages=[
                            ChatMessage(
                                role="user", content=f"DOCUMENTARY TOPIC: {topic}\n\nSOURCE TEXT:\n<<<\n{chunk}\n>>>"
                            )
                        ],
                        json_schema=_FACT_SCHEMA,
                        max_tokens=16000,
                        effort="medium",
                        purpose="facts",
                    )
                )
                for f in (resp.data or {}).get("facts", []):
                    if excerpt_in_text(f.get("excerpt", ""), text):
                        candidates.append(f)
                    else:
                        discarded += 1
        else:
            method = "heuristic"
            candidates = heuristic_fact_candidates(text)
        added = dup = 0
        for f in candidates:
            key = re.sub(r"\s+", " ", f["text"]).casefold()
            if key in existing:
                dup += 1
                continue
            existing.add(key)
            self.add_item(
                project_id,
                ItemCreate(
                    source_id=source_id,
                    kind=f.get("kind") or "fact",
                    text=f["text"][:5000],
                    excerpt=f.get("excerpt"),
                    event_date=(f.get("event_date") or None) and str(f["event_date"])[:32],
                    verification=Verification.SINGLE_SOURCE,
                    approved=False,
                ),
            )
            added += 1
        if progress:
            progress(1.0, "Done")
        log.info("Extracted %s facts from %s (%s, %s discarded)", added, source_id, method, discarded)
        return ExtractionResult(added=added, discarded_unverifiable=discarded, duplicates=dup, method=method)

    # ---------------------------------------------------------------- consistency

    def analyze_consistency(self, project_id: str) -> ConsistencyReport:
        """Find likely contradictions (same subject, different years) and corroborations (same statement in
        independent sources). Heuristic: results are suggestions shown to the user."""
        items = self.list_items(project_id)
        findings: list[ConsistencyFinding] = []
        toks = {i.id: _tokens(i.text) for i in items}
        yrs = {
            i.id: _years(i.text) | ({i.event_date[:4]} if i.event_date and i.event_date[:4].isdigit() else set())
            for i in items
        }
        for a, b in combinations(items, 2):
            ta, tb = toks[a.id], toks[b.id]
            if not ta or not tb:
                continue
            sim = len(ta & tb) / len(ta | tb)
            if sim < 0.4:
                continue
            ya, yb = yrs[a.id], yrs[b.id]
            if ya and yb and not (ya & yb):
                findings.append(
                    ConsistencyFinding(
                        kind="contradiction",
                        item_a=a.id,
                        item_b=b.id,
                        reason=f"Similar statements with different years ({', '.join(sorted(ya))} vs "
                        f"{', '.join(sorted(yb))})",
                    )
                )
            elif a.source_id != b.source_id and (sim >= 0.6 or (ya and ya == yb)):
                findings.append(
                    ConsistencyFinding(
                        kind="corroboration", item_a=a.id, item_b=b.id, reason="Same statement in independent sources"
                    )
                )
        return ConsistencyReport(
            findings=findings,
            contradictions=sum(f.kind == "contradiction" for f in findings),
            corroborations=sum(f.kind == "corroboration" for f in findings),
        )

    def apply_consistency(self, project_id: str, report: ConsistencyReport) -> int:
        """Mark contradicted / verified facts. Statuses the user set explicitly to 'verified' are not downgraded
        by corroboration; contradictions are always flagged because they need a human decision."""
        h = self.projects.open_project(project_id)
        changed = 0
        with h.session() as s:
            for f in report.findings:
                a, b = s.get(ResearchItem, f.item_a), s.get(ResearchItem, f.item_b)
                if a is None or b is None:
                    continue
                if f.kind == "contradiction":
                    for x, y in ((a, b), (b, a)):
                        x.verification = Verification.CONTRADICTED
                        x.contradicts_item_id = y.id
                    changed += 2
                else:
                    for x in (a, b):
                        if x.verification in (Verification.SINGLE_SOURCE, Verification.UNCERTAIN):
                            x.verification = Verification.VERIFIED
                            changed += 1
        return changed

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _snapshot_header(src: Source) -> str:
        return (
            f"Title: {src.title}\nURL: {src.url}\nPublisher: {src.publisher or ''}\nAuthor: {src.author or ''}\n"
            f"Published: {src.published_at or ''}\nAccessed: {src.accessed_at:%Y-%m-%d %H:%M} UTC\n---\n"
        )

    @staticmethod
    def _source_dto(r: Source, item_count: int) -> SourceDTO:
        return SourceDTO(
            id=r.id,
            url=r.url,
            title=r.title,
            publisher=r.publisher,
            author=r.author,
            published_at=r.published_at,
            accessed_at=r.accessed_at,
            source_type=r.source_type,
            reliability=r.reliability,
            origin=r.origin or "manual",
            notes=r.notes,
            has_text=bool(r.snapshot_path),
            item_count=item_count,
        )

    @staticmethod
    def _item_dto(it: ResearchItem, source_title: str) -> ItemDTO:
        return ItemDTO(
            id=it.id,
            source_id=it.source_id,
            source_title=source_title,
            kind=it.kind,
            text=it.text,
            excerpt=it.excerpt,
            event_date=it.event_date,
            verification=it.verification,
            contradicts_item_id=it.contradicts_item_id,
            approved=it.approved,
        )
