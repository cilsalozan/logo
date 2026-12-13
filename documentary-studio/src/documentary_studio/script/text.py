"""Script text format, scene parsing/rendering, duration estimates and keyword extraction (no AI needed).

Script text format (human-editable, also produced by AI generation)::

    ## Humanity's Return to the Moon
    [presenter: on camera]
    [chapter]
    [visuals: Apollo archival footage; Moon surface; SLS rocket]
    [keywords: Artemis program, SLS rocket, Orion spacecraft]
    [footage: archival video, rocket launch]
    [on-screen: ARTEMIS · 2022]
    [graphics: timeline 1969 → 2022]
    For more than half a century, humanity has dreamed of returning to the Moon…

Lines in square brackets directly under a heading are scene directives; everything else is narration.
If the text has no ``##`` headings, paragraphs are grouped into scenes automatically.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field

from documentary_studio.db.enums import PresenterMode

PRESENTER_ALIASES = {
    "on camera": PresenterMode.ON_CAMERA,
    "on-camera": PresenterMode.ON_CAMERA,
    "presenter": PresenterMode.ON_CAMERA,
    "voice-over": PresenterMode.VOICE_OVER,
    "voice over": PresenterMode.VOICE_OVER,
    "vo": PresenterMode.VOICE_OVER,
    "intro then voice-over": PresenterMode.INTRO_THEN_VO,
    "intro then vo": PresenterMode.INTRO_THEN_VO,
    "auto": PresenterMode.AUTO,
}
PRESENTER_TEXT = {
    PresenterMode.ON_CAMERA: "on camera",
    PresenterMode.VOICE_OVER: "voice-over",
    PresenterMode.INTRO_THEN_VO: "intro then voice-over",
    PresenterMode.AUTO: "auto",
}

_DIRECTIVE = re.compile(r"^\[(\w[\w\- ]*?)(?::\s*(.*))?\]$")


@dataclass
class SceneSpec:
    title: str = ""
    narration: str = ""
    presenter_mode: str = PresenterMode.AUTO
    chapter_start: bool = False
    visual_description: str = ""
    keywords: list[str] = field(default_factory=list)
    footage_types: list[str] = field(default_factory=list)
    on_screen_text: str = ""
    graphics: list[str] = field(default_factory=list)
    fact_refs: list[str] = field(default_factory=list)  # research item ids (AI generation / outline)


def _split_list(v: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,]", v) if x.strip()]


def word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'’-]+\b", text))


def estimate_duration_us(text: str, wpm: int) -> int:
    """Narration time at ``wpm`` words per minute, plus a short pause per sentence end."""
    words = word_count(text)
    if words == 0:
        return 0
    sentences = len(re.findall(r"[.!?…]+(\s|$)", text)) or 1
    seconds = words / max(wpm, 40) * 60 + sentences * 0.25
    return int(seconds * 1_000_000)


def narration_hash(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()


def parse_script(text: str, target_scene_seconds: int = 75, wpm: int = 150) -> list[SceneSpec]:
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    if not any(line.startswith("## ") for line in lines):
        return _auto_split(text, target_scene_seconds, wpm)
    scenes: list[SceneSpec] = []
    cur: SceneSpec | None = None
    narration: list[str] = []
    in_directives = False

    def close():
        if cur is not None:
            cur.narration = _clean_narration("\n".join(narration))
            scenes.append(cur)

    for raw in lines:
        line = raw.strip()
        if raw.startswith("## "):
            close()
            cur, narration, in_directives = SceneSpec(title=raw[3:].strip()), [], True
            continue
        if cur is None:
            continue  # text before the first heading (e.g. "# Title") is not narration
        m = _DIRECTIVE.match(line) if in_directives else None
        if m:
            _apply_directive(cur, m.group(1).strip().lower(), (m.group(2) or "").strip())
            continue
        if line:
            in_directives = False
        narration.append(raw)
    close()
    return scenes


def _apply_directive(scene: SceneSpec, key: str, value: str) -> None:
    if key == "presenter":
        scene.presenter_mode = PRESENTER_ALIASES.get(value.lower(), PresenterMode.AUTO)
    elif key == "chapter":
        scene.chapter_start = True
    elif key in ("visuals", "visual"):
        scene.visual_description = value
    elif key in ("keywords", "search"):
        scene.keywords = _split_list(value)
    elif key in ("footage", "footage types"):
        scene.footage_types = _split_list(value)
    elif key in ("on-screen", "on screen", "text"):
        scene.on_screen_text = value
    elif key == "graphics":
        scene.graphics = _split_list(value)


def _clean_narration(text: str) -> str:
    paras = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    return "\n\n".join(p for p in paras if p)


def _auto_split(text: str, target_scene_seconds: int, wpm: int) -> list[SceneSpec]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    target_words = max(40, int(target_scene_seconds / 60 * wpm))
    scenes: list[SceneSpec] = []
    buf: list[str] = []
    for p in paras:
        buf.append(p)
        if word_count("\n\n".join(buf)) >= target_words:
            scenes.append(SceneSpec(narration="\n\n".join(buf)))
            buf = []
    if buf:
        if scenes and word_count("\n\n".join(buf)) < target_words // 3:
            scenes[-1].narration += "\n\n" + "\n\n".join(buf)
        else:
            scenes.append(SceneSpec(narration="\n\n".join(buf)))
    for s in scenes:
        s.title = auto_title(s.narration)
    return scenes


def auto_title(narration: str, max_words: int = 7) -> str:
    first = re.split(r"(?<=[.!?])\s", narration.strip(), maxsplit=1)[0]
    words = first.split()
    return " ".join(words[:max_words]).rstrip(",;:") + ("…" if len(words) > max_words else "")


def render_script(title: str, scenes: list[SceneSpec]) -> str:
    out = [f"# {title}", ""] if title else []
    for s in scenes:
        out.append(f"## {s.title or 'Untitled scene'}")
        if s.presenter_mode and s.presenter_mode != PresenterMode.AUTO:
            out.append(f"[presenter: {PRESENTER_TEXT.get(s.presenter_mode, 'auto')}]")
        if s.chapter_start:
            out.append("[chapter]")
        if s.visual_description:
            out.append(f"[visuals: {s.visual_description}]")
        if s.keywords:
            out.append(f"[keywords: {', '.join(s.keywords)}]")
        if s.footage_types:
            out.append(f"[footage: {', '.join(s.footage_types)}]")
        if s.on_screen_text:
            out.append(f"[on-screen: {s.on_screen_text}]")
        if s.graphics:
            out.append(f"[graphics: {'; '.join(s.graphics)}]")
        out.append(s.narration.strip())
        out.append("")
    return "\n".join(out).rstrip() + "\n"


# ------------------------------------------------------------------------------------------- keywords

_STOP = set(
    """a an the and or but if then than that this these those there their they them he she it its his her
