"""Tests for the Antigravity-styled doc-tor Web UI routes and static assets."""

from __future__ import annotations

from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings

REPO_ROOT = Path(__file__).resolve().parent.parent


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
        assert 'id="app"' in html


def test_web_ui_static_assets(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        css_resp = client.get("/static/styles.css")
        assert css_resp.status_code == 200
        assert "text/css" in css_resp.headers.get("content-type", "")
        css = css_resp.text
        assert "--sidebar-w" in css
        assert "--color-brand-background" in css
        assert ".composer" in css
        assert ".f-drawer" in css
        assert ".f-datalist" in css
        assert ".f-toast-host" in css

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        content_type = js_resp.headers.get("content-type", "")
        assert "javascript" in content_type or "ecmascript" in content_type
        js = js_resp.text
        assert "zh-CN" in js
        assert "/docs/getting-started" in js
        assert "教程" in js
        assert "/api/v1/rag/ask/stream" in js
        assert "/api/v1/rag/ask" in js
        assert "/api/v1/doctor" in js
        assert "/api/v1/reindex" in js
        assert "/api/v1/conversations" in js
        assert "/api/v1/documents/tags" in js
        assert "/api/v1/wiki/export" in js
        assert "/api/v1/ontology/links" in js
        assert "neighbors?depth=" in js
        assert "conversation_id" in js
        assert "grounded" in js
        assert "abstained" in js
        assert "invalid_citations" in js
        assert "启用 Reranker" in js
        assert "✓ 已溯源" in js
        assert "证据不足拒答" in js
        assert "越界引用" in js
        assert "导出 ZIP" in js
        assert "/api/v1/documents/runs/recent" in js
        assert "ontology_extract" in js
        assert "处理日志" in js
        assert "dissect-dialog" in js
        assert "f-ont-form-" in js
        assert "/api/v2/ontologies/paths/query" in js
        assert "/api/v1/drive/storage/setup" in js
        assert "X-Google-Drive-Token" in js
        assert "drive.file" in js
        assert "f-md-datalist" in css
        # Enforce zero <table> tags in rendered Vue bundle
        assert "<table" not in js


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


def test_docker_deployment_files() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile
    assert "uv sync --locked --no-dev" in dockerfile
    assert "EXPOSE 8000" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/health" in dockerfile
    assert "doc_tor.api.app:app" in dockerfile

    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    svc = compose["services"]["doc-tor"]
    assert "8000:8000" in svc["ports"]
    assert "./data:/app/.doc-tor" in svc["volumes"]
    assert "./docs:/app/docs" in svc["volumes"]
    assert svc["restart"] == "unless-stopped"

    dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for entry in (".venv", ".git", ".doc-tor", "__pycache__", ".pytest_cache", "tests"):
        assert entry in dockerignore
