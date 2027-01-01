"""Tests for per-document processing logs, especially ontology element & instance tracing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.database import SCHEMA_VERSION


class _StubOntologyLLM:
    """Deterministic stub LLM emitting schema warnings, aliases, and relations."""

    def __init__(self, payload: dict[str, Any] | None = None, fail: bool = False) -> None:
        self._payload = payload or {}
        self._fail = fail

    def complete(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> str:
        return "stub answer"

    def complete_json(self, prompt: str, system: str | None = None) -> dict[str, Any]:
        if self._fail:
            raise RuntimeError("upstream LLM timeout")
        return self._payload


def test_heuristic_ingest_logs_all_stages_and_merges(kb: KnowledgeBase) -> None:
    res1 = kb.ingest_bytes(
        data=(
            b"---\nauthor: Alice\ntags: [RAG, Search]\n---\n"
            b"# Guide One\n\nUses `SQLite` and [[Hybrid Search]].\n"
        ),
        filename="guide_one.md",
        compile_wiki=True,
    )
    assert res1["run_id"]
    run1 = kb.db.get_processing_run(res1["run_id"])
    assert run1 is not None
    assert run1["status"] == "completed"
    assert run1["trigger"] == "upload"
    assert run1["document_id"] == res1["document_id"]

    stages = [entry["stage"] for entry in run1["logs"]]
    for expected in (
        "parse",
        "dedup",
        "chunk",
        "index_fts",
        "embed",
        "ontology_schema",
        "ontology_extract",
        "ontology_store",
        "wiki_compile",
        "complete",
    ):
        assert expected in stages

    schema_entry = next(e for e in run1["logs"] if e["stage"] == "ontology_schema")
    assert schema_entry["details"]["type_count"] >= 4
    type_names = {t["name"] for t in schema_entry["details"]["types"]}
    assert "Concept" in type_names
    assert "Technology" in type_names

    extract_entries = [e for e in run1["logs"] if e["stage"] == "ontology_extract"]
    instance_entry = next(e for e in extract_entries if "entities" in e["details"])
    assert instance_entry["details"]["mode"] == "heuristic"
    extracted_names = {e["name"] for e in instance_entry["details"]["entities"]}
    assert "SQLite" in extracted_names
    assert "Alice" in extracted_names
    assert "Hybrid Search" in extracted_names
    assert instance_entry["details"]["links"]

    store_entry = next(e for e in run1["logs"] if e["stage"] == "ontology_store")
    assert store_entry["details"]["entities_created"] >= 4
    assert store_entry["details"]["entities_merged"] == 0
    assert store_entry["details"]["links_stored"] >= 1

    # Second upload referencing SQLite should log a "merged" decision in ontology_store.
    res2 = kb.ingest_bytes(
        data=b"# Guide Two\n\nAlso relies on `SQLite`.\n",
        filename="guide_two.md",
        compile_wiki=False,
    )
    run2 = kb.db.get_processing_run(res2["run_id"])
    assert run2 is not None
    store2 = next(e for e in run2["logs"] if e["stage"] == "ontology_store")
    assert store2["details"]["entities_merged"] >= 1
    merged_events = [e for e in store2["details"]["entity_events"] if e["action"] == "merged"]
    assert any(e["name"] == "SQLite" for e in merged_events)


def test_llm_ontology_warnings_and_fallback_are_logged(settings: Settings) -> None:
    payload = {
        "entities": [
            {
                "name": "DocTor",
                "type": "UnknownCustomClass",
                "aliases": ["doc-tor"],
                "properties": {"lang": "python"},
                "summary": "Hybrid KB",
            },
            {
                "name": "LanceDB",
                "type": "Technology",
                "properties": {"kind": "vector"},
            },
        ],
        "links": [
            {"source": "DocTor", "relation": "USES_MAGIC", "target": "LanceDB"},
            {"source": "DocTor", "relation": "MENTIONS", "target": "GhostNode"},
        ],
    }
    kb_ok = KnowledgeBase(settings=settings, llm=_StubOntologyLLM(payload=payload))
    kb_ok.initialize()
    try:
        res = kb_ok.ingest_text("# Spec\n\nDocTor uses LanceDB.", title="Spec", compile_wiki=False)
        run = kb_ok.db.get_processing_run(res["run_id"])
        assert run is not None
        warnings = [e for e in run["logs"] if e["level"] == "warning"]
        assert any(
            e["stage"] == "ontology_schema"
            and e["details"].get("original_type") == "UnknownCustomClass"
            for e in warnings
        )
        assert any(
            e["stage"] == "ontology_extract"
            and e["details"].get("unresolved_or_self_loop_links") == 1
            and e["details"].get("skipped_links")
            == [
                {
                    "source": "DocTor",
                    "relation": "MENTIONS",
                    "target": "GhostNode",
                    "reason": "missing_target",
                }
            ]
            for e in warnings
        )
        inst = next(
            e
            for e in run["logs"]
            if e["stage"] == "ontology_extract" and "entities" in e["details"]
        )
        assert inst["details"]["mode"] == "llm"
        doctor_ent = next(e for e in inst["details"]["entities"] if e["name"] == "DocTor")
        assert doctor_ent["entity_type"] == "Concept"
        assert doctor_ent["properties"] == {"lang": "python"}
        assert doctor_ent["aliases"] == ["doc-tor"]
    finally:
        kb_ok.close()

    # Failing LLM should log heuristic_fallback warning and omit generic heading entities.
    kb_fail = KnowledgeBase(settings=settings, llm=_StubOntologyLLM(fail=True))
    kb_fail.initialize()
    try:
        res_fb = kb_fail.ingest_text(
            "# Fallback\n\n## 背景与目标\n\nUses `FastAPI`.",
            title="Fallback",
            compile_wiki=False,
        )
        run_fb = kb_fail.db.get_processing_run(res_fb["run_id"])
        assert run_fb is not None
        assert any(
            e["stage"] == "ontology_extract"
            and e["level"] == "warning"
            and e["details"].get("mode") == "heuristic_fallback"
            and "upstream LLM timeout" in str(e["details"].get("error", ""))
            for e in run_fb["logs"]
        )
        names_fb = {e.name for e in kb_fail.ontology.list_entities()}
        assert "背景与目标" not in names_fb
        assert "FastAPI" in names_fb
    finally:
        kb_fail.close()


def test_failed_parse_leaves_durable_error_run(kb: KnowledgeBase) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("corrupted file payload")

    kb.parser.parse_bytes = boom  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="corrupted file payload"):
        kb.ingest_bytes(b"bad", filename="broken.md")

    runs = kb.db.list_processing_runs(status="failed")
    assert len(runs) == 1
    assert runs[0]["source_label"] == "broken.md"
    assert runs[0]["document_id"] is None
    detail = kb.db.get_processing_run(runs[0]["id"])
    assert detail is not None
    assert detail["logs"][0]["stage"] == "parse"
    assert detail["logs"][0]["level"] == "error"
    assert "corrupted file payload" in detail["logs"][0]["message"]


def test_processing_logs_api_and_cli(settings: Settings, tmp_path: Path) -> None:
    assert SCHEMA_VERSION == 12
    app = create_app(settings)
    with TestClient(app) as client:
        upload = client.post(
            "/api/v1/documents/upload",
            files={
                "file": (
                    "arch.md",
                    b"# Arch\n\nUses `NetworkX` and `SQLite`.\n",
                    "text/markdown",
                )
            },
            data={"compile_wiki": "false"},
        )
        assert upload.status_code == 200
        body = upload.json()
        doc_id = body["document_id"]
        run_id = body["run_id"]

        recent = client.get("/api/v1/documents/runs/recent")
        assert recent.status_code == 200
        assert any(r["id"] == run_id for r in recent.json())

        detail = client.get(f"/api/v1/documents/runs/{run_id}?stage=ontology_extract")
        assert detail.status_code == 200
        assert all(entry["stage"] == "ontology_extract" for entry in detail.json()["logs"])

        doc_logs = client.get(f"/api/v1/documents/{doc_id}/logs")
        assert doc_logs.status_code == 200
        assert len(doc_logs.json()["runs"]) == 1

        assert client.get("/api/v1/documents/runs/does-not-exist").status_code == 404
        assert client.get("/api/v1/documents/does-not-exist/logs").status_code == 404

    runner = CliRunner()
    list_res = runner.invoke(cli_app, ["logs", "--data-dir", str(settings.data_dir)])
    assert list_res.exit_code == 0
    assert run_id in list_res.stdout

    json_res = runner.invoke(
        cli_app,
        [
            "logs",
            doc_id,
            "--stage",
            "ontology_store",
            "--json",
            "--data-dir",
            str(settings.data_dir),
        ],
    )
    assert json_res.exit_code == 0
    parsed = json.loads(json_res.stdout)
    assert len(parsed) == 1
    assert parsed[0]["logs"][0]["stage"] == "ontology_store"
