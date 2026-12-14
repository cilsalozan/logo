import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    from documentary_studio.ai.secrets import MemorySecretStore
    from documentary_studio.context import AppContext

    monkeypatch.setenv("DOCSTUDIO_HOME", str(tmp_path / "home"))
    c = AppContext.create(secrets=MemorySecretStore(), http_factory=fake_http_factory)
    yield c
    c.shutdown()


WIKI_SEARCH = {
    "query": {
        "search": [{"title": "Artemis I", "snippet": "<span>Artemis I</span> was an uncrewed Moon-orbiting mission"}]
    }
}
WIKI_ARTICLE = {
    "query": {
        "pages": [
            {
                "title": "Artemis I",
                "fullurl": "https://en.wikipedia.org/wiki/Artemis_I",
                "revisions": [{"timestamp": "2026-11-01T10:00:00Z"}],
                "extract": "Artemis I was an uncrewed Moon-orbiting mission that was launched in November 2022.\n\n"
                "The Space Launch System rocket lifted off on November 16, 2022 from Kennedy Space Center.\n\n"
                "The Orion spacecraft traveled about 2.1 million kilometers during the 25-day mission.\n\n"
                "References\nSome references",
            }
        ]
    }
}
HTML_PAGE = """<html><head><title>Artemis Program | NASA</title>
<meta property="og:site_name" content="NASA"><meta name="author" content="NASA Editors">
<meta property="article:published_time" content="2023-04-03T12:00:00Z"></head>
<body><nav>Home | Missions | Menu</nav><article>
<h1>Artemis Program</h1>
<p>With the Artemis campaign, NASA will land the first woman and first person of color on the Moon.</p>
<p>The Apollo 11 mission landed the first humans on the Moon in July 1969, and Apollo 17 was the last crewed
landing in December 1972.</p><p>Artemis II will send four astronauts around the Moon aboard the Orion spacecraft.</p>
</article><footer>Privacy policy</footer><script>var x=1;</script></body></html>"""


def _handler(request):
    import httpx

    url = str(request.url)
    if "wikipedia.org/w/api.php" in url:
        return httpx.Response(200, json=WIKI_SEARCH if "list=search" in url else WIKI_ARTICLE)
    if url.endswith("/robots.txt"):
        if "blocked.example" in url:
            return httpx.Response(200, text="User-agent: *\nDisallow: /")
        return httpx.Response(404)
    if "www.nasa.gov" in url:
        return httpx.Response(200, html=HTML_PAGE)
    if "paywall.example" in url:
        return httpx.Response(403)
    from media_mocks import media_handler

    return media_handler(request) or httpx.Response(404)


def fake_http_factory():
    import httpx

    from documentary_studio.research.http import HttpClient

    return HttpClient(transport=httpx.MockTransport(_handler))


@pytest.fixture
def moon():
    from documentary_studio.projects.schemas import ProjectCreate

    return ProjectCreate(
        title="The Return of Humanity to the Moon",
        topic="NASA Artemis program and the history of lunar exploration",
        target_duration_min=15,
        language="en",
        style="Cinematic science documentary",
        audience="General audience",
    )
