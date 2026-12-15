"""The edit planner: a pure, deterministic function from scenes + narration timing + approved media to an EditPlan.

Same inputs → same plan. It never picks footage that was not approved for the scene; where nothing fits, the
gap is shown with the presenter (if the scene is on camera) or with a "NEEDS FOOTAGE" slate, and the scene is
flagged. See ARCHITECTURE §I.4.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field

from documentary_studio.editing.align import norm_tokens
from documentary_studio.research.extract import _DATE_RE

US = 1_000_000
Policy = Literal["mixed", "pip", "presenter_led"]

_STOP = set(
    "the a an and or of to in on for with from at by is are was were be been this that these those it its as into "
    "over under about after before during their his her our your they we you he she them than then there here "
    "will would can could has have had not no but so if when what which who how all any some more most very "
    "just also only one two first last new "
    "bir ve ile bu şu o da de için gibi çok daha en olan olarak sonra önce".split()
)


class PlannerParams(BaseModel):
    policy: Policy = "mixed"
    min_shot_s: float = Field(default=2.5, ge=1.0, le=10.0)
    max_shot_s: float = Field(default=7.0, ge=2.0, le=30.0)
    presenter_intro_min_s: float = Field(default=3.0, ge=0.0, le=30.0)
    chapter_crossfade_s: float = Field(default=0.5, ge=0.0, le=3.0)
    date_lower_thirds: bool = True
    presenter_when_no_footage: bool = True  # on-camera scenes: show the presenter instead of a slate
    cutaway_min_relevance: float = Field(default=0.15, ge=0.0, le=1.0)  # presenter-led: only clearly fitting clips


class SentenceSpan(BaseModel):
    index: int
    text: str
    start: float | None  # source seconds (for 'estimated' scenes: seconds from the scene start)
    end: float | None
    status: str = "aligned"


class NarrationInput(BaseModel):
    recording_id: str | None = None
    kind: Literal["av", "audio_only"] | None = None
    timing: Literal["aligned", "recorded", "estimated"] = "estimated"
    ranges: list[tuple[float, float]] = []  # source seconds that are kept, in order
    sentences: list[SentenceSpan] = []
    estimated_s: float = 0.0
    attention: list[str] = []
    info: list[str] = []


class AssetInput(BaseModel):
    id: str
    kind: Literal["video", "image"]
    text: str  # title, tags, search query and description: what the clip shows
    duration_s: float | None = None
    relevance: float = 0.0  # discovery relevance to the scene
    pin_in_s: float | None = None
    pin_out_s: float | None = None
    title: str = ""


class SceneInput(BaseModel):
    id: str
    number: int
    title: str
    presenter_mode: str = "auto"
    chapter_start: bool = False
    on_screen_text: str = ""
    graphics: list[str] = []
    narration: NarrationInput
    assets: list[AssetInput] = []  # approved for this scene and downloaded
    approved_not_downloaded: int = 0


class PlanItem(BaseModel):
    track: str  # presenter | broll | narration | text
    start_us: int
    duration_us: int
    ref_type: str  # recording | asset | slate | text
    ref_id: str | None = None
    src_in_us: int = 0
    src_out_us: int | None = None
    scene_id: str | None = None
    volume_db: float = 0.0
    transition_in: dict | None = None
    effects: dict = {}
    text: dict | None = None
    flags: list[str] = []
    note: str = ""


class SceneReport(BaseModel):
    scene_id: str
    number: int
    title: str
    start_us: int
    duration_us: int
    timing: str
    attention: list[str] = []
    info: list[str] = []


class EditPlan(BaseModel):
    params: PlannerParams
    items: list[PlanItem]
    scenes: list[SceneReport]
    duration_us: int

    @property
    def attention_count(self) -> int:
        return sum(len(s.attention) for s in self.scenes)


def us(seconds: float) -> int:
    return round(seconds * US)


def content_tokens(text: str) -> set[str]:
    out = set()
    for t in norm_tokens(text):
        if t in _STOP or len(t) < 3:
            continue
        out.add(t[:-1] if len(t) > 4 and t.endswith("s") else t)  # crude plural folding
    return out


def text_match(sentence: str, asset_text: str) -> float:
    s, a = content_tokens(sentence), content_tokens(asset_text)
    if not s or not a:
        return 0.0
    return len(s & a) / min(len(s), 6)


# ---------------------------------------------------------------- scene timing helpers


class _SceneClock:
    """Maps source time of the narration recording to time on the scene's timeline (seconds from scene start)."""

    def __init__(self, n: NarrationInput) -> None:
        self.pieces: list[tuple[float, float, float]] = []  # (scene t0, src a, src b)
        t = 0.0
        for a, b in n.ranges:
            if b > a:
                self.pieces.append((t, a, b))
                t += b - a
        self.duration = t if self.pieces else max(0.0, n.estimated_s)
        self.estimated = not self.pieces

    def to_scene(self, src: float) -> float:
        if self.estimated:
            return min(max(0.0, src), self.duration)
        for t0, a, b in self.pieces:
            if src < a:
                return t0
            if src <= b:
                return t0 + (src - a)
        return self.duration

    def to_source(self, a: float, b: float) -> list[tuple[float, float, float]]:
        """Scene range [a, b) → [(scene start, src in, src out)], split where the edit cuts the recording."""
        out = []
        for t0, sa, sb in self.pieces:
            t1 = t0 + (sb - sa)
            lo, hi = max(a, t0), min(b, t1)
            if hi - lo > 1e-6:
                out.append((lo, sa + (lo - t0), sa + (hi - t0)))
        return out


