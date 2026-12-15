import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest
from fakes import FakeProvider
from media_mocks import sample_jpg, sample_mp4

from documentary_studio.core.errors import ValidationError
from documentary_studio.db.enums import SceneStatus
from documentary_studio.media.discovery import QueryPlan, SceneSearchInput, build_queries, rank
from documentary_studio.media.download import download_file
from documentary_studio.media.licenses import from_creative_commons, known
from documentary_studio.media.providers import (
    ALL_PROVIDERS,
    MediaCandidate,
    MediaQuery,
)
from documentary_studio.media.service import LicenseAcknowledgementRequired
from documentary_studio.research.http import FetchError

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required")

SCRIPT = """# Moon

## The Landing
[visuals: Moon surface; lunar module]
[keywords: Apollo 11, Moon landing]
In July 1969 the Apollo 11 lunar module landed on the Moon.

## Accounting
[keywords: spreadsheet accounting]
Quarterly tax spreadsheets and invoices.
"""


@pytest.fixture
def pid(ctx, moon):
    p = ctx.projects.create_project(moon).id
    ctx.scripts.apply_text(p, SCRIPT)
    ctx.media.set_provider_key("pexels", "pexels-key")
    ctx.media.set_provider_key("pixabay", "pixabay-key")
    return p


def scenes(ctx, pid):
    return ctx.scripts.get_script(pid).scenes


# ------------------------------------------------------------------ licenses


@pytest.mark.parametrize(
    ("text", "url", "risk"),
    [
        ("CC BY 4.0", None, "green"),
        ("CC BY-SA 3.0", None, "amber"),
        ("CC BY-NC 2.0", None, "red"),
        (None, "https://creativecommons.org/licenses/by-nd/4.0/", "red"),
        ("CC0", None, "green"),
        ("Public domain", None, "green"),
        ("GFDL", None, "red"),
        ("", None, "red"),
    ],
)
def test_license_classification(text, url, risk):
    assert from_creative_commons(text, url).risk == risk


def test_unknown_license_is_red_and_nasa_amber():
    assert known("unknown").risk == "red"
    assert known("nasa").risk == "amber"
    assert known("does-not-exist").code == "unknown"


# ------------------------------------------------------------------ providers


def test_providers_parse_responses(ctx):
    from conftest import fake_http_factory

    http = fake_http_factory()
    pex = ALL_PROVIDERS["pexels"](http, "pexels-key").search(MediaQuery(text="moon", kind="video"))
    assert pex[0].download_url == "https://cdn.example/moon_aerial.mp4"  # 1080p preferred over 4K
    assert pex[0].title.startswith("Aerial view of the moon")
    assert pex[0].license.code == "pexels" and pex[0].license.risk == "green"

    wiki = ALL_PROVIDERS["wikimedia"](http).search(MediaQuery(text="moon", kind="video"))
    assert [c.license.risk for c in wiki] == ["amber", "red"]
    assert wiki[0].creator == "Jane Doe"

    nasa = ALL_PROVIDERS["nasa"](http)
    found = nasa.search(MediaQuery(text="moon", kind="video"))
    assert found[0].license.risk == "amber"
    assert nasa.resolve_download(found[0].download_url).endswith("~medium.mp4")

    ia = ALL_PROVIDERS["internet_archive"](http)
    docs = ia.search(MediaQuery(text="moon", kind="video"))
    assert docs[0].license.code == "pdm" and docs[0].license.risk == "amber"  # uploader-declared → amber
    assert docs[1].license.risk == "red"
    assert ia.resolve_download(docs[0].download_url).endswith("/moon.mp4")


def test_missing_key_reports_readable_error(ctx):
    from conftest import fake_http_factory

    with pytest.raises(FetchError, match="API key"):
        ALL_PROVIDERS["pexels"](fake_http_factory(), "wrong").search(MediaQuery(text="moon"))


# ------------------------------------------------------------------ discovery engine


