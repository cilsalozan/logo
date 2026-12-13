import pytest
from fakes import FakeProvider

from documentary_studio.core.errors import ValidationError
from documentary_studio.research.extract import classify_source, excerpt_in_text, heuristic_fact_candidates
from documentary_studio.research.http import FetchError
from documentary_studio.research.service import ItemCreate, ItemUpdate, SourceCreate


@pytest.fixture
def pid(ctx, moon):
    return ctx.projects.create_project(moon).id


def test_classify_source():
    assert classify_source("https://www.nasa.gov/artemis") == "official"
    assert classify_source("https://en.wikipedia.org/wiki/X") == "encyclopedia"
    assert classify_source("https://www.reuters.com/a") == "news"
    assert classify_source("https://data.gov.tr/x") == "government"
    assert classify_source("https://www.nature.com/articles/1") == "scientific"
    assert classify_source("https://someblog.example/post") == "other"


def test_wikipedia_search_and_add(ctx, pid):
    results = ctx.research.search_wikipedia("Artemis", "en")
    assert results[0].title == "Artemis I" and "<span>" not in results[0].snippet
    src = ctx.research.add_wikipedia_article(pid, "Artemis I", "en")
    assert src.source_type == "encyclopedia" and src.origin == "wikipedia" and src.has_text
    text = ctx.research.get_source_text(pid, src.id)
    assert "November 16, 2022" in text and "References" not in text


def test_import_url_extracts_readable_text_and_metadata(ctx, pid):
    src = ctx.research.import_url(pid, "https://www.nasa.gov/artemis")
    assert src.title == "Artemis Program | NASA" and src.publisher == "NASA" and src.author == "NASA Editors"
    assert src.published_at.year == 2023 and src.source_type == "official" and src.reliability == 5
    text = ctx.research.get_source_text(pid, src.id)
    assert "Apollo 11" in text and "Privacy" not in text and "var x" not in text and "Menu" not in text
    with pytest.raises(ValidationError):
        ctx.research.import_url(pid, "https://www.nasa.gov/artemis")  # duplicate


def test_import_respects_robots_and_access_controls(ctx, pid):
    with pytest.raises(FetchError, match="robots"):
        ctx.research.import_url(pid, "https://blocked.example/page")
    with pytest.raises(FetchError, match="refused"):
        ctx.research.import_url(pid, "https://paywall.example/article")
    with pytest.raises(FetchError):
        ctx.research.import_url(pid, "ftp://x")


def test_heuristic_extraction_and_approval(ctx, pid):
    src = ctx.research.add_wikipedia_article(pid, "Artemis I")
    res = ctx.research.extract_facts(pid, src.id, provider=None)
    assert res.method == "heuristic" and res.added == 3
    items = ctx.research.list_items(pid)
    assert all(not i.approved and i.excerpt for i in items)
    assert ctx.research.extract_facts(pid, src.id).duplicates == 3
    ctx.research.set_approved(pid, [items[0].id], True)
    assert len(ctx.research.list_items(pid, approved_only=True)) == 1


def test_ai_extraction_discards_untraceable_facts(ctx, pid):
    src = ctx.research.add_wikipedia_article(pid, "Artemis I")
    fake = FakeProvider(
        lambda req: {
            "facts": [
                {
                    "kind": "date",
                    "text": "SLS launched on 16 November 2022.",
                    "excerpt": "The Space Launch System rocket lifted off on November 16, 2022",
                    "event_date": "2022-11-16",
                },
                {
                    "kind": "fact",
                    "text": "Invented fact.",
                    "excerpt": "This sentence is not in the article at all",
                    "event_date": None,
                },
            ]
        }
    )
    res = ctx.research.extract_facts(pid, src.id, provider=fake)
    assert res.method == "ai" and res.added == 1 and res.discarded_unverifiable == 1
    assert "SOURCE TEXT" in fake.requests[0].messages[0].content
    assert fake.requests[0].json_schema is not None


def test_item_requires_source_and_delete_rules(ctx, pid):
    with pytest.raises(ValidationError):
        ctx.research.add_item(pid, ItemCreate(source_id="nope", text="abc def"))
    src = ctx.research.add_source(pid, SourceCreate(url="https://www.esa.int/x", title="ESA"))
    it = ctx.research.add_item(pid, ItemCreate(source_id=src.id, text="ESA built the Orion service module."))
    with pytest.raises(ValidationError):
        ctx.research.delete_source(pid, src.id)
    ctx.research.update_item(pid, it.id, ItemUpdate(verification="verified", approved=True))
    assert ctx.research.list_items(pid)[0].verification == "verified"
    ctx.research.delete_source(pid, src.id, delete_items=True)
    assert ctx.research.list_items(pid) == [] and ctx.research.list_sources(pid) == []


def test_consistency_contradiction_and_corroboration(ctx, pid):
    a = ctx.research.add_source(pid, SourceCreate(url="https://a.example/1", title="A"))
    b = ctx.research.add_source(pid, SourceCreate(url="https://b.example/1", title="B"))
    i1 = ctx.research.add_item(pid, ItemCreate(source_id=a.id, text="Apollo 11 landed astronauts on the Moon in 1969"))
    i2 = ctx.research.add_item(pid, ItemCreate(source_id=b.id, text="Apollo 11 landed astronauts on the Moon in 1970"))
    i3 = ctx.research.add_item(
        pid, ItemCreate(source_id=a.id, text="The Orion capsule splashed down in the Pacific Ocean")
    )
    i4 = ctx.research.add_item(
        pid, ItemCreate(source_id=b.id, text="The Orion capsule splashed down in the Pacific Ocean safely")
    )
    rep = ctx.research.analyze_consistency(pid)
    kinds = {(f.kind, frozenset((f.item_a, f.item_b))) for f in rep.findings}
    assert ("contradiction", frozenset((i1.id, i2.id))) in kinds
    assert ("corroboration", frozenset((i3.id, i4.id))) in kinds
    ctx.research.apply_consistency(pid, rep)
    by_id = {i.id: i for i in ctx.research.list_items(pid)}
    assert by_id[i1.id].verification == "contradicted" and by_id[i1.id].contradicts_item_id == i2.id
    assert by_id[i3.id].verification == "verified"


def test_excerpt_matching_normalizes_whitespace_and_quotes():
    assert excerpt_in_text("lifted   off on “November 16”", 'The rocket lifted off on "November 16", 2022.')
    assert not excerpt_in_text("short", "short text")
    assert heuristic_fact_candidates("What happened in 1969? Nobody knows exactly what happened then.") == []
