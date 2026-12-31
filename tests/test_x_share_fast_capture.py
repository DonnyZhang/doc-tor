"""Tests for fast Android X App share capture URL cleaning and bounded fetch timeouts."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.ingestion.url_loader import JinaReaderClient, _validate_url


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
