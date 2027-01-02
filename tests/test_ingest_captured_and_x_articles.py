"""阶段 1 后端离线测试：统一客户端打包入库、X Articles 富媒体解析、CORS 与安全代理。"""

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
    _is_x_blocked_response,
    canonicalize_x_url,
    extract_wechat_article_from_html,
    extract_x_article_from_html,
    extract_x_payload_to_markdown,
    is_x_article_url,
    is_x_domain_url,
    parse_x_status_url,
)
from doc_tor.storage.drive_providers import GoogleDriveRestProvider, is_ignored_drive_entry
from doc_tor.storage.gdrive import FOLDER_MIME, IGNORED_DIRS

WX_SHORT_URL = "https://mp.weixin.qq.com/s/StageOneWxArticle01"
WX_IMG_URL = "https://mmbiz.qpic.cn/mmbiz_png/stage1demo/640?wx_fmt=png"
WX_DRIVE_IMG_ID = "1Stage1WxImgFile_0001"

X_IMG_COVER = "https://pbs.twimg.com/media/article_cover.jpg"
X_IMG_BODY = "https://pbs.twimg.com/media/article_body.png"
X_IMG_QUOTE = "https://pbs.twimg.com/media/quote_photo.webp"
X_DRIVE_COVER_ID = "1Stage1XCover_00001"
X_DRIVE_BODY_ID = "1Stage1XBody__00002"
X_DRIVE_QUOTE_ID = "1Stage1XQuote_00003"

SAMPLE_WX_HTML = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta property="og:title" content="阶段一微信端侧打包文章" />
  <meta property="og:url" content="{WX_SHORT_URL}" />
  <meta property="og:image" content="{WX_IMG_URL}" />
</head>
<body>
  <h1 id="activity-name">阶段一微信端侧打包文章</h1>
  <a id="js_name">端侧架构观察</a>
  <div id="js_content">
    <p>正文段落说明双源统一入库。</p>
    <p><img data-src="{WX_IMG_URL}" alt="架构示意图" /></p>
  </div>
  <script>var ct = "1798072200";</script>
</body>
</html>
"""

SAMPLE_X_ARTICLE_PAYLOAD: dict[str, Any] = {
    "tweet": {
        "author": {"name": "Alice", "screen_name": "alice_dev"},
        "created_at": "2027-01-01T10:00:00Z",
        "article": {
            "title": "X 长文章富媒体完整解析",
            "cover_media": {"media_info": {"original_img_url": X_IMG_COVER}},
            "media_entities": [
                {
                    "media_id": "mid_100",
                    "media_info": {"original_img_url": X_IMG_BODY},
                }
            ],
            "content_state": {
                "entityMap": [
                    {
                        "key": "0",
                        "value": {
                            "type": "MEDIA",
                            "data": {"mediaItems": [{"mediaId": "mid_100", "altText": "正文插图"}]},
                        },
                    },
                    {
                        "key": "1",
                        "value": {
                            "type": "MARKDOWN",
                            "data": {"markdown": "```python\nprint('hello x article')\n```"},
                        },
                    },
                    {"key": "2", "value": {"type": "DIVIDER", "data": {}}},
                    {
                        "key": "3",
                        "value": {
                            "type": "TWEET",
                            "data": {"tweetId": "1999888777666555444"},
                        },
                    },
                ],
                "blocks": [
                    {"type": "header-one", "text": "背景说明"},
                    {"type": "header-five", "text": "五级标题"},
                    {"type": "header-six", "text": "六级标题"},
                    {"type": "ordered-list-item", "text": "步骤一", "depth": 0},
                    {"type": "ordered-list-item", "text": "步骤二", "depth": 0},
                    {"type": "ordered-list-item", "text": "子步骤", "depth": 1},
                    {
                        "type": "atomic",
                        "text": " ",
                        "entityRanges": [{"key": 0, "offset": 0, "length": 1}],
                    },
                    {
                        "type": "atomic",
                        "text": " ",
                        "entityRanges": [{"key": 1, "offset": 0, "length": 1}],
                    },
                    {
                        "type": "atomic",
                        "text": " ",
                        "entityRanges": [{"key": 2, "offset": 0, "length": 1}],
                    },
                    {
                        "type": "atomic",
                        "text": " ",
                        "entityRanges": [{"key": 3, "offset": 0, "length": 1}],
                    },
                ],
            },
        },
    }
}

SAMPLE_X_HTML = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta property="og:title" content="WebView 抽取的 X 长文 / X" />
  <meta property="article:published_time" content="2027-01-01T12:00:00Z" />
</head>
<body>
  <main>
    <div data-testid="twitterArticleReadView">
      <div data-testid="User-Name">Bob (@bob_arch)</div>
      <h1 data-testid="twitterArticleTitle">WebView 抽取的 X 长文</h1>
      <div data-testid="twitterArticleCoverImage">
        <img src="{X_IMG_COVER}" alt="封面图" />
      </div>
      <div data-testid="longformRichTextComponent">
        <h2>第一章</h2>
        <p>来自受控网页视图的完整正文。</p>
        <p><img src="{X_IMG_BODY}" alt="流程配图" /></p>
        <p><img src="https://pbs.twimg.com/profile_images/123/avatar.jpg" alt="avatar" /></p>
        <div role="group"><button>Like</button></div>
      </div>
    </div>
  </main>
</body>
</html>
"""


