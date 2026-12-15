import pytest
from fakes import FakeProvider

from documentary_studio.core.errors import ValidationError
from documentary_studio.research.assistant import (
    approve_confirmed,
    auto_research,
    claude_prompt,
    draft_path,
    import_claude_answer,
    narration_options,
    parse_claude_answer,
    write_narration,
)
from documentary_studio.research.http import _status_message

ANSWER = """Sure — here is the research.

**===SOURCES===**
[1] Artemis Program | https://www.nasa.gov/artemis | NASA | 2023-04-03
[2] Paywalled article | https://paywall.example/story | Example News
[3] A book without a link | Some Press

===FACTS===
- Artemis II will send four astronauts around the Moon. || [2] || "anything" || 2025
- Artemis II will send four astronauts around the Moon aboard Orion. || [1] || "Artemis II will send four astronauts around the Moon aboard the Orion spacecraft"
- Apollo 17 was the last crewed Moon landing. || [1] || "Apollo 17 was the last crewed landing" || 1972-12
- A fact with an invented quote. || [1] || "this sentence is not on the page at all"
- A fact without a source.

===SCRIPT===
## Going Back
[presenter: on camera]
[keywords: moon, artemis]
More than fifty years after Apollo 17, astronauts are returning to the Moon.

## The Crew
[presenter: voice-over]
Artemis II will send four astronauts around the Moon.
"""


@pytest.fixture
def pid(ctx, moon):
    return ctx.projects.create_project(moon).id


def test_parse_answer_variants():
    a = parse_claude_answer(ANSWER)
    assert [s.n for s in a.sources] == [1, 2]  # [3] has no address
    assert a.sources[0].publisher == "NASA" and a.sources[0].date == "2023-04-03"
    assert len(a.facts) == 5 and a.facts[2].date == "1972-12" and a.facts[4].source_n is None
    assert a.facts[1].quote.startswith("Artemis II will send")
    assert a.script.startswith("## Going Back") and any("[3]" in p for p in a.problems)
    only_script = parse_claude_answer("## Scene\nSome narration.")
    assert only_script.script and not only_script.facts
    with pytest.raises(ValidationError, match="doesn't look like"):
        parse_claude_answer("Hello, how can I help?")


def test_prompt_contains_project_and_strict_format(ctx, pid):
    d = ctx.projects.get_details(pid)
    p = claude_prompt(d, "why now, the SLS rocket", 150, ["https://www.nasa.gov/artemis"])
    assert d.title in p and "why now, the SLS rocket" in p and "===SOURCES===" in p and "===SCRIPT===" in p
    assert f"{d.target_duration_min * 150} words" in p and "Do not invent" in p and "https://www.nasa.gov/artemis" in p


def test_import_checks_quotes_on_the_real_pages(ctx, pid):
    rep = import_claude_answer(ctx.research, pid, parse_claude_answer(ANSWER))
    assert rep.sources_added == 2  # NASA (fetched) and the paywalled page (kept, but not readable)
    assert rep.sources_fetched == 1
    assert rep.facts_added == 5 and rep.facts_confirmed == 2 and rep.script_saved
    items = {i.text: i for i in ctx.research.list_items(pid)}
    assert items["Apollo 17 was the last crewed Moon landing."].verification == "single_source"
    assert items["A fact with an invented quote."].verification == "uncertain"
    assert items["Artemis II will send four astronauts around the Moon."].verification == "uncertain"  # paywall
    assert not any(i.approved for i in items.values())  # nothing approved automatically
    srcs = {s.url: s for s in ctx.research.list_sources(pid)}
    assert srcs["https://www.nasa.gov/artemis"].has_text
    assert "could not be read" in srcs["https://paywall.example/story"].notes
    # importing the same answer again adds nothing twice
    again = import_claude_answer(ctx.research, pid, parse_claude_answer(ANSWER))
    assert again.facts_added == 0 and again.sources_added == 0
    assert approve_confirmed(ctx.research, pid) == 2


def test_next_step_uses_claude_draft_first(ctx, pid):
    import_claude_answer(ctx.research, pid, parse_claude_answer(ANSWER))
    assert narration_options(ctx.research, pid, None)["claude_draft"]
    res = write_narration(ctx.scripts, ctx.research, pid, None)
    assert res.method == "claude_draft" and res.scenes_added == 2
    scenes = ctx.scripts.get_script(pid).scenes
    assert [s.title for s in scenes] == ["Going Back", "The Crew"] and scenes[1].presenter_mode == "voice_over"
    assert not draft_path(ctx.research, pid).exists()  # used once, kept as narration_draft.used.md
    assert draft_path(ctx.research, pid).with_name("narration_draft.used.md").exists()


def test_next_step_without_ai_builds_draft_from_approved_facts(ctx, pid):
    with pytest.raises(ValidationError, match="Approve at least one"):
        write_narration(ctx.scripts, ctx.research, pid, None)
    src = ctx.research.add_wikipedia_article(pid, "Artemis I")
    ctx.research.extract_facts(pid, src.id)
    assert approve_confirmed(ctx.research, pid) >= 2
    res = write_narration(ctx.scripts, ctx.research, pid, None)
    assert res.method == "facts_draft"
    scenes = ctx.scripts.get_script(pid).scenes
    assert scenes[0].title == "Opening" and scenes[-1].title == "Closing"
    body = " ".join(s.narration_text for s in scenes[1:-1])
    assert "November 16, 2022" in body and "Kennedy Space Center" in body  # the facts' own words
    assert all(s.fact_refs for s in scenes[1:-1])


def test_next_step_with_ai_provider(ctx, pid):
    src = ctx.research.add_wikipedia_article(pid, "Artemis I")
    ctx.research.extract_facts(pid, src.id)
    approve_confirmed(ctx.research, pid)
    fake = FakeProvider(
        lambda req: {
            "title": "Moon",
            "scenes": [{"title": "Launch", "narration": "The rocket lifted off.", "fact_ids": []}],
        }
    )
    fake.display_name = "Fake AI"
    res = write_narration(ctx.scripts, ctx.research, pid, fake)
    assert res.method == "ai" and "Fake AI" in res.message
    assert ctx.scripts.get_script(pid).scenes[0].narration_text == "The rocket lifted off."


def test_auto_research_adds_articles_and_facts(ctx, pid):
    d = ctx.projects.get_details(pid)
    steps = []
    rep = auto_research(ctx.research, pid, d, "the SLS rocket", 3, None, lambda f, t: steps.append(t))
    assert rep.sources_added == ["Artemis I — Wikipedia"]  # the mock knows one article; no duplicates
    assert rep.facts_added >= 2 and rep.method == "heuristic"
    assert rep.queries[0] == d.topic and len(rep.queries) == 2 and steps
    again = auto_research(ctx.research, pid, d, "", 3)
    assert again.sources_added == []


def test_status_messages_only_mention_keys_for_keyed_services():
    assert "API key" in _status_message("api.pexels.com", 401)
    wiki = _status_message("en.wikipedia.org", 403)
    assert "no API key" in wiki and "Web research contact" in wiki
    other = _status_message("paywall.example", 403)
    assert "not an API key problem" in other
