"""Tests for WeChat Official Account article parsing, share target, and Drive sync parity."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.ingestion.url_loader import (
    JinaReaderClient,
    UrlFetchError,
    _parse_wechat_article_url,
    _validate_url,
)
from doc_tor.ontology.linkml_importer import FORBIDDEN_DOMAIN_NAMES
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.storage.gdrive import FOLDER_MIME

LONG_WX_URL = (
    "https://mp.weixin.qq.com/s?__biz=MzkyNDcxNzU5OQ==&mid=2247485607&idx=1"
    "&sn=68fe0943ce422030bc2994d4a4bcd89c"
    "&chksm=c0f39be5b1573096cb813c4a8d9c73a5a0977b2e8d2c66478b5519423631b4b9dec621491ca0"
    "&mpshare=1&scene=1&srcid=0101m2EtbRhCvRv30FUdySli"
    "&sharer_shareinfo=39d77e4f987365e725c73f19bf25831f"
    "&sharer_shareinfo_first=57114bcead04db79f0303963e788d7f7#rd"
)
SHORT_WX_URL = "https://mp.weixin.qq.com/s/BrWHz4l4r6WjcZQqS-qxrQ"

SAMPLE_WX_HTML = """<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta property="og:title" content="本体与规则引擎边界" />
  <meta property="og:url" content="https://mp.weixin.qq.com/s/BrWHz4l4r6WjcZQqS-qxrQ" />
  <meta name="author" content="数生万物志" />
  <meta name="description" content="企业业务规则放置位置解析。" />
  <title>微信公众平台</title>
</head>
<body>
  <h1 id="activity-name">本体与规则引擎边界</h1>
  <div id="meta_content">
    <span class="rich_media_meta_text">原创</span>
    <span class="rich_media_meta_text">张三</span>
    <a id="js_name">数生万物志</a>
    <em id="publish_time"></em>
  </div>
  <div id="js_content" style="visibility: hidden;">
    <section>
      <p>第一段，含<span style="font-weight: 700;">粗体强调</span>与&nbsp;空白。</p>
      <section style="display: none;"><p>隐藏广告不应出现</p></section>
    </section>
    <h1>核心章节一</h1>
    <h2>子章节 1.1</h2>
    <p><img data-src="//mmbiz.qpic.cn/mmbiz_png/abc123/640?wx_fmt=png" alt="架构图" /></p>
    <blockquote><p>引用的关键原则。</p></blockquote>
    <ul><li>原则 A</li><li>原则 B</li></ul>
    <table>
      <tr><th>能力</th><th>职责</th></tr>
      <tr><td>本体</td><td>定义语义</td></tr>
    </table>
    <div class="code-snippet__fix" data-lang="yaml">
      <ul class="code-snippet__line-index"><li>1</li><li>2</li></ul>
      <pre><code>classes:</code><code>  Loan: {}</code></pre>
    </div>
  </div>
  <script>
    var ct = "1798072200";
    var author = "张三";
    var nickname = htmlDecode("数生万物志");
  </script>
