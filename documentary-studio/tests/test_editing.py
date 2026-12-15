import shutil
import subprocess
from pathlib import Path

import pytest
from fakes import FakeTranscriber

from documentary_studio.editing.align import align_sentences, keep_ranges, norm_tokens, scene_sentences
from documentary_studio.editing.plan import (
    AssetInput,
    EditPlanner,
    NarrationInput,
    PlannerParams,
    SceneInput,
    SentenceSpan,
)
from documentary_studio.editing.transcribe import Word, glossary_prompt

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required")

SCRIPT = """## Return
[presenter: intro then voice-over]
[on-screen: Artemis I]
Welcome back to the Moon. On November 16, 2022, NASA launched the SLS rocket. The Orion spacecraft flew around the Moon.

## Splashdown
[presenter: voice-over]
Orion returned safely to Earth. The crew capsule landed in the Pacific Ocean.
"""


def words_from(text: str, t0: float = 0.0, step: float = 0.4) -> list[Word]:
    out = []
    for tok in text.split():
        if tok == "[pause]":
            t0 += 1.5
            continue
        out.append(Word(text=tok, start=round(t0, 3), end=round(t0 + step * 0.8, 3)))
        t0 += step
    return out


# ---------------------------------------------------------------- alignment


def test_alignment_last_reading_wins_and_misrecognition_is_tolerated():
    sents = scene_sentences("s", "The rocket launched in November. Orion flew around the Moon. It came back safely.")
    spoken = "the rocket launched in novembre [pause] orion flew around the uh orion flew around the moon it came back safely"
    words = words_from(spoken)
    t = align_sentences(words, sents)
    assert [x.status for x in t] == ["aligned", "aligned", "aligned"]
    assert t[0].word_range == (0, 4)  # 'novembre' belongs to sentence 1
    assert words[t[1].word_range[0]].text == "orion" and t[1].word_range[0] == 10  # the second reading
    ranges = keep_ranges(t, words, 0.0, 10.0)
    assert len(ranges) == 2  # the false start between the sentences is cut out
    assert ranges[0][1] < words[5].start and ranges[1][0] > words[8].end


def test_unrecognised_sentence_keeps_its_speech():
    sents = scene_sentences("s", "First sentence here. Zzz qqq vvv www. Third sentence ends it.")
    words = words_from("first sentence here [pause] mumble grumble [pause] third sentence ends it")
    t = align_sentences(words, sents)
    assert t[1].status == "missing"
    ranges = keep_ranges(t, words, 0.0, 20.0)
    assert len(ranges) == 1  # nothing between the neighbours is dropped


def test_alignment_is_fast_on_an_hour_of_speech():
    import random
    import time

    random.seed(3)
    vocab = [f"w{i}" for i in range(3000)]
    weights = [1 / (i + 1) for i in range(3000)]
    text = " ".join(" ".join(random.choices(vocab, weights, k=16)).capitalize() + "." for _ in range(600))
    sents = scene_sentences("x", text)
    toks = [t for s in sents for t in norm_tokens(s.text)]
    words = [Word(text="xx" if i % 7 == 0 else w, start=i * 0.4, end=i * 0.4 + 0.3) for i, w in enumerate(toks)]
    t0 = time.perf_counter()
    res = align_sentences(words, sents)
    assert time.perf_counter() - t0 < 5
    assert sum(r.status != "missing" for r in res) == 600


def test_glossary_prompt_collects_names():
    assert glossary_prompt(["NASA launched the Space Launch System from Kennedy.", "Orion and NASA"]) == (
        "NASA, Space Launch System, Kennedy, Orion"
    )


# ---------------------------------------------------------------- planner (pure)


def _scene(policy_mode="intro_then_vo", assets=None, **kw):
    n = NarrationInput(
        recording_id="r1",
        kind="av",
        timing="aligned",
        ranges=[(0.5, 6.0), (8.0, 20.0)],
        sentences=[
            SentenceSpan(index=0, text="Welcome back to the Moon.", start=0.6, end=2.5),
            SentenceSpan(index=1, text="On November 16, 2022, NASA launched the SLS rocket.", start=2.7, end=5.8),
            SentenceSpan(index=2, text="The Orion spacecraft flew around the Moon.", start=8.1, end=13),
            SentenceSpan(index=3, text="It returned safely to Earth.", start=13.2, end=19.8),
        ],
    )
    if assets is None:
        assets = [
            AssetInput(id="a1", kind="video", text="SLS rocket launch night", duration_s=12, relevance=0.5),
            AssetInput(id="a2", kind="video", text="Orion spacecraft moon flyby", duration_s=6, relevance=0.4),
            AssetInput(id="a3", kind="image", text="Earth splashdown capsule", relevance=0.3),
        ]
    return SceneInput(id="s1", number=1, title="Return", presenter_mode=policy_mode, narration=n, assets=assets, **kw)