def _cand(pid, title, risk="green", creator=None, width=1920, dur=10, query="q"):
    lic = known("pexels") if risk == "green" else known("nasa") if risk == "amber" else known("unknown")
    return MediaCandidate(
        provider="pexels",
        provider_asset_id=pid,
        kind="video",
        title=title,
        creator=creator,
        width=width,
        duration_s=dur,
        download_url=f"https://x/{pid}",
        license=lic,
        query=query,
    )


def test_build_queries_dedupes_and_prioritises_keywords():
    plan = build_queries(
        SceneSearchInput(
            title="Launch",
            narration="The rocket launched from Kennedy Space Center in Florida.",
            visual_description="rocket launch; launch rocket; crowd watching",
            keywords=["Space Launch System"],
            footage_types=["photo"],
        )
    )
    assert plan.queries[0] == "Space Launch System"
    assert sum(1 for q in plan.queries if set(q.lower().split()) == {"rocket", "launch"}) == 1
    assert plan.kinds[0] == "image"


def test_rank_excludes_red_and_orders_by_relevance():
    plan = QueryPlan(["moon"], ["video"], {"moon": 3.0, "surface": 2.0})
    res = rank(
        [
            _cand("1", "Pasta dinner"),
            _cand("2", "Moon surface close up"),
            _cand("3", "Moon surface", risk="red"),
            _cand("4", "Moon", width=640, dur=2),
        ],
        plan,
    )
    assert res.excluded_red == 1
    assert [r.candidate.provider_asset_id for r in res.ranked][:2] == ["2", "4"]
    assert res.ranked[-1].candidate.title == "Pasta dinner"


def test_rank_merges_duplicates_from_several_queries_and_diversifies():
    plan = QueryPlan(["a", "b"], ["video"], {"moon": 3.0})
    res = rank(
        [
            _cand("1", "Moon", query="a"),
            _cand("1", "Moon", query="b"),
            _cand("2", "Moon", creator="X"),
            _cand("3", "Moon", creator="X"),
        ],
        plan,
    )
    assert len(res.ranked) == 3
    assert res.ranked[0].candidate.provider_asset_id == "1" and res.ranked[0].queries == ["a", "b"]


# ------------------------------------------------------------------ service


def test_discovery_stores_candidates_without_red_or_duplicates(ctx, pid):
    sc = scenes(ctx, pid)[0]
    rep = ctx.media.discover_for_scene(pid, sc.id)
    assert rep.added > 0 and not rep.needs_attention
    assert rep.excluded_license >= 2  # CC BY-NC (Commons) and unlicensed Internet Archive item
    assert rep.duplicates >= 1  # Pixabay 302 and Commons 401 share a thumbnail
    assets = ctx.media.list_assets(pid, sc.id)
    assert assets and all(a.license.risk != "red" for a in assets)
    assert all(a.download_status == "not_downloaded" and a.local_path is None for a in assets)
    assert not any("pasta" in a.title.lower() for a in assets)  # irrelevant result filtered
    assert all(a.attribution for a in assets)


def test_rerun_keeps_reviewed_and_never_resuggests_rejected(ctx, pid):
    sc = scenes(ctx, pid)[0]
    ctx.media.discover_for_scene(pid, sc.id)
    first = ctx.media.list_assets(pid, sc.id)
    green = [a for a in first if a.license.risk == "green"]
    ctx.media.approve(pid, sc.id, green[0].id)
    ctx.media.reject(pid, sc.id, green[1].id)
    rep = ctx.media.discover_for_scene(pid, sc.id)
    assert rep.kept_reviewed == 2
    after = {a.id: a.link_approval for a in ctx.media.list_assets(pid, sc.id)}
    assert after[green[0].id] == "approved" and after[green[1].id] == "rejected"
    assert len([a for a in after.values() if a == "rejected"]) == 1


def test_scene_without_relevant_media_needs_attention(ctx, pid):
    sc = scenes(ctx, pid)[1]
    rep = ctx.media.discover_for_scene(pid, sc.id)
    assert rep.added == 0 and rep.needs_attention
    assert ctx.scripts.get_scene(pid, sc.id).status == SceneStatus.NEEDS_ATTENTION
    cov = {c.scene_id: c for c in ctx.media.coverage(pid)}
    assert cov[sc.id].needs_attention


