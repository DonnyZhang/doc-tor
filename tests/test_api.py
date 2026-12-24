"""FastAPI endpoint tests using TestClient with lifespan initialization."""

from __future__ import annotations

from fastapi.testclient import TestClient

from doc_tor.api import create_app
from doc_tor.config import Settings


def test_api_lifecycle_and_endpoints(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        # Health check
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        # Text ingest
        r = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "API Guide",
                "content": "# API Guide\n\nUses `FastAPI` and [[Hybrid Search]].",
                "format": "markdown",
            },
        )
        assert r.status_code == 200
        doc_id = r.json()["document_id"]

        # Multipart file upload
        r = client.post(
            "/api/v1/documents/upload",
            files={"file": ("notes.txt", b"Uploaded text about ontology graph.", "text/plain")},
        )
        assert r.status_code == 200

        # List & get document
        docs = client.get("/api/v1/documents").json()
        assert len(docs) == 2
        assert client.get(f"/api/v1/documents/{doc_id}").status_code == 200

        # Search & RAG ask
        hits = client.post(
            "/api/v1/search",
            json={"query": "FastAPI", "mode": "hybrid", "top_k": 3},
        )
        assert hits.status_code == 200
        assert len(hits.json()) >= 1

        ans = client.post(
            "/api/v1/rag/ask",
            json={"question": "What does API Guide use?", "save_to_wiki": True},
        )
        assert ans.status_code == 200
        assert ans.json()["citations"]

        # Ontology CRUD
        assert client.get("/api/v1/ontology/types").status_code == 200
        e1 = client.post(
            "/api/v1/ontology/entities",
            json={"name": "ServiceA", "entity_type": "Concept", "properties": {"tier": "1"}},
        ).json()
        e2 = client.post(
            "/api/v1/ontology/entities",
            json={"name": "ServiceB", "entity_type": "Concept"},
        ).json()
        link = client.post(
            "/api/v1/ontology/links",
            json={
                "source_entity_id": e1["id"],
                "relation_type": "DEPENDS_ON",
                "target_entity_id": e2["id"],
            },
        )
        assert link.status_code == 200
        neighbors = client.get(f"/api/v1/ontology/entities/{e1['id']}/neighbors")
        assert neighbors.status_code == 200
        assert any(n["name"] == "ServiceB" for n in neighbors.json()["neighbors"])

        # Wiki routes
        pages = client.get("/api/v1/wiki/pages")
        assert pages.status_code == 200
        assert len(pages.json()) >= 2
        assert client.post("/api/v1/wiki/compile").status_code == 200
        lint_resp = client.get("/api/v1/wiki/lint")
        assert lint_resp.status_code == 200
        assert lint_resp.json() == []
        prov_lint = client.get("/api/v1/wiki/lint?category=provenance")
        assert prov_lint.status_code == 200
        assert prov_lint.json() == []
        stamp_resp = client.post(
            "/api/v1/wiki/stamp",
            json={"slug": "sources/api-guide", "note": "manual review", "actor": "api-test"},
        )
        assert stamp_resp.status_code == 200
        assert stamp_resp.json()["frontmatter"]["revision"] >= 2
        assert client.get("/api/v1/wiki/pages/sources/api-guide").status_code == 200

        # Delete document
        assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 200
        assert client.get(f"/api/v1/documents/{doc_id}").status_code == 404