we our you your i me my of in on at to for from by with without into onto over under about after before during
while as is are was were be been being have has had do does did not no so such can could will would shall should
may might must also just only very more most much many some any each every all both few other another same own
again once here when where why how what which who whom whose because until between through against among within
across upon around along toward towards per via yet still even ever never always often today now one two first
last new old year years time times day days way part
bir ve ile bu şu o da de ki için gibi kadar daha en çok az her hiç ama fakat ancak veya ya yani ise olan olarak
olduğu oldu olur sonra önce şimdi bugün yıl yıllar zaman gün""".split()
)


def extract_keywords(text: str, limit: int = 8) -> list[str]:
    """Search keywords from narration: multi-word proper names first, then frequent content words."""
    phrases: Counter[str] = Counter()
    for m in re.finditer(r"\b([A-ZÇĞİÖŞÜ][\w'’-]+(?:\s+(?:of\s+|the\s+)?[A-ZÇĞİÖŞÜ0-9][\w'’-]*)*)", text):
        phrase = m.group(1).strip()
        words = phrase.split()
        if len(words) == 1 and (
            words[0].lower() in _STOP or m.start() == 0 or text[m.start() - 2 : m.start()] in (". ", "! ", "? ", "\n")
        ):
            continue  # sentence-initial capitalised word, probably not a name
        phrases[phrase] += 2 if len(words) > 1 else 1
    words = Counter(w for w in re.findall(r"\b[^\W\d_]{4,}\b", text.lower()) if w not in _STOP)
    out: list[str] = []
    seen: set[str] = set()
    for p, _ in phrases.most_common():
        if p.lower() not in seen:
            out.append(p)
            seen.update(x.lower() for x in p.split())
            seen.add(p.lower())
        if len(out) >= limit // 2 + 1:
            break
    for w, _ in words.most_common():
        if len(out) >= limit:
            break
        if w not in seen:
            out.append(w)
            seen.add(w)
    return out[:limit]