def _make_app(tmp_path: Path) -> Any:
    return create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            drive_auto_poll_enabled=False,
        )
    )


def _mock_drive_provider(
    monkeypatch: pytest.MonkeyPatch,
    *,
    root_id: str = "1Stage1RootFolder_01",
    token: str = "ya29.stage1-test-token",
    uploads: list[dict[str, Any]] | None = None,
    download_map: dict[str, tuple[bytes, str, str]] | None = None,
) -> list[dict[str, Any]]:
    recorded = uploads if uploads is not None else []
    downloads = download_map or {}

    def drive_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == f"Bearer {token}"
        parsed = urlparse(str(request.url))
        if request.method == "GET" and parsed.path == f"/drive/v3/files/{root_id}":
            return httpx.Response(
                200,
                json={
                    "id": root_id,
                    "name": "Stage1Vault",
                    "mimeType": FOLDER_MIME,
                    "parents": ["root"],
                    "trashed": False,
                },
            )
        if request.method == "GET" and parsed.path.startswith("/drive/v3/files/"):
            fid = parsed.path.rsplit("/", 1)[-1]
            if fid in downloads:
                raw_bytes, name, mime = downloads[fid]
                if parse_qs(parsed.query).get("alt") == ["media"]:
                    return httpx.Response(200, content=raw_bytes, headers={"content-type": mime})
                return httpx.Response(
                    200,
                    json={
                        "id": fid,
                        "name": name,
                        "mimeType": mime,
                        "size": str(len(raw_bytes)),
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
            fid = f"1Stage1Doc_{len(recorded) + 1:04d}"
            recorded.append({"meta": meta, "text": media_raw.decode("utf-8")})
            return httpx.Response(
                200,
                json={
                    "id": fid,
                    "name": meta["name"],
                    "mimeType": "text/markdown",
                    "parents": meta.get("parents") or [root_id],
                    "size": str(len(media_raw)),
                    "md5Checksum": f"md5-{fid}",
                    "modifiedTime": "2027-01-01T10:00:00Z",
                    "version": "1",
                    "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
                    "trashed": False,
                },
            )
        return httpx.Response(200, json={"files": []})

    orig_init = GoogleDriveRestProvider.__init__

    def _patched_init(self: GoogleDriveRestProvider, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(drive_handler)
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(GoogleDriveRestProvider, "__init__", _patched_init)
    return recorded


def test_x_url_rules_and_rich_article_parsing_and_blocked_detection() -> None:
    assert is_x_domain_url("https://m.x.com/alice/statuses/12345")
    assert is_x_domain_url("https://m.twitter.com/alice/status/12345")
    assert parse_x_status_url("https://m.x.com/alice/statuses/12345?s=20") == (
        "alice",
        "12345",
        "https://x.com/alice/status/12345",
    )
    assert is_x_article_url("https://x.com/alice/article/987654321")
    assert is_x_article_url("https://x.com/i/articles/987654321")
    assert canonicalize_x_url("https://m.twitter.com/alice/article/987654321?s=09") == (
        "https://x.com/alice/article/987654321"
    )

    def _mapper(url: str) -> str:
        return {
            X_IMG_COVER: f"gdrive://file/{X_DRIVE_COVER_ID}",
            X_IMG_BODY: f"gdrive://file/{X_DRIVE_BODY_ID}",
            X_IMG_QUOTE: f"gdrive://file/{X_DRIVE_QUOTE_ID}",
            WX_IMG_URL: f"gdrive://file/{WX_DRIVE_IMG_ID}",
        }.get(url, url)

    # 1. X Article 完整富媒体（cover_media、media_entities、content_state、atomic、有序列表）
    extracted = extract_x_payload_to_markdown(
        SAMPLE_X_ARTICLE_PAYLOAD,
        canonical_url="https://x.com/alice_dev/status/111222",
        image_url_mapper=_mapper,
    )
    assert extracted is not None
    title, md, meta = extracted
    assert title == "X 长文章富媒体完整解析"
    assert meta["content_kind"] == "x_article"
    assert meta["tags"] == ["x-article"]
    assert f"![cover](gdrive://file/{X_DRIVE_COVER_ID})" in md
    assert f"![正文插图](gdrive://file/{X_DRIVE_BODY_ID})" in md
    assert "```python\nprint('hello x article')\n```" in md
    assert "###### 五级标题" in md
    assert "###### 六级标题" in md
    assert "1. 步骤一\n2. 步骤二\n  1. 子步骤" in md
    assert "> [https://x.com/i/web/status/1999888777666555444]" in md
    assert "\n\n---\n\n" in md

    # 2. 引用推文配图提取与无效映射值拒绝
    quote_payload = {
        "tweet": {
            "author": {"name": "Carol", "screen_name": "carol"},
            "text": "推荐阅读这条引用推文。",
            "quote": {
                "author": {"screen_name": "quoted_user"},
                "text": "关键图表如下",
                "media": {"photos": [{"url": X_IMG_QUOTE, "altText": "引用配图"}]},
            },
        }
    }
    q_res = extract_x_payload_to_markdown(
        quote_payload,
        canonical_url="https://x.com/carol/status/333",
        image_url_mapper=_mapper,
    )
    assert q_res is not None
    _, q_md, q_meta = q_res
    assert q_meta["tags"] == ["x-post"]
    assert f"> ![引用配图](gdrive://file/{X_DRIVE_QUOTE_ID})" in q_md

    bad_wx = extract_wechat_article_from_html(
        SAMPLE_WX_HTML,
        final_url=WX_SHORT_URL,
        canonical_url=WX_SHORT_URL,
        image_url_mapper=lambda _u: "javascript:alert(1)",
    )
    assert bad_wx is not None
    assert "javascript:" not in bad_wx[1]
    assert WX_IMG_URL in bad_wx[1]

    # 3. X HTML 纯解析与头像噪声剔除
    x_html_res = extract_x_article_from_html(
        SAMPLE_X_HTML,
        final_url="https://x.com/bob_arch/article/555666",
        canonical_url="https://x.com/bob_arch/article/555666",
        image_url_mapper=_mapper,
    )
    assert x_html_res is not None
    xh_title, xh_md, xh_meta = x_html_res
    assert xh_title == "WebView 抽取的 X 长文"
    assert xh_meta["content_kind"] == "x_article"
    assert xh_meta["tags"] == ["x-article"]
    assert f"![cover](gdrive://file/{X_DRIVE_COVER_ID})" in xh_md
    assert f"![流程配图](gdrive://file/{X_DRIVE_BODY_ID})" in xh_md
    assert "profile_images" not in xh_md
    assert "Like" not in xh_md

    # 4. Jina Reader 返回 HTTP 200 登录墙脏页时必须拦截
    def _login_wall_handler(request: httpx.Request) -> httpx.Response:
        if "r.jina.ai" in str(request.url):
            return httpx.Response(
                200,
                text="Title: X\nMarkdown Content:\nDon't miss what's happening. Log in to X.",
            )
        return httpx.Response(404)

    loader = JinaReaderClient(transport=httpx.MockTransport(_login_wall_handler))
    with pytest.raises(UrlFetchError, match="登录墙|复制正文"):
        loader.fetch("https://x.com/alice/article/987654321")


def test_ingest_captured_all_four_kinds_and_dedup_before_drive_upload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uploads = _mock_drive_provider(monkeypatch)
    headers = {
        "X-DocTor-Drive-Token": "ya29.stage1-test-token",
        "X-DocTor-Drive-Folder-Id": "1Stage1RootFolder_01",
        "X-DocTor-Drive-Folder-Name": "Stage1Vault",
    }
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        # 1. wechat_html + 先查重后上传 Drive 幂等
        wx_body = {
            "url": WX_SHORT_URL,
            "payload_kind": "wechat_html",
            "html": SAMPLE_WX_HTML,
            "image_assets": [
                {
                    "original_url": WX_IMG_URL,
                    "drive_file_id": WX_DRIVE_IMG_ID,
                    "rel_path": "assets/img_0123456789abcdef.png",
                    "mime_type": "image/png",
                    "sha256": "0123456789abcdef",
                    "size_bytes": 1200,
                }
            ],
            "failed_image_urls": ["https://mmbiz.qpic.cn/failed.png"],
            "tags": ["shared"],
            "compile_wiki": False,
            "save_to_drive": True,
            "defer_ontology": True,
        }
        r1 = client.post("/api/v1/documents/ingest-captured", headers=headers, json=wx_body)
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["deduplicated"] is False
        assert d1["drive_sync"]["uploaded"] is True
        assert d1["images_saved"] == 1
        assert d1["images_failed"] == 1
        assert d1["canonical_url"] == WX_SHORT_URL
        assert len(uploads) == 1
        assert f"![架构示意图](gdrive://file/{WX_DRIVE_IMG_ID})" in uploads[0]["text"]

        # 重复投递同一内容：必须直接查重短路，不再重复调用 Drive 上传接口。
        r2 = client.post("/api/v1/documents/ingest-captured", headers=headers, json=wx_body)
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2["deduplicated"] is True
        assert d2["document_id"] == d1["document_id"]
        assert d2["drive_sync"]["uploaded"] is False
        assert d2["drive_sync"]["reused"] is True
        assert len(uploads) == 1

        # 2. x_fxtwitter_json
        r_fx = client.post(
            "/api/v1/documents/ingest-captured",
            headers=headers,
            json={
                "url": "https://x.com/alice_dev/status/111222?s=20",
                "payload_kind": "x_fxtwitter_json",
                "x_payload": SAMPLE_X_ARTICLE_PAYLOAD,
                "image_assets": [
                    {
                        "original_url": X_IMG_COVER,
                        "drive_file_id": X_DRIVE_COVER_ID,
                        "rel_path": "assets/img_cover.jpg",
                        "mime_type": "image/jpeg",
                    },
                    {
                        "original_url": X_IMG_BODY,
                        "drive_file_id": X_DRIVE_BODY_ID,
                        "rel_path": "assets/img_body.png",
                        "mime_type": "image/png",
                    },
                ],
                "compile_wiki": False,
                "save_to_drive": False,
                "defer_ontology": True,
            },
        )
        assert r_fx.status_code == 200, r_fx.text
        d_fx = r_fx.json()
        assert d_fx["canonical_url"] == "https://x.com/alice_dev/status/111222"
        assert d_fx["images_saved"] == 2
        doc_fx = client.get(f"/api/v1/documents/{d_fx['document_id']}").json()
        assert doc_fx["metadata"]["fetcher"] == "x-client-json"
        assert doc_fx["metadata"]["content_kind"] == "x_article"
        assert "x-article" in doc_fx["metadata"]["tags"]
        assert f"gdrive://file/{X_DRIVE_BODY_ID}" in doc_fx["markdown"]

        # 3. x_html
        r_xh = client.post(
            "/api/v1/documents/ingest-captured",
            headers=headers,
            json={
                "url": "https://x.com/bob_arch/article/555666",
                "payload_kind": "x_html",
                "html": SAMPLE_X_HTML,
                "image_assets": [
                    {
                        "original_url": X_IMG_COVER,
                        "drive_file_id": X_DRIVE_COVER_ID,
                        "rel_path": "assets/img_xcover.jpg",
                        "mime_type": "image/jpeg",
                    },
                    {
                        "original_url": X_IMG_BODY,
                        "drive_file_id": X_DRIVE_BODY_ID,
                        "rel_path": "assets/img_xbody.png",
                        "mime_type": "image/png",
                    },
                ],
                "compile_wiki": False,
                "save_to_drive": False,
                "defer_ontology": True,
            },
        )
        assert r_xh.status_code == 200, r_xh.text
        d_xh = r_xh.json()
        assert d_xh["images_saved"] == 2
        doc_xh = client.get(f"/api/v1/documents/{d_xh['document_id']}").json()
        assert doc_xh["metadata"]["fetcher"] == "x-client-html"
        assert f"![流程配图](gdrive://file/{X_DRIVE_BODY_ID})" in doc_xh["markdown"]

        # 4. markdown
        r_md = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": "https://example.com/notes/1",
                "payload_kind": "markdown",
                "title": "端侧 Markdown 笔记",
                "markdown": f"正文含图：![图示]({WX_IMG_URL})",
                "image_assets": [
                    {
                        "original_url": WX_IMG_URL,
                        "drive_file_id": WX_DRIVE_IMG_ID,
                        "rel_path": "assets/img_md.png",
                        "mime_type": "image/png",
                    }
                ],
                "compile_wiki": False,
                "save_to_drive": False,
                "defer_ontology": True,
            },
        )
        assert r_md.status_code == 200, r_md.text
        d_md = r_md.json()
        assert d_md["images_saved"] == 1
        doc_md = client.get(f"/api/v1/documents/{d_md['document_id']}").json()
        assert doc_md["metadata"]["fetcher"] == "client-markdown"
        assert f"![图示](gdrive://file/{WX_DRIVE_IMG_ID})" in doc_md["markdown"]


def test_ingest_captured_negative_validations(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        # 未知字段 422（extra="forbid"）
        assert (
            client.post(
                "/api/v1/documents/ingest-captured",
                json={
                    "url": "https://example.com/a",
                    "payload_kind": "markdown",
                    "markdown": "hello",
                    "unexpected_field": 1,
                },
            ).status_code
            == 422
        )
        # 互斥字段 422
        assert (
            client.post(
                "/api/v1/documents/ingest-captured",
                json={
                    "url": WX_SHORT_URL,
                    "payload_kind": "wechat_html",
                    "html": SAMPLE_WX_HTML,
                    "markdown": "should not coexist",
                },
            ).status_code
            == 422
        )
        # 非法 drive_file_id 422
        assert (
            client.post(
                "/api/v1/documents/ingest-captured",
                json={
                    "url": "https://example.com/a",
                    "payload_kind": "markdown",
                    "markdown": "hello",
                    "image_assets": [
                        {
                            "original_url": WX_IMG_URL,
                            "drive_file_id": "bad!id",
                            "rel_path": "assets/a.png",
                            "mime_type": "image/png",
                        }
                    ],
                },
            ).status_code
            == 422
        )
        # 拒绝 image/svg+xml
        assert (
            client.post(
                "/api/v1/documents/ingest-captured",
                json={
                    "url": "https://example.com/a",
                    "payload_kind": "markdown",
                    "markdown": "hello",
                    "image_assets": [
                        {
                            "original_url": WX_IMG_URL,
                            "drive_file_id": WX_DRIVE_IMG_ID,
                            "rel_path": "assets/a.svg",
                            "mime_type": "image/svg+xml",
                        }
                    ],
                },
            ).status_code
            == 422
        )
        # 微信验证码 422
        r_cap = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": WX_SHORT_URL,
                "payload_kind": "wechat_html",
                "html": "<html><body>当前环境异常，完成验证后即可继续访问</body></html>",
                "save_to_drive": False,
            },
        )
        assert r_cap.status_code == 422
        assert r_cap.json()["detail"]["code"] == "wechat_captcha_required"
        # 微信已删除 422
        r_del = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": WX_SHORT_URL,
                "payload_kind": "wechat_html",
                "html": "<html><body>该内容已被发布者删除</body></html>",
                "save_to_drive": False,
            },
        )
        assert r_del.status_code == 422
        assert r_del.json()["detail"]["code"] == "wechat_article_deleted"
        # X 登录墙 HTML 422
        r_x_login = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": "https://x.com/alice/article/777",
                "payload_kind": "x_html",
                "html": "<html><body><form action='/i/flow/login'>Log in to X</form></body></html>",
                "save_to_drive": False,
            },
        )
        assert r_x_login.status_code == 422
        assert r_x_login.json()["detail"]["code"] == "x_login_wall_required"
        # 缺 Drive Token 401
        r_401 = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": "https://example.com/a",
                "payload_kind": "markdown",
                "markdown": "hello",
                "save_to_drive": True,
                "drive_folder_id": "1Stage1RootFolder_01",
            },
        )
        assert r_401.status_code == 401
        assert r_401.json()["detail"]["code"] == "drive_auth_required"


