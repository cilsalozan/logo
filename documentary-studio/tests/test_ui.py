"""Offscreen UI smoke tests (QT_QPA_PLATFORM=offscreen)."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

pytest.importorskip("PySide6.QtWidgets")

from documentary_studio.ui.main_window import NAV, MainWindow
from documentary_studio.ui.pages.new_project_dialog import NewProjectDialog
from documentary_studio.ui.state import AppState


@pytest.fixture
def window(qtbot, ctx):
    w = MainWindow(AppState(ctx))
    qtbot.addWidget(w)
    w.show()
    return w


def test_navigation_covers_all_sections(window):
    assert [label for _, label in NAV] == [
        "Dashboard",
        "Projects",
        "Research",
        "Script & Scenes",
        "Media Library",
        "Recording Studio",
        "Automatic Edit",
        "Render & Export",
        "Settings",
    ]
    for row in range(len(NAV)):
        window.nav.setCurrentRow(row)
        assert window.stack.currentIndex() == row


def test_open_project_updates_ui(window, ctx, moon, qtbot):
    pid = ctx.projects.create_project(moon).id
    window.state.open_project(pid)
    assert moon.title in window.project_label.text()
    assert "Research" in window.stage_label.text()
    assert window.dashboard.tracker.isVisibleTo(window.dashboard)
    window.go_to("projects")
    assert window.projects_page.form.title.text() == moon.title
    window.projects_page.form.title.setText("Artemis")
    window.projects_page.save_details()
    assert ctx.projects.get_details(pid).title == "Artemis"
    assert "Artemis" in window.project_label.text()


def test_new_project_dialog_validation(qtbot):
    dlg = NewProjectDialog()
    qtbot.addWidget(dlg)
    dlg._accept()
    assert dlg.result_data is None and "Title" in dlg.error.text()
    dlg.form.title.setText("Moon")
    dlg.form.topic.setPlainText("Artemis")
    dlg._accept()
    assert dlg.result_data is not None and dlg.result_data.title == "Moon"


def test_ffmpeg_check_runs_in_background(window, qtbot):
    qtbot.waitUntil(lambda: window.dashboard.ffmpeg_info is not None, timeout=30000)


def test_research_and_script_pages_end_to_end(window, ctx, moon, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    pid = ctx.projects.create_project(moon).id
    window.state.open_project(pid)
    rp = window.research_page
    window.go_to("research")
    assert rp.stack.currentIndex() == 1
    src = ctx.research.add_wikipedia_article(pid, "Artemis I")
    rp.reload(src.id)
    assert rp.current_source_id() == src.id and "November 16, 2022" in rp.src_text.toPlainText()
    rp.extract_facts()  # no AI provider -> heuristic, background
    qtbot.waitUntil(lambda: len(rp.items) == 3, timeout=10000)
    rp.fact_table.selectAll()
    rp.set_approved(True)
    assert all(i.approved for i in ctx.research.list_items(pid))
    assert "3 approved" in rp.summary.text()

    sp = window.script_page
    window.go_to("script")
    assert not sp.btn_generate.isEnabled()  # no AI provider configured
    sp.outline()
    assert sp.scene_list.count() >= 3
    sp.scene_list.setCurrentRow(0)
    sp.f_narration.setPlainText("For more than half a century, humanity has dreamed of returning to the Moon.")
    assert sp._dirty
    sp.save_scene()
    assert ctx.scripts.get_script(pid).scenes[0].narration_text.startswith("For more than")
    sp.approve([sp.current.id], True)
    assert ctx.scripts.get_script(pid).approved_scenes == 1
    # dashboard reflects research + script progress
    assert "1/" in window.dashboard.tracker.boxes[1].detail.text()


def test_settings_ai_provider_card(window, ctx):
    card = window.settings_page.ai_card
    assert card.list.count() == 1  # "No AI provider" placeholder
    from documentary_studio.ai.manager import ProviderConfigDTO

    ctx.ai.save_config(ProviderConfigDTO(provider_type="ollama", display_name="Local", model="llama3.1"))
    card.refresh()
    assert "Local" in card.list.item(0).text() and "default" in card.list.item(0).text()


def test_media_page_review_flow(window, ctx, moon, qtbot):
    from documentary_studio.ui.pages.media import badge_pixmap

    pid = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(
        pid,
        "## The Landing\n[keywords: Apollo 11, Moon landing]\n[visuals: Moon surface; lunar module]\n"
        "In July 1969 the Apollo 11 lunar module landed on the Moon.\n\n## Launch\nThe rocket launched.\n",
    )
    ctx.media.set_provider_key("pexels", "pexels-key")
    window.state.open_project(pid)
    window.go_to("media")
    page = window.media_page
    assert page.scene_list.count() == 2
    scene_id = page.scene_id
    page.find_for_scene()
    qtbot.waitUntil(lambda: page.gallery.count() > 0, timeout=10000)
    assert "new suggestion" in page.result.text()
    # select a green item and approve it: the download starts automatically
    row = next(
        i
        for i in range(page.gallery.count())
        if page.assets[page.gallery.item(i).data(256)].license.risk == "green"
        and page.assets[page.gallery.item(i).data(256)].kind == "video"
    )
    page.gallery.setCurrentRow(row)
    aid = page.detail.asset.id
    assert page.detail.btn_approve.isEnabled() and not page.detail.btn_download.isEnabled()
    page.approve()
    qtbot.waitUntil(lambda: ctx.media.get_asset(pid, aid).download_status == "done", timeout=15000)
    qtbot.waitUntil(lambda: aid not in page._downloading, timeout=5000)
    assert "Downloaded" in page.detail.dl_status.text()
    assert not badge_pixmap(page.detail.asset).isNull()
    # drag & drop equivalent: assign to the second scene
    second = page.scene_list.item(1).data(256)
    page._assign(aid, second)
    assert ctx.media.list_assets(pid, second)[0].link_approval == "approved"
    assert "approved" in page.result.text()
    assert page.scene_id == scene_id


def test_settings_media_sources_card(window, ctx, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, _t, text, *a, **k: errors.append(text))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    card = window.settings_page.media_card
    row = card.rows["pexels"]
    assert "needs a key" in row.status.text()
    assert not row.btn_save.isEnabled() and "paste the key" in row.btn_save.toolTip()
    assert not row.btn_remove.isEnabled()
    # a wrong key is saved but the live test says it was refused
    row.edit.setText("wrong-key")
    row.save()
    qtbot.waitUntil(lambda: "refused" in row.status.text(), timeout=5000)
    assert errors and "Check that the whole key was copied" in errors[-1]
    # the right key, pasted with quotes and a copied "Authorization:" prefix, works
    row.edit.setText('  "Authorization: pexels-key" ')
    row.edit.returnPressed.emit()
    qtbot.waitUntil(lambda: "works" in row.status.text(), timeout=5000)
    assert row.edit.text() == "" and row.btn_remove.isEnabled() and row.btn_test.isEnabled()
    assert ctx.media.secrets.get(ctx.media._key_name("pexels")) == "pexels-key"
    assert ctx.media.provider_status()[0].has_key
    row.cb.setChecked(False)
    assert ctx.settings.settings.media_providers["pexels"] is False
    assert "switched off" in row.status.text()


def test_media_page_sources_hint_and_dialog(qtbot, ctx, moon, monkeypatch):
    from documentary_studio.ui.pages import media_settings
    from documentary_studio.ui.pages.media import MediaPage

    pid = ctx.projects.create_project(moon).id
    state = AppState(ctx)
    pages: list[str] = []
    state.request_page.connect(pages.append)
    page = MediaPage(state)
    qtbot.addWidget(page)
    page.show()
    state.open_project(pid)
    # no script yet: search is disabled and explains why, with a button to the script page
    assert not page.btn_find_all.isEnabled() and "write the script first" in page.btn_find_all.toolTip()
    assert page.hint.isVisible() and "No scenes yet" in page.hint.label.text()
    page.hint.action_button("Go to Script & Scenes").click()
    assert pages == ["script"]
    ctx.scripts.apply_text(pid, "## Opening\nThe Moon landing.\n")
    page.reload()
    assert page.btn_find_all.isEnabled() and page.btn_find.isEnabled()
    assert "Searching: Wikimedia Commons" in page.sources_line.text()
    assert "Pexels and Pixabay" in page.hint.label.text() and "free API key" in page.hint.label.text()

    def fake_exec(dlg):
        dlg.card.rows["pexels"].edit.setText("pexels-key")
        dlg.card.rows["pexels"].save()
        qtbot.waitUntil(lambda: "works" in dlg.card.rows["pexels"].status.text(), timeout=5000)
        dlg.card.rows["pixabay"].cb.setChecked(False)
        return 0

    monkeypatch.setattr(media_settings.MediaSourcesDialog, "exec", fake_exec)
    page.btn_sources.click()
    assert page.sources_line.text().startswith("Searching: Pexels, ")
    assert not page.hint.isVisible()
    # detail panel: disabled buttons say why
    assert "select an item in the gallery" in page.detail.btn_approve.toolTip()


def test_media_page_footage_filter(qtbot, ctx, moon):
    from documentary_studio.ui.pages.media import MediaPage

    pid = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(pid, "## Return to the Moon\n[keywords: moon, rocket launch]\nThe Moon and the rocket.\n")
    ctx.media.set_provider_key("pexels", "pexels-key")
    state = AppState(ctx)
    page = MediaPage(state)
    qtbot.addWidget(page)
    page.show()
    state.open_project(pid)
    assert not page.f_reset.isEnabled()
    page.find_for_scene()
    qtbot.waitUntil(lambda: not page.is_busy and page.gallery.count() > 0, timeout=15000)
    total = page.gallery.count()
    kinds = {a.kind for a in page.assets.values()}
    assert kinds == {"video", "image"}
    page.f_kind.setCurrentIndex(page.f_kind.findData("image"))  # instantly hides the videos
    assert 0 < page.gallery.count() < total and all(a.kind == "image" for a in page.assets.values())
    assert "hidden by the footage filter (images only)" in page.result.text()
    assert ctx.settings.settings.media_filter.kind == "image" and page.f_reset.isEnabled()
    page.f_max.setValue(5)
    page.f_min.setValue(10)  # max below min is corrected
    assert page.f_max.value() == 10
    page.reset_filter()
    assert page.gallery.count() == total and not ctx.settings.settings.media_filter.active


def _recording_page(qtbot, ctx, moon):
    from fakes import FakeCaptureBackend

    from documentary_studio.ui.pages.recording import RecordingPage

    pid = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(
        pid, "## Opening\nHello and welcome to the Moon.\n\n## Rocket\n[presenter: voice-over]\nThe rocket launched.\n"
    )
    ctx.settings.update(record_countdown_s=0)
    state = AppState(ctx)
    page = RecordingPage(state, backend_factory=FakeCaptureBackend.create)
    qtbot.addWidget(page)
    page.resize(1300, 850)
    page.show()
    state.open_project(pid)
    return pid, page


def test_recording_page_scene_mode(qtbot, ctx, moon):
    pid, page = _recording_page(qtbot, ctx, moon)
    assert page.backend is not None and page.camera.currentText() == "Test Camera"
    assert page.fmt.currentData().key == "1920x1080@30"  # spec default preferred over 4K
    assert page.prompter.blocks and page.scene_list.count() == 2
    page.scene_list.setCurrentRow(1)
    assert page.prompter.current == 1  # list and teleprompter stay in sync
    page.scene_list.setCurrentRow(0)
    page.toggle_record()
    qtbot.waitUntil(lambda: page.phase == "recording" and page.prompter.playing, timeout=3000)
    page.toggle_record()
    qtbot.waitUntil(lambda: page.phase == "idle", timeout=10000)
    assert "Saved take" in page.rec_label.text()
    takes = ctx.recording.list_takes(pid, page.scene_id)
    assert len(takes) == 1 and takes[0].is_selected and takes[0].file_path.endswith(".mkv")
    assert page.take_list.count() == 1 and "★" in page.take_list.item(0).text()
    assert "1 of 2" in page.summary.text()


def test_recording_page_without_script_explains_and_records_free(qtbot, ctx, moon, monkeypatch):
    from fakes import FakeCaptureBackend
    from PySide6.QtWidgets import QInputDialog

    from documentary_studio.ui.pages.recording import RecordingPage

    pid = ctx.projects.create_project(moon).id  # just a name: no script yet
    ctx.settings.update(record_countdown_s=0)
    state = AppState(ctx)
    pages: list[str] = []
    state.request_page.connect(pages.append)
    page = RecordingPage(state, backend_factory=FakeCaptureBackend.create)
    qtbot.addWidget(page)
    page.resize(1300, 850)
    page.show()
    state.open_project(pid)
    # Record is disabled and says why; the hint offers both ways forward
    assert not page.btn_record.isEnabled()
    assert "no script yet" in page.btn_record.toolTip() and "Free recording" in page.btn_record.toolTip()
    assert page.hint.isVisible() and "No script yet" in page.hint.label.text()
    page.hint.action_button("Write the script").click()
    assert pages == ["script"]
    page.hint.action_button("Record without script").click()
    assert page.mode.currentData() == "free" and page.btn_record.isEnabled()
    assert page.btn_assign.isVisibleTo(page) and not page.btn_use.isVisibleTo(page)
    page.toggle_record()
    qtbot.waitUntil(lambda: page.phase == "recording", timeout=3000)
    assert not page.mode.isEnabled() and "not while recording" in page.mode.toolTip()
    page.toggle_record()
    qtbot.waitUntil(lambda: page.phase == "idle", timeout=10000)
    takes = ctx.recording.list_takes(pid, free=True)
    assert len(takes) == 1 and "/Recording/Free/" in takes[0].file_path.replace("\\", "/")
    assert page.take_list.count() == 1 and "not assigned" in page.take_list.item(0).text()
    page.take_list.setCurrentRow(0)
    assert not page.btn_assign.isEnabled() and "no scenes yet" in page.btn_assign.toolTip()
    # write the script later, then assign the take
    ctx.scripts.apply_text(pid, "## Opening\nHello.\n\n## Rocket\nThe rocket.\n")
    page.reload()
    assert "Assign to scene" in page.hint.label.text()
    page.take_list.setCurrentRow(0)
    assert page.btn_assign.isEnabled()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("Scene 2 · Rocket", True))
    page.assign_take()
    assert "Scene 2 · Rocket" in page.take_list.item(0).text()
    page.mode.setCurrentIndex(page.mode.findData("scene"))
    page.scene_list.setCurrentRow(1)
    assert page.take_list.count() == 1 and "★" in page.take_list.item(0).text()
    assert "1 of 2" in page.summary.text()


def test_recording_page_continuous_markers(qtbot, ctx, moon):
    pid, page = _recording_page(qtbot, ctx, moon)
    page.mode.setCurrentIndex(1)
    assert page.btn_retake.isVisibleTo(page)
    page.toggle_record()
    qtbot.waitUntil(lambda: page.phase == "recording", timeout=3000)
    qtbot.wait(50)
    page.mark_retake()
    page.prompter.next_scene()  # presenter moves to scene 2 → scene_start marker
    page.toggle_record()
    qtbot.waitUntil(lambda: page.phase == "idle", timeout=10000)
    take = ctx.recording.list_takes(pid, continuous=True)[0]
    kinds = [(m.kind, m.scene_id) for m in take.markers]
    blocks = page.prompter.blocks
    assert kinds[0] == ("scene_start", blocks[0].scene_id)
    assert ("retake_flag", blocks[0].scene_id) in kinds and ("scene_start", blocks[1].scene_id) in kinds
    assert all(s.recorded for s in ctx.recording.scene_status(pid))


def test_teleprompter_controls_and_detach(qtbot, ctx, moon):
    _pid, page = _recording_page(qtbot, ctx, moon)
    tp = page.prompter
    tp.set_wpm(400)
    tp.play()
    qtbot.waitUntil(lambda: tp.current == 1 or not tp.playing, timeout=10000)
    tp.pause()
    page.font_pt.setValue(50)
    page.mirror.setChecked(True)
    assert ctx.settings.settings.prompter_font_pt == 50 and ctx.settings.settings.prompter_mirror
    page.toggle_detached()
    assert page.prompter_window is not None and tp.parent() is page.prompter_window
    win = page.prompter_window
    win.resize(700, 300)  # freely resizable
    win.on_top.setChecked(True)
    assert win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    win.toggle_full_screen()
    assert "Exit full screen" in win.btn_full.text()
    win.toggle_full_screen()
    win.btn_dock.click()
    assert page.prompter_window is None and tp.parent() is not None
    assert not tp.grab().isNull()


def _wheel(widget, notches: int):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    pos = QPointF(widget.width() / 2, widget.height() / 2)
    ev = QWheelEvent(
        pos,
        widget.mapToGlobal(pos),
        QPoint(),
        QPoint(0, 120 * notches),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, ev)


def test_teleprompter_mouse_click_and_wheel_speed(qtbot, ctx, moon):
    _pid, page = _recording_page(qtbot, ctx, moon)
    tp = page.prompter
    page.wpm.setValue(150)
    assert not tp.playing
    qtbot.mouseClick(tp, Qt.MouseButton.LeftButton)  # click anywhere on the text starts
    assert tp.playing
    _wheel(tp, 2)  # wheel while running = speed, synced to the spin box and saved
    assert tp.wpm == 160 and page.wpm.value() == 160 and ctx.settings.settings.prompter_wpm == 160
    _wheel(tp, -4)
    assert tp.wpm == 140 and page.wpm.value() == 140
    qtbot.mouseClick(tp, Qt.MouseButton.LeftButton)  # click again pauses
    assert not tp.playing
    y = tp._y
    _wheel(tp, -1)  # wheel while paused scrolls by hand, speed unchanged
    assert tp._y > y and tp.wpm == 140


def test_edit_page_transcribe_generate_and_inspect(qtbot, ctx, moon, tmp_path):
    import subprocess
    from pathlib import Path

    from fakes import FakeTranscriber

    from documentary_studio.ui.pages.edit import EditPage

    pid = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(
        pid,
        "## Opening\n[presenter: intro then voice-over]\nWelcome to the Moon. The Orion spacecraft flew around it.\n\n"
        "## Home\n[presenter: voice-over]\nOrion came home on December 11, 2022.\n",
    )
    scenes = ctx.scripts.get_script(pid).scenes
    sess = ctx.recording.start_session(pid, "scene", "cam", "mic")
    take = ctx.recording.begin_take(pid, sess, scenes[0].id, "av")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=d=8:s=160x90:r=25",
            "-f",
            "lavfi",
            "-i",
            "sine=d=8",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
            take.file_path,
        ],
        check=True,
    )
    ctx.recording.finish_take(pid, take.id)
    fake = FakeTranscriber()
    fake.spoken[take.id] = "welcome to the moon [pause] the orion spacecraft flew around it"
    ctx.editing._factory = lambda m, d: fake
    state = AppState(ctx)
    page = EditPage(state)
    qtbot.addWidget(page)
    page.resize(1400, 860)
    page.show()
    state.open_project(pid)
    assert "0 of 1" in page.tr_status.text() and page.btn_transcribe.isEnabled()
    assert page.hint.isVisible() and page.versions.count() == 0
    assert not page.btn_current.isEnabled() and "no version" in page.btn_current.toolTip()
    page.transcribe(False)
    qtbot.waitUntil(lambda: not page._transcribing, timeout=15000)
    assert "1 of 1" in page.tr_status.text() and not page.btn_transcribe.isEnabled()
    assert "Transcribed 1 recording" in page.progress_text.text()
    page.policy.setCurrentIndex(page.policy.findData("mixed"))
    page.generate()
    qtbot.waitUntil(lambda: page.versions.count() == 1, timeout=15000)
    tl = page.timeline
    assert tl is not None and tl.version == 1 and page.view.width() > 100
    texts = [page.attention.item(i).text() for i in range(page.attention.count())]
    assert any("Not recorded yet" in t and "Scene 2" in t for t in texts)
    slate = next(i for i in tl.items if i.ref_type == "slate")
    page._item_selected(slate)
    assert "No approved footage" in page.detail.text()
    pres = next(i for i in tl.items if i.track == "presenter")
    page._item_selected(pres)
    assert "Presenter" in page.detail.text() and "nothing is cut on disk" in page.detail.text()
    assert not page.view.grab().isNull()
    page.generate()
    qtbot.waitUntil(lambda: page.versions.count() == 2, timeout=15000)
    page.versions.setCurrentIndex(1)  # v1
    assert page.btn_current.isEnabled()
    page.use_version()
    assert ctx.editing.get_timeline(pid).version == 1
    assert Path(take.file_path).exists()


def test_research_assistant_flow(qtbot, ctx, moon, monkeypatch):
    from PySide6.QtGui import QDesktopServices, QGuiApplication
    from PySide6.QtWidgets import QDialog, QMessageBox

    from documentary_studio.ui.pages import research_assistant as ra
    from documentary_studio.ui.pages.research import ResearchPage

    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, title, *a, **k: shown.append(title))
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: shown.append(url.toString()))
    pid = ctx.projects.create_project(moon).id
    state = AppState(ctx)
    pages: list[str] = []
    state.request_page.connect(pages.append)
    page = ResearchPage(state)
    qtbot.addWidget(page)
    page.resize(1400, 900)
    page.show()
    state.open_project(pid)
    a = page.assistant
    assert a.topic.text() == moon.topic and a.btn_auto.isEnabled()
    assert not a.btn_next.isEnabled() and "approve at least one fact" in a.btn_next.toolTip()
    # 1. automatic research (free)
    a.focus.setText("the SLS rocket")
    a.focus.editingFinished.emit()
    a.research_automatically()
    qtbot.waitUntil(lambda: "Research finished" in shown, timeout=15000)
    assert page.sources and page.items and ctx.settings.settings.research_focus[pid] == "the SLS rocket"
    assert a.btn_approve.isEnabled() and "(" in a.btn_approve.text()
    # 2. Claude: copy the prompt, paste the answer
    a.copy_prompt()
    assert "===SOURCES===" in QGuiApplication.clipboard().text() and ra.CLAUDE_URL in shown
    from test_research_assistant import ANSWER

    QGuiApplication.clipboard().setText(ANSWER)

    def fake_exec(dlg):
        assert "===SOURCES===" in dlg.text.toPlainText()  # picked up from the clipboard
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ra.PasteAnswerDialog, "exec", fake_exec)
    a.paste_answer()
    qtbot.waitUntil(lambda: "Claude's answer imported" in shown, timeout=15000)
    assert "narration draft is ready" in a.status.text() and a.btn_next.isEnabled()
    # 3. approve and move on
    a.approve()
    assert any(i.approved for i in page.items)
    a.next_step()
    qtbot.waitUntil(lambda: "Narration ready" in shown, timeout=15000)
    assert pages[-1] == "script"
    assert [s.title for s in ctx.scripts.get_script(pid).scenes] == ["Going Back", "The Crew"]


def test_wikipedia_refusal_asks_for_contact_and_retries(qtbot, ctx, moon, monkeypatch):
    import httpx
    from conftest import _handler
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from documentary_studio.research.http import HttpClient
    from documentary_studio.ui.pages.research import ResearchPage

    def strict(request):  # like Wikipedia: no contact in the User-Agent → 403
        if "wikipedia.org" in str(request.url) and "@" not in request.headers.get("user-agent", ""):
            return httpx.Response(403)
        return _handler(request)

    ctx.research._http_factory = lambda: HttpClient(
        contact=ctx.settings.settings.http_contact, transport=httpx.MockTransport(strict)
    )
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, title, *a, **k: shown.append(title))
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, title, *a, **k: shown.append("ERROR " + title))
    asked: list[str] = []

    def get_text(_parent, title, label, *a, **k):
        asked.append(label)
        return "me@example.com", True

    monkeypatch.setattr(QInputDialog, "getText", get_text)
    pid = ctx.projects.create_project(moon).id
    state = AppState(ctx)
    page = ResearchPage(state)
    qtbot.addWidget(page)
    page.show()
    state.open_project(pid)
    page.assistant.research_automatically()
    qtbot.waitUntil(lambda: "Research finished" in shown, timeout=15000)
    assert len(asked) == 1 and "no API key" in asked[0]
    assert ctx.settings.settings.http_contact == "me@example.com" and page.sources
    assert not any(s.startswith("ERROR") for s in shown)