def test_mixed_plan_matches_sentences_and_is_deterministic():
    p1 = EditPlanner().plan([_scene()])
    p2 = EditPlanner().plan([_scene()])
    assert p1.model_dump() == p2.model_dump()
    assert p1.duration_us == 17_500_000  # 5.5 s + 12 s of kept narration
    broll = [i for i in p1.items if i.track == "broll"]
    pres = [i for i in p1.items if i.track == "presenter"]
    assert pres[0].start_us == 0 and pres[0].src_in_us == 500_000  # intro on camera, in sync with the audio
    assert [b.ref_id for b in broll] == ["a2", "a3"]  # Orion under the Orion sentence, Earth image under Earth
    assert "orion" in broll[0].note and broll[1].effects["ken_burns"]
    assert all(b.duration_us >= 2_500_000 for b in broll)  # no slivers
    dates = [i for i in p1.items if i.track == "text" and i.text["kind"] == "date"]
    assert dates and "suggested" in dates[0].flags
    narration = [i for i in p1.items if i.track == "narration"]
    assert [(n.src_in_us, n.src_out_us) for n in narration] == [(500_000, 6_000_000), (8_000_000, 20_000_000)]


def test_no_footage_gives_slate_or_presenter_never_random_media():
    vo = _scene("voice_over", assets=[])
    plan = EditPlanner().plan([vo])
    slates = [i for i in plan.items if i.ref_type == "slate"]
    assert len(slates) == 1 and slates[0].duration_us == plan.duration_us
    assert "needs_footage" in slates[0].flags and plan.scenes[0].attention
    assert not [i for i in plan.items if i.ref_type == "asset"]
    on_cam = EditPlanner().plan([_scene("on_camera", assets=[])])
    assert not [i for i in on_cam.items if i.ref_type == "slate"]
    assert sum(i.duration_us for i in on_cam.items if i.track == "presenter") == on_cam.duration_us
    assert any("presenter" in x for x in on_cam.scenes[0].info)


def test_policies_pip_and_presenter_led():
    pip = EditPlanner(PlannerParams(policy="pip")).plan([_scene()])
    pres = [i for i in pip.items if i.track == "presenter"]
    assert pres and all("pip" in i.effects for i in pres)
    assert sum(i.duration_us for i in pip.items if i.track == "broll") == pip.duration_us
    led = EditPlanner(PlannerParams(policy="presenter_led")).plan([_scene()])
    on_cam = sum(i.duration_us for i in led.items if i.track == "presenter")
    cut = sum(i.duration_us for i in led.items if i.track == "broll")
    assert on_cam + cut == led.duration_us and on_cam > 0 and cut > 0


def test_chapter_crossfade_and_estimated_scene():
    est = SceneInput(
        id="s2",
        number=2,
        title="Next",
        chapter_start=True,
        presenter_mode="voice_over",
        narration=NarrationInput(
            timing="estimated", estimated_s=8, sentences=[SentenceSpan(index=0, text="More.", start=0, end=8)]
        ),
    )
    plan = EditPlanner().plan([_scene(), est])
    first_of_2 = next(i for i in plan.items if i.scene_id == "s2" and i.track == "broll")
    assert first_of_2.transition_in == {"type": "crossfade", "duration_us": 500_000}
    assert not [i for i in plan.items if i.scene_id == "s2" and i.track == "narration"]


# ---------------------------------------------------------------- service (project → timeline)


def _clip(path: Path, seconds: float, video: bool = True) -> Path:
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    if video:
        cmd += ["-f", "lavfi", "-i", f"testsrc=d={seconds}:s=160x90:r=25"]
    cmd += ["-f", "lavfi", "-i", f"sine=d={seconds}"]
    if video:
        cmd += ["-c:v", "libx264"]
    cmd += ["-c:a", "aac", "-shortest", str(path)]
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture
def project(ctx, moon, tmp_path):
    pid = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(pid, SCRIPT)
    scenes = ctx.scripts.get_script(pid).scenes
    # approved footage for scene 1, a candidate that is never approved
    clip = _clip(tmp_path / "orion_spacecraft_moon.mp4", 8)
    a = ctx.media.import_local(pid, [clip], "own", scene_id=scenes[0].id)[0]
    ctx.media.approve(pid, scenes[0].id, a.id)
    other = _clip(tmp_path / "pasta_restaurant.mp4", 8)
    ctx.media.import_local(pid, [other], "own", scene_id=scenes[0].id)
    return pid, scenes, a


