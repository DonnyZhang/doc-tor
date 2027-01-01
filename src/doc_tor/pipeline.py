"""KnowledgeBase facade wiring ingestion, storage, ontology, RAG, and LLM Wiki."""

from __future__ import annotations

import importlib.util
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import yaml

from doc_tor.config import Settings
from doc_tor.ingestion.chunker import HeadingAwareChunker
from doc_tor.ingestion.converter import EXTENSION_TO_FORMAT, ConverterRegistry
from doc_tor.ingestion.parser import DocumentParser
from doc_tor.ingestion.url_loader import JinaReaderClient
from doc_tor.llm import (
    EmbeddingProvider,
    LLMProvider,
    create_embedding_provider,
    create_llm_provider,
)
from doc_tor.models.document import Document, DocumentFormat, ParsedDocument, utc_now
from doc_tor.models.ontology import (
    ComplianceReport,
    DocumentDissection,
    EntityInstance,
    ExtractionResult,
    OntologyDiffReport,
)
from doc_tor.models.retrieval import RAGResponse, RetrievalHit, RetrievalQuery, SearchMode
from doc_tor.ontology.diff import OntologyDiffEngine
from doc_tor.ontology.dissector import DocumentOntologyDissector
from doc_tor.ontology.evaluator import ConstraintEvaluator
from doc_tor.ontology.evolution import DynamicOntologyEngine
from doc_tor.ontology.extractor import OntologyExtractor
from doc_tor.ontology.linkml import (
    LinkMLBuildResult,
    LinkMLSchemaBuilder,
    validate_linkml_schema,
)
from doc_tor.ontology.linkml_importer import (
    _HELPER_CLASS_NAMES,
    LinkMLImporter,
    _collect_schema_slot_defs,
    _normalize_relation_type,
    _sanitize_yaml_value,
    extract_schema_enums,
    extract_schema_rules,
)
from doc_tor.ontology.manager import OntologyManager
from doc_tor.ontology.query import OntologyQueryService
from doc_tor.processing_log import ProcessingLogCollector, cap_log_items
from doc_tor.retrieval.hybrid import HybridRetriever
from doc_tor.retrieval.rag import RAGEngine
from doc_tor.retrieval.reranker import Reranker, create_reranker
from doc_tor.storage.database import Database
from doc_tor.storage.fts import SQLiteFTSIndex
from doc_tor.storage.graph import OntologyGraphStore
from doc_tor.storage.vector import LanceDBVectorStore, SQLiteVectorStore, VectorStore
from doc_tor.wiki.compiler import WikiCompiler
from doc_tor.wiki.store import WikiStore


class LinkMLDriveOnlyError(RuntimeError):
    """启用纯外部 LinkML 模式时，禁止在本地自动生成 LinkML 模型定义 YAML。"""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or "当前系统已启用纯外部模型模式：本地不生产 Ontology 的 LinkML YAML 定义，"
            "请从 Google Drive 获取该文件并导入到本地数据库。"
        )