def test_cors_private_proxy_assets_ignore_and_share_priority(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "assets" in IGNORED_DIRS
    assert is_ignored_drive_entry("assets", is_dir=True) is True

    _mock_drive_provider(
        monkeypatch,
        download_map={
            "1SvgFile_0001": (
                b"<svg xmlns='http://www.w3.org/2000/svg'/>",
                "bad.svg",
                "image/svg+xml",
            ),
            "1HtmlFile_0001": (b"<html><body>hi</body></html>", "page.html", "text/html"),
            "1JsFile_00001": (b"alert(1)", "x.js", "application/javascript"),
            "1PngFile_0001": (b"\x89PNG\r\n\x1a\n", "ok.png", "image/png"),
        },
    )
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        # CORS 预检（Tauri 来源、PATCH/PUT 与 Content-Disposition 暴露）
        for method in ("PATCH", "PUT"):
            r_opt = client.options(
                "/api/v1/documents/doc-1",
                headers={
                    "Origin": "https://tauri.localhost",
                    "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": "X-DocTor-Drive-Token, Content-Type",
                },
            )
            assert r_opt.status_code == 200
            allow_methods = r_opt.headers.get("access-control-allow-methods", "")
            assert method in allow_methods
        r_get_cors = client.get(
            "/health",
            headers={"Origin": "https://tauri.localhost"},
        )
        assert r_get_cors.status_code == 200
        expose = r_get_cors.headers.get("access-control-expose-headers", "")
        assert "Content-Disposition" in expose

        # 私有代理下载安全响应头与高危 MIME 降级为 attachment
        hdrs = {"X-DocTor-Drive-Token": "ya29.stage1-test-token"}
        for unsafe_fid in ("1SvgFile_0001", "1HtmlFile_0001", "1JsFile_00001"):
            resp = client.get(
                f"/api/v1/drive/storage/files/{unsafe_fid}/download?inline=true",
                headers=hdrs,
            )
            assert resp.status_code == 200
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("cache-control") == "private, max-age=3600"
            assert resp.headers.get("content-disposition", "").startswith("attachment;")

        r_png = client.get(
            "/api/v1/drive/storage/files/1PngFile_0001/download?inline=true",
            headers=hdrs,
        )
        assert r_png.status_code == 200
        assert r_png.headers.get("x-content-type-options") == "nosniff"
        assert r_png.headers.get("cache-control") == "private, max-age=3600"
        assert r_png.headers.get("content-disposition", "").startswith("inline;")

        # /share 多 URL 优先选中微信或 X（含 t.co）
        r_wx = client.get(
            "/share",
            params={"text": f"引用 https://example.com/a，原文 {WX_SHORT_URL}"},
            follow_redirects=False,
        )
        assert r_wx.status_code == 302
        assert parse_qs(r_wx.headers["location"].split("?", 1)[1])["share_url"] == [WX_SHORT_URL]

        r_tco = client.get(
            "/share",
            params={"text": "先看博客 https://example.com/blog 再看 https://t.co/AbCdEf12"},
            follow_redirects=False,
        )
        assert r_tco.status_code == 302
        assert parse_qs(r_tco.headers["location"].split("?", 1)[1])["share_url"] == [
            "https://t.co/AbCdEf12"
        ]


def test_private_proxy_blocks_unsafe_mime_variants_and_extensions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unsafe_cases = {
        "1SvgUpper_001": (b"<svg/>", "a.bin", "IMAGE/SVG+XML; charset=utf-8"),
        "1HtmlUpper_01": (b"<html/>", "b.bin", "Text/HTML; charset=UTF-8"),
        "1XhtmlParam_1": (b"<html/>", "c.bin", "Application/XHTML+XML; charset=utf-8"),
        "1SvgXml_00001": (b"<svg/>", "evil.svg", "application/xml"),
        "1XmlText_0001": (b"<xml/>", "evil.xml", "text/xml"),
        "1SvgPng_00001": (b"<svg/>", "evil.svg", "image/png"),
        "1HtmlPlain_01": (b"<script/>", "evil.html", "text/plain"),
        "1MjsOctet_001": (b"export {}", "evil.mjs", "application/octet-stream"),
    }
    _mock_drive_provider(monkeypatch, download_map=unsafe_cases)
    app = _make_app(tmp_path)
    hdrs = {"X-DocTor-Drive-Token": "ya29.stage1-test-token"}
    with TestClient(app) as client:
        for fid in unsafe_cases:
            resp = client.get(
                f"/api/v1/drive/storage/files/{fid}/download?inline=true",
                headers=hdrs,
            )
            assert resp.status_code == 200, fid
            assert resp.headers.get("x-content-type-options") == "nosniff", fid
            assert resp.headers.get("cache-control") == "private, max-age=3600", fid
            cd = resp.headers.get("content-disposition", "")
            assert cd.startswith("attachment;"), f"{fid}: {cd}"


def test_ingest_captured_local_then_backfill_drive_then_dedup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uploads = _mock_drive_provider(monkeypatch)
    headers = {
        "X-DocTor-Drive-Token": "ya29.stage1-test-token",
        "X-DocTor-Drive-Folder-Id": "1Stage1RootFolder_01",
        "X-DocTor-Drive-Folder-Name": "Stage1Vault",
    }
    payload = {
        "url": WX_SHORT_URL,
        "payload_kind": "wechat_html",
        "html": SAMPLE_WX_HTML,
        "compile_wiki": False,
        "defer_ontology": True,
    }
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        # 1. 先仅落本地（无 drive_file_id）
        r1 = client.post(
            "/api/v1/documents/ingest-captured",
            json={**payload, "save_to_drive": False},
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["deduplicated"] is False
        assert len(uploads) == 0

        # 2. 同内容开启 save_to_drive：补上传 Drive 并复用原 document_id
        r2 = client.post(
            "/api/v1/documents/ingest-captured",
            headers=headers,
            json={**payload, "save_to_drive": True},
        )
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2["document_id"] == d1["document_id"]
        assert d2["updated"] is True
        assert d2["drive_sync"]["uploaded"] is True
        assert len(uploads) == 1

        # 3. 已有 drive_file_id 后第三次提交：直接短路跳过上传
        r3 = client.post(
            "/api/v1/documents/ingest-captured",
            headers=headers,
            json={**payload, "save_to_drive": True},
        )
        assert r3.status_code == 200, r3.text
        d3 = r3.json()
        assert d3["document_id"] == d1["document_id"]
        assert d3["deduplicated"] is True
        assert d3["drive_sync"]["uploaded"] is False
        assert d3["drive_sync"]["reused"] is True
        assert len(uploads) == 1


def test_ingest_captured_multibyte_16mib_limit_and_zero_outbound_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 5,600,000 个中文字符小于 16M 字符，但 UTF-8 字节数约为 16.8 MiB，必须返回 422。
    oversized_zh = "中" * 5_600_000
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        r_html = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": WX_SHORT_URL,
                "payload_kind": "wechat_html",
                "html": f"<div id='js_content'>{oversized_zh}</div>",
                "save_to_drive": False,
            },
        )
        assert r_html.status_code == 422

        r_md = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": "https://example.com/big-md",
                "payload_kind": "markdown",
                "markdown": oversized_zh,
                "save_to_drive": False,
            },
        )
        assert r_md.status_code == 422

        r_x_json = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": "https://x.com/alice/status/999000",
                "payload_kind": "x_fxtwitter_json",
                "x_payload": {"text": oversized_zh},
                "save_to_drive": False,
            },
        )
        assert r_x_json.status_code == 422

        # 显式拦截所有外网 HTTP 调用与 JinaReaderClient.fetch，确认 4 种载荷均零外网抓取。
        real_send = httpx.Client.send

        def _forbid_external_send(
            self: httpx.Client, request: httpx.Request, *args: Any, **kwargs: Any
        ) -> httpx.Response:
            if request.url.host != "testserver":
                raise AssertionError(f"检测到非预期第三方外网请求：{request.url}")
            return real_send(self, request, *args, **kwargs)

        def _forbid_jina_fetch(self: JinaReaderClient, url: str) -> Any:
            raise AssertionError(f"ingest-captured 不应调用 url_loader.fetch：{url}")

        monkeypatch.setattr(httpx.Client, "send", _forbid_external_send)
        monkeypatch.setattr(JinaReaderClient, "fetch", _forbid_jina_fetch)

        for body in (
            {
                "url": WX_SHORT_URL,
                "payload_kind": "wechat_html",
                "html": SAMPLE_WX_HTML,
                "compile_wiki": False,
                "save_to_drive": False,
            },
            {
                "url": "https://x.com/alice_dev/status/111222",
                "payload_kind": "x_fxtwitter_json",
                "x_payload": SAMPLE_X_ARTICLE_PAYLOAD,
                "compile_wiki": False,
                "save_to_drive": False,
            },
            {
                "url": "https://x.com/bob_arch/article/555666",
                "payload_kind": "x_html",
                "html": SAMPLE_X_HTML,
                "compile_wiki": False,
                "save_to_drive": False,
            },
            {
                "url": "https://example.com/note-offline",
                "payload_kind": "markdown",
                "markdown": "完全离线入库的 Markdown 内容。",
                "compile_wiki": False,
                "save_to_drive": False,
            },
        ):
            resp = client.post("/api/v1/documents/ingest-captured", json=body)
            assert resp.status_code == 200, resp.text


