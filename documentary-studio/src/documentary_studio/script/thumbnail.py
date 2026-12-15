"""Thumbnail prompt builder: a detailed, ready-to-paste prompt for an image generator (Gemini, Midjourney, …).

Nothing is generated or sent anywhere here. The prompt is built from the project (title, topic, audience) and
its scenes (visual descriptions, keywords). Optionally the default AI provider polishes it and proposes headline
texts, using the same facts only: the thumbnail must promise what the video really shows.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Literal

from pydantic import BaseModel, Field

from documentary_studio.ai.base import ChatMessage, LLMProvider, LLMRequest, parse_json_text

Tool = Literal["gemini", "midjourney", "generic"]

STYLES: dict[str, str] = {
    "cinematic": "cinematic documentary still, dramatic natural lighting, shallow depth of field, rich contrast, "
    "subtle film grain, teal-and-amber colour grade",
    "bold": "bold high-contrast YouTube style, saturated colours, strong rim light, crisp subject separation, "
    "simple uncluttered background",
    "minimal": "minimal and clean, one strong subject, large negative space, muted palette with one accent colour",
    "archival": "archival documentary look, slightly desaturated, period-appropriate textures, soft vignette",
}
STYLE_LABELS = {
    "cinematic": "Cinematic documentary",
    "bold": "Bold YouTube",
    "minimal": "Minimal / clean",
    "archival": "Archival / historical",
}
TOOL_LABELS = {"gemini": "Gemini / Imagen", "midjourney": "Midjourney", "generic": "Any image generator"}

_STOP = set(
    "the a an and or of to in on for with from at by is are was were be this that these those it its as into "
    "over under about after before during their his her our your they we you i he she them than then".split()
)


class ThumbnailOptions(BaseModel):
    headline: str = Field(default="", max_length=60)  # text on the thumbnail; 2–4 words work best
    style: str = "cinematic"
    tool: Tool = "gemini"
    presenter: bool = False  # include the presenter's face (from a reference photo the user attaches)
    subject: str = ""  # override for the main subject; default: taken from the scenes


class ThumbnailPrompt(BaseModel):
    prompt: str
    negative: str
    headline_options: list[str] = []
    notes: list[str] = []
    used_ai: bool = False


def main_subject(title: str, topic: str, visuals: list[str], keywords: list[str]) -> str:
    """The most telling visual subject: the first scene's visual description, else the commonest keywords."""
    for v in visuals:
        v = v.strip().rstrip(".")
        if v:
            return v.split(";")[0].split(". ")[0][:220]
    common = [k for k, _ in Counter(k.strip().lower() for k in keywords if k.strip()).most_common(3)]
    if common:
        return ", ".join(common)
    return (topic or title).strip()[:220]


def default_headline(title: str) -> str:
    words = [w for w in re.findall(r"[\w'’-]+", title)]
    if 0 < len(words) <= 4:
        return title.upper()
    key = [w for w in words if w.lower() not in _STOP]
    return " ".join(key[:3]).upper()


def build_prompt(
    title: str,
    topic: str,
    audience: str,
    visuals: list[str],
    keywords: list[str],
    opts: ThumbnailOptions,
) -> ThumbnailPrompt:
    subject = opts.subject.strip() or main_subject(title, topic, visuals, keywords)
    headline = opts.headline.strip()
    style = STYLES.get(opts.style, STYLES["cinematic"])
    lines = [
        f'YouTube thumbnail for a documentary video titled "{title}".',
        "Format: 16:9 landscape, 1280×720 pixels, must stay readable when shown small on a phone.",
        f"Main subject: {subject}. Make it large, sharp and instantly recognisable; one clear focal point.",
    ]
    if opts.presenter:
        lines.append(
            "Presenter: include the person from the attached reference photo, chest-up on the right third, "
            "looking into the camera with a curious, engaged expression; keep their real likeness, do not alter "
            "their identity."
        )
        comp = "Subject on the left two thirds, presenter on the right third"
    else:
        comp = "Subject slightly off-centre following the rule of thirds"
    if headline:
        side = "upper left" if opts.presenter else "the side with the most empty space"
        lines.append(
            f'Text: the words "{headline}" in very large, bold, clean sans-serif capitals, maximum two lines, '
            f"in {side}, white with a dark outline or soft shadow for contrast. Spell the text exactly as written; "
            "no other text anywhere."
        )
    else:
        lines.append("No text in the image (the title will be added separately).")
    lines += [
        f"Composition: {comp}; strong depth (clear foreground and background); leave breathing room around the "
        "edges; the bottom-right corner stays free because YouTube places the video length there.",
        f"Style: {style}.",
        "Colour: high contrast between subject and background, a warm accent against a cool background.",
        "Content must honestly match the documentary: no invented events, no fake quotes, no misleading arrows or "
        "circles.",
    ]
    if audience.strip():
        lines.append(f"Audience: {audience.strip()}.")
    negative = (
        "logos, watermarks, brand names, agency insignia, signatures, extra text, misspelled text, small text, "
        "clutter, collage of many images, distorted faces, extra fingers, low resolution, blurry subject, "
        "fake screenshots, clickbait arrows"
    )
    if opts.tool == "midjourney":
        prompt = " ".join(lines) + " --ar 16:9 --style raw --no " + negative
    elif opts.tool == "gemini":
        prompt = "Create an image.\n" + "\n".join(lines) + f"\nAvoid: {negative}."
    else:
        prompt = "\n".join(lines) + f"\nNegative prompt: {negative}."
    notes = [
        "Generate 3–4 variations and compare them at small size (about 250 px wide).",
        "Check the spelling of the headline in the result; image generators sometimes misspell text. If it does, "
        "generate without text and add the headline in an image editor.",
        "Do not use real logos (e.g. space-agency insignia) or recognisable people other than yourself without "
        "permission.",
    ]
    if opts.presenter:
        notes.insert(0, "Attach a well-lit photo of yourself as the reference image together with this prompt.")
    return ThumbnailPrompt(prompt=prompt, negative=negative, notes=notes)


_AI_SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "headline_options": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["subject", "headline_options"],
    "additionalProperties": False,
}


def ai_suggestions(
    provider: LLMProvider, title: str, topic: str, scene_summaries: list[str], language: str
) -> tuple[str, list[str]]:
    """Ask the AI for the strongest visual subject and 3 short headline texts, using only the given content."""
    req = LLMRequest(
        system=(
            "You help design YouTube thumbnails for documentaries. Use only the information given; do not invent "
            "events, numbers or claims. Headlines are 2-4 words, curiosity-driven but truthful, in the video's "
            "language."
        ),
        messages=[
            ChatMessage(
                role="user",
                content=(
                    f"Title: {title}\nTopic: {topic}\nLanguage: {language}\nScenes:\n"
                    + "\n".join(f"- {s}" for s in scene_summaries[:20])
                    + "\n\nReturn JSON: 'subject' = one concrete, visually striking scene for the thumbnail "
                    "(what is in the picture, max 30 words); 'headline_options' = 3 headline texts."
                ),
            )
        ],
        json_schema=_AI_SCHEMA,
        max_tokens=800,
        effort="low",
        purpose="thumbnail",
    )
    resp = provider.complete(req)
    data = resp.data if isinstance(resp.data, dict) else parse_json_text(resp.text)
    subject = str(data.get("subject", "")).strip()[:300]
    heads = [str(h).strip()[:60] for h in data.get("headline_options", []) if str(h).strip()][:3]
    return subject, heads
