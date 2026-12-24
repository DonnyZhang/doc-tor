"""Tests for ontology schema, entity upsert, typed links, traversal, and extraction."""

from __future__ import annotations

from doc_tor.models import OntologyType, PropertySpec
from doc_tor.pipeline import KnowledgeBase


def test_default_types_and_custom_type(kb: KnowledgeBase) -> None:
    type_names = {t.name for t in kb.ontology.list_types()}
    assert {"Concept", "Person", "Organization", "Technology", "Document", "Event"}.issubset(
        type_names
    )

    custom = OntologyType(
        name="Dataset",
        description="Training or evaluation dataset.",
        properties=[PropertySpec(name="size", value_type="string")],
        allowed_relations=["USED_BY"],
    )
    kb.ontology.register_type(custom)
    assert kb.ontology.get_type("Dataset") is not None


def test_entity_upsert_links_and_multihop_neighbors(kb: KnowledgeBase) -> None:
    a = kb.ontology.add_entity("FastAPI", entity_type="Technology", properties={"lang": "Python"})
    a_updated = kb.ontology.add_entity(
        "fastapi", entity_type="Technology", aliases=["fast-api"], properties={"role": "API"}
    )
    assert a_updated.id == a.id
    assert a_updated.properties == {"lang": "Python", "role": "API"}
    assert "fast-api" in a_updated.aliases

    b = kb.ontology.add_entity("doc-tor", entity_type="Concept")
    c = kb.ontology.add_entity("SQLite", entity_type="Technology")
    kb.ontology.add_link(b.id, "USES", a.id, weight=0.9)
    kb.ontology.add_link(b.id, "USES", c.id, weight=1.0)

    hop1_entities, hop1_links = kb.ontology.get_neighbors(b.id, depth=1)
    assert {e.name for e in hop1_entities} == {"FastAPI", "SQLite"}
    assert len(hop1_links) == 2

    hop2_entities, _ = kb.ontology.get_neighbors(a.id, depth=2)
    assert {e.name for e in hop2_entities} == {"doc-tor", "SQLite"}


def test_heuristic_extraction_on_ingest(kb: KnowledgeBase) -> None:
    md = (
        "---\nauthor: Donny\ntags: [knowledge-base, ontology]\n---\n\n"
        "# Overview\n\n"
        "We connect [[Hybrid Retrieval]] with `networkx` and `typer`."
    )
    res = kb.ingest_text(md, title="Overview")
    assert res["entities"] >= 4
    assert res["links"] >= 2
    names = {e.name for e in kb.ontology.list_entities()}
    assert "Donny" in names
    assert "Hybrid Retrieval" in names
    assert "networkx" in names