def test_long_x_article_mentioning_login_phrase_is_not_blocked(tmp_path: Path) -> None:
    paragraph = (
        "在讨论身份验证与浏览器会话边界时，许多架构文章会引用诸如 "
        "Log in to X 或立即登录等界面文案作为示例。"
    )
    long_body = "".join(f"<p>{paragraph}</p>" for _ in range(20))
    long_html = f"""<!doctype html>
    <html>
      <head><meta property="og:title" content="认证架构长文" /></head>
      <body>
        <main>
          <div data-testid="twitterArticleReadView">
            <h1 data-testid="twitterArticleTitle">认证架构长文</h1>
            <div data-testid="longformRichTextComponent">{long_body}</div>
          </div>
        </main>
      </body>
    </html>"""

    extracted = extract_x_article_from_html(
        long_html,
        final_url="https://x.com/bob_arch/article/888999",
        canonical_url="https://x.com/bob_arch/article/888999",
    )
    assert extracted is not None
    assert len(extracted[1]) >= 600
    assert "Log in to X" in extracted[1]
    assert "立即登录" in extracted[1]

    # Jina 文本响应若正文长度 >= 600 字符且非登录源 URL，不应误判拦截。
    long_jina_text = (
        "Title: 认证架构长文\n"
        "URL Source: https://x.com/bob_arch/article/888999\n"
        "Markdown Content:\n"
        + (paragraph * 20)
    )
    assert _is_x_blocked_response(long_jina_text) is False

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/documents/ingest-captured",
            json={
                "url": "https://x.com/bob_arch/article/888999",
                "payload_kind": "x_html",
                "html": long_html,
                "compile_wiki": False,
                "save_to_drive": False,
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["canonical_url"] == "https://x.com/bob_arch/article/888999"