def test_ai_queries_are_used_when_available(ctx, pid):
    sc = scenes(ctx, pid)[0]
    ai = FakeProvider(lambda req: {"queries": ["lunar module on the moon", "apollo astronaut"]})
    rep = ctx.media.discover_for_scene(pid, sc.id, ai=ai)
    assert rep.used_ai_queries and rep.queries[0] == "lunar module on the moon"
    assert ai.requests[0].purpose == "media_queries"


def test_no_providers_enabled(ctx, pid):
    for p in ALL_PROVIDERS:
        ctx.media.set_provider_enabled(p, False)
    with pytest.raises(ValidationError, match="No media provider"):
        ctx.media.discover_for_scene(pid, scenes(ctx, pid)[0].id)


def test_keys_are_not_in_settings_file(ctx, pid):
    text = ctx.settings.path.read_text(encoding="utf-8") if ctx.settings.path.exists() else ""
    assert "pexels-key" not in text and "pixabay-key" not in text
    st = {p.name: p for p in ctx.media.provider_status()}
    assert st["pexels"].has_key and st["pexels"].usable


def test_approval_rules_and_download(ctx, pid):
    sc = scenes(ctx, pid)[0]
    ctx.media.discover_for_scene(pid, sc.id)
    assets = ctx.media.list_assets(pid, sc.id)
    amber = next(a for a in assets if a.license.risk == "amber")
    with pytest.raises(LicenseAcknowledgementRequired):
        ctx.media.approve(pid, sc.id, amber.id)
    assert ctx.media.approve(pid, sc.id, amber.id, acknowledge_license=True).link_approval == "approved"

    green = next(a for a in assets if a.provider == "pexels" and a.kind == "video")
    with pytest.raises(ValidationError, match="approved"):
        ctx.media.download(pid, green.id)  # never before approval
    ctx.media.approve(pid, sc.id, green.id)
    assert green.id in ctx.media.pending_downloads(pid)
    seen = []
    done = ctx.media.download(pid, green.id, progress=lambda d, t: seen.append((d, t)))
    assert done.download_status == "done" and seen
    path = Path(done.local_path)
    assert path.parent.name == "Scene_001" and path.parent.parent.name == "Media"
    assert path.read_bytes() == sample_mp4()
    assert done.duration_s == pytest.approx(6.0, abs=0.2) and done.width == 320
    assert green.id not in ctx.media.pending_downloads(pid)
    assert "Ann Lens" in ctx.media.credits(pid)


def test_red_asset_can_never_be_approved(ctx, pid, tmp_path):
    sc = scenes(ctx, pid)[0]
    f = tmp_path / "unknown.jpg"
    f.write_bytes(sample_jpg())
    a = ctx.media.import_local(pid, [f], "unknown", scene_id=sc.id)[0]
    assert a.license.risk == "red" and a.link_approval == "candidate"
    with pytest.raises(ValidationError, match="cannot be approved"):
        ctx.media.approve(pid, sc.id, a.id)


def test_download_resumes_partial_file(ctx, tmp_path):
    from conftest import fake_http_factory

    dest = tmp_path / "clip.mp4"
    body = sample_mp4()
    (tmp_path / "clip.mp4.part").write_bytes(body[:1000])
    size, sha = download_file(fake_http_factory(), "https://cdn.example/x.mp4", dest)
    assert size == len(body) and dest.read_bytes() == body
    assert sha == hashlib.sha256(body).hexdigest()
    assert not (tmp_path / "clip.mp4.part").exists()


def test_download_rejects_web_page(tmp_path):
    from conftest import fake_http_factory

    with pytest.raises(FetchError, match="web page"):
        download_file(fake_http_factory(), "https://cdn.example/login.mp4", tmp_path / "x.mp4")


