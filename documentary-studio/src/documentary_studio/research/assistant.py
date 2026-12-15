"""Research assistant: the guided way from a topic to approved facts and a narration draft.

Three ways to collect research, none of which needs a paid service:

1. **Automatic (free):** the app searches Wikipedia itself, adds the best articles and finds fact candidates
   (with the configured AI provider if there is one, otherwise rule-based).
2. **Claude on claude.ai (no API key):** the app writes a precise research prompt; the user pastes it into
   Claude (their normal subscription, which can search the web) and pastes the answer back. The app imports the
   sources, facts and narration draft, fetches each source page and checks that the quoted words are really
   there. Nothing is trusted blindly: facts whose quote cannot be found stay marked *uncertain*.
3. **By hand:** Wikipedia search, web pages, manual sources (the existing tools).

Then "write the narration" turns the research into readable narration in Script & Scenes.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from documentary_studio.ai.base import LLMProvider
from documentary_studio.core.errors import DocumentaryStudioError, ValidationError
from documentary_studio.db.enums import Verification
from documentary_studio.projects.schemas import ProjectDetails
from documentary_studio.research.extract import excerpt_in_text
from documentary_studio.research.http import FetchError
from documentary_studio.research.service import ItemCreate, ResearchService, SourceCreate

log = logging.getLogger(__name__)

ProgressFn = Callable[[float, str], None]
LANG_NAMES = {"en": "English", "tr": "Turkish", "de": "German", "fr": "French", "es": "Spanish"}


# ---------------------------------------------------------------- 1. automatic research


class AutoResearchReport(BaseModel):
    queries: list[str]
    sources_added: list[str]
    facts_added: int
    method: str  # ai | heuristic | none
    errors: list[str] = []


def _queries(topic: str, focus: str) -> list[str]:
    out = [topic.strip()]
    for part in re.split(r"[\n;,?]+", focus or ""):
        part = part.strip(" -•\t")
        if len(part) > 3 and len(out) < 4:
            out.append(f"{topic.strip()} {part}" if topic.strip().lower() not in part.lower() else part)
    return [q for i, q in enumerate(out) if q and q not in out[:i]]


def auto_research(
    research: ResearchService,
    project_id: str,
    details: ProjectDetails,
    focus: str = "",
    max_articles: int = 4,
    provider: LLMProvider | None = None,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
) -> AutoResearchReport:
    """Search Wikipedia (project language, plus English for other languages), add the best new articles and
    find fact candidates in them. Nothing is approved automatically."""
    topic = (details.topic or details.title).strip()
    if not topic:
        raise ValidationError("Enter the topic of the video first.")
    queries = _queries(topic, focus)
    langs = [details.language] + (["en"] if details.language != "en" else [])
    have = {s.url for s in research.list_sources(project_id)}
    picked: list[tuple[str, str]] = []  # (title, lang)
    errors: list[str] = []
    for lang in langs:
        for q in queries:
            if len(picked) >= max_articles:
                break
            if progress:
                progress(0.05, f"Searching Wikipedia ({lang}) for “{q}”…")
            try:
                results = research.search_wikipedia(q, lang)
            except DocumentaryStudioError as exc:
                errors.append(str(exc))
                if "403" in str(exc) or "Could not reach" in str(exc):
                    raise ValidationError(str(exc)) from exc
                continue
            for r in results[:3]:
                if len(picked) >= max_articles:
                    break
                if r.url in have or any(t == r.title for t, _ in picked):
                    continue
                if re.search(r"\(disambiguation\)|^List of |^Outline of ", r.title):
                    continue
                picked.append((r.title, lang))
                have.add(r.url)
        if len(picked) >= max(2, max_articles // 2):
            break  # enough in the project language; English only fills gaps
    added: list[str] = []
    facts = 0
    method = "none"
    for i, (title, lang) in enumerate(picked):
        if cancel is not None and cancel.is_set():
            break
        if progress:
            progress(0.1 + 0.85 * i / max(1, len(picked)), f"Reading “{title}” ({i + 1} of {len(picked)})…")
        try:
            src = research.add_wikipedia_article(project_id, title, lang)
        except DocumentaryStudioError as exc:
            errors.append(f"{title}: {exc}")
            continue
        added.append(src.title)
        try:
            res = research.extract_facts(project_id, src.id, provider)
            facts += res.added
            method = res.method
        except DocumentaryStudioError as exc:
            errors.append(f"{title}: facts not extracted ({exc})")
    if progress:
        progress(1.0, "Research finished.")
    return AutoResearchReport(queries=queries, sources_added=added, facts_added=facts, method=method, errors=errors)


# ---------------------------------------------------------------- 2. Claude on claude.ai (copy & paste)


def claude_prompt(details: ProjectDetails, focus: str, wpm: int, existing_sources: list[str]) -> str:
    """A self-contained research + script prompt for claude.ai, asking for a strictly parseable answer."""
    lang = LANG_NAMES.get(details.language, details.language)
    words = details.target_duration_min * wpm
    scenes = max(3, min(14, round(details.target_duration_min * 1.2)))
    known = "\n".join(f"- {u}" for u in existing_sources[:15]) or "- (none yet)"
    return f"""You are the researcher and scriptwriter for a documentary YouTube video. Please use web search.

