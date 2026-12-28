"""Tests for Python Code Ontology modeling, reasoning, recomposition, and Drive sync."""

from __future__ import annotations

import json
import subprocess
import tarfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.models.ontology import EntityInstance, RelationLink
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.database import Database
from doc_tor.storage.gdrive import (
    DriveSyncError,
    GoogleDriveCodeStore,
    pack_repository,
    safe_extract_tar,
)
from doc_tor.storage.graph import OntologyGraphStore


def _create_sample_python_repo(root: Path, repo_pkg: str = "demo_pkg") -> Path:
    """Create a miniature Python repo with models, storage, service, API, and tests."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo-repo"\nversion = "0.1.0"\n'
        'dependencies = [\n  "pydantic>=2.9.0",\n  "fastapi>=0.115.0",\n]\n',
        encoding="utf-8",
    )
    src = root / "src" / repo_pkg
    src.mkdir(parents=True, exist_ok=True)
    (src / "__init__.py").write_text('"""Demo package."""\n', encoding="utf-8")

    (src / "models.py").write_text(
        '"""Domain models."""\n'
        "from pydantic import BaseModel\n\n\n"
        "class SearchHit(BaseModel):\n"
        '    """A ranked search hit."""\n\n'
        "    chunk_id: str\n"
        "    score: float\n",
        encoding="utf-8",
    )

    (src / "fts.py").write_text(
        '"""Fulltext BM25 Chinese segmentation search."""\n'
        f"from {repo_pkg}.models import SearchHit\n\n\n"
        "def segment_cjk_tokens(text: str) -> list[str]:\n"
        '    """Split CJK and identifier tokens."""\n'
        "    return [t.lower() for t in text.split() if t]\n\n\n"
        "class FulltextIndex:\n"
        '    """Simple BM25-style index."""\n\n'
        "    def search(self, query: str) -> list[SearchHit]:\n"
        '        """Search indexed documents."""\n'
        "        tokens = segment_cjk_tokens(query)\n"
        "        return [SearchHit(chunk_id=t, score=1.0) for t in tokens]\n",
        encoding="utf-8",
    )

    (src / "hybrid.py").write_text(
        '"""Hybrid retrieval engine combining fulltext and graph."""\n'
        f"from {repo_pkg}.fts import FulltextIndex\n"
        f"from {repo_pkg}.models import SearchHit\n\n\n"
        "class HybridRetriever:\n"
        '    """Fuse fulltext search hits using RRF."""\n\n'
        "    def __init__(self, fts: FulltextIndex) -> None:\n"
        "        self.fts = fts\n\n"
        "    def retrieve(self, query: str) -> list[SearchHit]:\n"
        '        """Run hybrid retrieval over query."""\n'
        "        return self.fts.search(query)\n",
        encoding="utf-8",
    )

    (src / "api.py").write_text(
        '"""FastAPI route exposing hybrid search."""\n'
        "from fastapi import APIRouter\n"
        f"from {repo_pkg}.fts import FulltextIndex\n"
        f"from {repo_pkg}.hybrid import HybridRetriever\n\n"
        "router = APIRouter()\n\n\n"
        '@router.post("/search")\n'
        "def search_endpoint(query: str) -> list[dict[str, object]]:\n"
        '    """HTTP search endpoint."""\n'
        "    retriever = HybridRetriever(FulltextIndex())\n"
        "    return [h.model_dump() for h in retriever.retrieve(query)]\n",
        encoding="utf-8",
    )

    tests_dir = root / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_hybrid.py").write_text(
        f"from {repo_pkg}.fts import FulltextIndex, segment_cjk_tokens\n"
        f"from {repo_pkg}.hybrid import HybridRetriever\n\n"
        "def test_retrieve() -> None:\n"
        "    assert segment_cjk_tokens('Hello World') == ['hello', 'world']\n"
        "    hits = HybridRetriever(FulltextIndex()).retrieve('hello')\n"
        "    assert len(hits) == 1\n",
        encoding="utf-8",
    )
    return root


def test_multidigraph_and_fqn_isolation_across_repos(tmp_path: Path) -> None:
    db = Database(tmp_path / "iso.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        # Same symbol name & entity_type in two different repos must NOT collide!
        a = store.upsert_entity(
            EntityInstance(
                id="a",
                name="UserService",
                entity_type="CodeClass",
                canonical_key="repo-a::src/auth.py::UserService",
                scope="repo-a",
            )
        )
        b = store.upsert_entity(
            EntityInstance(
                id="b",
                name="UserService",
                entity_type="CodeClass",
                canonical_key="repo-b::src/users.py::UserService",
                scope="repo-b",
            )
        )
        assert a.id != b.id
        assert len(store.list_entities(entity_type="CodeClass")) == 2
        assert len(store.list_entities(scope="repo-a")) == 1
        assert len(store.list_entities(scope="repo-b")) == 1

        # MultiDiGraph must preserve multiple distinct relations between the same pair (a -> b).
        store.add_link(
            RelationLink(
                id="l1", source_entity_id=a.id, relation_type="IMPORTS", target_entity_id=b.id
            )
        )
        store.add_link(
            RelationLink(
                id="l2", source_entity_id=a.id, relation_type="CALLS", target_entity_id=b.id
            )
        )
        g = store.build_networkx_graph()
        edge_rels = {data["relation_type"] for _, _, data in g.edges(data=True)}
        assert edge_rels == {"IMPORTS", "CALLS"}
    finally:
        db.close()


def test_python_code_ontology_ingest_locate_reason_and_recompose(tmp_path: Path) -> None:
    repo = _create_sample_python_repo(tmp_path / "demo_repo")
    kb = KnowledgeBase(Settings(data_dir=tmp_path / "kb"))
    kb.initialize()
    try:
        stats = kb.ingest_python_repo(repo, repo_name="demo-repo")
        assert stats["source_modules"] == 5
        assert stats["test_modules"] == 1
        assert stats["entities_by_type"]["DataSchema"] >= 1
        assert stats["entities_by_type"]["CodeClass"] >= 2
        assert stats["entities_by_type"]["ApiEndpoint"] >= 1
        assert stats["links_by_type"]["CALLS"] >= 2
        assert stats["links_by_type"]["TESTED_BY"] >= 2
        assert stats["links_by_type"]["PROVIDES_CAPABILITY"] >= 1

        # Re-ingesting the same repo must be idempotent without duplicating entities
        stats2 = kb.ingest_python_repo(repo, repo_name="demo-repo")
        assert stats2["entities"] == stats["entities"]

        # Semantic + Chinese capability locate with exact file/line provenance
        located = kb.locate_code("中文分词 全文检索 HybridRetriever", repo="demo-repo", top_k=5)
        assert located
        names = {r["name"] for r in located}
        assert (
            "HybridRetriever" in names or "FulltextIndex" in names or "segment_cjk_tokens" in names
        )
        for row in located:
            assert row["rel_path"].endswith(".py")
            assert row["start_line"] >= 1
            assert row["end_line"] >= row["start_line"]

        # Directed call chain: search_endpoint -> HybridRetriever -> FulltextIndex -> segment
        trace = kb.trace_code("search_endpoint", "segment_cjk_tokens", repo="demo-repo")
        assert trace["found"] is True
        assert trace["paths"][0]["hops"] >= 2

        # Impact analysis catches FulltextIndex, search_endpoint, and test_hybrid
        impact = kb.code_impact("segment_cjk_tokens", repo="demo-repo")
        assert impact["found"] is True
        assert impact["summary"]["test_count"] >= 1
        assert impact["summary"]["direct_count"] >= 1

        # Dependency closure pulls FulltextIndex + segment_cjk_tokens + SearchHit + pydantic
        closure = kb.code_closure(["HybridRetriever"], repo="demo-repo")
        closure_names = {s["name"] for s in closure["internal_symbols"]}
        assert "HybridRetriever" in closure_names
        assert "FulltextIndex" in closure_names
        assert "segment_cjk_tokens" in closure_names
        assert any(t["rel_path"] == "tests/test_hybrid.py" for t in closure["supporting_tests"])

        # Architecture insights
        insights = kb.code_insights(repo="demo-repo")
        assert insights["circular_module_imports"] == []
        assert len(insights["reusable_mature_hubs"]) >= 2

        # Code Recomposition: assemble a provenance-tracked scaffold on disk
        out_dir = tmp_path / "recomposed_out"
        plan = kb.recompose_code(
            "构建一个支持中文分词全文检索与混合召回的 Python 检索组件",
            repo="demo-repo",
            target_package="my_search_kit",
            min_maturity=0.3,
            write_to=out_dir,
        )
        assert plan["selected_components"]
        assert plan["provenance"]
        assert (out_dir / "pyproject.toml").is_file()
        assert (out_dir / "RECOMPOSITION_BLUEPRINT.md").is_file()
        assert (out_dir / "src" / "my_search_kit" / "facade.py").is_file()
        bp = (out_dir / "RECOMPOSITION_BLUEPRINT.md").read_text(encoding="utf-8")
        assert "Selected Mature Building Blocks" in bp
        assert "Deterministic Dependency Closure" in bp
    finally:
        kb.close()


def test_gdrive_pack_extract_and_mocked_sync(tmp_path: Path) -> None:
    repo = _create_sample_python_repo(tmp_path / "drive_repo")
    # Put an ignored cache file that must NOT enter the archive
    cache_dir = repo / "__pycache__"
    cache_dir.mkdir()
    (cache_dir / "junk.pyc").write_bytes(b"\x00\x01")

    tar_path = tmp_path / "demo-source.tar.gz"
    manifest = pack_repository(repo, tar_path, repo_name="demo-repo")
    assert manifest["repo_name"] == "demo-repo"
    assert manifest["total_files"] >= 6
    assert manifest["languages"]["python"] >= 5
    assert all("__pycache__" not in f["rel_path"] for f in manifest["files"])

    # Safe extract round-trip
    extracted = safe_extract_tar(tar_path, tmp_path / "unpacked")
    assert (extracted / "demo-repo" / "pyproject.toml").is_file()

    # Path traversal archive must be rejected
    evil_tar = tmp_path / "evil.tar.gz"
    with tarfile.open(evil_tar, "w:gz") as tf:
        dummy = tmp_path / "dummy.txt"
        dummy.write_text("x", encoding="utf-8")
        tf.add(dummy, arcname="../escape.txt")
    with pytest.raises(DriveSyncError):
        safe_extract_tar(evil_tar, tmp_path / "evil_out")

    # Mocked gdrive CLI push_repository + push_snapshot round-trip
    calls: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[1:3] == ["readonly", "search"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
        if cmd[1:3] == ["readonly", "ls"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
        if cmd[1:3] == ["mutate", "mkdir"]:
            name = cmd[3]
            return subprocess.CompletedProcess(
                cmd, 0, stdout=f"Created folder: {name} (ID: id-{name})\n", stderr=""
            )
        if cmd[1:3] == ["mutate", "upload"]:
            fname = Path(cmd[3]).name
            return subprocess.CompletedProcess(
                cmd, 0, stdout=f"Uploaded: {fname} (ID: file-{fname})\n", stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    drive = GoogleDriveCodeStore(runner=fake_runner)
    push_res = drive.push_repository(repo, repo_name="demo-repo")
    assert push_res["repo_folder_id"] == "id-demo-repo"
    assert push_res["files"]["archive"]["action"] == "uploaded"
    assert push_res["files"]["manifest"]["action"] == "uploaded"

    db_path = tmp_path / "snap.db"
    db = Database(db_path)
    db.initialize()
    db.close()
    snap_res = drive.push_snapshot(db_path, ontology_export={"counts": {"entities": 3}})
    assert "knowledge.db" in snap_res["files"]
    assert "code-ontology.json" in snap_res["files"]


def test_code_api_and_cli_smoke(tmp_path: Path) -> None:
    repo = _create_sample_python_repo(tmp_path / "api_repo")
    data_dir = tmp_path / "api_kb"

    # CLI smoke: ingest -> locate -> closure -> recompose
    runner = CliRunner()
    r1 = runner.invoke(
        cli_app, ["code", "ingest", str(repo), "--name", "api-repo", "--data-dir", str(data_dir)]
    )
    assert r1.exit_code == 0, r1.output
    assert "Indexed Python repo 'api-repo'" in r1.output

    r2 = runner.invoke(
        cli_app, ["code", "locate", "HybridRetriever", "--data-dir", str(data_dir), "--json"]
    )
    assert r2.exit_code == 0, r2.output
    located = json.loads(r2.output)
    assert any(item["name"] == "HybridRetriever" for item in located)

    # FastAPI smoke: /api/v1/code/*
    app = create_app(Settings(data_dir=data_dir))
    with TestClient(app) as client:
        res_loc = client.post("/api/v1/code/locate", json={"query": "HybridRetriever"})
        assert res_loc.status_code == 200
        assert res_loc.json()["count"] >= 1

        res_imp = client.post("/api/v1/code/reason/impact", json={"symbol": "segment_cjk_tokens"})
        assert res_imp.status_code == 200
        assert res_imp.json()["found"] is True

        res_rec = client.post(
            "/api/v1/code/recompose",
            json={"requirement": "中文分词检索组件", "target_package": "kit", "min_maturity": 0.3},
        )
        assert res_rec.status_code == 200
        assert "blueprint_markdown" in res_rec.json()
        assert res_rec.json()["verification"]["syntax_ok"] is True


def test_four_step_verification_loop_and_github_fallback(tmp_path: Path) -> None:
    from doc_tor.code.github_search import GitHubCodeSearcher, normalize_github_query

    assert "token bucket" in normalize_github_query("分布式令牌桶限流与熔断器")
    assert "circuit breaker" in normalize_github_query("分布式令牌桶限流与熔断器")

    repo = _create_sample_python_repo(tmp_path / "verify_repo")
    kb = KnowledgeBase(Settings(data_dir=tmp_path / "verify_kb"))
    kb.initialize()
    try:
        kb.ingest_python_repo(repo, repo_name="verify-repo")

        # Mocked gh CLI for deterministic GitHub fallback testing
        def fake_gh(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            if cmd[1:3] == ["search", "repos"]:
                payload = [
                    {
                        "fullName": "acme/py-token-bucket",
                        "description": "Thread-safe token bucket rate limiter in Python",
                        "stargazersCount": 420,
                        "license": {"key": "mit", "name": "MIT License"},
                        "url": "https://github.com/acme/py-token-bucket",
                        "updatedAt": "2026-12-01T00:00:00Z",
                    }
                ]
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
            if cmd[1:3] == ["search", "code"]:
                payload = [
                    {
                        "path": "src/limiter.py",
                        "repository": {
                            "nameWithOwner": "acme/py-token-bucket",
                            "url": "https://github.com/acme/py-token-bucket",
                        },
                        "url": "https://github.com/acme/py-token-bucket/blob/main/src/limiter.py",
                    }
                ]
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="Logged in\n", stderr="")

        kb.github_searcher = GitHubCodeSearcher(runner=fake_gh)
        kb.code_verifier.github_searcher = kb.github_searcher

        # Case A: In-KB goal passes all 4 steps, including isolated standalone import
        ok_report = kb.verify_code_ontology(
            "中文分词 全文检索 HybridRetriever",
            repo="verify-repo",
            target_package="standalone_kit",
            min_maturity=0.3,
            run_isolated_import=True,
        )
        assert ok_report["step_1_query"]["status"] == "hit"
        assert ok_report["step_1_query"]["github_fallback_triggered"] is False
        assert ok_report["step_2_reason"]["status"] == "passed"
        assert ok_report["step_3_recompose"]["status"] == "passed"
        assert ok_report["step_3_recompose"]["static_verification"]["standalone_ready"] is True
        assert ok_report["step_3_recompose"]["isolated_runtime_import"]["ok"] is True
        assert ok_report["overall_ready"] is True

        # Case B: Out-of-KB goal must NOT false-positive; it triggers GitHub public code fallback
        miss_report = kb.verify_code_ontology(
            "分布式令牌桶限流与熔断器 token bucket circuit breaker",
            repo="verify-repo",
            github_fallback=True,
        )
        assert miss_report["step_1_query"]["confidence"] in {"miss", "low"}
        assert miss_report["step_1_query"]["github_fallback_triggered"] is True
        gh_repos = miss_report["step_1_query"]["github_fallback"]["repositories"]
        assert gh_repos and gh_repos[0]["full_name"] == "acme/py-token-bucket"
        assert any(
            imp["stage"] == "1_query" and imp["category"] == "coverage_gap"
            for imp in miss_report["step_4_improvements"]
        )
    finally:
        kb.close()
