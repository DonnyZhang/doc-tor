"""Tests for per-request BYOK LLM header override and /api/v1/llm/test endpoint."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.llm.byok import (
    HEADER_LLM_API_KEY,
    HEADER_LLM_BASE_URL,
    HEADER_LLM_MODEL,
    HEADER_LLM_PRESET,
    RequestScopedLLM,
    byok_llm_context,
    is_byok_active,
    is_real_llm,
    parse_byok_headers,
)
from doc_tor.llm.local import HeuristicLLMProvider


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
        llm_provider="local",
        embedding_provider="local",
    )


def test_parse_byok_headers_gemini_preset_defaults() -> None:
    cfg = parse_byok_headers(
        {
            HEADER_LLM_API_KEY: "test-key-123",
            HEADER_LLM_PRESET: "gemini",
        }
    )
    assert cfg is not None
    assert cfg.api_key == "test-key-123"
    assert cfg.preset == "gemini"
    assert cfg.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert cfg.model == "gemini-3.5-flash-lite"


def test_parse_byok_headers_rejects_missing_key_and_bad_url() -> None:
    assert parse_byok_headers({}) is None
    assert (
        parse_byok_headers(
            {
                HEADER_LLM_API_KEY: "test-key",
                HEADER_LLM_BASE_URL: "ftp://example.com/v1",
            }
        )
        is None
    )
    assert (
        parse_byok_headers(
            {
                HEADER_LLM_API_KEY: "bad\nkey",
            }
        )
        is None
    )


def test_request_scoped_llm_isolation() -> None:
    proxy = RequestScopedLLM(HeuristicLLMProvider())
    assert is_real_llm(proxy) is False
    assert is_byok_active() is False

    with byok_llm_context(
        {
            HEADER_LLM_API_KEY: "secret-key",
            HEADER_LLM_PRESET: "gemini",
            HEADER_LLM_MODEL: "gemini-2.5-flash",
        }
    ):
        assert is_byok_active() is True
        assert is_real_llm(proxy) is True
        assert proxy.model == "gemini-2.5-flash"

    # Restored after request context exits
    assert is_byok_active() is False
    assert is_real_llm(proxy) is False


def test_llm_test_endpoint_default_and_byok_override(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    captured: dict[str, Any] = {}

    class FakeOpenAILLM:
        def __init__(self, base_url: str, model: str, api_key: str | None = None, **_: Any) -> None:
            self.base_url = base_url
            self.model = model
            self.api_key = api_key
            captured["base_url"] = base_url
            captured["model"] = model
            captured["api_key"] = api_key

        def complete(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> str:
            return "OK"

        def close(self) -> None:
            pass

    monkeypatch.setattr("doc_tor.llm.byok.OpenAICompatibleLLM", FakeOpenAILLM)

    with TestClient(create_app(_settings(tmp_path))) as client:
        # Without BYOK headers -> server offline heuristic
        res_default = client.post("/api/v1/llm/test")
        assert res_default.status_code == 200
        body_default = res_default.json()
        assert body_default["ok"] is False
        assert body_default["source"] == "server"

        # With BYOK headers -> overrides per request only
        res_byok = client.post(
            "/api/v1/llm/test",
            headers={
                "X-DocTor-LLM-Api-Key": "byok-test-token",
                "X-DocTor-LLM-Preset": "gemini",
                "X-DocTor-LLM-Model": "gemini-3.5-flash-lite",
            },
        )
        assert res_byok.status_code == 200
        body_byok = res_byok.json()
        assert body_byok["ok"] is True
        assert body_byok["source"] == "byok"
        assert body_byok["model"] == "gemini-3.5-flash-lite"
        assert body_byok["reply"] == "OK"
        assert captured["api_key"] == "byok-test-token"
        assert captured["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai"

        # Subsequent request without headers is NOT polluted
        res_after = client.post("/api/v1/llm/test")
        assert res_after.status_code == 200
        assert res_after.json()["source"] == "server"
        assert res_after.json()["ok"] is False