def test_import_local_copies_and_never_moves(ctx, pid, tmp_path):
    sc = scenes(ctx, pid)[0]
    src = tmp_path / "my clip.mp4"
    src.write_bytes(sample_mp4())
    out = ctx.media.import_local(pid, [src], "own", scene_id=sc.id)
    assert src.exists() and src.read_bytes() == sample_mp4()
    a = out[0]
    assert a.origin == "local" and a.kind == "video" and a.link_approval == "approved"
    assert Path(a.local_path).parent.name == "Scene_001" and a.thumbnail
    # importing the identical file again re-uses the asset instead of duplicating it
    again = ctx.media.import_local(pid, [src], "own")
    assert again[0].id == a.id
    with pytest.raises(ValidationError, match="attribution"):
        ctx.media.import_local(pid, [src], "cc-by-4.0")
    cov = {c.scene_id: c for c in ctx.media.coverage(pid)}[sc.id]
    assert cov.approved == 1 and cov.covered_s == pytest.approx(6.0, abs=0.2)


def test_assign_and_unassign_between_scenes(ctx, pid, tmp_path):
    s1, s2 = scenes(ctx, pid)
    src = tmp_path / "a.jpg"
    src.write_bytes(sample_jpg())
    a = ctx.media.import_local(pid, [src], "own", scene_id=s1.id)[0]
    moved = ctx.media.assign(pid, a.id, s2.id)
    assert moved.link_approval == "approved"
    ctx.media.unassign(pid, s1.id, a.id)
    assert ctx.media.list_assets(pid, s1.id) == []
    assert Path(a.local_path).exists()  # file is never deleted by unassigning


def test_import_rejects_non_media(ctx, pid, tmp_path):
    bad = tmp_path / "notes.mp4"
    bad.write_text("hello")
    with pytest.raises(ValidationError, match="No files were imported"):
        ctx.media.import_local(pid, [bad], "own")


def test_probe_and_thumbnail(tmp_path):
    from documentary_studio.media.probe import dhash, hamming, make_thumbnail, probe

    ff, fp = Path(shutil.which("ffmpeg")), Path(shutil.which("ffprobe"))
    v = tmp_path / "v.mp4"
    v.write_bytes(sample_mp4())
    info = probe(fp, v)
    assert info.kind == "video" and info.width == 320
    th = tmp_path / "t.jpg"
    assert make_thumbnail(ff, v, th)
    img = tmp_path / "i.jpg"
    img.write_bytes(sample_jpg())
    assert probe(fp, img).kind == "image"
    assert hamming(dhash(ff, img), dhash(ff, img)) == 0
    assert subprocess.run([str(ff), "-version"], capture_output=True).returncode == 0


def test_media_filter_rules():
    from documentary_studio.media.filters import MediaFilter

    f = MediaFilter(kind="video", min_height=1080, min_duration_s=5, max_duration_s=30, landscape_only=True)
    assert f.rejects("video", 1920, 1080, 12, "amber") is None
    assert f.rejects("image", 4000, 3000, None, "green") == "type"
    assert f.rejects("video", 1280, 720, 12, "green") == "definition"
    assert f.rejects("video", 1920, 800, 12, "green") is None  # wide 1080p format still counts as 1080p
    assert f.rejects("video", 1080, 1920, 12, "green") == "orientation"
    assert f.rejects("video", 1920, 1080, 3, "green") == "length"
    assert f.rejects("video", 1920, 1080, 45, "green") == "length"
    assert f.rejects("video", None, None, None, "green") is None  # unknown passes by default
    assert MediaFilter(exclude_unknown=True).rejects("video", None, None, 5, "green") == "unknown size"
    assert MediaFilter(green_only=True).rejects("image", 10, 10, None, "amber") == "licence"
    assert not MediaFilter().active and f.active and "Full HD" in f.describe()


def test_discovery_respects_media_filter(ctx, pid):
    from documentary_studio.media.filters import MediaFilter

    ctx.settings.update(media_filter=MediaFilter(kind="video", min_height=1080, min_duration_s=10))
    sc = scenes(ctx, pid)[0]
    rep = ctx.media.discover_for_scene(pid, sc.id)
    assert rep.filtered_out > 0 and "videos only" in rep.filter_text
    assets = ctx.media.list_assets(pid, sc.id)
    assert assets and all(a.kind == "video" for a in assets)
    for a in assets:
        assert a.height is None or max(a.width * 9 / 16, a.height) >= 1040
        assert a.duration_s is None or a.duration_s >= 10
