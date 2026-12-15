from fakes import FakeProvider

from documentary_studio.script.thumbnail import (
    ThumbnailOptions,
    ai_suggestions,
    build_prompt,
    default_headline,
    main_subject,
)


def test_prompt_contains_subject_headline_and_safety_rules():
    res = build_prompt(
        "The Return of Humanity to the Moon",
        "Artemis",
        "curious adults",
        ["", "Orion capsule above the lunar surface at sunrise; Earth in the background"],
        ["moon"],
        ThumbnailOptions(headline="BACK TO THE MOON", tool="gemini", presenter=True),
    )
    p = res.prompt
    assert p.startswith("Create an image.")
    assert "Orion capsule above the lunar surface at sunrise" in p
    assert '"BACK TO THE MOON"' in p and "16:9" in p and "bottom-right corner stays free" in p
    assert "reference photo" in p and "Attach a well-lit photo" in res.notes[0]
    assert "logos" in res.negative and "no invented events" in p


def test_tool_variants_and_no_text():
    mj = build_prompt("Moon", "", "", [], ["moon", "rocket", "moon"], ThumbnailOptions(headline="", tool="midjourney"))
    assert "--ar 16:9" in mj.prompt and "--no logos" in mj.prompt and "No text in the image" in mj.prompt
    assert "Main subject: moon, rocket" in mj.prompt
    gen = build_prompt("Moon", "", "", [], [], ThumbnailOptions(tool="generic", style="archival"))
    assert "Negative prompt:" in gen.prompt and "archival documentary look" in gen.prompt


def test_defaults():
    assert default_headline("Apollo 11") == "APOLLO 11"
    assert default_headline("The Return of Humanity to the Moon") == "RETURN HUMANITY MOON"
    assert main_subject("T", "Topic", [], []) == "Topic"


def test_ai_suggestions_use_only_given_content():
    fake = FakeProvider(
        lambda req: {
            "subject": "Orion over the Moon",
            "headline_options": ["BACK TO THE MOON", "WHY NOW?", "50 YEARS LATER"],
        }
    )
    subject, heads = ai_suggestions(fake, "Return to the Moon", "Artemis", ["Opening: rocket on the pad"], "en")
    assert subject == "Orion over the Moon" and len(heads) == 3
    req = fake.requests[0]
    assert "do not invent" in req.system and "rocket on the pad" in req.messages[0].content


def test_thumbnail_dialog(qtbot, ctx, moon):
    from documentary_studio.ui.pages.thumbnail import ThumbnailDialog
    from documentary_studio.ui.state import AppState

    pid = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(pid, "## Opening\n[visuals: rocket on the launch pad at night]\nThe rocket waits.\n")
    dlg = ThumbnailDialog(AppState(ctx), pid)
    qtbot.addWidget(dlg)
    assert "rocket on the launch pad at night" in dlg.output.toPlainText()
    assert not dlg.btn_ai.isEnabled() and "no AI provider" in dlg.btn_ai.toolTip()
    dlg.headline.setText("WAITING FOR LAUNCH")
    dlg.tool.setCurrentIndex(dlg.tool.findData("midjourney"))
    assert '"WAITING FOR LAUNCH"' in dlg.output.toPlainText() and "--ar 16:9" in dlg.output.toPlainText()
    dlg.copy()
    from PySide6.QtGui import QGuiApplication

    assert QGuiApplication.clipboard().text() == dlg.output.toPlainText()
