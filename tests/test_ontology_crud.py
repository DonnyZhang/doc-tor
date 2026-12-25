"""Tests for full ontology CRUD (entity get/edit/delete, link delete, conflict & cache)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings


def _client(tmp_path: Path) -> TestClient:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
    )
    app = create_app(settings=settings)
    return TestClient(app)


def test_entity_get_update_conflict_and_404(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        kb = client.app.state.kb
        assert client.get("/api/v1/ontology/entities/missing").status_code == 404
        assert (
            client.patch("/api/v1/ontology/entities/missing", json={"summary": "x"}).status_code
            == 404
        )
        assert client.delete("/api/v1/ontology/entities/missing").status_code == 404
        assert client.delete("/api/v1/ontology/links/missing").status_code == 404

        r1 = client.post(
            "/api/v1/ontology/entities",
            json={
                "name": "FastAPI",
                "entity_type": "Technology",
                "aliases": ["fast-api"],
                "properties": {"lang": "Python"},
                "summary": "Web framework",
            },
        )
        assert r1.status_code == 200
        ent_id = r1.json()["id"]

        r2 = client.post(
            "/api/v1/ontology/entities",
            json={"name": "SQLite", "entity_type": "Technology"},
        )
        assert r2.status_code == 200

        # GET by ID
        got = client.get(f"/api/v1/ontology/entities/{ent_id}")
        assert got.status_code == 200
        assert got.json()["name"] == "FastAPI"

        # Warm graph cache
        kb.ontology.get_neighbors(ent_id, depth=1)
        version_before = kb.graph_store.cache_version

        # PATCH updates fields and recomputes normalized_name
        patched = client.patch(
            f"/api/v1/ontology/entities/{ent_id}",
            json={
                "name": "FastAPI Framework",
                "aliases": ["fastapi", "ASGI API"],
                "properties": {"lang": "Python", "async": True},
                "summary": "Modern Python API framework",
            },
        )
        assert patched.status_code == 200
        data = patched.json()
        assert data["name"] == "FastAPI Framework"
        assert data["aliases"] == ["fastapi", "ASGI API"]
        assert data["properties"] == {"lang": "Python", "async": True}
        assert data["summary"] == "Modern Python API framework"
        assert kb.graph_store.cache_version > version_before
        assert kb.ontology.find_entity_by_name("fastapi framework", "Technology") is not None

        # Empty name returns 400
        bad = client.patch(f"/api/v1/ontology/entities/{ent_id}", json={"name": "   "})
        assert bad.status_code == 400

        # Duplicate (normalized_name, entity_type) returns 409 without mutating existing entity
        conflict = client.patch(
            f"/api/v1/ontology/entities/{ent_id}",
            json={"name": "sqlite"},
        )
        assert conflict.status_code == 409
        still_ok = client.get(f"/api/v1/ontology/entities/{ent_id}")
        assert still_ok.json()["name"] == "FastAPI Framework"

        # Clearing aliases/properties/summary explicitly works
        cleared = client.patch(
            f"/api/v1/ontology/entities/{ent_id}",
            json={"aliases": [], "properties": {}, "summary": ""},
        )
        assert cleared.status_code == 200
        assert cleared.json()["aliases"] == []
        assert cleared.json()["properties"] == {}
        assert cleared.json()["summary"] == ""


def test_delete_entity_cascades_links_and_invalidates_cache(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        kb = client.app.state.kb
        a = client.post(
            "/api/v1/ontology/entities",
            json={"name": "doc-tor", "entity_type": "Concept"},
        ).json()
        b = client.post(
            "/api/v1/ontology/entities",
            json={"name": "NetworkX", "entity_type": "Technology"},
        ).json()
        c = client.post(
            "/api/v1/ontology/entities",
            json={"name": "SQLite", "entity_type": "Technology"},
        ).json()

        link_ab = client.post(
            "/api/v1/ontology/links",
            json={
                "source_entity_id": a["id"],
                "relation_type": "USES",
                "target_entity_id": b["id"],
            },
        ).json()
        link_ac = client.post(
            "/api/v1/ontology/links",
            json={
                "source_entity_id": a["id"],
                "relation_type": "USES",
                "target_entity_id": c["id"],
            },
        ).json()

        # Warm cache
        neighbors, links = kb.ontology.get_neighbors(a["id"], depth=1)
        assert {e.name for e in neighbors} == {"NetworkX", "SQLite"}
        assert len(links) == 2
        v1 = kb.graph_store.cache_version

        # Delete single link first — entities stay intact, cache invalidated
        del_link = client.delete(f"/api/v1/ontology/links/{link_ab['id']}")
        assert del_link.status_code == 200
        assert del_link.json() == {"deleted": True, "link_id": link_ab["id"]}
        assert kb.graph_store.cache_version > v1
        assert client.delete(f"/api/v1/ontology/links/{link_ab['id']}").status_code == 404

        neighbors_after_link, links_after_link = kb.ontology.get_neighbors(a["id"], depth=1)
        assert {e.name for e in neighbors_after_link} == {"SQLite"}
        assert [lk.id for lk in links_after_link] == [link_ac["id"]]

        # Delete entity cascades remaining connected link and invalidates cache
        v2 = kb.graph_store.cache_version
        del_ent = client.delete(f"/api/v1/ontology/entities/{a['id']}")
        assert del_ent.status_code == 200
        assert del_ent.json() == {"deleted": True, "entity_id": a["id"]}
        assert kb.graph_store.cache_version > v2
        assert client.get(f"/api/v1/ontology/entities/{a['id']}").status_code == 404
        assert client.delete(f"/api/v1/ontology/entities/{a['id']}").status_code == 404
        assert client.get("/api/v1/ontology/links").json() == []
        neighbors_c, links_c = kb.ontology.get_neighbors(c["id"], depth=1)
        assert neighbors_c == []
        assert links_c == []
