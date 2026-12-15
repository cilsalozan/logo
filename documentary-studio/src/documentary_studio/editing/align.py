"""Align the recognised words of a recording with the script's sentences.

The script is known, so recognition errors matter little: the words are matched to the script as a sequence,
and each sentence gets the time range of its words. Matching runs on the *reversed* sequences, so when a sentence
was read more than once (a retake), the **last** reading is the one that matches.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel

from documentary_studio.editing.transcribe import Word
from documentary_studio.research.extract import split_sentences

_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
LEAD_PAD = 0.15  # seconds kept before the first word of a sentence
TAIL_PAD = 0.25  # seconds kept after the last word
MAX_PAUSE = 1.0  # longer pauses between sentences are shortened (cut) in the edit
CLUSTER_GAP = 6  # matched words further apart than this belong to different readings


def norm_tokens(text: str) -> list[str]:
    return [t.casefold().replace("’", "'") for t in _TOKEN.findall(text or "")]


@dataclass(frozen=True)
class ScriptSentence:
    scene_id: str
    index: int  # position within the scene
    text: str


def scene_sentences(scene_id: str, narration: str) -> list[ScriptSentence]:
    return [ScriptSentence(scene_id, i, s) for i, s in enumerate(split_sentences(narration or ""))]


class SentenceTiming(BaseModel):
    scene_id: str
    index: int
    text: str
    start: float | None  # seconds in the source file
    end: float | None
    score: float  # share of the sentence's words found in the recording
    status: Literal["aligned", "partial", "missing", "estimated"]
    word_range: tuple[int, int] | None = None  # first/last transcript word index


def _largest_cluster(idx: list[int], gap: int) -> list[int]:
    if not idx:
        return []
    best: list[int] = []
    cur = [idx[0]]
    for i in idx[1:]:
        if i - cur[-1] <= gap:
            cur.append(i)
        else:
            if len(cur) > len(best):
                best = cur
            cur = [i]
    return cur if len(cur) > len(best) else best


def _match_pairs(s: list[str], t: list[str], s0: int = 0, t0: int = 0) -> list[tuple[int, int]]:
    """Matching token positions (script, transcript), monotonic.

    Small problems: one reversed SequenceMatcher (later readings win). Large problems (long continuous
    recordings): split at *anchors*, 4-word sequences occurring exactly once in both, chosen in order (longest
    increasing subsequence), then solve the small pieces between anchors. This keeps an hour of speech fast.
    """
    if not s or not t:
        return []
    if len(s) * len(t) <= 250_000:
        n_s, n_t = len(s), len(t)
        sm = SequenceMatcher(None, s[::-1], t[::-1], autojunk=False)
        return sorted(
            (s0 + n_s - 1 - (a + k), t0 + n_t - 1 - (b + k))
            for a, b, size in sm.get_matching_blocks()
            for k in range(size)
        )
    n = 4

    def grams(seq: list[str]) -> dict[tuple[str, ...], list[int]]:
        out: dict[tuple[str, ...], list[int]] = defaultdict(list)
        for i in range(len(seq) - n + 1):
            out[tuple(seq[i : i + n])].append(i)
        return out

    gs, gt = grams(s), grams(t)
    cand = sorted((ps[0], gt[g][0]) for g, ps in gs.items() if len(ps) == 1 and len(gt.get(g, ())) == 1)
    anchors = _lis(cand)
    # drop anchors overlapping the previous one
    kept: list[tuple[int, int]] = []
    for a in anchors:
        if not kept or (a[0] >= kept[-1][0] + n and a[1] >= kept[-1][1] + n):
            kept.append(a)
    if not kept:  # nothing unique to hold on to: fall back to the direct method on halves
        hs, ht = len(s) // 2, len(t) // 2
        return _match_pairs(s[:hs], t[:ht], s0, t0) + _match_pairs(s[hs:], t[ht:], s0 + hs, t0 + ht)
    pairs: list[tuple[int, int]] = []
    ps, pt = 0, 0
    for a_s, a_t in kept:
        pairs += _match_pairs(s[ps:a_s], t[pt:a_t], s0 + ps, t0 + pt)
        pairs += [(s0 + a_s + k, t0 + a_t + k) for k in range(n)]
        ps, pt = a_s + n, a_t + n
    pairs += _match_pairs(s[ps:], t[pt:], s0 + ps, t0 + pt)
    return pairs


def _lis(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Longest chain of pairs increasing in both coordinates (pairs are sorted by the first one)."""
    import bisect

    tails: list[int] = []  # smallest t-value ending a chain of each length
    tail_idx: list[int] = []
    prev = [-1] * len(pairs)
    for i, (_a, b) in enumerate(pairs):
        k = bisect.bisect_left(tails, b)
        if k == len(tails):
            tails.append(b)
            tail_idx.append(i)
        else:
            tails[k] = b
            tail_idx[k] = i
        prev[i] = tail_idx[k - 1] if k else -1
    out = []
    i = tail_idx[-1] if tail_idx else -1
    while i >= 0:
        out.append(pairs[i])
        i = prev[i]
    return out[::-1]


def _extend(cluster: list[int], words: list[Word], taken: set[int], before: int, after: int) -> list[int]:
    """Include misrecognised words at the edges of a sentence (e.g. 'novembre' for 'November').

    At most as many words as the script has unmatched at that edge, only words no other sentence claimed, and
    only while the speech is continuous (no pause longer than 0.7 s).
    """
    first, last = cluster[0], cluster[-1]
    i = last + 1
    while after > 0 and i < len(words) and i not in taken and words[i].start - words[i - 1].end < 0.7:
        last = i
        after -= 1
        i += 1
    i = first - 1
    while before > 0 and i >= 0 and i not in taken and words[i + 1].start - words[i].end < 0.7:
        first = i
        before -= 1
        i -= 1
    return [first, *cluster[1:-1], last] if len(cluster) > 1 or first != last else [first]


