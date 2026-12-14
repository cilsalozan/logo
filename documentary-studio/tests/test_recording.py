import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from documentary_studio.core.errors import ValidationError
from documentary_studio.db.enums import SceneStatus
from documentary_studio.recording.teleprompter import block_at, paragraphs, reading_seconds

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required")

SCRIPT = """## Opening
[presenter: on camera]
Hello and welcome.

This is the second paragraph.

## The Rocket
[presenter: voice-over]
The rocket launched in November.
"""


@pytest.fixture
def pid(ctx, moon):
    p = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(p, SCRIPT)
    return p


def write_clip(path: Path, seconds: float = 2.0) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=d={seconds}:s=160x90:r=25",
            "-f",
            "lavfi",
            "-i",
            f"sine=d={seconds}",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


def scenes(ctx, pid):
    return ctx.scripts.get_script(pid).scenes


def test_teleprompter_model(ctx, pid):
    blocks = ctx.recording.teleprompter_blocks(pid)
    assert [b.title for b in blocks] == ["Opening", "The Rocket"]
    assert blocks[0].on_camera and not blocks[1].on_camera
    assert blocks[0].text == "Hello and welcome.\n\nThis is the second paragraph."
    assert paragraphs("a\n b\n\n\nc") == ["a b", "c"]
    assert reading_seconds("one two three four five", 150) == pytest.approx(2.0)
    assert block_at(blocks, [0, 100], 50) == 0 and block_at(blocks, [0, 100], 150) == 1


@needs_ffmpeg
def test_scene_takes_are_numbered_protected_and_selected(ctx, pid):
    sc = scenes(ctx, pid)[0]
    sess = ctx.recording.start_session(pid, "scene", "cam-1", "mic-1", "1920x1080", 30)
    t1 = ctx.recording.begin_take(pid, sess, sc.id, "av")
    assert t1.status == "recording" and t1.take_number == 1
    assert Path(t1.file_path).parent.name == "Scene_001" and t1.file_path.endswith(".mkv")
    write_clip(Path(t1.file_path))
    t1 = ctx.recording.finish_take(pid, t1.id, duration_us=1_900_000)
    assert t1.status == "ok" and t1.is_selected and t1.duration_s == pytest.approx(2.0, abs=0.2)
    if os.name != "nt":
        assert not os.stat(t1.file_path).st_mode & stat.S_IWUSR  # original is read-only
    assert ctx.scripts.get_scene(pid, sc.id).status == SceneStatus.RECORDED

    t2 = ctx.recording.begin_take(pid, sess, sc.id, "av")
    assert t2.take_number == 2 and t2.file_path != t1.file_path
    write_clip(Path(t2.file_path), 1.0)
    t2 = ctx.recording.finish_take(pid, t2.id)
    assert not t2.is_selected  # the first good take stays selected
    ctx.recording.select_take(pid, t2.id)
    st = {s.scene_id: s for s in ctx.recording.scene_status(pid)}[sc.id]
    assert st.selected_take_id == t2.id and st.takes == 2 and st.recorded

    # rejecting the selected take selects the newest remaining one; the file is kept
    ctx.recording.reject_take(pid, t2.id)
    assert Path(t2.file_path).exists()
    st = {s.scene_id: s for s in ctx.recording.scene_status(pid)}[sc.id]
    assert st.selected_take_id == t1.id and st.takes == 1
    with pytest.raises(ValidationError, match="rejected"):
        ctx.recording.select_take(pid, t2.id)
    assert ctx.recording.restore_take(pid, t2.id).status == "ok"


@needs_ffmpeg
def test_script_change_flags_take(ctx, pid):
    from documentary_studio.script.service import SceneUpdate

    sc = scenes(ctx, pid)[0]
    sess = ctx.recording.start_session(pid, "scene", "cam", "mic")
    t = ctx.recording.begin_take(pid, sess, sc.id, "av")
    write_clip(Path(t.file_path), 1.0)
    ctx.recording.finish_take(pid, t.id)
    ctx.scripts.update_scene(pid, sc.id, SceneUpdate(narration_text="Completely different words now."))
    assert ctx.recording.get_take(pid, t.id).script_changed
    assert {s.scene_id: s for s in ctx.recording.scene_status(pid)}[sc.id].script_changed


@needs_ffmpeg
def test_continuous_recording_markers_and_segments(ctx, pid):
    s1, s2 = scenes(ctx, pid)
    sess = ctx.recording.start_session(pid, "continuous", "cam", "mic")
    t = ctx.recording.begin_take(pid, sess, None, "av")
    assert "Continuous" in t.file_path and t.scene_id is None
    ctx.recording.add_marker(pid, t.id, 0, "scene_start", s1.id)
    ctx.recording.add_marker(pid, t.id, 1_200_000, "retake_flag", s1.id)
    ctx.recording.add_marker(pid, t.id, 1_500_000, "scene_start", s2.id)
    write_clip(Path(t.file_path), 3.0)
    ctx.recording.finish_take(pid, t.id)
    segs = ctx.recording.continuous_segments(pid, t.id)
    assert [(g.scene_id, g.start_us) for g in segs] == [(s1.id, 0), (s2.id, 1_500_000)]
    assert segs[1].end_us == pytest.approx(3_000_000, abs=200_000)
    st = ctx.recording.scene_status(pid)
    assert all(x.in_continuous and x.recorded for x in st)
    assert ctx.scripts.get_scene(pid, s2.id).status == SceneStatus.RECORDED
    with pytest.raises(ValidationError, match="Continuous"):
        ctx.recording.select_take(pid, t.id)
    assert len(ctx.recording.list_takes(pid, continuous=True)) == 1