VIDEO
- Title: {details.title}
- Topic: {details.topic or details.title}
- What it should focus on: {focus.strip() or "the most important facts, events and why they matter"}
- Audience: {details.audience or "general audience"}
- Style: {details.style or "documentary, clear and engaging"}
- Length: about {details.target_duration_min} minutes, that is about {words} words of narration
- Language of facts and narration: {lang}
- Extra instructions: {details.instructions or "-"}

Sources the project already has:
{known}

TASK 1 — RESEARCH
Find 12–30 important facts from reliable sources (official agencies, museums, universities, scientific papers,
reputable news, encyclopedias). For every fact give the source and a short quote copied word for word from that
source page, so it can be checked automatically. Do not invent facts, numbers, dates, quotes or sources. If
sources disagree, say so in the fact.

TASK 2 — NARRATION
Write the narration the presenter will read, using only the facts from Task 1. Split it into about {scenes}
scenes. Spoken language, easy to read aloud, no stage directions inside the narration.

ANSWER FORMAT — follow it exactly, plain text, no tables, nothing before the first marker:

===SOURCES===
[1] Title of the page | https://full.url/of/the/page | Publisher | YYYY-MM-DD (publication date if known)
[2] …

===FACTS===
- The fact as one clear sentence. || [1] || "exact words copied from source 1" || YYYY-MM-DD (date of the event, if any)
- …

===SCRIPT===
## Title of scene 1
[presenter: on camera]
[visuals: what should be shown, e.g. archive photo of the launch pad]
[keywords: 2–5 short English search terms for stock footage]
Narration paragraph(s) for this scene.

## Title of scene 2
[presenter: voice-over]
[visuals: …]
[keywords: …]
Narration…