def _sentence_bounds(n: NarrationInput, clock: _SceneClock) -> list[tuple[float, float, str]]:
    """(start, end, text) of each sentence on the scene timeline; unrecognised ones fill the gap around them."""
    spans: list[list] = []
    for s in sorted(n.sentences, key=lambda x: x.index):
        if s.start is None or s.end is None:
            spans.append([None, None, s.text])
        else:
            spans.append([clock.to_scene(s.start), clock.to_scene(s.end), s.text])
    if not spans:
        return [(0.0, clock.duration, "")]
    # fill unknown starts/ends from neighbours
    for i, sp in enumerate(spans):
        if sp[0] is None:
            prev_end = next((spans[j][1] for j in range(i - 1, -1, -1) if spans[j][1] is not None), 0.0)
            nxt = next((spans[j][0] for j in range(i + 1, len(spans)) if spans[j][0] is not None), clock.duration)
            sp[0], sp[1] = prev_end, nxt
    # a sentence starting just after a cut in the recording starts at the cut (no 0.1 s fragments)
    cuts = [t0 for t0, _a, _b in clock.pieces]
    for sp in spans:
        near = [c for c in cuts if 0 <= sp[0] - c <= 0.35]
        if near:
            sp[0] = near[-1]
    # make them contiguous: each sentence owns the time up to the next sentence's start
    out = []
    for i, (a, _b, text) in enumerate(spans):
        start = 0.0 if i == 0 else a
        end = spans[i + 1][0] if i + 1 < len(spans) else clock.duration
        out.append((start, max(start, end), text))
    return out


