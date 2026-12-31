"""Tests for fast Android X App share capture, local Drive queue fallback, and batch flush."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.drive.protocol import AGENT_PROTOCOL_FILENAME, MANIFEST_FILENAME
from doc_tor.ingestion.url_loader import JinaReaderClient, _validate_url
from doc_tor.llm.base import LLMProvider
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.storage.gdrive import FOLDER_MIME

ROOT_FOLDER_ID = "1FastShareDriveRoot001"
DRIVE_TOKEN = "ya29.fast-share-valid-token"
EXPIRED_TOKEN = "ya29.fast-share-expired-token"


class _SpyFailingLLM(LLMProvider):
    """Spy LLM that fails loudly if ever invoked during fast deferred share capture."""

    model = "spy-no-llm-call"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def generate(self, prompt: str, system: str | None = None) -> str:
        self.calls.append(prompt)
        raise AssertionError("LLM must NOT be called during fast deferred share capture")


class _MockFlatDriveV3:
    """In-memory Google Drive REST API v3 simulator for flat-root queue tests."""

    def __init__(
        self,
        *,
        folder_id: str = ROOT_FOLDER_ID,
        expected_token: str = DRIVE_TOKEN,
    ) -> None:
        self.folder_id = folder_id
        self.expected_token = expected_token
        self.files: dict[str, dict[str, Any]] = {}
        self._id_seq = 0
        self._rev_seq = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def get_root_file(self, name: str) -> dict[str, Any] | None:
        return next(
            (
                f
                for f in self.files.values()
                if f["parent_id"] == self.folder_id and f["name"] == name
            ),
            None,
        )

    def _meta(self, rec: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": rec["id"],
            "name": rec["name"],
            "mimeType": rec["mimeType"],
            "size": str(len(rec["content"])),
            "md5Checksum": f"md5-{rec['id']}-{rec['version']}",
            "modifiedTime": rec["modifiedTime"],
            "headRevisionId": rec["headRevisionId"],
            "version": rec["version"],
            "webViewLink": rec["webViewLink"],
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization", "") != f"Bearer {self.expected_token}":
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})

        parsed = urlparse(str(request.url))
        path = parsed.path
        qs = parse_qs(parsed.query)

        if request.method == "GET" and path.endswith("/drive/v3/files"):
            q = (qs.get("q") or [""])[0]
            name_match = re.search(r"name = '([^']+)'", q)
            parent_match = re.search(r"'([^']+)' in parents", q)
            parent_id = parent_match.group(1) if parent_match else self.folder_id
            matched: list[dict[str, Any]] = []
            for rec in self.files.values():
                if rec["parent_id"] != parent_id:
                    continue
                if name_match and rec["name"] != name_match.group(1):
                    continue
                matched.append(self._meta(rec))
            matched.sort(key=lambda r: r["modifiedTime"], reverse=True)
            return httpx.Response(200, json={"files": matched})

        if request.method == "POST" and "/upload/drive/v3/files" in path:
            ct = request.headers.get("content-type", "")
            match = re.search(r"boundary=([^\s;]+)", ct)
            assert match is not None
            boundary = match.group(1).encode("ascii")
            parts = request.content.split(b"--" + boundary)
            meta_raw = parts[1].split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            media_hdr, media_body = parts[2].split(b"\r\n\r\n", 1)
            media_raw = media_body.removesuffix(b"\r\n")
            meta_json = json.loads(meta_raw.decode("utf-8"))
            media_ct_line = media_hdr.decode("utf-8").strip()
            media_ct = (
                media_ct_line.split(":", 1)[1].strip()
                if ":" in media_ct_line
                else "application/octet-stream"
            )
            self._id_seq += 1
            self._rev_seq += 1
            fid = f"drive_f_{self._id_seq}"
            rec = {
                "id": fid,
                "name": meta_json["name"],
                "parent_id": (meta_json.get("parents") or [self.folder_id])[0],
                "mimeType": media_ct,
                "content": media_raw,
                "modifiedTime": f"2026-12-31T08:00:{self._rev_seq:02d}Z",
                "headRevisionId": f"rev-{self._rev_seq}",
                "version": str(self._rev_seq),
                "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
            }
            self.files[fid] = rec
            return httpx.Response(200, json=self._meta(rec))

        if request.method == "PATCH" and "/upload/drive/v3/files/" in path:
            fid = path.rsplit("/", 1)[-1]
            rec = self.files.get(fid)
            if rec is None:
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            self._rev_seq += 1
            rec["content"] = request.content
            rec["mimeType"] = request.headers.get("content-type", rec["mimeType"])
            rec["modifiedTime"] = f"2026-12-31T08:00:{self._rev_seq:02d}Z"
            rec["headRevisionId"] = f"rev-{self._rev_seq}"
            rec["version"] = str(self._rev_seq)
            return httpx.Response(200, json=self._meta(rec))

        if request.method == "GET" and "/drive/v3/files/" in path:
            fid = path.rsplit("/", 1)[-1]
            if fid == self.folder_id:
                return httpx.Response(
                    200,
                    json={
                        "id": self.folder_id,
                        "name": "doc-tor-storage",
                        "mimeType": FOLDER_MIME,
                        "webViewLink": f"https://drive.google.com/drive/folders/{self.folder_id}",
                        "trashed": False,
                    },
                )
            rec = self.files.get(fid)
            if rec is None:
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            if (qs.get("alt") or [""])[0] == "media":
                return httpx.Response(
                    200,
                    content=rec["content"],
                    headers={"Content-Type": rec["mimeType"]},
                )
            return httpx.Response(200, json=self._meta(rec))

        return httpx.Response(
            404,
            json={"error": {"message": f"Unhandled {request.method} {path}"}},
        )


def _bind_mock_drive(app: Any, mock_drive: _MockFlatDriveV3) -> None:
    kb = app.state.kb
    kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
        access_token=tok,
        transport=mock_drive.transport(),
    )


def _make_app(tmp_path: Path) -> Any:
    return create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )


def test_share_target_and_url_loader_clean_noisy_android_x_share(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        # 1. Noisy Android X App share text with Chinese sentence punctuation + zero-width chars
        r = client.get(
            "/share",
            params={
                "text": (
                    "看看这篇\u200b "
                    "https://x.com/vivigft5/status/2138270253960540611?2N=abc&s=09。\ufeff"
                ),
            },
            follow_redirects=False,
        )
        assert r.status_code == 302
        loc = r.headers["location"]
        assert loc.startswith("/#/documents?")
        qs = parse_qs(loc.split("?", 1)[1])
        assert qs["share_url"] == [
            "https://x.com/vivigft5/status/2138270253960540611?2N=abc&s=09"
        ]

        # 2. Direct url param with wrapped Chinese punctuation / brackets
        r_direct = client.get(
            "/share",
            params={
                "url": "\ufeffhttps://x.com/vivigft5/status/2138270253960540611?s=09】。",
            },
            follow_redirects=False,
        )
        assert r_direct.status_code == 302
        qs_direct = parse_qs(r_direct.headers["location"].split("?", 1)[1])
        assert qs_direct["share_url"] == [
            "https://x.com/vivigft5/status/2138270253960540611?s=09"
        ]

    # 3. _validate_url also strips invisible chars and trailing punctuation
    cleaned, _ = _validate_url(
        "\u200bhttps://x.com/vivigft5/status/2138270253960540611?2N=abc&s=09。\ufeff"
    )
    assert cleaned == "https://x.com/vivigft5/status/2138270253960540611?2N=abc&s=09"

    # Balanced parentheses in valid URLs are preserved, unmatched trailing ')' is stripped
    wiki_clean, _ = _validate_url("https://en.wikipedia.org/wiki/Python_(programming_language)")
    assert wiki_clean == "https://en.wikipedia.org/wiki/Python_(programming_language)"
    unmatched_clean, _ = _validate_url("https://x.com/foo/status/123?s=09)")
    assert unmatched_clean == "https://x.com/foo/status/123?s=09"

    # 4. FxTwitter/vxTwitter client timeout is bounded <= 15s even when self.timeout=60.0
    observed_timeouts: list[httpx.Timeout] = []
    real_client_cls = httpx.Client

    def _recording_client(*args: Any, **kwargs: Any) -> httpx.Client:
        cli = real_client_cls(*args, **kwargs)
        observed_timeouts.append(cli.timeout)
        return cli

    monkeypatch.setattr("doc_tor.ingestion.url_loader.httpx.Client", _recording_client)

    def _fx_handler(request: httpx.Request) -> httpx.Response:
        if "api.fxtwitter.com/2/thread/2138270253960540611" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "tweet": {
                        "author": {"name": "Gordon", "screen_name": "vivigft5"},
                        "text": "Google Antigravity 的真正实力解析。",
                    }
                },
            )
        return httpx.Response(404)

    loader = JinaReaderClient(timeout=60.0, transport=httpx.MockTransport(_fx_handler))
    title, md, meta = loader.fetch(
        "https://x.com/vivigft5/status/2138270253960540611?2N=abc&s=09。"
    )
    assert "Gordon (@vivigft5)" in title
    assert "Google Antigravity 的真正实力解析。" in md
    assert meta["source_url"] == "https://x.com/vivigft5/status/2138270253960540611"
    assert observed_timeouts
    assert observed_timeouts[0].read is not None and observed_timeouts[0].read <= 15.0
    assert observed_timeouts[0].connect is not None and observed_timeouts[0].connect <= 8.0


def test_ingest_url_fallback_local_when_missing_drive_token_and_zero_llm_calls(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    app = _make_app(tmp_path)
    spy_llm = _SpyFailingLLM()
    x_url = "https://x.com/vivigft5/status/2138270253960540611?2N=abc&s=09"
    canonical_url = "https://x.com/vivigft5/status/2138270253960540611"
    x_markdown = (
        "# Gordon (@vivigft5): Google Antigravity\n\n"
        f"- Source: {canonical_url}\n\n"
        "---\n\n"
        "Google Antigravity 的真正实力在于多智能体协同与实时工程闭环。"
    )

    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm._default = spy_llm  # noqa: SLF001
        monkeypatch.setattr(
            kb.url_loader,
            "fetch",
            lambda _u: (
                "Gordon (@vivigft5): Google Antigravity",
                x_markdown,
                {
                    "source_url": canonical_url,
                    "source": "x",
                    "content_kind": "x_post",
                    "tags": ["x-post"],
                },
            ),
        )

        # Default fallback_local_if_no_drive_token=False still returns 401
        r_strict = client.post(
            "/api/v1/documents/ingest-url",
            json={"url": x_url, "queue_for_agent": True, "compile_wiki": False},
        )
        assert r_strict.status_code == 401

        # With fallback_local_if_no_drive_token=True and NO Drive headers -> HTTP 200 fast capture
        r_fast = client.post(
            "/api/v1/documents/ingest-url",
            json={
                "url": x_url,
                "tags": ["mobile-share"],
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        assert r_fast.status_code == 200, r_fast.text
        body = r_fast.json()
        doc_id = body["document_id"]
        assert body["ontology_deferred"] is True
        assert body["drive_queued"] is False
        assert body["pending_drive_queue"] is True
        assert body["drive_queue_reason"] == "missing_drive_token"
        assert body["entities"] == 0
        assert spy_llm.calls == []

        stored = client.get(f"/api/v1/documents/{doc_id}").json()
        assert "Google Antigravity 的真正实力" in stored["markdown"]
        assert stored["metadata"]["pending_drive_queue"] is True
        assert stored["metadata"]["ontology_status"] == "pending_agent"
        assert set(stored["metadata"]["tags"]) == {"x-post", "mobile-share"}


def test_ingest_url_fallback_local_on_expired_drive_token_then_queue_single_doc(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    app = _make_app(tmp_path)
    spy_llm = _SpyFailingLLM()
    mock_drive = _MockFlatDriveV3()
    x_url = "https://x.com/vivigft5/status/2138270253960540611"
    x_markdown = "# Gordon (@vivigft5)\n\nFull 1,424-char Chinese post captured cleanly."

    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm._default = spy_llm  # noqa: SLF001
        _bind_mock_drive(app, mock_drive)
        monkeypatch.setattr(
            kb.url_loader,
            "fetch",
            lambda _u: (
                "Gordon (@vivigft5): Antigravity",
                x_markdown,
                {
                    "source_url": x_url,
                    "source": "x",
                    "content_kind": "x_post",
                    "tags": ["x-post"],
                },
            ),
        )

        expired_headers = {
            "X-DocTor-Drive-Token": EXPIRED_TOKEN,
            "X-DocTor-Drive-Folder-Id": ROOT_FOLDER_ID,
            "X-DocTor-Drive-Folder-Name": "doc-tor-storage",
        }
        r_expired = client.post(
            "/api/v1/documents/ingest-url",
            headers=expired_headers,
            json={
                "url": x_url,
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        assert r_expired.status_code == 200, r_expired.text
        exp_body = r_expired.json()
        doc_id = exp_body["document_id"]
        assert exp_body["ontology_deferred"] is True
        assert exp_body["drive_queued"] is False
        assert exp_body["pending_drive_queue"] is True
        assert exp_body["drive_queue_reason"] == "drive_auth_expired"
        assert spy_llm.calls == []

        stored_before = client.get(f"/api/v1/documents/{doc_id}").json()
        assert stored_before["metadata"]["pending_drive_queue"] is True
        assert stored_before["metadata"]["ontology_status"] == "pending_agent"
        assert "Full 1,424-char Chinese post" in stored_before["markdown"]

        # POST /documents/{doc_id}/queue-drive requires Drive token
        r_no_tok = client.post(f"/api/v1/documents/{doc_id}/queue-drive", json={})
        assert r_no_tok.status_code == 401

        # Missing doc -> 404
        valid_headers = {
            "X-DocTor-Drive-Token": DRIVE_TOKEN,
            "X-DocTor-Drive-Folder-Id": ROOT_FOLDER_ID,
            "X-DocTor-Drive-Folder-Name": "doc-tor-storage",
        }
        r_missing = client.post(
            "/api/v1/documents/nonexistent-doc-id/queue-drive",
            headers=valid_headers,
            json={},
        )
        assert r_missing.status_code == 404

        # Re-authorized user taps 1-click queue-drive -> writes <doc_id>.md + manifest + protocol
        r_push = client.post(
            f"/api/v1/documents/{doc_id}/queue-drive",
            headers=valid_headers,
            json={},
        )
        assert r_push.status_code == 200, r_push.text
        push_body = r_push.json()
        assert push_body["ok"] is True
        assert push_body["document_id"] == doc_id
        assert push_body["title"] == "Gordon (@vivigft5): Antigravity"
        assert push_body["protocol_synced"] is True
        assert push_body["manifest_item"]["doc_id"] == doc_id
        assert push_body["manifest_item"]["status"] == "pending"
        assert push_body["manifest_item"]["source_file"] == f"{doc_id}.md"

        # Drive root now has <doc_id>.md, manifest.json (pending), AGENT_PROTOCOL.md
        assert mock_drive.get_root_file(f"{doc_id}.md") is not None
        assert mock_drive.get_root_file(AGENT_PROTOCOL_FILENAME) is not None
        manifest_rec = mock_drive.get_root_file(MANIFEST_FILENAME)
        assert manifest_rec is not None
        manifest_json = json.loads(manifest_rec["content"].decode("utf-8"))
        assert len(manifest_json["items"]) == 1
        assert manifest_json["items"][0]["doc_id"] == doc_id
        assert manifest_json["items"][0]["status"] == "pending"

        # Local document metadata cleared pending_drive_queue and stamped Drive info
        stored_after = client.get(f"/api/v1/documents/{doc_id}").json()
        assert stored_after["metadata"]["pending_drive_queue"] is False
        assert stored_after["metadata"]["storage_backend"] == "google_drive_api"
        assert stored_after["metadata"]["drive_folder_id"] == ROOT_FOLDER_ID
        assert stored_after["metadata"]["drive_file_id"] == push_body["drive_file"]["file_id"]
        assert stored_after["metadata"]["ontology_status"] == "pending_agent"

        # Re-ingesting with valid token succeeds directly and sets drive_queued=True
        r_direct_ok = client.post(
            "/api/v1/documents/ingest-url",
            headers=valid_headers,
            json={
                "url": x_url,
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        assert r_direct_ok.status_code == 200, r_direct_ok.text
        ok_body = r_direct_ok.json()
        assert ok_body["drive_queued"] is True
        assert ok_body["pending_drive_queue"] is False
        assert spy_llm.calls == []


def test_batch_enqueue_pending_via_drive_oauth_and_local_mirror(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    app = _make_app(tmp_path)
    spy_llm = _SpyFailingLLM()
    mock_drive = _MockFlatDriveV3()

    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm._default = spy_llm  # noqa: SLF001
        _bind_mock_drive(app, mock_drive)

        monkeypatch.setattr(
            kb.url_loader,
            "fetch",
            lambda u: (
                f"Post {u.rsplit('/', 1)[-1]}",
                f"# Post {u.rsplit('/', 1)[-1]}\n\nCaptured content for {u}.",
                {"source_url": u, "source": "x", "content_kind": "x_post", "tags": ["x-post"]},
            ),
        )

        # Capture 2 URLs and 1 pasted X Article without Drive tokens
        r1 = client.post(
            "/api/v1/documents/ingest-url",
            json={
                "url": "https://x.com/alice/status/1001",
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        r2 = client.post(
            "/api/v1/documents/ingest-url",
            json={
                "url": "https://x.com/bob/status/1002",
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        r3 = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "X Article Pasted Copy",
                "content": "# X Article\n\nLong copied body from X App.",
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200
        doc1 = r1.json()["document_id"]
        doc2 = r2.json()["document_id"]
        doc3 = r3.json()["document_id"]

        # Flush subset (doc1, doc2) via Google Drive OAuth headers
        valid_headers = {
            "X-DocTor-Drive-Token": DRIVE_TOKEN,
            "X-DocTor-Drive-Folder-Id": ROOT_FOLDER_ID,
            "X-DocTor-Drive-Folder-Name": "doc-tor-storage",
        }
        r_flush = client.post(
            "/api/v1/drive/enqueue-pending",
            headers=valid_headers,
            json={"doc_ids": [doc1, doc2]},
        )
        assert r_flush.status_code == 200, r_flush.text
        flush_body = r_flush.json()
        assert flush_body["ok"] is True
        assert flush_body["total_pending"] == 2
        assert flush_body["enqueued_count"] == 2
        assert flush_body["failed_count"] == 0
        assert {item["doc_id"] for item in flush_body["results"]} == {doc1, doc2}
        assert all(item["status"] == "enqueued" for item in flush_body["results"])

        # Verify Drive files + manifest entries
        assert mock_drive.get_root_file(f"{doc1}.md") is not None
        assert mock_drive.get_root_file(f"{doc2}.md") is not None
        assert mock_drive.get_root_file(AGENT_PROTOCOL_FILENAME) is not None
        manifest_rec = mock_drive.get_root_file(MANIFEST_FILENAME)
        assert manifest_rec is not None
        manifest_data = json.loads(manifest_rec["content"].decode("utf-8"))
        assert {it["doc_id"] for it in manifest_data["items"]} == {doc1, doc2}

        # doc1 & doc2 cleared pending_drive_queue; doc3 still pending
        meta1 = client.get(f"/api/v1/documents/{doc1}").json()["metadata"]
        meta2 = client.get(f"/api/v1/documents/{doc2}").json()["metadata"]
        meta3 = client.get(f"/api/v1/documents/{doc3}").json()["metadata"]
        assert meta1["pending_drive_queue"] is False
        assert meta2["pending_drive_queue"] is False
        assert meta3["pending_drive_queue"] is True

        # Now flush remaining doc3 to a local_mirror watch via watch_id
        mirror_dir = tmp_path / "mirror_inbox"
        mirror_dir.mkdir()
        watch = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "Local Mirror Inbox",
                "folder_ref": str(mirror_dir),
                "provider": "local_mirror",
            },
        ).json()
        watch_id = watch["id"]

        r_flush_local = client.post(
            "/api/v1/drive/enqueue-pending",
            json={"watch_id": watch_id},
        )
        assert r_flush_local.status_code == 200, r_flush_local.text
        local_body = r_flush_local.json()
        assert local_body["ok"] is True
        assert local_body["total_pending"] == 1
        assert local_body["enqueued_count"] == 1
        assert local_body["failed_count"] == 0
        assert (mirror_dir / f"{doc3}.md").is_file()
        assert (mirror_dir / MANIFEST_FILENAME).is_file()
        assert (mirror_dir / AGENT_PROTOCOL_FILENAME).is_file()
        meta3_after = client.get(f"/api/v1/documents/{doc3}").json()["metadata"]
        assert meta3_after["pending_drive_queue"] is False

        # Second call when 0 docs are pending returns clean 0-count summary
        r_empty = client.post("/api/v1/drive/enqueue-pending", headers=valid_headers, json={})
        assert r_empty.status_code == 200
        assert r_empty.json() == {
            "ok": True,
            "total_pending": 0,
            "enqueued_count": 0,
            "failed_count": 0,
            "results": [],
        }
        assert spy_llm.calls == []


def test_ingest_text_x_article_fallback_missing_and_expired_token(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    spy_llm = _SpyFailingLLM()
    mock_drive = _MockFlatDriveV3()

    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm._default = spy_llm  # noqa: SLF001
        _bind_mock_drive(app, mock_drive)

        # 1. Missing token + fallback_local_if_no_drive_token=True -> HTTP 200 local fallback
        r_missing = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "X Article Fallback 1",
                "content": "# Long X Article\n\nBody text pasted from X App.",
                "tags": ["x-article"],
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        assert r_missing.status_code == 200, r_missing.text
        b1 = r_missing.json()
        assert b1["ontology_deferred"] is True
        assert b1["drive_queued"] is False
        assert b1["pending_drive_queue"] is True
        assert b1["drive_queue_reason"] == "missing_drive_token"
        d1 = client.get(f"/api/v1/documents/{b1['document_id']}").json()
        assert d1["metadata"]["pending_drive_queue"] is True
        assert d1["metadata"]["ontology_status"] == "pending_agent"

        # 2. Expired token + fallback_local_if_no_drive_token=True -> HTTP 200 local fallback
        r_expired = client.post(
            "/api/v1/documents/ingest",
            headers={
                "X-DocTor-Drive-Token": EXPIRED_TOKEN,
                "X-DocTor-Drive-Folder-Id": ROOT_FOLDER_ID,
            },
            json={
                "title": "X Article Fallback 2",
                "content": "# Second Long X Article\n\nMore body text from X App.",
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        assert r_expired.status_code == 200, r_expired.text
        b2 = r_expired.json()
        assert b2["ontology_deferred"] is True
        assert b2["drive_queued"] is False
        assert b2["pending_drive_queue"] is True
        assert b2["drive_queue_reason"] == "drive_auth_expired"
        d2 = client.get(f"/api/v1/documents/{b2['document_id']}").json()
        assert d2["metadata"]["pending_drive_queue"] is True
        assert d2["metadata"]["ontology_status"] == "pending_agent"

        # 3. Valid token + fallback_local_if_no_drive_token=True -> immediately queued to Drive
        r_ok = client.post(
            "/api/v1/documents/ingest",
            headers={
                "X-DocTor-Drive-Token": DRIVE_TOKEN,
                "X-DocTor-Drive-Folder-Id": ROOT_FOLDER_ID,
                "X-DocTor-Drive-Folder-Name": "doc-tor-storage",
            },
            json={
                "title": "X Article Direct Queue",
                "content": "# Direct X Article\n\nQueued straight to Drive.",
                "compile_wiki": False,
                "queue_for_agent": True,
                "fallback_local_if_no_drive_token": True,
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        b3 = r_ok.json()
        assert b3["ontology_deferred"] is True
        assert b3["drive_queued"] is True
        assert b3["pending_drive_queue"] is False
        assert mock_drive.get_root_file(f"{b3['document_id']}.md") is not None
        d3 = client.get(f"/api/v1/documents/{b3['document_id']}").json()
        assert d3["metadata"]["pending_drive_queue"] is False
        assert spy_llm.calls == []