def align_sentences(words: list[Word], sentences: list[ScriptSentence]) -> list[SentenceTiming]:
    t_tokens: list[str] = []
    t_word: list[int] = []
    for wi, w in enumerate(words):
        for tok in norm_tokens(w.text):
            t_tokens.append(tok)
            t_word.append(wi)
    s_tokens: list[str] = []
    s_sent: list[int] = []
    s_first: list[int] = []  # first token position of each sentence
    counts: list[int] = []
    for si, s in enumerate(sentences):
        toks = norm_tokens(s.text)
        s_first.append(len(s_tokens))
        counts.append(len(toks))
        s_tokens.extend(toks)
        s_sent.extend([si] * len(toks))

    matched: dict[int, list[tuple[int, int]]] = defaultdict(list)  # sentence → (transcript word, script pos)
    for si_tok, ti_tok in _match_pairs(s_tokens, t_tokens):
        matched[s_sent[si_tok]].append((t_word[ti_tok], si_tok))

    clusters: list[list[int]] = []
    edges: list[tuple[int, int]] = []  # unmatched script words before / after the matched part
    for si in range(len(sentences)):
        pairs = sorted(matched.get(si, []))
        cl = _largest_cluster(sorted({w for w, _ in pairs}), CLUSTER_GAP)
        clusters.append(cl)
        if cl:
            pos = [p for w, p in pairs if cl[0] <= w <= cl[-1]]
            edges.append((min(pos) - s_first[si], s_first[si] + counts[si] - 1 - max(pos)))
        else:
            edges.append((0, 0))
    taken = {i for c in clusters for i in c}
    out: list[SentenceTiming] = []
    prev_end = 0.0
    for si, s in enumerate(sentences):
        cluster = clusters[si]
        score = len(cluster) / counts[si] if counts[si] else 0.0
        if cluster and score >= 0.3:
            cluster = _extend(cluster, words, taken, *edges[si])
        if not cluster or score < 0.3:
            out.append(
                SentenceTiming(
                    scene_id=s.scene_id,
                    index=s.index,
                    text=s.text,
                    start=None,
                    end=None,
                    score=round(score, 3),
                    status="missing",
                )
            )
            continue
        start, end = words[cluster[0]].start, words[cluster[-1]].end
        start = max(start, prev_end)  # keep the order of the script
        end = max(end, start + 0.05)
        prev_end = end
        out.append(
            SentenceTiming(
                scene_id=s.scene_id,
                index=s.index,
                text=s.text,
                start=round(start, 3),
                end=round(end, 3),
                score=round(min(1.0, score), 3),
                status="aligned" if score >= 0.6 else "partial",
                word_range=(cluster[0], cluster[-1]),
            )
        )
    return out


def proportional_timings(sentences: list[ScriptSentence], start: float, end: float) -> list[SentenceTiming]:
    """Without a transcript: spread the sentences over the speech by word count (timing level 'recorded')."""
    counts = [max(1, len(norm_tokens(s.text))) for s in sentences]
    total = sum(counts) or 1
    span = max(0.0, end - start)
    t = start
    out = []
    for s, c in zip(sentences, counts, strict=True):
        d = span * c / total
        out.append(
            SentenceTiming(
                scene_id=s.scene_id,
                index=s.index,
                text=s.text,
                start=round(t, 3),
                end=round(t + d, 3),
                score=0.0,
                status="estimated",
            )
        )
        t += d
    return out


def keep_ranges(timings: list[SentenceTiming], words: list[Word], lo: float, hi: float) -> list[tuple[float, float]]:
    """The parts of the recording that the edit uses for one scene, in source seconds.

    * every recognised sentence, with a little air before and after;
    * pauses longer than ``MAX_PAUSE`` and false starts / earlier readings between sentences are left out;
    * if a sentence was not recognised, everything between its neighbours is kept, so speech is never dropped
      just because recognition failed.
    """
    found = [t for t in timings if t.start is not None]
    if not found:
        return [(lo, hi)] if hi > lo else []
    used_words: set[int] = set()
    for t in found:
        if t.word_range:
            used_words.update(range(t.word_range[0], t.word_range[1] + 1))
    ranges: list[list[float]] = []
    prev: SentenceTiming | None = None
    for t in timings:
        if t.start is None:
            continue
        a, b = max(lo, t.start - LEAD_PAD), min(hi, t.end + TAIL_PAD)
        if prev is None:
            ranges.append([a, b])
        else:
            between = [t2 for t2 in timings if prev.index < t2.index < t.index]
            missing_between = any(t2.start is None for t2 in between)
            gap_words = [
                i for i, w in enumerate(words) if w.start >= prev.end and w.end <= t.start and i not in used_words
            ]
            gap = t.start - prev.end
            if missing_between or (gap <= MAX_PAUSE and not gap_words):
                ranges[-1][1] = max(ranges[-1][1], b)
            else:
                a = max(a, ranges[-1][1])
                if b > a:
                    ranges.append([a, b])
        prev = t
    # unrecognised sentences at the very start or end of the scene: keep that speech too
    first, last = found[0], found[-1]
    if any(t.start is None for t in timings if t.index < first.index):
        ranges[0][0] = lo
    if any(t.start is None for t in timings if t.index > last.index):
        ranges[-1][1] = hi
    return [(round(a, 3), round(b, 3)) for a, b in ranges if b - a > 0.05]