def _subtract(total: tuple[float, float], cut: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out = [total]
    for c0, c1 in cut:
        nxt = []
        for a, b in out:
            if c1 <= a or c0 >= b:
                nxt.append((a, b))
                continue
            if c0 > a:
                nxt.append((a, c0))
            if c1 < b:
                nxt.append((c1, b))
        out = nxt
    return [(a, b) for a, b in out if b - a > 0.05]


def _slots(
    free: list[tuple[float, float]], sentences: list[tuple[float, float, str]], p: PlannerParams
) -> list[tuple[float, float, str]]:
    """Cut the free (non-presenter) time into shots: at sentence starts, then into pieces of ≤ max_shot."""
    pieces: list[tuple[float, float, str]] = []
    for a, b in free:
        for s0, s1, text in sentences:
            lo, hi = max(a, s0), min(b, s1)
            if hi - lo > 0.05:
                pieces.append((lo, hi, text))
    # merge pieces that are too short into their neighbour (keeps the sentence text of the longer one)
    merged: list[list] = []
    for lo, hi, text in pieces:
        if (
            merged
            and abs(merged[-1][1] - lo) < 1e-6
            and (hi - lo < p.min_shot_s or merged[-1][1] - merged[-1][0] < p.min_shot_s)
        ):
            if (hi - lo) > (merged[-1][1] - merged[-1][0]):
                merged[-1][2] = text
            merged[-1][1] = hi
        else:
            merged.append([lo, hi, text])
    out = []
    for lo, hi, text in merged:
        n = max(1, math.ceil((hi - lo) / p.max_shot_s - 1e-9))
        step = (hi - lo) / n
        for k in range(n):
            out.append((lo + k * step, lo + (k + 1) * step, text))
    return out


# ---------------------------------------------------------------- planner


class EditPlanner:
    def __init__(self, params: PlannerParams | None = None) -> None:
        self.p = params or PlannerParams()

    def plan(self, scenes: list[SceneInput]) -> EditPlan:
        items: list[PlanItem] = []
        reports: list[SceneReport] = []
        cursor = 0.0
        for i, sc in enumerate(scenes):
            first, last = i == 0, i == len(scenes) - 1
            rep, sc_items, dur = self._scene(sc, cursor, first, last)
            items += sc_items
            reports.append(rep)
            cursor += dur
        items.sort(key=lambda it: (it.start_us, _TRACK_ORDER.get(it.track, 9)))
        return EditPlan(params=self.p, items=items, scenes=reports, duration_us=us(cursor))

    def _scene(self, sc: SceneInput, t0: float, first: bool, last: bool):
        p = self.p
        n = sc.narration
        clock = _SceneClock(n)
        dur = clock.duration
        attention = list(n.attention)
        info = list(n.info)
        rep = SceneReport(
            scene_id=sc.id,
            number=sc.number,
            title=sc.title,
            start_us=us(t0),
            duration_us=us(dur),
            timing=n.timing,
            attention=attention,
            info=info,
        )
        if dur <= 0.05:
            attention.append("This scene has no narration and no recording, so it is left out of the edit.")
            rep.attention, rep.info = attention, info
            return rep, [], 0.0
        items: list[PlanItem] = []
        sentences = _sentence_bounds(n, clock)
        has_video = n.kind == "av" and not clock.estimated
        mode = sc.presenter_mode

        # 1. narration audio: the kept parts of the recording, back to back
        for st, a, b in clock.to_source(0.0, dur):
            items.append(
                PlanItem(
                    track="narration",
                    start_us=us(t0 + st),
                    duration_us=us(b - a),
                    ref_type="recording",
                    ref_id=n.recording_id,
                    src_in_us=us(a),
                    src_out_us=us(b),
                    scene_id=sc.id,
                )
            )

        # 2. presenter time (policy)
        presenter_spans: list[tuple[float, float]] = []
        pip = False
        presenter_ok = has_video and mode != "voice_over"
        if presenter_ok and p.policy == "presenter_led":
            presenter_spans = [(0.0, dur)]
        elif presenter_ok and p.policy == "pip":
            pip = True
        elif presenter_ok:  # mixed
            intro = mode in ("on_camera", "intro_then_vo") or (mode == "auto" and (sc.chapter_start or first or last))
            if intro:
                end = 0.0
                for _s0, s1, _t in sentences:
                    end = s1
                    if end >= p.presenter_intro_min_s:
                        break
                if dur - end < p.min_shot_s:  # too little left for B-roll: stay on camera
                    end = dur
                presenter_spans = [(0.0, min(end, dur))]

        # 3. B-roll slots
        if p.policy == "presenter_led" and presenter_ok:
            slots = self._cutaways(sc, sentences)
            presenter_spans = _subtract((0.0, dur), [(a, b) for a, b, _ in slots]) if slots else [(0.0, dur)]
        else:
            free = _subtract((0.0, dur), presenter_spans)
            slots = _slots(free, sentences, p)

        broll, fallback = self._fill(sc, slots, presenter_ok)
        presenter_spans += fallback
        presenter_spans.sort()

        for a, b in _merge(presenter_spans):
            for st, sa, sb in clock.to_source(a, b):
                items.append(
                    PlanItem(
                        track="presenter",
                        start_us=us(t0 + st),
                        duration_us=us(sb - sa),
                        ref_type="recording",
                        ref_id=n.recording_id,
                        src_in_us=us(sa),
                        src_out_us=us(sb),
                        scene_id=sc.id,
                        volume_db=-120.0,
                        note="presenter on camera (sound comes from the narration track)",
                    )
                )
        if pip:
            for st, sa, sb in clock.to_source(0.0, dur):
                items.append(
                    PlanItem(
                        track="presenter",
                        start_us=us(t0 + st),
                        duration_us=us(sb - sa),
                        ref_type="recording",
                        ref_id=n.recording_id,
                        src_in_us=us(sa),
                        src_out_us=us(sb),
                        scene_id=sc.id,
                        volume_db=-120.0,
                        effects={"pip": {"corner": "bottom_right", "scale": 0.3}},
                        note="presenter picture-in-picture",
                    )
                )
        for it in broll:
            it.start_us += us(t0)
            items.append(it)

        gap = sum(it.duration_us for it in broll if it.ref_type == "slate") / US
        if gap:
            msg = f"{gap:.0f} s without footage: approve more media for this scene (shown as a NEEDS FOOTAGE slate)."
            attention.append(msg)
        fb = sum(b - a for a, b in fallback)
        if fb:
            info.append(f"{fb:.0f} s show the presenter because no more approved footage was available.")
        if sc.approved_not_downloaded:
            attention.append(f"{sc.approved_not_downloaded} approved item(s) are not downloaded yet and were not used.")
        if not sc.assets and not presenter_ok:
            attention.append("No approved footage for this voice-over scene.")

        # 4. text overlays
        texts: list[tuple[float, float]] = []
        if sc.on_screen_text.strip():
            a, b = min(0.5, dur / 4), min(dur, 4.5)
            items.append(
                PlanItem(
                    track="text",
                    start_us=us(t0 + a),
                    duration_us=us(b - a),
                    ref_type="text",
                    scene_id=sc.id,
                    text={"kind": "lower_third", "text": sc.on_screen_text.strip()},
                    note="on-screen text",
                )
            )
            texts.append((a, b))
        if p.date_lower_thirds:
            for s0, s1, text in sentences:
                m = _DATE_RE.search(text)
                if not m:
                    continue
                a, b = s0, min(s1, s0 + 4.0)
                if b - a < 1.5 or any(a < y and b > x for x, y in texts):
                    continue
                items.append(
                    PlanItem(
                        track="text",
                        start_us=us(t0 + a),
                        duration_us=us(b - a),
                        ref_type="text",
                        scene_id=sc.id,
                        text={"kind": "date", "text": m.group(0)},
                        flags=["suggested"],
                        note=f"date mentioned: “{m.group(0)}”",
                    )
                )
                texts.append((a, b))
        for g in sc.graphics:
            info.append(f"Graphic requested: {g} (add it in the Timeline Editor).")

        # 5. chapter transition
        if sc.chapter_start and not first and p.chapter_crossfade_s > 0:
            for it in items:
                if it.track in ("presenter", "broll") and it.start_us == us(t0) and "pip" not in it.effects:
                    it.transition_in = {"type": "crossfade", "duration_us": us(p.chapter_crossfade_s)}
        rep.attention, rep.info = attention, info  # the report holds copies of the lists given at creation
        return rep, items, dur

    # ------------------------------------------------------------ footage choice

    def _cutaways(self, sc: SceneInput, sentences) -> list[tuple[float, float, str]]:
        """Presenter-led: one B-roll cutaway per sentence (not the first) that has a clearly fitting clip."""
        out = []
        for i, (s0, s1, text) in enumerate(sentences):
            if i == 0 or s1 - s0 < self.p.min_shot_s:
                continue
            best = max((text_match(text, a.text) for a in sc.assets), default=0.0)
            if best >= self.p.cutaway_min_relevance:
                out.append((s0, min(s1, s0 + self.p.max_shot_s), text))
        return out

    def _fill(self, sc: SceneInput, slots, presenter_ok: bool):
        """Choose clips for the slots. Returns (B-roll items with scene-relative start, presenter fallback spans)."""
        p = self.p
        usage: dict[str, int] = {}
        next_in: dict[str, float] = {}
        exhausted: set[str] = set()
        last_id: str | None = None
        items: list[PlanItem] = []
        fallback: list[tuple[float, float]] = []
        n_images = 0
        slots = [list(x) for x in slots]
        for k, (a, b, text) in enumerate(slots):
            t = a
            while b - t > 0.05:
                remaining = b - t
                if (
                    remaining < 1.0
                    and items
                    and items[-1].ref_type == "asset"
                    and items[-1].start_us + items[-1].duration_us == us(t)
                ):
                    # a sliver is left: hand it to the next shot, or let the previous shot run a little longer
                    if k + 1 < len(slots) and abs(slots[k + 1][0] - b) < 1e-6:
                        slots[k + 1][0] = t
                        break
                    if self._stretch(items[-1], remaining, sc.assets, next_in):
                        break
                cand = self._best(sc.assets, text, usage, last_id, exhausted, next_in)
                if cand is None:
                    if presenter_ok and p.presenter_when_no_footage:
                        fallback.append((t, b))
                    else:
                        items.append(
                            PlanItem(
                                track="broll",
                                start_us=us(t),
                                duration_us=us(remaining),
                                ref_type="slate",
                                scene_id=sc.id,
                                flags=["needs_attention", "needs_footage"],
                                text={"title": "NEEDS FOOTAGE", "subtitle": text[:90]},
                                note="no approved footage left for this part",
                            )
                        )
                    break
                asset, score = cand
                if asset.kind == "image":
                    take = remaining
                    n_images += 1
                    zoom = "in" if n_images % 2 else "out"
                    items.append(
                        PlanItem(
                            track="broll",
                            start_us=us(t),
                            duration_us=us(take),
                            ref_type="asset",
                            ref_id=asset.id,
                            scene_id=sc.id,
                            effects={"ken_burns": {"zoom": zoom, "amount": 0.08}, "fit": "cover"},
                            note=_why(asset, text, score),
                        )
                    )
                else:
                    lo, hi = _usable(asset)
                    start = next_in.get(asset.id, lo)
                    avail = hi - start
                    if avail < min(p.min_shot_s, remaining) - 1e-6:
                        if start > lo:  # used up: start again from its beginning, once
                            next_in[asset.id] = lo
                            usage[asset.id] = usage.get(asset.id, 0) + 1
                            if hi - lo < min(p.min_shot_s, remaining):
                                exhausted.add(asset.id)
                        else:
                            exhausted.add(asset.id)
                        continue
                    take = min(remaining, avail)
                    items.append(
                        PlanItem(
                            track="broll",
                            start_us=us(t),
                            duration_us=us(take),
                            ref_type="asset",
                            ref_id=asset.id,
                            src_in_us=us(start),
                            src_out_us=us(start + take),
                            scene_id=sc.id,
                            volume_db=-120.0,
                            effects={"fit": "cover"},
                            note=_why(asset, text, score),
                        )
                    )
                    next_in[asset.id] = start + take
                usage[asset.id] = usage.get(asset.id, 0) + 1
                last_id = asset.id
                t += take
        # one slate per gap, not one per shot
        merged: list[PlanItem] = []
        for it in items:
            prev = merged[-1] if merged else None
            if prev and prev.ref_type == it.ref_type == "slate" and prev.start_us + prev.duration_us == it.start_us:
                prev.duration_us += it.duration_us
            else:
                merged.append(it)
        return merged, fallback

    @staticmethod
    def _stretch(item: PlanItem, extra: float, assets: list[AssetInput], next_in: dict[str, float]) -> bool:
        a = next((x for x in assets if x.id == item.ref_id), None)
        if a is None:
            return False
        if a.kind == "video":
            end_src = (item.src_out_us or 0) / US
            if (a.duration_s or 10.0) - end_src < extra:  # not enough clip left
                return False
            item.src_out_us = us(end_src + extra)
            next_in[a.id] = end_src + extra
        item.duration_us += us(extra)
        return True

    @staticmethod
    def _best(assets: list[AssetInput], text: str, usage, last_id, exhausted, next_in):
        best = None
        for a in sorted(assets, key=lambda x: x.id):
            if a.id in exhausted:
                continue
            score = text_match(text, a.text) + 0.3 * a.relevance - 0.25 * usage.get(a.id, 0)
            if a.id == last_id and len([x for x in assets if x.id not in exhausted]) > 1:
                score -= 1.0  # never the same clip twice in a row if there is another one
            if best is None or score > best[1] + 1e-9:
                best = (a, score)
        return best


def _usable(a: AssetInput) -> tuple[float, float]:
    """Part of a clip worth using: the user's pinned range, else the clip minus 0.5 s at each end."""
    dur = a.duration_s if a.duration_s else 10.0
    lo = a.pin_in_s if a.pin_in_s is not None else min(0.5, dur / 4)
    hi = a.pin_out_s if a.pin_out_s is not None else max(lo, dur - min(0.5, dur / 4))
    return lo, hi


def _why(a: AssetInput, text: str, score: float) -> str:
    shared = sorted(content_tokens(text) & content_tokens(a.text))
    because = f"matches “{', '.join(shared[:4])}”" if shared else "approved for this scene"
    return f"{a.title or a.kind}: {because}"


def _merge(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


_TRACK_ORDER = {"presenter": 0, "broll": 1, "text": 2, "narration": 3}