@needs_ffmpeg
def test_crash_recovery(ctx, pid):
    sc = scenes(ctx, pid)[0]
    sess = ctx.recording.start_session(pid, "scene", "cam", "mic")
    t = ctx.recording.begin_take(pid, sess, sc.id, "av")
    write_clip(Path(t.file_path), 1.0)  # file written, but the app "crashed" before finish_take
    empty = ctx.recording.begin_take(pid, sess, sc.id, "av")  # reserved but nothing written
    recovered = ctx.recording.recover_interrupted(pid)
    assert [r.id for r in recovered] == [t.id] and recovered[0].status == "recovered" and recovered[0].is_selected
    with pytest.raises(ValidationError):
        ctx.recording.get_take(pid, empty.id)


def test_abort_without_data_removes_reservation(ctx, pid):
    sc = scenes(ctx, pid)[0]
    sess = ctx.recording.start_session(pid, "scene", None, "mic")
    t = ctx.recording.begin_take(pid, sess, sc.id, "audio_only")
    assert t.file_path.endswith(".mka")
    assert ctx.recording.abort_take(pid, t.id, "device lost") is None
    assert ctx.recording.list_takes(pid, sc.id) == []


def test_validation(ctx, pid):
    with pytest.raises(ValidationError, match="camera or a microphone"):
        ctx.recording.start_session(pid, "scene", None, None)
    sess = ctx.recording.start_session(pid, "scene", "cam", None)
    with pytest.raises(ValidationError, match="scene"):
        ctx.recording.begin_take(pid, sess, None, "av")
    d = ctx.recording.disk_status(pid)
    assert d.free_bytes > 0 and d.minutes_left_hd > 0


@needs_ffmpeg
def test_free_recording_without_script_then_assign(ctx, moon):
    pid = ctx.projects.create_project(moon).id  # brand-new project: no script at all
    sess = ctx.recording.start_session(pid, "free", None, "mic")
    t1 = ctx.recording.begin_take(pid, sess, None, "audio_only")
    assert Path(t1.file_path).parent.name == "Free" and t1.file_path.endswith(".mka") and t1.scene_id is None
    write_clip(Path(t1.file_path), 1.0)
    t1 = ctx.recording.finish_take(pid, t1.id)
    assert t1.status == "ok" and not t1.is_selected
    sess2 = ctx.recording.start_session(pid, "free", "cam", "mic")
    t2 = ctx.recording.begin_take(pid, sess2, None, "av")
    assert t2.take_number == 2  # numbered across sessions, never reusing a name
    write_clip(Path(t2.file_path), 1.0)
    t2 = ctx.recording.finish_take(pid, t2.id)
    assert [t.id for t in ctx.recording.list_takes(pid, free=True)] == [t2.id, t1.id]
    with pytest.raises(ValidationError, match="Assign"):
        ctx.recording.select_take(pid, t1.id)

    # the script is written afterwards; the takes are assigned to its scenes
    ctx.scripts.apply_text(pid, SCRIPT)
    sc = scenes(ctx, pid)
    a1 = ctx.recording.assign_take(pid, t1.id, sc[0].id)
    assert a1.is_selected and a1.scene_label == "Scene 1 · Opening" and not a1.script_changed
    assert ctx.scripts.get_scene(pid, sc[0].id).status == SceneStatus.RECORDED
    assert [t.id for t in ctx.recording.list_takes(pid, sc[0].id)] == [t1.id]
    a2 = ctx.recording.assign_take(pid, t2.id, sc[0].id)
    assert not a2.is_selected  # the first assigned take stays the chosen one
    # moving the chosen take to another scene promotes the remaining take
    ctx.recording.assign_take(pid, t1.id, sc[1].id)
    st = {s.scene_id: s for s in ctx.recording.scene_status(pid)}
    assert st[sc[0].id].selected_take_id == t2.id and st[sc[1].id].selected_take_id == t1.id
    # unassigning keeps the file and the take
    un = ctx.recording.assign_take(pid, t1.id, None)
    assert un.scene_id is None and not un.is_selected and Path(un.file_path).exists()
    assert not {s.scene_id: s for s in ctx.recording.scene_status(pid)}[sc[1].id].recorded
    # scene and continuous takes cannot be re-assigned this way
    sess3 = ctx.recording.start_session(pid, "scene", "cam", "mic")
    t3 = ctx.recording.begin_take(pid, sess3, sc[0].id, "av")
    write_clip(Path(t3.file_path), 1.0)
    ctx.recording.finish_take(pid, t3.id)
    with pytest.raises(ValidationError, match="Only free"):
        ctx.recording.assign_take(pid, t3.id, sc[1].id)