class KnowledgeBase:
    """Primary entry point coordinating all doc-tor subsystems."""

    def __init__(
        self,
        settings: Settings | None = None,
        llm: LLMProvider | None = None,
        embedder: EmbeddingProvider | None = None,
        vector_store: VectorStore | None = None,
        registry: ConverterRegistry | None = None,
        url_loader: JinaReaderClient | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.settings.ensure_dirs()

        self.db = Database(self.settings.db_path)
        self.fts = SQLiteFTSIndex(self.db)
        self.graph_store = OntologyGraphStore(self.db)

        self.llm = llm or create_llm_provider(self.settings)
        self.embedder = embedder or create_embedding_provider(self.settings)

        if vector_store is not None:
            self.vector_store: VectorStore = vector_store
        elif self.settings.vector_backend == "lancedb":
            self.vector_store = LanceDBVectorStore(self.settings.lancedb_dir)
        else:
            self.vector_store = SQLiteVectorStore(self.db)

        self.registry = registry or ConverterRegistry(
            prefer_markitdown=self.settings.prefer_markitdown
        )
        self.url_loader = url_loader or JinaReaderClient(
            base_url=self.settings.jina_reader_base_url,
            api_key=self.settings.jina_api_key,
            timeout=self.settings.jina_timeout,
        )
        self.parser = DocumentParser(self.registry)
        self.chunker = HeadingAwareChunker(
            chunk_size=self.settings.chunk_size,
            chunk_overlap=self.settings.chunk_overlap,
        )

        self.ontology = OntologyManager(
            graph_store=self.graph_store,
            extractor=OntologyExtractor(self.llm, allow_dynamic_types=True),
        )
        self.ontology_evolution = DynamicOntologyEngine(
            graph_store=self.graph_store,
            llm=self.llm,
        )
        self.ontology_query = OntologyQueryService(
            db=self.db,
            graph_store=self.graph_store,
        )
        self.ontology_query.embedder = self.embedder
        self.reranker = reranker if reranker is not None else create_reranker(self.settings)
        self.retriever = HybridRetriever(
            db=self.db,
            fts=self.fts,
            vector_store=self.vector_store,
            embedder=self.embedder,
            graph_store=self.graph_store,
            reranker=self.reranker,
        )
        self.rag = RAGEngine(
            retriever=self.retriever,
            llm=self.llm,
            graph_store=self.graph_store,
        )
        self.wiki_store = WikiStore(self.settings.wiki_dir)
        self.wiki = WikiCompiler(
            wiki_store=self.wiki_store,
            db=self.db,
            graph_store=self.graph_store,
            llm=self.llm,
            max_age_days=self.settings.wiki_stale_days,
        )
        from doc_tor.drive.service import DriveSyncService

        self.drive = DriveSyncService(self)

    def initialize(self) -> None:
        """Create directories, initialize SQLite tables, seed ontology types, and init Wiki."""
        self.settings.ensure_dirs()
        self.db.initialize()
        self.ontology.seed_default_types()
        self.wiki_store.ensure_initialized()
        self.drive.ensure_default_watch_from_settings()

    def close(self) -> None:
        self.drive.stop_background_scheduler()
        self.db.close()

    def _current_embedding_info(self) -> tuple[str, str, int]:
        provider_name = type(self.embedder).__name__
        raw_model = getattr(self.embedder, "model", None)
        if raw_model:
            model = str(raw_model)
        elif "Hashing" in provider_name:
            model = "hashing"
        else:
            model = self.settings.embedding_model
        dim = int(getattr(self.embedder, "dimension", self.settings.embedding_dim))
        return provider_name, model, dim

    def _record_embedding_meta(self, dim: int | None) -> None:
        provider, model, _ = self._current_embedding_info()
        self.db.set_meta("embedding_provider", provider)
        self.db.set_meta("embedding_model", model)
        if dim is not None:
            self.db.set_meta("embedding_dim", str(dim))

    @staticmethod
    def _entity_embedding_text(e: EntityInstance) -> str:
        props_text = " ".join(
            f"{k}:{v}" for k, v in list(e.properties.items())[:12]
        )
        return (
            f"{e.name} [{e.entity_type}] {' '.join(e.aliases)} {e.summary} {props_text}"
        ).strip()

    def _embed_and_store_entities(
        self,
        entities: list[EntityInstance],
        *,
        batch_size: int = 64,
    ) -> int:
        """Compute and persist dense embeddings for ontology entities into entity_vectors."""
        if not entities:
            return 0
        total = 0
        step = max(1, batch_size)
        for start in range(0, len(entities), step):
            batch = entities[start : start + step]
            texts = [self._entity_embedding_text(e) for e in batch]
            vecs = self.embedder.embed(texts)
            pairs = [
                (ent.id, vec)
                for ent, vec in zip(batch, vecs, strict=True)
                if vec
            ]
            if pairs:
                self.graph_store.upsert_entity_vectors(pairs)
                total += len(pairs)
        return total

    def _refresh_constraint_evaluations(self) -> None:
        """Refresh cached constraint evaluations for the current ontology_revision."""
        rev = self.graph_store.get_ontology_revision()
        constraints = self.graph_store.list_constraints()
        if not constraints:
            self.graph_store.save_constraint_evaluations(rev, [])
            return
        doc_by_cid = {c.id: c.document_id for c in constraints}
        type_ancestors = self.ontology_query.reasoner.get_type_ancestors_map()
        report = ConstraintEvaluator().evaluate(
            scope="knowledge_base",
            title="Knowledge Base",
            entities=self.graph_store.list_entities(),
            constraints=constraints,
            links=self.graph_store.list_links(),
            type_ancestors=type_ancestors,
        )
        pairs = [
            (doc_by_cid.get(chk.constraint_id, ""), chk)
            for chk in report.checks
        ]
        self.graph_store.save_constraint_evaluations(rev, pairs)

    def _index_parsed(
        self,
        parsed: ParsedDocument,
        compile_wiki: bool = True,
        *,
        log_collector: ProcessingLogCollector | None = None,
        trigger: str = "ingest",
        defer_ontology: bool = False,
        forced_doc_id: str | None = None,
        force_reprocess: bool = False,
    ) -> dict[str, Any]:
        collector = log_collector or ProcessingLogCollector(
            self.db,
            source_label=parsed.source_path or parsed.title,
            trigger=trigger,
        )
        try:
            clean_forced_id = (forced_doc_id or "").strip()
            existing: Document | None = None
            existing_by_path: Document | None = None
            if clean_forced_id:
                prior = self.db.get_document(clean_forced_id)
                updated = prior is not None
                if prior is not None:
                    existing_by_path = prior
                doc_id = clean_forced_id
            else:
                existing = self.db.get_document_by_hash(parsed.content_hash)
                if existing is None and parsed.source_path:
                    existing_by_path = self.db.get_document_by_source_path(parsed.source_path)
                updated = existing is None and existing_by_path is not None
                prior = existing or existing_by_path
                doc_id = prior.id if prior else str(uuid.uuid4())

            # Short-circuit on exact content_hash deduplication unless forced to reprocess.
            if existing is not None and not clean_forced_id and not force_reprocess:
                collector.bind_document(existing.id)
                collector.log(
                    "dedup",
                    "info",
                    (
                        f"Matched existing document by content hash ({existing.id}); "
                        "skipped redundant chunking, embedding, ontology extraction, "
                        "and Wiki compilation."
                    ),
                    {
                        "mode": "deduplicated",
                        "document_id": existing.id,
                        "content_hash": existing.content_hash,
                        "source_path": existing.source_path,
                    },
                )
                existing_chunks = self.db.get_chunks_by_document(existing.id)
                existing_entities = [
                    e
                    for e in self.graph_store.list_entities()
                    if existing.id in e.source_doc_ids
                ]
                existing_ent_ids = {e.id for e in existing_entities}
                existing_links = [
                    lk
                    for lk in self.graph_store.list_links()
                    if lk.source_doc_id == existing.id
                    or (
                        not lk.source_doc_id
                        and lk.source_entity_id in existing_ent_ids
                    )
                ]
                existing_rules = self.graph_store.list_rules(document_id=existing.id)
                existing_constraints = self.graph_store.list_constraints(document_id=existing.id)
                existing_domains = [
                    d.domain_api_name
                    for d in self.graph_store.get_document_domains(existing.id)
                ]
                ontology_revision = self.graph_store.get_ontology_revision()
                ontology_deferred = (
                    existing.metadata.get("ontology_status") == "pending_agent"
                )
                summary = {
                    "document_id": existing.id,
                    "title": existing.title,
                    "format": existing.format.value,
                    "chunks": len(existing_chunks),
                    "entities": len(existing_entities),
                    "links": len(existing_links),
                    "rules": len(existing_rules),
                    "constraints": len(existing_constraints),
                    "domains": existing_domains,
                    "ontology_revision": ontology_revision,
                    "ontology_deferred": ontology_deferred,
                    "wiki_pages": 0,
                    "deduplicated": True,
                    "updated": False,
                    "ontology_error": None,
                }
                collector.log(
                    "complete",
                    "info",
                    (
                        f"Deduplicated '{existing.title}' ({existing.id}) "
                        f"in {collector.elapsed_ms()} ms."
                    ),
                    summary,
                )
                collector.finish(status="completed", summary=summary)
                return {
                    "document_id": existing.id,
                    "title": existing.title,
                    "format": existing.format.value,
                    "chunks": len(existing_chunks),
                    "entities": len(existing_entities),
                    "links": len(existing_links),
                    "rules": len(existing_rules),
                    "constraints": len(existing_constraints),
                    "domains": existing_domains,
                    "ontology_revision": ontology_revision,
                    "ontology_deferred": ontology_deferred,
                    "wiki_pages": [],
                    "deduplicated": True,
                    "updated": False,
                    "run_id": collector.run_id,
                }

            now = utc_now()
            doc_metadata = dict(parsed.metadata)
            if defer_ontology:
                doc_metadata.setdefault("ontology_status", "pending_agent")
            doc = Document(
                id=doc_id,
                title=parsed.title,
                source_path=parsed.source_path,
                format=parsed.format,
                content_hash=parsed.content_hash,
                markdown=parsed.markdown,
                metadata=doc_metadata,
                created_at=prior.created_at if prior else now,
                updated_at=now,
            )
            collector.bind_document(doc.id)

            if existing is not None:
                dedup_mode = "deduplicated"
                dedup_msg = f"Matched existing document by content hash ({doc.id})."
            elif updated:
                dedup_mode = "updated"
                dedup_msg = (
                    f"Updating existing document '{doc.id}' (forced_doc_id)."
                    if clean_forced_id
                    else f"Updating existing document for source_path '{doc.source_path}'."
                )
            else:
                dedup_mode = "new"
                dedup_msg = f"Created new document '{doc.title}' ({doc.id})."
            collector.log(
                "dedup",
                "info",
                dedup_msg,
                {
                    "mode": dedup_mode,
                    "document_id": doc.id,
                    "content_hash": doc.content_hash,
                    "source_path": doc.source_path,
                },
            )

            if updated:
                self.graph_store.remove_document_references(doc.id)
            self.db.upsert_document(doc)

            t0 = time.monotonic()
            chunks = self.chunker.chunk(doc, sections=parsed.sections)
            self.db.replace_chunks(doc.id, chunks)
            headings_sample, headings_truncated = cap_log_items(
                [" > ".join(c.metadata.heading_path) for c in chunks],
                limit=20,
            )
            collector.log(
                "chunk",
                "info",
                f"Split document into {len(chunks)} chunk(s).",
                {
                    "chunk_count": len(chunks),
                    "chunk_size": self.settings.chunk_size,
                    "chunk_overlap": self.settings.chunk_overlap,
                    "total_chars": sum(len(c.content) for c in chunks),
                    "headings_sample": headings_sample,
                    "headings_truncated": headings_truncated,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
            )

            t0 = time.monotonic()
            self.fts.index_chunks(doc, chunks)
            collector.log(
                "index_fts",
                "info",
                f"Indexed {len(chunks)} chunk(s) into SQLite FTS5.",
                {
                    "chunk_count": len(chunks),
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
            )

            t0 = time.monotonic()
            emb_provider, emb_model, emb_dim = self._current_embedding_info()
            doc_chunk_vectors: list[list[float]] | None = None
            if chunks:
                vectors = self.embedder.embed([c.content for c in chunks])
                doc_chunk_vectors = vectors
                self.vector_store.upsert(chunks, vectors)
                actual_dim = len(vectors[0]) if vectors else None
                self._record_embedding_meta(actual_dim)
                collector.log(
                    "embed",
                    "info",
                    (
                        f"Embedded {len(vectors)} chunk(s) with {emb_provider} "
                        f"({emb_model}, dim={actual_dim})."
                    ),
                    {
                        "provider": emb_provider,
                        "model": emb_model,
                        "dimension": actual_dim,
                        "vector_count": len(vectors),
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                    },
                )
            else:
                self.vector_store.delete_document(doc.id)
                collector.log(
                    "embed",
                    "info",
                    "No chunks to embed; cleared any prior vectors.",
                    {
                        "provider": emb_provider,
                        "model": emb_model,
                        "dimension": emb_dim,
                        "vector_count": 0,
                    },
                )

            if defer_ontology:
                extraction_entities: list[EntityInstance] = []
                entities_count = 0
                links_count = 0
                rules_count = 0
                constraints_count = 0
                domains: list[str] = []
                ontology_revision = self.graph_store.get_ontology_revision()
                ontology_error: str | None = None
                collector.log(
                    "ontology_extract",
                    "info",
                    (
                        "Deferred ontology extraction for offline Agent LinkML handoff "
                        "(skipped LLM extraction and dynamic ontology evolution)."
                    ),
                    {
                        "deferred": True,
                        "ontology_status": doc.metadata.get("ontology_status", "pending_agent"),
                        "ontology_revision": ontology_revision,
                    },
                )
            else:
                extraction = self.ontology.extract_and_store(
                    doc,
                    chunks,
                    event_logger=collector.event_logger,
                )
                self._embed_and_store_entities(extraction.entities)

                t0 = time.monotonic()
                evo = self.ontology_evolution.evolve_for_document(
                    doc,
                    extraction,
                    trigger="update" if updated else "ingest",
                    doc_vectors=doc_chunk_vectors,
                )
                self._apply_dynamic_type_hints()
                if updated:
                    self.ontology_evolution.reconcile_pruned_schemas(trigger="update")
                    evo["ontology_revision"] = self.graph_store.get_ontology_revision()
                self._refresh_constraint_evaluations()
                collector.log(
                    "ontology_evolve",
                    "info",
                    (
                        f"Evolved dynamic ontology to rev #{evo['ontology_revision']} "
                        f"(domains={', '.join(evo['domains'])}, "
                        f"object_types={len(evo['evolved_object_types'])}, "
                        f"link_types={len(evo['evolved_link_types'])})."
                    ),
                    {
                        "ontology_revision": evo["ontology_revision"],
                        "domains": evo["domains"],
                        "evolved_object_types": evo["evolved_object_types"],
                        "evolved_link_types": evo["evolved_link_types"],
                        "event_count": len(evo["events"]),
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                    },
                )
                extraction_entities = extraction.entities
                entities_count = len(extraction.entities)
                links_count = len(extraction.links)
                rules_count = len(extraction.rules)
                constraints_count = len(extraction.constraints)
                domains = evo["domains"]
                ontology_revision = evo["ontology_revision"]
                ontology_error = self.ontology.last_extraction_error

            wiki_pages: list[str] = []
            if compile_wiki:
                t0 = time.monotonic()
                if updated and existing_by_path is not None and existing_by_path.title != doc.title:
                    self.wiki.remove_document_page(doc.id, title=existing_by_path.title)
                source_page = self.wiki.compile_document(doc.id)
                wiki_pages.append(source_page.slug)
                for ent in extraction_entities:
                    ent_page = self.wiki.compile_entity(ent.id)
                    wiki_pages.append(ent_page.slug)
                self.wiki_store.rebuild_index()
                action = "update" if updated else "ingest"
                verb = "Updated" if updated else "Ingested"
                self.wiki_store.append_log(
                    action,
                    f"{verb} '{doc.title}' ({len(chunks)} chunks, "
                    f"{entities_count} entities, {links_count} links).",
                    pages=wiki_pages,
                    actor="doc-tor/ingest",
                )
                pages_capped, pages_truncated = cap_log_items(wiki_pages, limit=50)
                collector.log(
                    "wiki_compile",
                    "info",
                    f"Compiled {len(wiki_pages)} Wiki page(s) and rebuilt index.",
                    {
                        "compiled_count": len(wiki_pages),
                        "wiki_pages": pages_capped,
                        "wiki_pages_truncated": pages_truncated,
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                    },
                )
            else:
                collector.log(
                    "wiki_compile",
                    "info",
                    "Skipped Wiki compilation (compile_wiki=False).",
                    {"compiled_count": 0, "skipped": True},
                )

            summary = {
                "document_id": doc.id,
                "title": doc.title,
                "format": doc.format.value,
                "chunks": len(chunks),
                "entities": entities_count,
                "links": links_count,
                "rules": rules_count,
                "constraints": constraints_count,
                "domains": domains,
                "ontology_revision": ontology_revision,
                "ontology_deferred": defer_ontology,
                "wiki_pages": len(wiki_pages),
                "deduplicated": existing is not None,
                "updated": updated,
                "ontology_error": ontology_error,
            }
            collector.log(
                "complete",
                "info",
                (
                    f"Finished '{doc.title}': {len(chunks)} chunk(s), "
                    f"{entities_count} entity(ies), "
                    f"{links_count} link(s), "
                    f"{rules_count} rule(s), "
                    f"{constraints_count} constraint(s) "
                    f"in {collector.elapsed_ms()} ms."
                ),
                summary,
            )
            collector.finish(status="completed", summary=summary)

            return {
                "document_id": doc.id,
                "title": doc.title,
                "format": doc.format.value,
                "chunks": len(chunks),
                "entities": entities_count,
                "links": links_count,
                "rules": rules_count,
                "constraints": constraints_count,
                "domains": domains,
                "ontology_revision": ontology_revision,
                "ontology_deferred": defer_ontology,
                "wiki_pages": wiki_pages,
                "deduplicated": existing is not None,
                "updated": updated,
                "run_id": collector.run_id,
            }
        except Exception as exc:
            collector.log(
                "error",
                "error",
                f"Processing failed ({type(exc).__name__}): {exc}",
                {"error_type": type(exc).__name__, "error": str(exc)},
            )
            collector.finish(
                status="failed",
                summary={"error_type": type(exc).__name__, "error": str(exc)},
            )
            raise

    @staticmethod
    def _log_parse_event(
        collector: ProcessingLogCollector,
        parsed: ParsedDocument,
        ms: int,
    ) -> None:
        collector.log(
            "parse",
            "info",
            (
                f"Parsed '{parsed.title}' [{parsed.format.value}] "
                f"({len(parsed.markdown)} chars, {len(parsed.sections)} section(s))."
            ),
            {
                "title": parsed.title,
                "format": parsed.format.value,
                "source_path": parsed.source_path,
                "content_hash": parsed.content_hash,
                "markdown_chars": len(parsed.markdown),
                "section_count": len(parsed.sections),
                "metadata_keys": sorted(parsed.metadata.keys()),
                "duration_ms": ms,
            },
        )

    def ingest_file(self, path: Path, compile_wiki: bool = True) -> dict[str, Any]:
        target = Path(path)
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {target}")
        collector = ProcessingLogCollector(
            self.db,
            source_label=str(target),
            trigger="file",
        )
        t0 = time.monotonic()
        try:
            parsed = self.parser.parse_file(target)
        except Exception as exc:
            collector.log(
                "parse",
                "error",
                f"Failed to parse file '{target}' ({type(exc).__name__}): {exc}",
                {"error_type": type(exc).__name__, "error": str(exc)},
            )
            collector.finish(
                status="failed",
                summary={"error_type": type(exc).__name__, "error": str(exc)},
            )
            raise
        self._log_parse_event(collector, parsed, int((time.monotonic() - t0) * 1000))
        return self._index_parsed(
            parsed,
            compile_wiki=compile_wiki,
            log_collector=collector,
            trigger="file",
        )

    def ingest_bytes(
        self,
        data: bytes,
        filename: str,
        fmt: DocumentFormat | None = None,
        compile_wiki: bool = True,
        metadata: dict[str, Any] | None = None,
        *,
        source_path: str | None = None,
        trigger: str = "upload",
        defer_ontology: bool = False,
        forced_doc_id: str | None = None,
    ) -> dict[str, Any]:
        collector = ProcessingLogCollector(
            self.db,
            source_label=source_path or filename,
            trigger=trigger,
        )
        t0 = time.monotonic()
        try:
            parsed = self.parser.parse_bytes(
                data=data, filename=filename, fmt=fmt, extra_metadata=metadata
            )
            if source_path:
                parsed.source_path = source_path
        except Exception as exc:
            collector.log(
                "parse",
                "error",
                f"Failed to parse upload '{filename}' ({type(exc).__name__}): {exc}",
                {"error_type": type(exc).__name__, "error": str(exc), "bytes": len(data)},
            )
            collector.finish(
                status="failed",
                summary={"error_type": type(exc).__name__, "error": str(exc)},
            )
            raise
        self._log_parse_event(collector, parsed, int((time.monotonic() - t0) * 1000))
        return self._index_parsed(
            parsed,
            compile_wiki=compile_wiki,
            log_collector=collector,
            trigger=trigger,
            defer_ontology=defer_ontology,
            forced_doc_id=forced_doc_id,
        )

    def ingest_text(
        self,
        content: str,
        title: str,
        fmt: DocumentFormat = DocumentFormat.MARKDOWN,
        compile_wiki: bool = True,
        metadata: dict[str, Any] | None = None,
        source_path: str | None = None,
        *,
        defer_ontology: bool = False,
        forced_doc_id: str | None = None,
    ) -> dict[str, Any]:
        collector = ProcessingLogCollector(
            self.db,
            source_label=title,
            trigger="text",
        )
        t0 = time.monotonic()
        try:
            parsed = self.parser.parse_text(
                content=content, title=title, fmt=fmt, metadata=metadata
            )
            if source_path:
                parsed.source_path = source_path
        except Exception as exc:
            collector.log(
                "parse",
                "error",
                f"Failed to parse text '{title}' ({type(exc).__name__}): {exc}",
                {"error_type": type(exc).__name__, "error": str(exc)},
            )
            collector.finish(
                status="failed",
                summary={"error_type": type(exc).__name__, "error": str(exc)},
            )
            raise
        self._log_parse_event(collector, parsed, int((time.monotonic() - t0) * 1000))
        return self._index_parsed(
            parsed,
            compile_wiki=compile_wiki,
            log_collector=collector,
            trigger="text",
            defer_ontology=defer_ontology,
            forced_doc_id=forced_doc_id,
        )

    def ingest_url(
        self,
        url: str,
        title: str | None = None,
        compile_wiki: bool = True,
        metadata: dict[str, Any] | None = None,
        *,
        defer_ontology: bool = False,
        forced_doc_id: str | None = None,
    ) -> dict[str, Any]:
        collector = ProcessingLogCollector(
            self.db,
            source_label=url,
            trigger="url",
        )
        t0 = time.monotonic()
        try:
            fetched_title, markdown, fetch_meta = self.url_loader.fetch(url)
            parsed = self.parser.parse_text(
                content=markdown,
                title=title or fetched_title,
                fmt=DocumentFormat.MARKDOWN,
                source_path=url,
                metadata={**fetch_meta, **(metadata or {})},
            )
        except Exception as exc:
            collector.log(
                "parse",
                "error",
                f"Failed to fetch/parse URL '{url}' ({type(exc).__name__}): {exc}",
                {"error_type": type(exc).__name__, "error": str(exc), "url": url},
            )
            collector.finish(
                status="failed",
                summary={"error_type": type(exc).__name__, "error": str(exc)},
            )
            raise
        self._log_parse_event(collector, parsed, int((time.monotonic() - t0) * 1000))
        return self._index_parsed(
            parsed,
            compile_wiki=compile_wiki,
            log_collector=collector,
            trigger="url",
            defer_ontology=defer_ontology,
            forced_doc_id=forced_doc_id,
        )

    def ingest_directory(
        self,
        path: Path,
        recursive: bool = True,
        compile_wiki: bool = True,
    ) -> list[dict[str, Any]]:
        root = Path(path)
        if not root.is_dir():
            raise NotADirectoryError(f"Directory not found: {root}")
        resolved_root = root.resolve()
        excluded_roots: list[Path] = []
        for candidate in (self.settings.wiki_dir.resolve(), self.settings.data_dir.resolve()):
            if resolved_root != candidate and not resolved_root.is_relative_to(candidate):
                excluded_roots.append(candidate)

        iterator = root.rglob("*") if recursive else root.glob("*")
        supported = set(EXTENSION_TO_FORMAT.keys())
        files = sorted(
            p
            for p in iterator
            if p.is_file()
            and p.suffix.lower() in supported
            and not any(p.resolve().is_relative_to(ex) for ex in excluded_roots)
        )
        results: list[dict[str, Any]] = []
        for file_path in files:
            results.append(self.ingest_file(file_path, compile_wiki=compile_wiki))
        return results

    def delete_document(self, doc_id: str, *, sync_wiki: bool = True) -> bool:
        doc = self.db.get_document(doc_id)
        self.vector_store.delete_document(doc_id)
        retract_stats = self.graph_store.remove_document_references(doc_id)
        deleted = self.db.delete_document(doc_id)
        if deleted:
            self.db.detach_deleted_document_from_drive_items(doc_id)
            self.ontology_evolution.on_document_deleted(doc_id, doc.title if doc else "")
            if retract_stats.get("updated_entities", 0) > 0:
                self._embed_and_store_entities(self.graph_store.list_entities())
            self._refresh_constraint_evaluations()
            affected: list[str] = []
            if doc is not None and sync_wiki and (self.settings.wiki_dir / "index.md").exists():
                affected = self.wiki.remove_document_page(doc_id, title=doc.title)
            if (self.settings.wiki_dir / "log.md").exists() or affected:
                self.wiki_store.append_log(
                    "delete_document",
                    f"Deleted document '{doc_id}' from knowledge base.",
                    pages=affected or None,
                    actor="doc-tor",
                )
        return deleted

    def suggest_entity_merges(
        self,
        min_score: float = 0.78,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return ranked duplicate entity merge suggestions across the knowledge base."""
        return self.ontology.suggest_entity_merges(min_score=min_score, limit=limit)

    def merge_entities(
        self,
        source_id: str,
        target_id: str,
    ) -> EntityInstance:
        """Merge source entity into target entity, updating embeddings, schemas & cache."""
        merged = self.ontology.merge_entities(source_id, target_id)
        self._embed_and_store_entities([merged])
        self.ontology_evolution.reconcile_pruned_schemas(trigger="merge", bump_revision=False)
        self._refresh_constraint_evaluations()
        return merged

    def _apply_dynamic_type_hints(self) -> None:
        """Apply LLM-supplied display names/descriptions to newly induced ObjectTypes."""
        hints = getattr(self.ontology.extractor, "last_type_hints", None) or {}
        if not hints:
            return
        for type_name, meta in hints.items():
            existing = self.graph_store.get_type(type_name)
            if existing is None or existing.locked:
                continue
            disp = str(meta.get("display_name") or "").strip()
            desc = str(meta.get("description") or "").strip()
            updates: dict[str, str] = {}
            if disp and existing.display_name == existing.name and disp != existing.name:
                updates["display_name"] = disp
            if desc and existing.description.startswith("由文档《"):
                updates["description"] = desc
            if updates:
                self.graph_store.upsert_type(existing.model_copy(update=updates))

    def rebuild_dynamic_ontology(
        self,
        *,
        use_llm: bool = False,
        reextract: bool = False,
    ) -> dict[str, Any]:
        """Reconcile all dynamic BusinessDomains, ObjectTypes, and LinkTypes from stored docs."""
        docs = self.db.list_documents()
        reextracted_docs = 0
        if reextract:
            for doc in docs:
                chunks = self.db.get_chunks_by_document(doc.id)
                self.graph_store.remove_document_references(doc.id)
                self.graph_store.replace_document_rules(doc.id, [])
                self.graph_store.replace_document_constraints(doc.id, [])
                extraction = self.ontology.extract_and_store(doc, chunks)
                self._embed_and_store_entities(extraction.entities)
                reextracted_docs += 1

        res = self.ontology_evolution.rebuild_from_kb(docs, use_llm=use_llm)
        if reextract:
            self._apply_dynamic_type_hints()
        self._embed_and_store_entities(self.graph_store.list_entities())
        self._refresh_constraint_evaluations()
        llm_provider = type(self.llm).__name__
        llm_model = str(getattr(self.llm, "model", self.settings.llm_model))
        return {
            **res,
            "reextracted_docs": reextracted_docs,
            "llm_provider": llm_provider,
            "llm_model": llm_model,
        }

    def reindex_vectors(self, batch_size: int = 64) -> dict[str, Any]:
        """Re-embed all stored chunks and entities in batches and update vector store + kb_meta."""
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")

        self.ontology_query.embedder = self.embedder
        all_chunks = self.db.list_all_chunks()
        existing_doc_ids = {d.id for d in self.db.list_documents()}
        chunk_doc_ids = {c.document_id for c in all_chunks}
        for doc_id in existing_doc_ids | chunk_doc_ids:
            self.vector_store.delete_document(doc_id)

        actual_dim: int | None = None
        by_doc: dict[str, tuple[list[Any], list[list[float]]]] = {}
        for start in range(0, len(all_chunks), batch_size):
            batch = all_chunks[start : start + batch_size]
            vectors = self.embedder.embed([c.content for c in batch])
            if vectors and actual_dim is None:
                actual_dim = len(vectors[0])
            for chunk, vector in zip(batch, vectors, strict=True):
                doc_chunks, doc_vectors = by_doc.setdefault(chunk.document_id, ([], []))
                doc_chunks.append(chunk)
                doc_vectors.append(vector)

        # Upsert per complete document so delete-by-doc backends (e.g. LanceDB)
        # never wipe earlier batches of a document with > batch_size chunks.
        for doc_chunks, doc_vectors in by_doc.values():
            self.vector_store.upsert(doc_chunks, doc_vectors)

        all_entities = self.graph_store.list_entities()
        if all_entities:
            self._embed_and_store_entities(all_entities, batch_size=batch_size)

        provider, model, _ = self._current_embedding_info()
        if actual_dim is not None:
            self._record_embedding_meta(actual_dim)
        return {
            "documents": len(chunk_doc_ids),
            "chunks": len(all_chunks),
            "embedding_provider": provider,
            "embedding_model": model,
            "embedding_dim": actual_dim,
        }

    def check_embedding_fingerprint(self) -> dict[str, Any]:
        """Compare persisted kb_meta / vector dimensions against current embedder settings."""
        stored_provider = self.db.get_meta("embedding_provider")
        stored_model = self.db.get_meta("embedding_model")
        stored_dim_raw = self.db.get_meta("embedding_dim")
        stored_dim = (
            int(stored_dim_raw.strip())
            if stored_dim_raw and stored_dim_raw.strip().isdigit()
            else None
        )
        stored_dims = (
            list(self.vector_store.stored_dims())
            if hasattr(self.vector_store, "stored_dims")
            else []
        )
        cur_provider, cur_model, cur_dim = self._current_embedding_info()
        stored = {
            "provider": stored_provider,
            "model": stored_model,
            "dim": stored_dim,
            "dims": stored_dims,
        }
        current = {
            "provider": cur_provider,
            "model": cur_model,
            "dim": cur_dim,
        }

        if stored_dims and any(dim != cur_dim for dim in stored_dims):
            return {
                "status": "mismatch",
                "stored": stored,
                "current": current,
                "reason": (
                    f"Stored vector dims {stored_dims} do not match "
                    f"current embedding dim {cur_dim}."
                ),
            }
        if not stored_dims and not stored_provider and not stored_model and stored_dim is None:
            return {"status": "empty", "stored": stored, "current": current, "reason": None}
        if stored_dim is not None and stored_dim != cur_dim:
            return {
                "status": "mismatch",
                "stored": stored,
                "current": current,
                "reason": f"Stored embedding dim {stored_dim} != current {cur_dim}.",
            }
        if stored_provider and stored_provider != cur_provider:
            return {
                "status": "mismatch",
                "stored": stored,
                "current": current,
                "reason": (
                    f"Stored embedding provider '{stored_provider}' != current '{cur_provider}'."
                ),
            }
        if stored_model and stored_model != cur_model:
            return {
                "status": "mismatch",
                "stored": stored,
                "current": current,
                "reason": f"Stored embedding model '{stored_model}' != current '{cur_model}'.",
            }
        if not stored_dims:
            return {"status": "empty", "stored": stored, "current": current, "reason": None}
        return {"status": "ok", "stored": stored, "current": current, "reason": None}

    def _probe_url(self, url: str) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=3.0, follow_redirects=False) as client:
                response = client.head(url)
                return {
                    "url": url,
                    "ok": response.status_code < 500,
                    "status": response.status_code,
                }
        except httpx.HTTPError as exc:
            return {"url": url, "ok": False, "error": str(exc)}

    def doctor(self, check_network: bool = False) -> dict[str, Any]:
        """Return structured health diagnostics for storage, Wiki, embeddings, and providers."""
        lint_issues = self.wiki.lint()
        errors = sum(1 for issue in lint_issues if issue.severity == "error")
        warnings = len(lint_issues) - errors
        _, emb_model, _ = self._current_embedding_info()

        report: dict[str, Any] = {
            "data_dir": str(self.settings.data_dir),
            "db_path": str(self.settings.db_path),
            "wiki_dir": str(self.settings.wiki_dir),
            "counts": {
                "documents": len(self.db.list_documents()),
                "chunks": len(self.db.list_all_chunks()),
                "entities": len(self.graph_store.list_entities()),
                "links": len(self.graph_store.list_links()),
                "wiki_pages": len(self.wiki_store.list_pages()),
            },
            "wiki_lint": {
                "errors": errors,
                "warnings": warnings,
                "total": len(lint_issues),
            },
            "embedding": self.check_embedding_fingerprint(),
            "optional_extras": {
                name: importlib.util.find_spec(module) is not None
                for name, module in (
                    ("pypdf", "pypdf"),
                    ("docx", "docx"),
                    ("pptx", "pptx"),
                    ("openpyxl", "openpyxl"),
                    ("markitdown", "markitdown"),
                    ("lancedb", "lancedb"),
                )
            },
            "providers": {
                "llm_provider": type(self.llm).__name__,
                "llm_preset": self.settings.llm_preset,
                "llm_model": str(getattr(self.llm, "model", self.settings.llm_model))
                or self.settings.llm_model,
                "embedding_provider": type(self.embedder).__name__,
                "embedding_model": emb_model,
                "reranker_provider": self.settings.reranker_provider,
                "jina_api_key_set": bool(self.settings.jina_api_key),
            },
        }
        if check_network:
            report["network"] = {
                "llm_base_url": self._probe_url(self.settings.llm_base_url),
                "jina_reader_base_url": self._probe_url(self.settings.jina_reader_base_url),
            }
        return report

    def search(
        self,
        query: str,
        mode: SearchMode = SearchMode.HYBRID,
        top_k: int = 5,
        doc_ids: list[str] | None = None,
        rerank: bool = True,
    ) -> list[RetrievalHit]:
        return self.retriever.search(
            RetrievalQuery(query=query, mode=mode, top_k=top_k, doc_ids=doc_ids),
            rerank=rerank,
        )

    def ask(
        self,
        question: str,
        mode: SearchMode = SearchMode.HYBRID,
        top_k: int = 5,
        save_to_wiki: bool = False,
        note_title: str | None = None,
        rerank: bool = True,
    ) -> RAGResponse:
        if rerank:
            response = self.rag.ask(question=question, top_k=top_k, mode=mode)
        else:

            class _NoRerankRetriever:
                def __init__(self, inner: HybridRetriever) -> None:
                    self._inner = inner

                def search(self, query: RetrievalQuery) -> list[RetrievalHit]:
                    return self._inner.search(query, rerank=False)

            no_rerank_rag = RAGEngine(
                retriever=_NoRerankRetriever(self.retriever),  # type: ignore[arg-type]
                llm=self.llm,
                graph_store=self.graph_store,
            )
            response = no_rerank_rag.ask(question=question, top_k=top_k, mode=mode)
        if save_to_wiki:
            self.wiki.save_rag_note(response, title=note_title)
        return response

    def get_document_dissection(self, document_id: str) -> DocumentDissection | None:
        """Return entities+properties, link states, rules, and constraints for a document."""
        doc = self.db.get_document(document_id)
        if doc is None:
            return None
        all_entities = self.graph_store.list_entities()
        doc_entities = [e for e in all_entities if document_id in e.source_doc_ids]
        ent_by_id = {e.id: e for e in all_entities}
        doc_ent_ids = {e.id for e in doc_entities}
        doc_chunk_ids = {c.id for c in self.db.get_chunks_by_document(document_id)}

        doc_links = [
            lk
            for lk in self.graph_store.list_links()
            if lk.source_doc_id == document_id
            or (lk.evidence_chunk_id and lk.evidence_chunk_id in doc_chunk_ids)
            or (lk.source_entity_id in doc_ent_ids and lk.target_entity_id in doc_ent_ids)
        ]
        rules = self.graph_store.list_rules(document_id=document_id)
        constraints = self.graph_store.list_constraints(document_id=document_id)

        link_status_counts: dict[str, int] = {}
        formatted_links: list[dict[str, Any]] = []
        for lk in doc_links:
            link_status_counts[lk.status] = link_status_counts.get(lk.status, 0) + 1
            src_ent = ent_by_id.get(lk.source_entity_id)
            tgt_ent = ent_by_id.get(lk.target_entity_id)
            formatted_links.append(
                {
                    "id": lk.id,
                    "source_id": lk.source_entity_id,
                    "source": src_ent.name if src_ent else lk.source_entity_id,
                    "relation_type": lk.relation_type,
                    "target_id": lk.target_entity_id,
                    "target": tgt_ent.name if tgt_ent else lk.target_entity_id,
                    "status": lk.status,
                    "condition": lk.condition,
                    "evidence_excerpt": lk.evidence_excerpt,
                    "properties": lk.properties,
                    "weight": lk.weight,
                }
            )

        formatted_entities = [
            {
                "id": e.id,
                "name": e.name,
                "entity_type": e.entity_type,
                "aliases": e.aliases,
                "properties": e.properties,
                "summary": e.summary,
            }
            for e in doc_entities
        ]

        # Parse stored raw LinkML schema (if any) to enrich schema dissection fields
        raw_pkg = self.db.get_document_linkml_package(document_id)
        schema_dict: dict[str, Any] | None = None
        if raw_pkg and raw_pkg["schema_yaml"].strip():
            try:
                parsed = yaml.safe_load(raw_pkg["schema_yaml"])
                if isinstance(parsed, dict):
                    schema_dict = parsed
            except yaml.YAMLError:
                schema_dict = None

        has_imported_linkml = bool(
            raw_pkg is not None or doc.metadata.get("ontology_status") == "imported_linkml"
        )
        schema_source = "imported_linkml" if has_imported_linkml else "extracted"

        classes_dict = (
            schema_dict.get("classes")
            if isinstance(schema_dict, dict) and isinstance(schema_dict.get("classes"), dict)
            else {}
        )
        slots_dict = (
            schema_dict.get("slots")
            if isinstance(schema_dict, dict) and isinstance(schema_dict.get("slots"), dict)
            else {}
        )
        enums_dict = (
            schema_dict.get("enums")
            if isinstance(schema_dict, dict) and isinstance(schema_dict.get("enums"), dict)
            else {}
        )
        default_range = (
            str(schema_dict.get("default_range") or "string").strip()
            if isinstance(schema_dict, dict)
            else "string"
        )

        # Build per-document instance counts for object_types and link_types
        doc_entity_type_counts: dict[str, int] = {}
        for ent in doc_entities:
            doc_entity_type_counts[ent.entity_type] = (
                doc_entity_type_counts.get(ent.entity_type, 0) + 1
            )
        doc_link_rel_counts: dict[str, int] = {}
        for lk in doc_links:
            rel_key = lk.relation_type.upper()
            doc_link_rel_counts[rel_key] = doc_link_rel_counts.get(rel_key, 0) + 1

        # Build object_types from ontology_types tied to this document
        doc_otypes = [
            ot for ot in self.graph_store.list_types() if document_id in ot.source_doc_ids
        ]
        object_types_out: list[dict[str, Any]] = []
        total_slot_count = 0
        fallback_enums_map: dict[str, list[dict[str, Any]]] = {}

        for ot in doc_otypes:
            dumped = ot.model_dump(mode="json")
            ot_count = doc_entity_type_counts.get(ot.name, 0)
            if ot.api_name and ot.api_name != ot.name:
                ot_count += doc_entity_type_counts.get(ot.api_name, 0)
            dumped["instance_count"] = ot_count
            cls_raw = classes_dict.get(ot.name)
            cls_def = cls_raw if isinstance(cls_raw, dict) else {}
            if cls_def:
                dumped["is_a"] = str(cls_def.get("is_a") or "").strip()
                dumped["abstract"] = bool(cls_def.get("abstract", False))
                dumped["tree_root"] = bool(cls_def.get("tree_root", False))
                ordered_names, merged_usage, inline_attrs = _collect_schema_slot_defs(
                    ot.name, classes_dict, slots_dict
                )
                slot_meta_by_name: dict[str, dict[str, Any]] = {}
                for s_name in ordered_names:
                    top_def = slots_dict.get(s_name)
                    s_def = dict(top_def) if isinstance(top_def, dict) else {}
                    if s_name in inline_attrs:
                        s_def = {**s_def, **inline_attrs[s_name]}
                    u_def = merged_usage.get(s_name, {})
                    rng = str(u_def.get("range") or s_def.get("range") or default_range).strip()
                    slot_meta_by_name[s_name] = {
                        "identifier": bool(
                            u_def["identifier"]
                            if u_def.get("identifier") is not None
                            else s_def.get("identifier", False)
                        ),
                        "range": rng,
                        "multivalued": bool(
                            u_def["multivalued"]
                            if u_def.get("multivalued") is not None
                            else s_def.get("multivalued", False)
                        ),
                    }
                for prop in dumped.get("properties") or []:
                    meta = slot_meta_by_name.get(prop.get("name", ""))
                    if meta:
                        prop["identifier"] = meta["identifier"]
                        prop["range"] = meta["range"]
                        prop["multivalued"] = prop.get("multivalued") or meta["multivalued"]
                dumped["identifier_slots"] = [
                    name for name, m in slot_meta_by_name.items() if m["identifier"]
                ]
            else:
                dumped["is_a"] = ""
                dumped["abstract"] = False
                dumped["tree_root"] = False
                dumped["identifier_slots"] = []
            props = dumped.get("properties") or []
            total_slot_count += len(props)
            for prop in props:
                e_vals = prop.get("enum_values") or []
                if e_vals:
                    enum_key = f"{ot.name}.{prop.get('name', '')}"
                    if enum_key not in fallback_enums_map:
                        fallback_enums_map[enum_key] = [
                            {"text": str(v), "description": "", "meaning": ""} for v in e_vals
                        ]
            object_types_out.append(dumped)

        # Build link_types from ontology_link_types + any relation slots from stored schema_yaml
        doc_ltypes = [
            lt for lt in self.graph_store.list_link_types() if document_id in lt.source_doc_ids
        ]
        link_types_out: list[dict[str, Any]] = []
        seen_lt_apis: set[str] = set()
        for lt in doc_ltypes:
            dumped_lt = lt.model_dump(mode="json")
            dumped_lt["instance_count"] = doc_link_rel_counts.get(lt.api_name.upper(), 0)
            link_types_out.append(dumped_lt)
            seen_lt_apis.add(lt.api_name)

        if classes_dict:
            for cls_name, cls_def in classes_dict.items():
                cls_key = str(cls_name).strip()
                if not cls_key or cls_key in _HELPER_CLASS_NAMES or not isinstance(cls_def, dict):
                    continue
                if bool(cls_def.get("tree_root")) or bool(cls_def.get("abstract")):
                    continue
                ordered_names, merged_usage, inline_attrs = _collect_schema_slot_defs(
                    cls_key, classes_dict, slots_dict
                )
                for s_name in ordered_names:
                    top_def = slots_dict.get(s_name)
                    s_def = dict(top_def) if isinstance(top_def, dict) else {}
                    if s_name in inline_attrs:
                        s_def = {**s_def, **inline_attrs[s_name]}
                    u_def = merged_usage.get(s_name, {})
                    rng = str(u_def.get("range") or s_def.get("range") or default_range).strip()
                    if (
                        rng in classes_dict
                        and rng not in enums_dict
                        and rng not in _HELPER_CLASS_NAMES
                    ):
                        rel_api = _normalize_relation_type(s_def.get("title") or s_name)
                        if rel_api in seen_lt_apis:
                            continue
                        seen_lt_apis.add(rel_api)
                        multivalued = bool(
                            u_def["multivalued"]
                            if u_def.get("multivalued") is not None
                            else s_def.get("multivalued", False)
                        )
                        desc = str(
                            u_def.get("description")
                            or s_def.get("description")
                            or s_def.get("title")
                            or ""
                        ).strip()
                        link_types_out.append(
                            {
                                "api_name": rel_api,
                                "display_name": str(s_def.get("title") or "").strip()
                                or rel_api.replace("_", " ").title(),
                                "description": desc,
                                "source_object_types": [cls_key],
                                "target_object_types": [rng],
                                "cardinality": "ONE_TO_MANY" if multivalued else "ONE_TO_ONE",
                                "allowed_statuses": ["active"],
                                "domain_api_names": [],
                                "source_doc_ids": [document_id],
                                "instance_count": doc_link_rel_counts.get(rel_api.upper(), 0),
                            }
                        )

        # Build enums from schema_yaml (fallback to stored ValueTypes / PropertySpec.enum_values)
        enums_out: list[dict[str, Any]] = []
        if schema_dict is not None:
            enums_out = extract_schema_enums(schema_dict)
        if not enums_out:
            doc_vtypes = self.graph_store.list_value_types(document_id=document_id)
            if doc_vtypes:
                enums_out = [
                    {
                        "name": vt.name,
                        "description": vt.description,
                        "values": [
                            {
                                "text": opt.value,
                                "description": opt.description,
                                "meaning": opt.meaning,
                            }
                            for opt in vt.permissible_values
                        ],
                    }
                    for vt in doc_vtypes
                ]
        if not enums_out and fallback_enums_map:
            enums_out = [
                {"name": name, "description": "", "values": vals}
                for name, vals in fallback_enums_map.items()
            ]

        schema_rules_out = extract_schema_rules(schema_dict) if schema_dict is not None else []

        return DocumentDissection(
            document_id=doc.id,
            title=doc.title,
            format=doc.format.value,
            entities=formatted_entities,
            links=formatted_links,
            rules=rules,
            constraints=constraints,
            object_types=object_types_out,
            link_types=link_types_out,
            enums=enums_out,
            schema_rules=schema_rules_out,
            has_imported_linkml=has_imported_linkml,
            schema_source=schema_source,
            summary={
                "entity_count": len(formatted_entities),
                "entities_with_properties": sum(1 for e in doc_entities if e.properties),
                "link_count": len(formatted_links),
                "link_status_counts": link_status_counts,
                "rule_count": len(rules),
                "constraint_count": len(constraints),
                "object_type_count": len(object_types_out),
                "link_type_count": len(link_types_out),
                "enum_count": len(enums_out),
                "slot_count": total_slot_count,
                "schema_rule_count": len(schema_rules_out),
                "has_imported_linkml": has_imported_linkml,
            },
        )

    def dissect_text(
        self,
        content: str,
        *,
        title: str = "Untitled",
        fmt: DocumentFormat = DocumentFormat.TEXT,
        metadata: dict[str, Any] | None = None,
        compile_wiki: bool = False,
    ) -> DocumentDissection:
        """Ingest raw text and immediately return its full structured ontology dissection."""
        res = self.ingest_text(
            content=content,
            title=title,
            fmt=fmt,
            metadata=metadata,
            compile_wiki=compile_wiki,
        )
        dissection = self.get_document_dissection(res["document_id"])
        assert dissection is not None
        return dissection

    def evaluate_compliance(
        self,
        document_id: str | None = None,
        *,
        domain: str | None = None,
        warning_headroom_pct: float = 10.0,
    ) -> ComplianceReport | None:
        """Evaluate dissected constraints against entity properties with safety margins & alerts."""
        evaluator = ConstraintEvaluator(warning_headroom_pct=warning_headroom_pct)
        type_ancestors = self.ontology_query.reasoner.get_type_ancestors_map()
        all_entities = self.graph_store.list_entities()
        all_links = self.graph_store.list_links()

        if document_id is not None:
            doc = self.db.get_document(document_id)
            if doc is None:
                return None
            constraints = self.graph_store.list_constraints(document_id=document_id)
            doc_entities = [e for e in all_entities if document_id in e.source_doc_ids]
            doc_chunk_ids = {c.id for c in self.db.get_chunks_by_document(document_id)}
            doc_links = [
                lk
                for lk in all_links
                if lk.evidence_chunk_id and lk.evidence_chunk_id in doc_chunk_ids
            ]
            return evaluator.evaluate(
                scope=f"document:{doc.id}",
                title=doc.title,
                entities=doc_entities or all_entities,
                constraints=constraints,
                links=doc_links,
                type_ancestors=type_ancestors,
            )

        clean_domain = domain.strip() if domain and domain.strip() else None
        if clean_domain is not None:
            want_dom = clean_domain.lower()
            doc_to_domains, _, _ = self.ontology_query._build_domain_maps()
            constraints = [
                c
                for c in self.graph_store.list_constraints()
                if any(
                    d.lower() == want_dom
                    for d in doc_to_domains.get(c.document_id, ["general"])
                )
            ]
            domain_entities = [
                e
                for e in all_entities
                if any(
                    d.lower() == want_dom
                    for d in self.ontology_query._entity_domains(e, doc_to_domains)
                )
            ]
            ent_by_id = {e.id: e for e in all_entities}
            domain_links = [
                lk
                for lk in all_links
                if any(
                    d.lower() == want_dom
                    for d in self.ontology_query._link_to_record(
                        lk, ent_by_id, doc_to_domains
                    )["domains"]
                )
                or (
                    lk.source_doc_id
                    and any(
                        d.lower() == want_dom
                        for d in doc_to_domains.get(lk.source_doc_id, [])
                    )
                )
            ]
            dom_obj = self.graph_store.get_domain(clean_domain)
            if dom_obj is None:
                dom_obj = next(
                    (
                        d
                        for d in self.graph_store.list_domains()
                        if d.api_name.lower() == want_dom
                    ),
                    None,
                )
            dom_title = dom_obj.display_name if dom_obj is not None else clean_domain
            return evaluator.evaluate(
                scope=f"domain:{clean_domain}",
                title=f"Domain: {dom_title}",
                entities=domain_entities or all_entities,
                constraints=constraints,
                links=domain_links,
                type_ancestors=type_ancestors,
            )

        constraints = self.graph_store.list_constraints()
        docs = self.db.list_documents()
        title = (
            docs[0].title
            if len(docs) == 1
            else f"Knowledge Base ({len(docs)} documents)"
        )
        return evaluator.evaluate(
            scope="knowledge_base",
            title=title,
            entities=all_entities,
            constraints=constraints,
            links=all_links,
            type_ancestors=type_ancestors,
        )

    def diff_documents(
        self,
        base_doc_id: str,
        target_doc_id: str,
    ) -> OntologyDiffReport | None:
        """Compare isolated per-document ontology dissections across two periods or versions."""
        base_doc = self.db.get_document(base_doc_id)
        target_doc = self.db.get_document(target_doc_id)
        if base_doc is None or target_doc is None:
            return None

        dissector = DocumentOntologyDissector()
        base_chunks = self.db.get_chunks_by_document(base_doc.id)
        target_chunks = self.db.get_chunks_by_document(target_doc.id)
        base_res = dissector.dissect(base_doc, base_chunks, [], [])
        target_res = dissector.dissect(target_doc, target_chunks, [], [])

        return OntologyDiffEngine().diff(
            base_doc_id=base_doc.id,
            base_title=base_doc.title,
            base_result=base_res,
            target_doc_id=target_doc.id,
            target_title=target_doc.title,
            target_result=target_res,
        )

    def export_document_linkml(
        self,
        document_id: str,
        *,
        use_llm: bool | None = None,
    ) -> LinkMLBuildResult | None:
        """Model a single stored document into a LinkML YAML schema + data instances list."""
        doc = self.db.get_document(document_id)
        if doc is None:
            return None

        if use_llm and not self.settings.drive_only_linkml:
            chunks = self.db.get_chunks_by_document(doc.id)
            dissector = DocumentOntologyDissector(
                llm=self.llm,
                enable_llm_enrichment=True,
            )
            extraction = dissector.dissect(doc, chunks, [], [], use_llm=True)
            return LinkMLSchemaBuilder().build(
                title=doc.title,
                source_id=doc.id,
                extraction=extraction,
            )

        raw_pkg = self.db.get_document_linkml_package(document_id)
        if raw_pkg and raw_pkg["schema_yaml"].strip():
            try:
                parsed_schema = yaml.safe_load(raw_pkg["schema_yaml"])
            except yaml.YAMLError:
                parsed_schema = None
            if isinstance(parsed_schema, dict) and parsed_schema:
                parsed_data: dict[str, Any] = {}
                if raw_pkg["data_yaml"].strip():
                    try:
                        raw_d = yaml.safe_load(raw_pkg["data_yaml"])
                        if isinstance(raw_d, dict):
                            parsed_data = raw_d
                    except yaml.YAMLError:
                        parsed_data = {}

                clean_schema = _sanitize_yaml_value(parsed_schema)
                clean_data = _sanitize_yaml_value(parsed_data)
                issues = validate_linkml_schema(parsed_schema)

                classes_dict = (
                    parsed_schema.get("classes")
                    if isinstance(parsed_schema.get("classes"), dict)
                    else {}
                )
                slots_dict = (
                    parsed_schema.get("slots")
                    if isinstance(parsed_schema.get("slots"), dict)
                    else {}
                )
                enums_dict = (
                    parsed_schema.get("enums")
                    if isinstance(parsed_schema.get("enums"), dict)
                    else {}
                )
                all_slot_names: set[str] = {str(k) for k in slots_dict}
                domain_classes: list[str] = []
                for cls_name, cls_def in classes_dict.items():
                    cls_key = str(cls_name).strip()
                    cdef = cls_def if isinstance(cls_def, dict) else {}
                    if (
                        cls_key
                        and cls_key not in _HELPER_CLASS_NAMES
                        and not bool(cdef.get("tree_root"))
                        and not bool(cdef.get("abstract"))
                    ):
                        domain_classes.append(cls_key)
                    attrs = cdef.get("attributes")
                    if isinstance(attrs, dict):
                        all_slot_names.update(str(k) for k in attrs)

                raw_entities = clean_data.get("entities")
                data_instances = (
                    [e for e in raw_entities if isinstance(e, dict)]
                    if isinstance(raw_entities, list)
                    else []
                )
                raw_links = clean_data.get("stateful_links")
                if not isinstance(raw_links, list) or (
                    not raw_links and isinstance(clean_data.get("links"), list)
                ):
                    raw_links = clean_data.get("links")
                data_links = (
                    [lk for lk in raw_links if isinstance(lk, dict)]
                    if isinstance(raw_links, list)
                    else []
                )

                doc_rules = self.graph_store.list_rules(document_id=document_id)
                doc_constraints = self.graph_store.list_constraints(document_id=document_id)
                schema_rules = extract_schema_rules(parsed_schema)
                data_rules = clean_data.get("rules")
                data_rules_count = len(data_rules) if isinstance(data_rules, list) else 0
                data_constraints = clean_data.get("constraints")
                data_cons_count = (
                    len(data_constraints) if isinstance(data_constraints, list) else 0
                )

                schema_id = str(
                    raw_pkg["schema_id"] or parsed_schema.get("id") or f"urn:doc-tor:{doc.id}"
                ).strip()
                schema_name = str(
                    raw_pkg["schema_name"] or parsed_schema.get("name") or doc.id
                ).strip()
                title = str(
                    parsed_schema.get("title") or doc.title or schema_name or doc.id
                ).strip()

                return LinkMLBuildResult(
                    schema_id=schema_id,
                    schema_name=schema_name,
                    title=title,
                    yaml_text=raw_pkg["schema_yaml"],
                    schema_dict=clean_schema,
                    data_instances=data_instances,
                    data_model=clean_data,
                    data_yaml_text=raw_pkg["data_yaml"],
                    stats={
                        "classes": len(classes_dict),
                        "domain_classes": len(domain_classes),
                        "slots": len(all_slot_names),
                        "enums": len(enums_dict),
                        "rules": max(len(doc_rules), len(schema_rules), data_rules_count),
                        "constraints": max(len(doc_constraints), data_cons_count),
                        "entities_modeled": len(data_instances),
                        "links_modeled": len(data_links),
                        "data_instances": len(data_instances),
                    },
                    valid=not any(i.severity == "error" for i in issues),
                    validation_issues=issues,
                    schema_source="imported",
                )

        if self.settings.drive_only_linkml:
            raise LinkMLDriveOnlyError(
                f"文档「{doc.title}」尚未从 Google Drive 导入对应的 LinkML 模型定义 YAML。"
                "本地不生产 LinkML 模型定义，请先从 Google Drive 获取并导入到本地数据库。"
            )

        dissection = self.get_document_dissection(document_id)
        if dissection is None:
            return None
        doc_otypes = [
            ot for ot in self.graph_store.list_types() if document_id in ot.source_doc_ids
        ]
        doc_ifaces = self.graph_store.list_interfaces(document_id=document_id)
        doc_vtypes = self.graph_store.list_value_types(document_id=document_id)
        return LinkMLSchemaBuilder().build_from_dissection(
            dissection,
            object_types=doc_otypes or None,
            interfaces=doc_ifaces or None,
            value_types=doc_vtypes or None,
        )

    def export_text_linkml(
        self,
        content: str,
        *,
        title: str = "Untitled",
        fmt: DocumentFormat = DocumentFormat.TEXT,
        metadata: dict[str, Any] | None = None,
        compile_wiki: bool = False,
        use_llm: bool | None = None,
    ) -> LinkMLBuildResult:
        """Ingest arbitrary document text and emit its LinkML schema + data instances list."""
        if self.settings.drive_only_linkml:
            raise LinkMLDriveOnlyError(
                "当前系统已启用纯外部模型模式：不支持从文本在本地生成 LinkML YAML。"
                "请从 Google Drive 获取 LinkML 模型定义文件并导入到本地数据库。"
            )
        res = self.ingest_text(
            content=content,
            title=title,
            fmt=fmt,
            metadata=metadata,
            compile_wiki=compile_wiki,
        )
        built = self.export_document_linkml(res["document_id"], use_llm=use_llm)
        assert built is not None
        return built

    def export_kb_linkml(self) -> LinkMLBuildResult:
        """Compile the entire knowledge base into a unified LinkML schema + data instances."""
        docs = self.db.list_documents()
        title = (
            docs[0].title
            if len(docs) == 1
            else f"doc-tor Knowledge Base ({len(docs)} documents)"
        )
        entities = self.graph_store.list_entities()
        if self.settings.drive_only_linkml:
            if self.ontology_query.reasoner.has_ontology_schema():
                return self.ontology_query.reasoner.export_merged_linkml(
                    domain=None,
                    title=title,
                    source_id="knowledge_base",
                )
            raise LinkMLDriveOnlyError(
                "本地数据库尚未包含从 Google Drive 导入的 LinkML Ontology 模型定义。"
                "本地不生产 LinkML 模型定义 YAML，请先执行 Google Drive LinkML 同步导入。"
            )
        if not entities and self.ontology_query.reasoner.has_ontology_schema():
            return self.ontology_query.reasoner.export_merged_linkml(
                domain=None,
                title=title,
                source_id="knowledge_base",
            )
        entity_type_names = {e.entity_type for e in entities}
        kb_otypes = [
            ot
            for ot in self.graph_store.list_types()
            if ot.source_doc_ids
            or ot.implements
            or ot.parent_type
            or ot.properties
            or ot.name in entity_type_names
            or ot.api_name in entity_type_names
        ]
        kb_ifaces = self.graph_store.list_interfaces()
        kb_vtypes = self.graph_store.list_value_types()
        extraction = ExtractionResult(
            entities=entities,
            links=self.graph_store.list_links(),
            rules=self.graph_store.list_rules(),
            constraints=self.graph_store.list_constraints(),
        )
        return LinkMLSchemaBuilder().build(
            title=title,
            source_id="knowledge_base",
            extraction=extraction,
            object_types=kb_otypes or None,
            interfaces=kb_ifaces or None,
            value_types=kb_vtypes or None,
        )

    def import_linkml_package(
        self,
        *,
        schema_yaml: str,
        data_yaml: str = "",
        document_id: str | None = None,
        document_title: str = "",
        source_url: str = "",
        source_markdown: str | None = None,
        source_type: str = "document",
        tags: list[str] | None = None,
        source_drive_file_id: str = "",
        compile_wiki: bool = True,
        trigger: str = "linkml_import",
        import_mode: str = "",
    ) -> dict[str, Any]:
        """Validate and idempotently import a LinkML schema + optional data YAML package."""
        collector = ProcessingLogCollector(
            self.db,
            source_label=(document_title or document_id or "linkml_package").strip(),
            trigger=trigger,
        )
        importer = LinkMLImporter(self.graph_store)
        try:
            schema_dict, data_dict = importer.parse_yaml_pair(schema_yaml, data_yaml)
            validation_warnings = importer.validate_package(schema_dict, data_dict)

            schema_id = str(schema_dict.get("id") or "").strip()
            schema_name = str(schema_dict.get("name") or "").strip()
            schema_title = str(schema_dict.get("title") or "").strip()
            target_doc_id = importer._resolve_document_id(
                explicit_document_id=document_id,
                schema_dict=schema_dict,
                data_dict=data_dict,
                schema_id=schema_id,
                schema_name=schema_name,
            )
            resolved_title = (
                (document_title or "").strip()
                or str(data_dict.get("document_title") or data_dict.get("title") or "").strip()
                or schema_title
                or schema_name
                or target_doc_id
            )
            collector.bind_document(target_doc_id)

            # Cloud Run ephemeral /tmp self-healing: restore missing source Markdown from Drive
            document_restored = False
            if source_markdown and source_markdown.strip():
                existing_doc = self.db.get_document(target_doc_id)
                if existing_doc is None or not (existing_doc.markdown or "").strip():
                    restore_meta: dict[str, Any] = {
                        "source_type": (source_type or "document").strip() or "document",
                        "restored_from": "linkml_handoff",
                        "ontology_status": "pending_agent",
                    }
                    if source_url and source_url.strip():
                        restore_meta["source_url"] = source_url.strip()
                    if tags:
                        cleaned_tags = [str(t).strip() for t in tags if str(t).strip()]
                        if cleaned_tags:
                            restore_meta["tags"] = cleaned_tags
                    if source_drive_file_id and source_drive_file_id.strip():
                        restore_meta["drive_file_id"] = source_drive_file_id.strip()
                        restore_meta["storage_backend"] = "google_drive_api"
                    self.ingest_text(
                        content=source_markdown,
                        title=resolved_title or target_doc_id,
                        source_path=(source_url or "").strip() or f"gdrive://{target_doc_id}.md",
                        metadata=restore_meta,
                        compile_wiki=False,
                        defer_ontology=True,
                        forced_doc_id=target_doc_id,
                    )
                    document_restored = True
                    collector.log(
                        "restore_document",
                        "info",
                        f"Restored missing source document '{target_doc_id}' from source Markdown.",
                        {
                            "document_id": target_doc_id,
                            "markdown_chars": len(source_markdown),
                            "source_drive_file_id": source_drive_file_id,
                        },
                    )

            t0 = time.monotonic()
            prior_doc = self.db.get_document(target_doc_id)
            prior_ontology_status = (
                str(prior_doc.metadata.get("ontology_status") or "") if prior_doc else ""
            )
            result = importer.import_package(
                schema_yaml=schema_yaml,
                data_yaml=data_yaml,
                document_id=document_id,
                document_title=document_title,
                source_url=source_url,
                trigger=trigger,
                import_mode=import_mode,
                parsed_schema=schema_dict,
                parsed_data=data_dict,
                validation_result=validation_warnings,
            )
            collector.bind_document(result.document_id)

            now = utc_now()
            doc = self.db.get_document(result.document_id)
            is_placeholder_doc = bool(
                doc is not None and doc.metadata.get("imported_from") == "linkml_package"
            )
            has_ontology_change = bool(result.event_ids)
            if doc is not None and (
                has_ontology_change
                or prior_ontology_status != "imported_linkml"
                or document_restored
            ):
                updated_meta = dict(doc.metadata)
                updated_meta["ontology_status"] = "imported_linkml"
                updated_meta["linkml_schema_id"] = result.schema_id
                updated_meta["linkml_imported_at"] = now.isoformat()
                if source_drive_file_id and source_drive_file_id.strip():
                    updated_meta.setdefault("drive_file_id", source_drive_file_id.strip())
                if tags and not updated_meta.get("tags"):
                    cleaned_tags = [str(t).strip() for t in tags if str(t).strip()]
                    if cleaned_tags:
                        updated_meta["tags"] = cleaned_tags
                self.db.upsert_document(
                    doc.model_copy(
                        update={
                            "metadata": updated_meta,
                            "updated_at": now,
                        }
                    )
                )

            doc_entities = [
                ent
                for ent in self.graph_store.list_entities()
                if result.document_id in ent.source_doc_ids
            ]
            embedded_entities = (
                self._embed_and_store_entities(doc_entities)
                if (has_ontology_change or document_restored)
                else 0
            )
            if has_ontology_change:
                self._refresh_constraint_evaluations()

            wiki_pages: list[str] = []
            should_compile_wiki = (
                compile_wiki
                and getattr(self.settings, "enable_wiki", True)
                and doc is not None
                and (has_ontology_change or document_restored)
                and not (is_placeholder_doc and not document_restored and not has_ontology_change)
            )
            if should_compile_wiki:
                source_page = self.wiki.compile_document(result.document_id)
                wiki_pages.append(source_page.slug)
                for ent in doc_entities:
                    ent_page = self.wiki.compile_entity(ent.id)
                    wiki_pages.append(ent_page.slug)
                self.wiki_store.rebuild_index()
                self.wiki_store.append_log(
                    "linkml_import",
                    (
                        f"Imported LinkML package '{result.schema_name}' for '{result.document_id}'"
                        f" ({result.entities_upserted} entities, {result.links_upserted} links,"
                        f" {result.rules_upserted} rules, {result.constraints_upserted}"
                        " constraints)."
                    ),
                    pages=wiki_pages,
                    actor="doc-tor/linkml-import",
                )

            payload: dict[str, Any] = {
                **result.model_dump(mode="json"),
                "document_restored": document_restored,
            }
            collector.log(
                "linkml_import",
                "info",
                (
                    f"Imported LinkML package '{result.schema_name}' into rev "
                    f"#{result.ontology_revision}: {len(result.domains)} domain(s), "
                    f"{result.object_types_upserted} object type(s), "
                    f"{result.interfaces_upserted} interface(s), "
                    f"{result.value_types_upserted} value type(s), "
                    f"{result.entities_upserted} entity(ies), {result.links_upserted} link(s), "
                    f"{result.rules_upserted} rule(s), {result.constraints_upserted} constraint(s)."
                ),
                {
                    **payload,
                    "embedded_entities": embedded_entities,
                    "wiki_pages_count": len(wiki_pages),
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
            )
            collector.finish(status="completed", summary=payload)
            return payload
        except Exception as exc:
            collector.log(
                "error",
                "error",
                f"LinkML import failed ({type(exc).__name__}): {exc}",
                {"error_type": type(exc).__name__, "error": str(exc)},
            )
            collector.finish(
                status="failed",
                summary={"error_type": type(exc).__name__, "error": str(exc)},
            )
            raise

