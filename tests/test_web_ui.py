"""Tests for the Antigravity-styled doc-tor Web UI routes and static assets."""

from __future__ import annotations

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings


def test_web_ui_index_served(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        html = resp.text
        assert 'lang="zh-CN"' in html
        assert "doc-tor" in html
        assert "/static/styles.css" in html
        assert "/static/app.js" in html


def test_web_ui_static_assets(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        css_resp = client.get("/static/styles.css")
        assert css_resp.status_code == 200
        assert "text/css" in css_resp.headers.get("content-type", "")
        assert "--agy-zenith-blue" in css_resp.text

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        content_type = js_resp.headers.get("content-type", "")
        assert "javascript" in content_type or "ecmascript" in content_type
        assert "zh-CN" in js_resp.text


def test_web_ui_preserves_api_and_docs(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "text/html" in docs.headers.get("content-type", "")

        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200
        assert "/" not in openapi.json().get("paths", {})
