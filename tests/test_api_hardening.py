"""Tests for API hardening (Bearer auth, upload cap/threadpool), doctor, and reindex."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings

runner = CliRunner()


def test_api_bearer_auth_enabled(settings: Settings) -> None:
    authed_settings = settings.model_copy(update={"api_token": "s3cr3t-token"})
    app = create_app(authed_settings)
    with TestClient(app) as client:
        # Unauthenticated public routes stay accessible
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 200

        # Missing / invalid tokens rejected on /api/v1/*
        assert client.get("/api/v1/documents").status_code == 401
        assert (
            client.get(
                "/api/v1/documents",
                headers={"Authorization": "Bearer wrong-token"},
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/documents",
                headers={"Authorization": "Basic s3cr3t-token"},
            ).status_code
            == 401
        )
        assert client.get("/api/v1/doctor").status_code == 401
        assert client.post("/api/v1/reindex").status_code == 401

        # Valid token succeeds
        headers = {"Authorization": "Bearer s3cr3t-token"}
        assert client.get("/api/v1/documents", headers=headers).status_code == 200
        assert client.get("/api/v1/doctor", headers=headers).status_code == 200
        assert client.post("/api/v1/reindex", headers=headers).status_code == 200


def test_api_bearer_auth_disabled_by_default(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/documents").status_code == 200
        assert client.get("/api/v1/doctor").status_code == 200


def test_api_upload_size_cap_and_threadpool(settings: Settings) -> None:
    capped_settings = settings.model_copy(update={"max_upload_bytes": 1024})
    app = create_app(capped_settings)
    with TestClient(app) as client:
        ok_resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("small.txt", b"a" * 512, "text/plain")},
        )
        assert ok_resp.status_code == 200, ok_resp.text

        too_big_resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("big.txt", b"b" * 2048, "text/plain")},
        )
        assert too_big_resp.status_code == 413
        assert "1024" in too_big_resp.json()["detail"]


def test_api_doctor_and_reindex(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        ing = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Doctor Sample",
                "content": "Knowledge base content for doctor and reindex checks.",
                "compile_wiki": True,
            },
        )
        assert ing.status_code == 200

        doc_resp = client.get("/api/v1/doctor?check_network=false")
        assert doc_resp.status_code == 200
        report = doc_resp.json()
        assert report["counts"]["documents"] == 1
        assert report["embedding"]["status"] == "ok"
        assert "wiki_lint" in report
        assert "optional_extras" in report
        assert "providers" in report

        reindex_resp = client.post("/api/v1/reindex")
        assert reindex_resp.status_code == 200
        reidx = reindex_resp.json()
        assert reidx["documents"] == 1
        assert reidx["chunks"] >= 1
        assert reidx["embedding_dim"] == settings.embedding_dim


def test_cli_doctor_and_reindex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = str(tmp_path / "kb")
    wiki_dir = str(tmp_path / "docs")
    sample = tmp_path / "note.md"
    sample.write_text("# CLI Hardening\n\nDoctor and reindex smoke test.", encoding="utf-8")

    monkeypatch.setenv("DOC_TOR_LLM_PROVIDER", "local")
    monkeypatch.setenv("DOC_TOR_EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("DOC_TOR_EMBEDDING_DIM", "64")

    assert (
        runner.invoke(
            cli_app, ["ingest", str(sample), "--data-dir", data_dir, "--wiki-dir", wiki_dir]
        ).exit_code
        == 0
    )

    # Human-readable doctor
    res = runner.invoke(
        cli_app,
        ["doctor", "--strict", "--data-dir", data_dir, "--wiki-dir", wiki_dir],
    )
    assert res.exit_code == 0, res.output
    assert "Embedding:" in res.output
    assert "ok" in res.output

    # JSON doctor
    json_res = runner.invoke(
        cli_app,
        ["doctor", "--json", "--data-dir", data_dir, "--wiki-dir", wiki_dir],
    )
    assert json_res.exit_code == 0, json_res.output
    parsed = json.loads(json_res.output)
    assert parsed["counts"]["documents"] == 1
    assert parsed["embedding"]["status"] == "ok"

    # Changing embedding dim triggers mismatch under --strict
    monkeypatch.setenv("DOC_TOR_EMBEDDING_DIM", "128")
    mismatch_res = runner.invoke(
        cli_app,
        ["doctor", "--strict", "--data-dir", data_dir, "--wiki-dir", wiki_dir],
    )
    assert mismatch_res.exit_code == 1
    assert "mismatch" in mismatch_res.output

    # Reindex resolves mismatch
    reindex_res = runner.invoke(
        cli_app,
        ["reindex", "--batch-size", "16", "--data-dir", data_dir, "--wiki-dir", wiki_dir],
    )
    assert reindex_res.exit_code == 0, reindex_res.output
    assert "Reindexed" in reindex_res.output
    assert "dim=128" in reindex_res.output

    recovered = runner.invoke(
        cli_app,
        ["doctor", "--strict", "--data-dir", data_dir, "--wiki-dir", wiki_dir],
    )
    assert recovered.exit_code == 0, recovered.output