</body>
</html>
"""


def test_clean_and_parse_wechat_urls() -> None:
    cleaned_quoted, _ = _validate_url(f"\u200b“{LONG_WX_URL.replace('&', '&amp;')}”。\ufeff")
    assert cleaned_quoted == LONG_WX_URL
    parsed_long = _parse_wechat_article_url(cleaned_quoted)
    assert parsed_long is not None
    fetch_url, canonical_url = parsed_long
    assert "chksm=" in fetch_url
    assert "sharer_shareinfo=" not in fetch_url
    assert "mpshare=" not in fetch_url
    assert canonical_url == (
        "https://mp.weixin.qq.com/s?__biz=MzkyNDcxNzU5OQ%3D%3D"
        "&mid=2247485607&idx=1&sn=68fe0943ce422030bc2994d4a4bcd89c"
    )

    cleaned_short, _ = _validate_url(f"“{SHORT_WX_URL}”")
    assert cleaned_short == SHORT_WX_URL
    parsed_short = _parse_wechat_article_url(cleaned_short)
    assert parsed_short == (SHORT_WX_URL, SHORT_WX_URL)

    assert _parse_wechat_article_url("https://example.com/s/abc") is None
    assert "wechat-article" in FORBIDDEN_DOMAIN_NAMES
    assert "wechat_article" in FORBIDDEN_DOMAIN_NAMES


def test_wechat_html_extraction_handles_visibility_hidden_and_rich_blocks() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "mp.weixin.qq.com" in str(request.url):
            return httpx.Response(200, text=SAMPLE_WX_HTML, headers={"content-type": "text/html"})
        return httpx.Response(404)

    loader = JinaReaderClient(transport=httpx.MockTransport(handler))
    title, md, meta = loader.fetch(LONG_WX_URL)

    assert title == "本体与规则引擎边界"
    assert meta["fetcher"] == "wechat-html"
    assert meta["content_kind"] == "wechat_article"
    assert meta["tags"] == ["wechat-article"]
    assert meta["wechat_account"] == "数生万物志"
    assert meta["author"] == "张三（数生万物志）"
    assert meta["published_time"] == "2026-12-24T00:30:00Z"
    assert meta["source_url"] == SHORT_WX_URL

    assert "# 本体与规则引擎边界" in md
    assert "- Author: 张三（数生万物志）" in md
    assert f"- Source: [{SHORT_WX_URL}]({SHORT_WX_URL})" in md
    assert "- Published: 2026-12-24T00:30:00Z" in md
    assert "第一段，含**粗体强调**与 空白。" in md
    assert "隐藏广告不应出现" not in md
    assert "## 核心章节一" in md
    assert "### 子章节 1.1" in md
    assert "![架构图](https://mmbiz.qpic.cn/mmbiz_png/abc123/640?wx_fmt=png)" in md
    assert "> 引用的关键原则。" in md
    assert "- 原则 A\n- 原则 B" in md
    assert "| 能力 | 职责 |" in md
    assert "```yaml\nclasses:\n  Loan: {}\n```" in md


def test_wechat_image_desc_fallback_and_errors() -> None:
    image_post_html = """<!doctype html>
    <html>
      <head><meta property="og:image" content="//mmbiz.qpic.cn/cover/640" /></head>
      <body>
        <h1 id="activity-name">图文动态标题</h1>
        <a id="js_name">测试号</a>
        <div id="js_image_desc">这是图文贴的正文说明。</div>
      </body>
    </html>"""

    def img_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=image_post_html)

    title, md, meta = JinaReaderClient(transport=httpx.MockTransport(img_handler)).fetch(
        SHORT_WX_URL
    )
    assert title == "图文动态标题"
    assert "这是图文贴的正文说明。" in md
    assert meta["content_kind"] == "wechat_article"

    def deleted_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>该内容已被发布者删除</body></html>")

    with pytest.raises(UrlFetchError, match="已被发布者删除"):
        JinaReaderClient(transport=httpx.MockTransport(deleted_handler)).fetch(SHORT_WX_URL)

    jina_called = False

    def captcha_handler(request: httpx.Request) -> httpx.Response:
        nonlocal jina_called
        if str(request.url).startswith("https://r.jina.ai/"):
            jina_called = True
            return httpx.Response(
                200,
                text=(
                    "Title: Weixin Official Accounts Platform\n"
                    "Final URL: https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=abc\n"
                    "Markdown Content:\n环境异常，完成验证后即可继续访问"
                ),
            )
        return httpx.Response(
            200,
            text="<html><body>当前环境异常，完成验证后即可继续访问</body></html>",
        )

    with pytest.raises(UrlFetchError, match="wappoc_appmsgcaptcha") as exc_info:
        JinaReaderClient(transport=httpx.MockTransport(captcha_handler)).fetch(SHORT_WX_URL)
    assert "手动粘贴全文" in str(exc_info.value)
    assert not jina_called


def test_share_target_and_drive_sync_parity_for_wechat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root_id = "1UserWeChatRoot_0001"
    token = "ya29.wechat-drive-token"
    uploads: list[dict[str, Any]] = []
    files: dict[str, dict[str, Any]] = {}

    def drive_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == f"Bearer {token}"
        parsed = urlparse(str(request.url))
        if request.method == "GET" and parsed.path == f"/drive/v3/files/{root_id}":
            return httpx.Response(
                200,
                json={
                    "id": root_id,
                    "name": "MyVault",
                    "mimeType": FOLDER_MIME,
                    "parents": ["root"],
                    "trashed": False,
                },
            )
        if request.method == "POST" and "/upload/drive/v3/files" in parsed.path:
            ct = request.headers.get("content-type", "")
            m = re.search(r"boundary=([^\s;]+)", ct)
            assert m is not None
            parts = request.content.split(b"--" + m.group(1).encode("ascii"))
            meta_raw = parts[1].split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            media_raw = parts[2].split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            meta = json.loads(meta_raw.decode("utf-8"))
            fid = f"1WxFile_{len(uploads) + 1:04d}"
            entry = {
                "id": fid,
                "name": meta["name"],
                "mimeType": "text/markdown",
                "parents": meta.get("parents") or [root_id],
                "size": str(len(media_raw)),
                "md5Checksum": f"md5-{fid}",
                "modifiedTime": "2027-01-01T08:00:00Z",
                "version": "1",
                "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
                "trashed": False,
            }
            files[fid] = entry
            uploads.append({"meta": meta, "text": media_raw.decode("utf-8")})
            return httpx.Response(200, json=entry)
        return httpx.Response(200, json={"files": []})

    def wx_fetch_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=SAMPLE_WX_HTML, headers={"content-type": "text/html"})

    orig_build = GoogleDriveRestProvider.__init__

    def _patched_init(self: GoogleDriveRestProvider, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(drive_handler)
        orig_build(self, *args, **kwargs)

    monkeypatch.setattr(GoogleDriveRestProvider, "__init__", _patched_init)

    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        # 1. /share strips quotes and filters generic title "微信"
        share_resp = client.get(
            "/share",
            params={"title": "微信", "text": f"好文推荐 “{LONG_WX_URL}”"},
            follow_redirects=False,
        )
        assert share_resp.status_code == 302
        qs = parse_qs(share_resp.headers["location"].split("?", 1)[1])
        assert qs["share_url"] == [LONG_WX_URL]
        assert "share_title" not in qs

        # 2. Override url_loader with mocked WeChat HTML transport and ingest with Drive sync
        app.state.kb.url_loader = JinaReaderClient(transport=httpx.MockTransport(wx_fetch_handler))
        ingest_resp = client.post(
            "/api/v1/documents/ingest-url",
            headers={
                "X-DocTor-Drive-Token": token,
                "X-DocTor-Drive-Folder-Id": root_id,
                "X-DocTor-Drive-Folder-Name": "MyVault",
            },
            json={
                "url": qs["share_url"][0],
                "tags": ["wechat-article", "shared"],
                "save_to_drive": True,
                "defer_ontology": True,
            },
        )
        assert ingest_resp.status_code == 200, ingest_resp.text
        data = ingest_resp.json()
        assert data["title"] == "本体与规则引擎边界"
        assert data["drive_sync"]["uploaded"] is True
        assert data["drive_sync"]["temp_file_deleted"] is True
        assert data["drive_sync"]["folder_name"] == "MyVault"
        assert len(uploads) == 1
        assert uploads[0]["meta"]["name"].endswith(".md")
        assert uploads[0]["meta"]["name"] == "本体与规则引擎边界.md"
        uploaded_md = uploads[0]["text"]
        assert f"- Source: [{SHORT_WX_URL}]({SHORT_WX_URL})" in uploaded_md
        assert "sharer_shareinfo" not in uploaded_md
        assert "- Author: 张三（数生万物志）" in uploaded_md
        assert "## 核心章节一" in uploaded_md
        assert "![架构图](https://mmbiz.qpic.cn/mmbiz_png/abc123/640?wx_fmt=png)" in uploaded_md

        doc = app.state.kb.db.get_document(data["document_id"])
        assert doc is not None
        assert doc.source_path == SHORT_WX_URL
        assert doc.metadata["source_url"] == SHORT_WX_URL
        assert doc.metadata["ontology_status"] == "pending_agent"
        assert doc.metadata["content_kind"] == "wechat_article"
