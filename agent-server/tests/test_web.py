"""Web tool tests with fake HTTP responses: no network or SearXNG needed."""
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import web  # noqa: E402
from tools import ToolError  # noqa: E402


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """Pretend every hostname resolves to a public address, except the ones named 'local*'."""
    def fake_resolve(host):
        if host.startswith("local") or host.startswith("127.") or host == "192.168.1.1":
            return ["127.0.0.1"]
        return ["93.184.215.14"]
    monkeypatch.setattr(web, "_resolve_ips", fake_resolve)


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


PAGE = b"""<html><head><title>FastWidget 3.0 docs</title><style>.x{}</style></head>
<body><nav>Home | Docs</nav><h1>Install</h1><p>Run <code>pip install fastwidget</code>.</p>
<script>alert(1)</script><ul><li>One</li><li>Two</li></ul><pre>def f():
    return 1</pre><footer>(c) 2026</footer></body></html>"""


def test_prefers_main_content_and_skips_navigation():
    body = "<p>" + "Real documentation text. " * 20 + "</p>"
    html = (f"<body><div role='navigation'><ul><li>Menu</li><li><div>x</div></li></ul></div>"
            f"<p>Outside main</p><main><h2>API</h2>{body}<aside>Ad</aside></main></body>")
    _, text = web.html_to_text(html)
    assert text.startswith("## API") and "Real documentation text." in text
    for junk in ("Menu", "Outside main", "Ad"):
        assert junk not in text


def test_search_formats_results():
    def handler(req):
        assert req.url.path == "/search" and req.url.params["format"] == "json"
        return httpx.Response(200, json={"results": [
            {"title": "FastWidget", "url": "https://fw.dev", "content": "A   widget\nlibrary"},
            {"title": "Other", "url": "https://o.dev", "content": ""}]})
    out = web.web_search("fastwidget", client=client(handler))
    assert "Untrusted" in out and "1. FastWidget\n   https://fw.dev\n   A widget library" in out
    assert "2. Other" in out


def test_search_unreachable_is_a_clear_error():
    def handler(req):
        raise httpx.ConnectError("refused")
    with pytest.raises(ToolError, match="docker compose up"):
        web.web_search("x", client=client(handler))


def test_search_json_disabled():
    with pytest.raises(ToolError, match="json"):
        web.web_search("x", client=client(lambda r: httpx.Response(403)))


def test_fetch_extracts_clean_text():
    handler = lambda r: httpx.Response(200, content=PAGE, headers={"content-type": "text/html; charset=utf-8"})
    out = web.fetch_url("https://fw.dev/docs", client=client(handler))
    assert "Title: FastWidget 3.0 docs" in out
    assert "# Install" in out and "pip install fastwidget" in out and "- One" in out
    assert "def f():\n    return 1" in out
    for junk in ("alert(1)", ".x{}", "Home | Docs", "(c) 2026"):
        assert junk not in out


@pytest.mark.parametrize("url", ["http://localhost:11434/api/tags", "http://127.0.0.1:5055/health",
                                 "http://192.168.1.1/", "file:///C:/Windows/win.ini", "ftp://x.org/"])
def test_fetch_refuses_local_and_odd_urls(url):
    with pytest.raises(ToolError, match="Refused|Only http"):
        web.fetch_url(url, client=client(lambda r: httpx.Response(200, text="secret")))


def test_redirect_to_local_address_is_refused():
    def handler(req):
        return httpx.Response(302, headers={"location": "http://localhost:11434/"})
    with pytest.raises(ToolError, match="Refused"):
        web.fetch_url("https://evil.example/", client=client(handler))


def test_redirect_is_followed():
    def handler(req):
        if req.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, text="hello", headers={"content-type": "text/plain"})
    out = web.fetch_url("https://fw.dev/old", client=client(handler))
    assert "URL: https://fw.dev/new" in out and "hello" in out


def test_binary_is_refused():
    with pytest.raises(ToolError, match="Not a text page"):
        web.fetch_url("https://fw.dev/a.zip", client=client(
            lambda r: httpx.Response(200, content=b"PK", headers={"content-type": "application/zip"})))


def test_long_page_comes_in_parts():
    text = "word " * 5000
    handler = lambda r: httpx.Response(200, text=text, headers={"content-type": "text/plain"})
    first = web.fetch_url("https://fw.dev/long", client=client(handler))
    assert "call fetch_url again with start_char=" in first
    nxt = int(first.rsplit("start_char=", 1)[1].rstrip("]"))
    second = web.fetch_url("https://fw.dev/long", start_char=nxt, client=client(handler))
    assert f"[characters {nxt}-" in second
