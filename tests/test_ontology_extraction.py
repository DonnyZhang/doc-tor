"""Tests for batched ontology extraction, validation, error visibility, and disambiguation."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from doc_tor.models.document import Chunk, Document, DocumentFormat
from doc_tor.models.ontology import OntologyType, PropertySpec
from doc_tor.ontology.extractor import OntologyExtractor
from doc_tor.ontology.manager import OntologyManager
from doc_tor.ontology.schema import DEFAULT_ONTOLOGY_TYPES
from doc_tor.storage.database import Database
from doc_tor.storage.graph import OntologyGraphStore


class _SequenceLLM:
    """Fake LLM returning scripted JSON objects per batch call."""

    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        return "{}"

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
    ) -> dict[str, Any]:
        self.prompts.append(prompt)
        idx = len(self.prompts) - 1
        item = self.responses[idx] if idx < len(self.responses) else {"entities": [], "links": []}
        if isinstance(item, Exception):
            raise item
        return item


def _make_doc(doc_id: str, title: str) -> Document:
    return Document(
        id=doc_id,
        title=title,
        format=DocumentFormat.MARKDOWN,
        content_hash=f"hash-{doc_id}",
        markdown=f"# {title}\n",
    )


def _make_chunks(doc_id: str, count: int, chunk_chars: int = 900) -> list[Chunk]:
    chunks: list[Chunk] = []
    for i in range(count):
        marker = f"MARKER_{i}"
        body = marker + " " + ("x" * max(0, chunk_chars - len(marker) - 1))
        chunks.append(Chunk(id=f"{doc_id}-c{i}", document_id=doc_id, chunk_index=i, content=body))
    return chunks


def _make_manager(tmp_path: Path, llm: _SequenceLLM, **kwargs: Any) -> OntologyManager:
    db = Database(tmp_path / "kb.db")
    db.initialize()
    store = OntologyGraphStore(db)
    extractor = OntologyExtractor(llm=llm, **kwargs)
    manager = OntologyManager(store, extractor)
    manager.seed_default_types()
    return manager


def test_long_document_batched_extraction_and_merging() -> None:
    doc = _make_doc("doc-long", "Long Architecture Spec")
    chunks = _make_chunks(doc.id, count=14, chunk_chars=900)  # >12k chars

    llm = _SequenceLLM(
        [
            {
                "entities": [
                    {
                        "name": "RAG",
                        "type": "Concept",
                        "aliases": ["检索增强生成"],
                        "properties": {"stage": "retrieval", "notes": ""},
                        "summary": "Short RAG summary.",
                    },
                    {
                        "name": "HeadService",
                        "type": "Technology",
                        "aliases": [],
                        "properties": {"layer": "api"},
                        "summary": "Early component mentioning MARKER_0.",
                    },
                ],
                "links": [],
            },
            {
                "entities": [
                    {
                        "name": "检索增强生成",
                        "type": "Concept",
                        "aliases": ["Retrieval-Augmented Generation"],
                        "properties": {"stage": "ignored", "notes": "Uses citations"},
                        "summary": (
                            "A much longer summary describing Retrieval-Augmented Generation."
                        ),
                    }
                ],
                "links": [],
            },
            {
                "entities": [
                    {
                        "name": "TailWorker",
                        "type": "Technology",
                        "aliases": [],
                        "properties": {},
                        "summary": "Late component mentioning MARKER_13.",
                    }
                ],
                "links": [
                    {
                        "source": "TailWorker",
                        "relation": "relates_to",
                        "target": "Retrieval-Augmented Generation",
                        "properties": {"cross_batch": True},
                    },
                    {
                        "source": "HeadService",
                        "relation": "USES",
                        "target": "TailWorker",
                        "properties": {},
                    },
                ],
            },
        ]
    )

    extractor = OntologyExtractor(llm=llm, batch_max_chars=5000)
    result = extractor.extract(doc, chunks, DEFAULT_ONTOLOGY_TYPES)

    assert len(llm.prompts) == 3
    assert "MARKER_0" in llm.prompts[0]
    assert "MARKER_13" in llm.prompts[2]
    assert "Batch 1/3" in llm.prompts[0]
    assert "Batch 3/3" in llm.prompts[2]

    by_name = {e.name: e for e in result.entities}
    assert set(by_name) == {"RAG", "HeadService", "TailWorker"}

    rag = by_name["RAG"]
    assert "检索增强生成" in rag.aliases
    assert "Retrieval-Augmented Generation" in rag.aliases
    # Richer existing value preserved, empty field filled, longer summary preferred
    assert rag.properties == {"stage": "retrieval", "notes": "Uses citations"}
    assert "much longer summary" in rag.summary
    assert len(rag.source_chunk_ids) >= 2

    # Cross-batch links resolved via canonical name AND alias
    id_to_name = {e.id: e.name for e in result.entities}
    link_tuples = {
        (id_to_name[lk.source_entity_id], lk.relation_type, id_to_name[lk.target_entity_id])
        for lk in result.links
    }
    assert ("TailWorker", "RELATES_TO", "RAG") in link_tuples
    assert ("HeadService", "USES", "TailWorker") in link_tuples
    assert extractor.last_error is None


def test_schema_validation_unknown_type_and_allowed_relations_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    doc = _make_doc("doc-schema", "Schema Test")
    chunks = [Chunk(id="c1", document_id=doc.id, chunk_index=0, content="Dataset feeds Model.")]
    custom_types = [
        *DEFAULT_ONTOLOGY_TYPES,
        OntologyType(
            name="Dataset",
            description="Evaluation dataset",
            properties=[PropertySpec(name="size")],
            allowed_relations=["USED_BY"],
        ),
    ]
    llm = _SequenceLLM(
        [
            {
                "entities": [
                    {"name": "EvalSet", "type": "Dataset", "aliases": [], "properties": {}},
                    {"name": "MyWidget", "type": "UnknownKind", "aliases": [], "properties": {}},
                ],
                "links": [
                    {"source": "EvalSet", "relation": "invents", "target": "MyWidget"},
                ],
            }
        ]
    )
    extractor = OntologyExtractor(llm=llm)

    with caplog.at_level(logging.WARNING):
        result = extractor.extract(doc, chunks, custom_types)

    by_name = {e.name: e for e in result.entities}
    assert by_name["EvalSet"].entity_type == "Dataset"
    assert by_name["MyWidget"].entity_type == "Concept"
    assert len(result.links) == 1
    assert result.links[0].relation_type == "INVENTS"
    assert any("Unknown entity type 'UnknownKind'" in r.message for r in caplog.records)
    assert any("allowed_relations" in r.message for r in caplog.records)


def test_alias_disambiguation_across_two_documents(tmp_path: Path) -> None:
    llm = _SequenceLLM(
        [
            {
                "entities": [
                    {
                        "name": "RAG",
                        "type": "Concept",
                        "aliases": ["检索增强生成"],
                        "properties": {"category": "architecture", "detail": ""},
                        "summary": "Short.",
                    }
                ],
                "links": [],
            },
            {
                "entities": [
                    {
                        "name": "检索增强生成",
                        "type": "Concept",
                        "aliases": ["Retrieval Augmented"],
                        "properties": {"category": "other", "detail": "Grounded QA"},
                        "summary": "Detailed bilingual RAG architecture summary.",
                    },
                    {
                        "name": "doc-tor",
                        "type": "Technology",
                        "aliases": [],
                        "properties": {},
                        "summary": "Hybrid KB.",
                    },
                ],
                "links": [
                    {"source": "doc-tor", "relation": "USES", "target": "检索增强生成"},
                ],
            },
        ]
    )
    manager = _make_manager(tmp_path, llm)

    doc1 = _make_doc("d1", "English Doc")
    chunks1 = [Chunk(id="d1-c0", document_id="d1", chunk_index=0, content="RAG with citations.")]
    res1 = manager.extract_and_store(doc1, chunks1)
    assert len(res1.entities) == 1
    rag_id = res1.entities[0].id

    doc2 = _make_doc("d2", "Chinese Doc")
    chunks2 = [
        Chunk(
            id="d2-c0",
            document_id="d2",
            chunk_index=0,
            content="doc-tor 使用检索增强生成。",
        )
    ]
    res2 = manager.extract_and_store(doc2, chunks2)

    all_entities = manager.list_entities()
    assert len(all_entities) == 2

    rag = manager.get_entity(rag_id)
    assert rag is not None
    assert rag.name == "RAG"
    assert "检索增强生成" in rag.aliases
    assert "Retrieval Augmented" in rag.aliases
    assert rag.properties == {"category": "architecture", "detail": "Grounded QA"}
    assert "Detailed bilingual" in rag.summary
    assert set(rag.source_doc_ids) == {"d1", "d2"}

    # Link target was remapped to canonical RAG entity ID
    assert len(res2.links) == 1
    assert res2.links[0].target_entity_id == rag_id


def test_llm_error_logs_warning_populates_last_error_and_clears(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    llm = _SequenceLLM(
        [
            RuntimeError("401 Unauthorized"),
            {
                "entities": [{"name": "RecoveredEntity", "type": "Concept"}],
                "links": [],
            },
        ]
    )
    manager = _make_manager(tmp_path, llm)
    doc = _make_doc("d-err", "Fallback Doc")
    chunks = [
        Chunk(
            id="d-err-c0",
            document_id=doc.id,
            chunk_index=0,
            content="Mentions [[Graph]] and `SQLite`.",
        )
    ]

    with caplog.at_level(logging.WARNING):
        res_fallback = manager.extract_and_store(doc, chunks)

    assert any("falling back to heuristic" in r.message for r in caplog.records)
    assert manager.last_extraction_error == "RuntimeError: 401 Unauthorized"
    assert manager.extractor.last_error == "RuntimeError: 401 Unauthorized"
    # Heuristic fallback still produced entities
    assert any(e.name == "Graph" for e in res_fallback.entities)

    # Next successful extraction clears last_error
    doc2 = _make_doc("d-ok", "Ok Doc")
    chunks2 = [Chunk(id="d-ok-c0", document_id=doc2.id, chunk_index=0, content="RecoveredEntity")]
    res_ok = manager.extract_and_store(doc2, chunks2)
    assert manager.last_extraction_error is None
    assert manager.extractor.last_error is None
    assert [e.name for e in res_ok.entities] == ["RecoveredEntity"]


def test_extractor_rejects_invalid_batch_params() -> None:
    llm = _SequenceLLM([])
    with pytest.raises(ValueError, match="batch_max_chars"):
        OntologyExtractor(llm=llm, batch_max_chars=0)
    with pytest.raises(ValueError, match="max_batches"):
        OntologyExtractor(llm=llm, max_batches=0)


def test_llm_strips_placeholder_properties() -> None:
    doc = _make_doc("doc-placeholder", "Placeholder Test")
    chunks = [
        Chunk(id="p-c0", document_id=doc.id, chunk_index=0, content="StarRiver uses VecCore.")
    ]
    llm = _SequenceLLM(
        [
            {
                "entities": [
                    {
                        "name": "StarRiver",
                        "type": "Organization",
                        "properties": {
                            "industry": "未知",
                            "url": "N/A",
                            "note": "  ",
                            "tier": "core",
                        },
                    },
                    {
                        "name": "VecCore",
                        "type": "Technology",
                        "properties": {"version": "unknown", "category": "vector engine"},
                    },
                ],
                "links": [
                    {
                        "source": "StarRiver",
                        "relation": "USES",
                        "target": "VecCore",
                        "properties": {"since": "暂无", "role": "primary"},
                    }
                ],
            }
        ]
    )
    extractor = OntologyExtractor(llm=llm)
    result = extractor.extract(doc, chunks, DEFAULT_ONTOLOGY_TYPES)
    by_name = {e.name: e for e in result.entities}
    assert by_name["StarRiver"].properties == {"tier": "core"}
    assert by_name["VecCore"].properties == {"category": "vector engine"}
    assert len(result.links) == 1
    assert result.links[0].properties == {"role": "primary"}


def test_llm_resolves_document_title_links_and_normalizes_authored_by() -> None:
    doc = _make_doc("doc-roadmap", "StarRiver 2027 Q1 迭代路线图")
    chunks = [
        Chunk(
            id="rm-c0",
            document_id=doc.id,
            chunk_index=0,
            content="作者：陈思琪。VecCore 将进行重索引优化。",
        )
    ]
    llm = _SequenceLLM(
        [
            {
                "entities": [
                    {"name": "陈思琪", "type": "Person", "properties": {"role": "作者"}},
                    {"name": "VecCore", "type": "Technology", "properties": {}},
                ],
                "links": [
                    {
                        "source": "陈思琪",
                        "relation": "AUTHORED_BY",
                        "target": "StarRiver 2027 Q1 迭代路线图",
                    },
                    {
                        "source": "VecCore",
                        "relation": "RELATES_TO",
                        "target": "StarRiver 2027 Q1 迭代路线图",
                    },
                ],
            }
        ]
    )
    events: list[tuple[str, str, str, dict[str, Any]]] = []
    extractor = OntologyExtractor(llm=llm)
    result = extractor.extract(
        doc,
        chunks,
        DEFAULT_ONTOLOGY_TYPES,
        event_logger=lambda stage, level, msg, details: events.append((stage, level, msg, details)),
    )

    by_name = {e.name: e for e in result.entities}
    assert "StarRiver 2027 Q1 迭代路线图" in by_name
    assert by_name["StarRiver 2027 Q1 迭代路线图"].entity_type == "Document"

    id_to_name = {e.id: e.name for e in result.entities}
    triples = {
        (id_to_name[lk.source_entity_id], lk.relation_type, id_to_name[lk.target_entity_id])
        for lk in result.links
    }
    assert ("StarRiver 2027 Q1 迭代路线图", "AUTHORED_BY", "陈思琪") in triples
    assert ("VecCore", "RELATES_TO", "StarRiver 2027 Q1 迭代路线图") in triples
    assert any(
        stage == "ontology_schema" and details.get("normalized_direction") is True
        for stage, _level, _msg, details in events
    )
    assert not any(
        stage == "ontology_extract" and details.get("unresolved_or_self_loop_links")
        for stage, _level, _msg, details in events
    )
