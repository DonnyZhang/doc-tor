"""Tests for the Antigravity-styled doc-tor Web UI routes and static assets."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "doc_tor" / "web"
MAX_JS_CHUNK_BYTES = 500 * 1024


class _AssetReferenceParser(HTMLParser):
    """解析入口 HTML 中引用的脚本、模块预加载与样式表路径。"""

    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[str] = []
        self.modulepreloads: list[str] = []
        self.stylesheets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        lower_tag = tag.lower()
        if lower_tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        elif lower_tag == "link" and attr_map.get("href"):
            rel_tokens = {token.lower() for token in attr_map.get("rel", "").split()}
            href = attr_map["href"]
            if "modulepreload" in rel_tokens:
                self.modulepreloads.append(href)
            if "stylesheet" in rel_tokens:
                self.stylesheets.append(href)


def _assert_js_content_type(content_type: str) -> None:
    assert "javascript" in content_type or "ecmascript" in content_type


def test_web_ui_index_served(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        html = resp.text
        assert 'lang="zh-CN"' in html
        assert "doc-tor" in html
        assert 'id="app"' in html
        assert "/static/app.js" not in html
        assert "/static/styles.css" not in html

        parser = _AssetReferenceParser()
        parser.feed(html)
        assert parser.scripts, "入口 HTML 至少应包含一个 script 引用"
        assert parser.stylesheets, "入口 HTML 至少应包含一个 stylesheet 引用"
        for asset_url in (*parser.scripts, *parser.modulepreloads, *parser.stylesheets):
            assert asset_url.startswith("/static/assets/"), (
                f"静态资源未哈希化至 /static/assets/: {asset_url}"
            )

        legacy_js = client.get("/static/app.js")
        assert legacy_js.status_code == 404
        legacy_css = client.get("/static/styles.css")
        assert legacy_css.status_code == 404

        manifest_resp = client.get("/manifest.webmanifest")
        assert manifest_resp.status_code == 200
        assert manifest_resp.content

        sw_resp = client.get("/sw.js")
        assert sw_resp.status_code == 200
        assert sw_resp.content
        _assert_js_content_type(sw_resp.headers.get("content-type", ""))
        assert "CACHE_NAME" in sw_resp.text
        assert "/static/app.js" not in sw_resp.text


def test_web_ui_static_assets(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        parser = _AssetReferenceParser()
        parser.feed(index_resp.text)
        assert parser.scripts
        assert parser.stylesheets

        js_bodies: dict[str, str] = {}
        css_bodies: dict[str, str] = {}

        for js_url in (*parser.scripts, *parser.modulepreloads):
            resp = client.get(js_url)
            assert resp.status_code == 200, js_url
            assert resp.content, js_url
            _assert_js_content_type(resp.headers.get("content-type", ""))
            js_bodies[js_url] = resp.text

        for css_url in parser.stylesheets:
            resp = client.get(css_url)
            assert resp.status_code == 200, css_url
            assert resp.content, css_url
            assert "text/css" in resp.headers.get("content-type", "")
            css_bodies[css_url] = resp.text

        assets_dir = WEB_DIR / "assets"
        assert assets_dir.is_dir(), "缺少拆包静态资产目录 src/doc_tor/web/assets"
        asset_js_files = sorted(assets_dir.glob("*.js"))
        asset_css_files = sorted(assets_dir.glob("*.css"))
        assert len(asset_js_files) >= 5, f"拆包后 JS 分块数量不足: {len(asset_js_files)}"
        assert asset_css_files, "未发现拆包后的 CSS 产物"

        for js_file in asset_js_files:
            asset_url = f"/static/assets/{js_file.name}"
            if asset_url not in js_bodies:
                resp = client.get(asset_url)
                assert resp.status_code == 200, asset_url
                assert resp.content, asset_url
                _assert_js_content_type(resp.headers.get("content-type", ""))
                js_bodies[asset_url] = resp.text
            assert js_file.stat().st_size < MAX_JS_CHUNK_BYTES, (
                f"JS 分块超出 500 KiB: {js_file.name}"
            )

        for css_file in asset_css_files:
            asset_url = f"/static/assets/{css_file.name}"
            if asset_url not in css_bodies:
                resp = client.get(asset_url)
                assert resp.status_code == 200, asset_url
                assert resp.content, asset_url
                assert "text/css" in resp.headers.get("content-type", "")
                css_bodies[asset_url] = resp.text

        css = "\n".join(css_bodies.values())
        assert "--sidebar-w" in css
        assert "--color-brand-background" in css
        assert ".composer" in css
        assert ".f-drawer" in css
        assert ".f-datalist" in css
        assert ".f-toast-host" in css

        js = "\n".join(js_bodies.values())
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
        assert "X-DocTor-Drive-Token" in js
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