Use "[presenter: on camera]", "[presenter: voice-over]" or "[presenter: intro then voice-over]" for each scene.
"""


class ParsedSource(BaseModel):
    n: int
    title: str
    url: str
    publisher: str | None = None
    date: str | None = None


class ParsedFact(BaseModel):
    text: str
    source_n: int | None
    quote: str | None = None
    date: str | None = None


class ClaudeAnswer(BaseModel):
    sources: list[ParsedSource]
    facts: list[ParsedFact]
    script: str | None
    problems: list[str] = []


_URL = re.compile(r"https?://[^\s|)>\]]+")
_DATE = re.compile(r"\b(\d{4}(?:-\d{2}(?:-\d{2})?)?)\b")


def _section(text: str, name: str) -> str | None:
    m = re.search(rf"^[#*\s]*={{2,}}\s*{name}\s*={{2,}}[*\s]*$", text, re.M | re.I)
    if not m:
        return None
    rest = text[m.end() :]
    nxt = re.search(r"^[#*\s]*={2,}\s*[A-Z ]+\s*={2,}[*\s]*$", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def parse_claude_answer(text: str) -> ClaudeAnswer:
    text = (text or "").replace("\r\n", "\n").strip()
    text = re.sub(r"^```[a-z]*\n|\n```$", "", text)
    problems: list[str] = []
    sources: list[ParsedSource] = []
    sec = _section(text, "SOURCES")
    for line in (sec or "").splitlines():
        line = line.strip().lstrip("-*• ").strip()
        m = re.match(r"^\[(\d+)\]\s*(.+)$", line)
        if not m:
            continue
        url = _URL.search(m.group(2))
        if not url:
            problems.append(f"Source [{m.group(1)}] has no web address and was skipped.")
            continue
        parts = [p.strip() for p in m.group(2).split("|")]
        title = parts[0] if parts and not _URL.match(parts[0]) else url.group(0)
        rest = [p for p in parts[1:] if not _URL.search(p)]
        date = next((d.group(1) for p in rest if (d := _DATE.search(p))), None)
        publisher = next((p for p in rest if p and not _DATE.fullmatch(p.split(" ")[0])), None)
        sources.append(
            ParsedSource(
                n=int(m.group(1)),
                title=title.strip("*_ "),
                url=url.group(0).rstrip(".,"),
                publisher=publisher,
                date=date,
            )
        )
    facts: list[ParsedFact] = []
    sec = _section(text, "FACTS")
    for line in (sec or "").splitlines():
        line = line.strip()
        if not re.match(r"^[-*•]|\d+[.)]", line):
            continue
        line = re.sub(r"^([-*•]|\d+[.)])\s*", "", line)
        parts = [p.strip() for p in line.split("||")]
        stmt = parts[0].strip("* ")
        if len(stmt) < 8:
            continue
        ref = next((int(r.group(1)) for p in parts[1:] if (r := re.search(r"\[(\d+)\]", p))), None)
        quote = next((p.strip().strip('"“”„') for p in parts[1:] if re.match(r'^["“„]', p.strip())), None)
        date = next(
            (
                d.group(1)
                for p in parts[1:]
                if not re.match(r'^["“„]', p.strip()) and (d := _DATE.search(p)) and not re.search(r"\[\d+\]", p)
            ),
            None,
        )
        facts.append(ParsedFact(text=stmt, source_n=ref, quote=quote, date=date))
    script = _section(text, "SCRIPT")
    if script is not None:
        script = script.strip() or None
    if not sources and not facts and script is None and re.search(r"^##\s+\S", text, re.M):
        script = text  # just a script, without the markers
    if not sources and not facts and not script:
        raise ValidationError(
            "This doesn't look like Claude's answer to the research prompt (no ===SOURCES===, ===FACTS=== or "
            "===SCRIPT=== sections found). Copy Claude's whole answer and paste it again."
        )
    if facts and not sources:
        problems.append("The answer has facts but no source list; they are kept as uncertain.")
    return ClaudeAnswer(sources=sources, facts=facts, script=script, problems=problems)


class ClaudeImportReport(BaseModel):
    sources_added: int
    sources_fetched: int
    facts_added: int
    facts_confirmed: int  # the quoted words were found on the source page
    facts_unconfirmed: int
    script_saved: bool
    problems: list[str] = []


def draft_path(research: ResearchService, project_id: str) -> Path:
    return research.projects.open_project(project_id).layout.data_dir / "narration_draft.md"


def import_claude_answer(
    research: ResearchService,
    project_id: str,
    answer: ClaudeAnswer,
    fetch_pages: bool = True,
    progress: ProgressFn | None = None,
) -> ClaudeImportReport:
    """Store Claude's sources and facts as research (unapproved) and keep the narration as a draft.

    Each source page is fetched (robots.txt respected) so its text is kept in the project; a fact counts as
    *confirmed* only when its quoted words are found on that page. Nothing is approved automatically.
    """
    problems = list(answer.problems)
    existing = {s.url.rstrip("/"): s for s in research.list_sources(project_id)}
    by_n: dict[int, tuple[str, str]] = {}  # n → (source id, stored text)
    fetched = added = 0
    for i, src in enumerate(answer.sources):
        if progress:
            progress(0.8 * i / max(1, len(answer.sources)), f"Checking source {i + 1} of {len(answer.sources)}…")
        key = src.url.rstrip("/")
        if key in existing:
            s = existing[key]
            by_n[src.n] = (s.id, research.get_source_text(project_id, s.id) if s.has_text else "")
            continue
        text = ""
        note = "Found by Claude (claude.ai)."
        if fetch_pages:
            try:
                dto = research.import_url(project_id, src.url)
                fetched += 1
                added += 1
                research.update_source(project_id, dto.id, notes=note, title=dto.title or src.title)
                by_n[src.n] = (dto.id, research.get_source_text(project_id, dto.id))
                existing[key] = dto
                continue
            except (FetchError, ValidationError) as exc:
                note += f" The page could not be read automatically ({exc}); its facts are unconfirmed."
        published = None
        if src.date:
            try:
                published = datetime.fromisoformat(src.date if len(src.date) > 4 else f"{src.date}-01-01")
            except ValueError:
                published = None
        dto = research.add_source(
            project_id,
            SourceCreate(url=src.url, title=src.title, publisher=src.publisher, published_at=published, notes=note),
            origin="claude",
        )
        added += 1
        existing[key] = dto
        by_n[src.n] = (dto.id, text)
    placeholder: str | None = None
    facts_added = confirmed = 0
    known = {re.sub(r"\s+", " ", it.text).casefold() for it in research.list_items(project_id)}
    for f in answer.facts:
        if re.sub(r"\s+", " ", f.text).casefold() in known:
            continue
        sid, text = by_n.get(f.source_n or -1, (None, ""))
        if sid is None:
            if placeholder is None and "claude://no-source" in existing:
                placeholder = existing["claude://no-source"].id
            if placeholder is None:
                placeholder = research.add_source(
                    project_id,
                    SourceCreate(
                        url="claude://no-source",
                        title="Claude — facts without a listed source",
                        notes="Claude gave these facts without a source. Check them before use.",
                    ),
                    origin="claude",
                ).id
            sid = placeholder
        ok = bool(f.quote and text and excerpt_in_text(f.quote, text))
        confirmed += ok
        research.add_item(
            project_id,
            ItemCreate(
                source_id=sid,
                text=f.text[:5000],
                excerpt=f.quote,
                event_date=f.date,
                verification=Verification.SINGLE_SOURCE if ok else Verification.UNCERTAIN,
            ),
        )
        known.add(re.sub(r"\s+", " ", f.text).casefold())
        facts_added += 1
    saved = False
    if answer.script:
        path = draft_path(research, project_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(answer.script, encoding="utf-8")
        saved = True
    if progress:
        progress(1.0, "Imported.")
    return ClaudeImportReport(
        sources_added=added,
        sources_fetched=fetched,
        facts_added=facts_added,
        facts_confirmed=confirmed,
        facts_unconfirmed=facts_added - confirmed,
        script_saved=saved,
        problems=problems,
    )


def approve_confirmed(research: ResearchService, project_id: str) -> int:
    """Approve every fact whose wording was confirmed in its source (rule-based finds, AI finds checked against
    the source text, Claude facts with a quote found on the page)."""
    ids = [
        it.id
        for it in research.list_items(project_id)
        if not it.approved and it.verification in ("verified", "single_source") and it.excerpt
    ]
    return research.set_approved(project_id, ids, True) if ids else 0


# ---------------------------------------------------------------- 3. next step: narration


class NarrationResult(BaseModel):
    method: str  # claude_draft | ai | facts_draft
    scenes_added: int
    scenes_updated: int
    message: str


def narration_options(research: ResearchService, project_id: str, provider: LLMProvider | None) -> dict:
    approved = sum(1 for it in research.list_items(project_id) if it.approved)
    return {
        "claude_draft": draft_path(research, project_id).is_file(),
        "ai": provider is not None and provider.available,
        "approved_facts": approved,
    }


def write_narration(
    scripts, research: ResearchService, project_id: str, provider: LLMProvider | None
) -> NarrationResult:
    """Turn the research into narration in Script & Scenes, best available way first:
    Claude's draft (pasted answer) → the configured AI provider (from approved facts) → a draft from the approved
    facts. Earlier script versions are kept (Script & Scenes → Versions)."""
    draft = draft_path(research, project_id)
    if draft.is_file():
        rep = scripts.apply_text(project_id, draft.read_text(encoding="utf-8"), generated_by="claude.ai")
        used = draft.with_name("narration_draft.used.md")
        used.unlink(missing_ok=True)
        draft.replace(used)  # kept for reference; not applied twice
        return NarrationResult(
            method="claude_draft",
            scenes_added=rep.added,
            scenes_updated=rep.updated,
            message="Claude's narration was added to Script & Scenes.",
        )
    if provider is not None and provider.available:
        rep = scripts.generate_with_ai(project_id, provider)
        return NarrationResult(
            method="ai",
            scenes_added=rep.added,
            scenes_updated=rep.updated,
            message=f"The narration was written by {provider.display_name} from your approved facts.",
        )
    rep = scripts.draft_from_facts(project_id)
    return NarrationResult(
        method="facts_draft",
        scenes_added=rep.added,
        scenes_updated=rep.updated,
        message="A narration draft was built from your approved facts. Rewrite it in your own words.",
    )
