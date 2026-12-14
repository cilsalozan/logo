"""Offscreen UI smoke tests (QT_QPA_PLATFORM=offscreen)."""

import pytest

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
        "Timeline Editor",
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


def test_settings_media_sources_card(window, ctx):
    card = window.settings_page.media_card
    cb, edit, status = card.rows["pexels"]
    assert "needs a key" in status.text()
    edit.setText("secret-key")
    card._save_key("pexels")
    assert "ready" in status.text() and edit.text() == ""
    assert ctx.media.provider_status()[0].has_key
    cb.setChecked(False)
    assert ctx.settings.settings.media_providers["pexels"] is False
