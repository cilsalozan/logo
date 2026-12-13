import pytest
from fakes import FakeProvider

from documentary_studio.core.errors import ValidationError
from documentary_studio.db.project_models import Recording, RecordingSession
from documentary_studio.research.service import ItemCreate, SourceCreate
from documentary_studio.script.service import SceneUpdate
from documentary_studio.script.text import estimate_duration_us, extract_keywords, parse_script, render_script

SCRIPT = """# Back to the Moon

## Humanity's Return
[presenter: on camera]
[chapter]
[visuals: Apollo archival footage; Moon surface]
[keywords: Artemis program, Apollo 11]
For more than half a century, humanity has dreamed of returning to the Moon.

Now NASA is going back.

## The Rocket
[presenter: voice-over]
On November 16, 2022, NASA launched the Space Launch System from Kennedy Space Center in Florida.
"""


@pytest.fixture
def pid(ctx, moon):
    return ctx.projects.create_project(moon).id


def test_parse_and_render_roundtrip():
    specs = parse_script(SCRIPT)
    assert [s.title for s in specs] == ["Humanity's Return", "The Rocket"]
    assert specs[0].presenter_mode == "on_camera" and specs[0].chapter_start
    assert specs[0].keywords == ["Artemis program", "Apollo 11"]
    assert specs[0].narration.endswith("Now NASA is going back.")
    assert parse_script(render_script("Back to the Moon", specs)) == specs


def test_auto_split_without_headings():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 60 + "." for i in range(6))
    specs = parse_script(text, target_scene_seconds=60, wpm=150)
    assert 2 <= len(specs) <= 6 and all(s.title for s in specs)


def test_duration_and_keywords():
    assert 3_500_000 < estimate_duration_us("word " * 10 + ".", 150) < 4_600_000
    kws = extract_keywords("NASA launched the Space Launch System from Kennedy Space Center. The Orion capsule flew.")
    assert "Space Launch System" in kws and "Kennedy Space Center" in kws


def test_apply_text_and_edit_preserves_ids_and_links(ctx, pid):
    rep = ctx.scripts.apply_text(pid, SCRIPT)
    assert rep.added == 2
    script = ctx.scripts.get_script(pid)
    assert script.title == "Back to the Moon"
    s1, s2 = script.scenes
    assert (s1.stable_key, s2.stable_key) == ("scene_001", "scene_002")
    ctx.scripts.set_approved(pid, [s1.id, s2.id], True)
    # give scene 2 a recording so it must never be deleted
    h = ctx.projects.open_project(pid)
    with h.session() as s:
        sess = RecordingSession(project_id=pid, mode="scene")
        s.add(sess)
        s.flush()
        s.add(Recording(session_id=sess.id, scene_id=s2.id, file_path="Recording/x.mp4"))

    edited = SCRIPT.replace("Now NASA is going back.", "Now NASA is finally going back.")
    edited = edited[: edited.index("## The Rocket")] + "## A New Era\nA brand new scene about the Gateway station.\n"
    rep = ctx.scripts.apply_text(pid, edited)
    assert (rep.updated, rep.added, rep.archived, rep.reapproval_needed) == (1, 1, 1, 1)
    script = ctx.scripts.get_script(pid, include_archived=True)
    by_key = {s.stable_key: s for s in script.scenes}
    assert by_key["scene_001"].id == s1.id and not by_key["scene_001"].approved  # narration changed
    assert by_key["scene_002"].archived and by_key["scene_002"].id == s2.id
    assert "scene_003" in by_key  # key 002 not reused
    assert len(ctx.scripts.list_snapshots(pid)) == 1
    restored = ctx.scripts.restore_snapshot(pid, ctx.scripts.list_snapshots(pid)[0].id)
    assert restored.added >= 1


def test_scene_operations(ctx, pid):
    ctx.scripts.apply_text(pid, SCRIPT)
    s1, s2 = ctx.scripts.get_script(pid).scenes
    new = ctx.scripts.add_scene(pid, after_scene_id=s1.id, title="Interlude")
    assert [s.title for s in ctx.scripts.get_script(pid).scenes] == ["Humanity's Return", "Interlude", "The Rocket"]
    with pytest.raises(ValidationError):
        ctx.scripts.set_approved(pid, [new.id], True)  # empty narration
    upd = ctx.scripts.update_scene(
        pid,
        new.id,
        SceneUpdate(
            narration_text="Fifty years passed.", presenter_mode="voice_over", search_keywords=["Moon", "Gateway"]
        ),
    )
    assert upd.est_duration_us > 0 and upd.search_keywords == ["Moon", "Gateway"]
    assert "## Interlude" in ctx.scripts.get_script(pid).full_text
    ctx.scripts.move_scene(pid, new.id, +1)
    assert ctx.scripts.get_script(pid).scenes[-1].id == new.id
    assert ctx.scripts.remove_scene(pid, new.id) == "deleted"
    assert len(ctx.scripts.get_script(pid).scenes) == 2
    assert ctx.scripts.suggest_keywords(pid, s2.id)


def test_outline_without_ai(ctx, pid):
    src = ctx.research.add_source(pid, SourceCreate(url="https://www.nasa.gov/a", title="NASA"))
    for y in (1969, 1972, 2022):
        it = ctx.research.add_item(pid, ItemCreate(source_id=src.id, text=f"Event in {y} happened.", event_date=str(y)))
        ctx.research.set_approved(pid, [it.id], True)
    rep = ctx.scripts.create_outline(pid)
    scenes = ctx.scripts.get_script(pid).scenes
    assert rep.added == len(scenes) and scenes[0].title == "Opening" and scenes[-1].title == "Closing"
    assert sum(len(s.fact_refs) for s in scenes) == 3
    with pytest.raises(ValidationError):
        ctx.scripts.create_outline(pid)


def test_ai_generation_uses_only_approved_facts_and_drops_invented_ids(ctx, pid):
    with pytest.raises(ValidationError):
        ctx.scripts.generate_with_ai(pid, FakeProvider(lambda r: {}))
    src = ctx.research.add_source(pid, SourceCreate(url="https://www.nasa.gov/a", title="NASA"))
    ok = ctx.research.add_item(
        pid, ItemCreate(source_id=src.id, text="SLS launched on 16 November 2022.", approved=True)
    )
    ctx.research.add_item(pid, ItemCreate(source_id=src.id, text="Unapproved claim.", approved=False))

    def respond(req):
        assert ok.id in req.messages[0].content and "Unapproved claim" not in req.messages[0].content
        return {
            "title": "Back to the Moon",
            "scenes": [
                {
                    "title": "Launch",
                    "narration": "On 16 November 2022 the SLS rocket lifted off.",
                    "presenter": "intro_then_vo",
                    "chapter_start": True,
                    "visual_description": "SLS launch",
                    "search_keywords": ["SLS launch"],
                    "footage_types": ["rocket launch"],
                    "on_screen_text": "16 NOV 2022",
                    "graphics": [],
                    "fact_ids": [ok.id, "invented-id"],
                }
            ],
        }

    fake = FakeProvider(respond)
    rep = ctx.scripts.generate_with_ai(pid, fake)
    assert rep.added == 1
    sc = ctx.scripts.get_script(pid).scenes[0]
    assert sc.fact_refs == [ok.id] and sc.presenter_mode == "intro_then_vo" and sc.on_screen_text == "16 NOV 2022"
    assert fake.requests[0].json_schema["required"] == ["title", "scenes"]