def _take(ctx, pid, scene_id, seconds):
    sess = ctx.recording.start_session(pid, "scene", "cam", "mic")
    t = ctx.recording.begin_take(pid, sess, scene_id, "av")
    _clip(Path(t.file_path), seconds)
    return ctx.recording.finish_take(pid, t.id)


@needs_ffmpeg
def test_generate_timeline_versions_from_a_project(ctx, project):
    pid, scenes, asset = project
    fake = FakeTranscriber()
    ctx.editing._factory = lambda m, d: fake
    take = _take(ctx, pid, scenes[0].id, 12)

    # 1. not transcribed yet: the take is used as a whole, scene 2 is estimated and flagged
    v1 = ctx.editing.generate(pid)
    assert v1.version == 1 and v1.is_current and v1.attention >= 1
    rep = {r.number: r for r in v1.scenes}
    assert rep[1].timing == "recorded" and rep[2].timing == "estimated"
    assert any("Not recorded yet" in a for a in rep[2].attention)
    used = {i.ref_id for i in v1.items if i.ref_type == "asset"}
    assert used == {asset.id}  # only the approved clip, never the unapproved candidate
    assert any(i.ref_type == "slate" for i in v1.items if i.scene_id == scenes[1].id)
    assert any(i.track == "narration" and i.ref_id == take.id for i in v1.items)

    # 2. transcribe (with a false start) → exact cuts
    fake.spoken[take.id] = (
        "welcome back to the moon on november 16 2022 nasa launched [pause] on november 16 2022 nasa launched "
        "the sls rocket the orion spacecraft flew around the moon"
    )
    status = ctx.editing.transcription_status(pid)
    assert [s.transcribed for s in status] == [False]
    rep_t = ctx.editing.transcribe(pid)
    assert rep_t.transcribed == 1 and not rep_t.errors
    assert fake.calls[0][1] == "en" and "NASA" in fake.calls[0][2]  # language + glossary from the script
    assert ctx.editing.transcription_status(pid)[0].transcribed
    assert ctx.editing.transcribe(pid).transcribed == 0  # nothing left to do
    v2 = ctx.editing.generate(pid)
    assert v2.version == 2 and v2.is_current
    assert {r.number: r.timing for r in v2.scenes}[1] == "aligned"
    narr = [i for i in v2.items if i.track == "narration"]
    assert len(narr) == 2  # the first, broken reading is cut out
    assert sum(i.duration_us for i in narr) < 12_000_000
    assert [t.version for t in ctx.editing.list_timelines(pid)] == [2, 1]  # v1 kept
    ctx.editing.set_current(pid, v1.id)
    assert ctx.editing.get_timeline(pid).version == 1
    # the recording itself is untouched (read-only original still there)
    assert Path(take.file_path).exists()


@needs_ffmpeg
def test_continuous_recording_without_transcript_uses_markers(ctx, project):
    pid, scenes, _ = project
    sess = ctx.recording.start_session(pid, "continuous", "cam", "mic")
    t = ctx.recording.begin_take(pid, sess, None, "av")
    ctx.recording.add_marker(pid, t.id, 0, "scene_start", scenes[0].id)
    ctx.recording.add_marker(pid, t.id, 6_000_000, "scene_start", scenes[1].id)
    _clip(Path(t.file_path), 10)
    ctx.recording.finish_take(pid, t.id)
    inputs = ctx.editing.scene_inputs(pid)
    assert inputs[0].narration.ranges == [(0.0, 6.0)] and inputs[0].narration.timing == "recorded"
    assert inputs[1].narration.ranges[0][0] == 6.0
    plan = ctx.editing.plan(pid)
    assert all(r.timing == "recorded" for r in plan.scenes)


def test_settings_default_policy_follows_project(ctx, moon):
    pid = ctx.projects.create_project(moon.model_copy(update={"presentation_style": "pip"})).id
    assert ctx.editing.default_params(pid).policy == "pip"
