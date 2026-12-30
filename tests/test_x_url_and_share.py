"""Tests for no-login X/Twitter URL fetching and Android PWA Web Share Target."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.ingestion.url_loader import JinaReaderClient, UrlFetchError


def test_x_thread_fetched_via_fxtwitter_without_login() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.fxtwitter.com/2/thread/123456" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "thread": [
                        {
                            "author": {"name": "Alice", "screen_name": "alice_ai"},
                            "created_at": "2026-12-30T10:00:00Z",
                            "text": "First post on dynamic ontology design.",
                        },
                        {
                            "author": {"name": "Alice", "screen_name": "alice_ai"},
                            "created_at": "2026-12-30T10:01:00Z",
                            "text": "Second post covering LinkML export.",
                        },
                    ]
                },
            )
        return httpx.Response(404)

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    title, md, meta = client.fetch("https://x.com/alice_ai/status/123456?s=20")
    assert "Alice (@alice_ai)" in title
    assert "First post on dynamic ontology design." in md
    assert "Second post covering LinkML export." in md
    assert meta["fetcher"] == "fxtwitter-thread"
    assert meta["content_kind"] == "x_thread"
    assert meta["tweet_count"] == 2
    assert meta["source_url"] == "https://x.com/alice_ai/status/123456"


def test_x_article_blocks_extracted_from_fxtwitter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.fxtwitter.com/2/thread/999" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "tweet": {
                        "author": {"name": "Bob", "screen_name": "bob"},
                        "created_at": "2026-12-29T08:00:00Z",
                        "article": {
                            "title": "Deep Dive into Ontology Graphs",
                            "content": {
                                "blocks": [
                                    {"type": "header-one", "text": "Why Ontologies Matter"},
                                    {
                                        "type": "unstyled",
                                        "text": "Structured semantics beat flat RAG.",
                                    },
                                    {"type": "unordered-list-item", "text": "Typed links"},
                                ]
                            },
                        },
                    }
                },
            )
        return httpx.Response(404)

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    title, md, meta = client.fetch("https://twitter.com/bob/status/999")
    assert title == "Deep Dive into Ontology Graphs"
    assert "## Why Ontologies Matter" in md
    assert "Structured semantics beat flat RAG." in md
    assert "- Typed links" in md
    assert meta["content_kind"] == "x_article"


def test_x_falls_back_to_vxtwitter_then_oembed() -> None:
    def handler_vx(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "api.vxtwitter.com" in u:
            return httpx.Response(
                200,
                json={
                    "text": "Fallback tweet body from vxTwitter.",
                    "user_name": "Carol",
                    "user_screen_name": "carol",
                    "date": "Wed Dec 30 2026",
                },
            )
        return httpx.Response(503)

    c_vx = JinaReaderClient(transport=httpx.MockTransport(handler_vx))
    title, md, meta = c_vx.fetch("https://x.com/carol/status/42")
    assert "Carol (@carol)" in title
    assert "Fallback tweet body from vxTwitter." in md
    assert meta["fetcher"] == "vxtwitter"

    def handler_oembed(request: httpx.Request) -> httpx.Response:
        if "publish.twitter.com/oembed" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "author_name": "Dave",
                    "html": "<blockquote><p>Hello from oEmbed!</p></blockquote>",
                },
            )
        return httpx.Response(503)

    c_oe = JinaReaderClient(transport=httpx.MockTransport(handler_oembed))
    t2, md2, m2 = c_oe.fetch("https://x.com/dave/status/43")
    assert "Dave" in t2
    assert "Hello from oEmbed!" in md2
    assert m2["fetcher"] == "x-oembed"


def test_x_failure_gives_actionable_chinese_guidance() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlFetchError, match="复制正文"):
        client.fetch("https://x.com/i/article/777")


def test_android_pwa_manifest_sw_and_share_redirect(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
        )
    )
    with TestClient(app) as client:
        r_manifest = client.get("/manifest.webmanifest")
        assert r_manifest.status_code == 200
        manifest = json.loads(r_manifest.text)
        assert manifest["share_target"]["action"] == "/share"

        r_sw = client.get("/sw.js")
        assert r_sw.status_code == 200
        assert r_sw.headers.get("service-worker-allowed") == "/"

        # Android X app often sends the URL embedded inside `text`.
        r_share_x = client.get(
            "/share",
            params={"text": "Worth reading! https://x.com/alice/status/12345"},
            follow_redirects=False,
        )
        assert r_share_x.status_code == 302
        expected_share = "share_url=https%3A%2F%2Fx.com%2Falice%2Fstatus%2F12345"
        assert expected_share in r_share_x.headers["location"]

        # Plain copied X Article text routes to share_text.
        r_share_txt = client.get(
            "/share",
            params={"title": "My Article", "text": "Long article body without url"},
            follow_redirects=False,
        )
        assert r_share_txt.status_code == 302
        assert "share_text=" in r_share_txt.headers["location"]
        assert "share_title=My+Article" in r_share_txt.headers["location"]
