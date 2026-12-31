"""KnowledgeBase facade wiring ingestion, storage, ontology, RAG, and LLM Wiki."""

from __future__ import annotations

import importlib.util
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from doc_tor.code import (
    CodeOntologyVerifier,
    CodeReasoner,
    CodeRecomposer,
    GitHubCodeSearcher,
    PythonCodeAnalyzer,
)
from doc_tor.config import Settings
from doc_tor.ingestion.chunker import HeadingAwareChunker
from doc_tor.ingestion.converter import EXTENSION_TO_FORMAT, ConverterRegistry
from doc_tor.ingestion.parser import DocumentParser
from doc_tor.ingestion.url_loader import JinaReaderClient
from doc_tor.llm import (
    EmbeddingProvider,
    LLMProvider,
    RequestScopedLLM,
    create_embedding_provider,
    create_llm_provider,
    is_byok_active,
    unwrap_llm,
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
from doc_tor.ontology.linkml import LinkMLBuildResult, LinkMLSchemaBuilder
from doc_tor.ontology.linkml_importer import LinkMLImporter
from doc_tor.ontology.manager import OntologyManager
from doc_tor.ontology.query import OntologyQueryService
from doc_tor.processing_log import ProcessingLogCollector, cap_log_items
from doc_tor.retrieval.hybrid import HybridRetriever
from doc_tor.retrieval.rag import RAGEngine
from doc_tor.retrieval.reranker import Reranker, create_reranker
from doc_tor.storage.database import Database
from doc_tor.storage.fts import SQLiteFTSIndex
from doc_tor.storage.gdrive import GoogleDriveCodeStore
from doc_tor.storage.graph import OntologyGraphStore
from doc_tor.storage.vector import LanceDBVectorStore, SQLiteVectorStore, VectorStore
from doc_tor.wiki.compiler import WikiCompiler
from doc_tor.wiki.store import WikiStore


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

        self.llm = RequestScopedLLM(llm or create_llm_provider(self.settings))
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
        self.code_analyzer = PythonCodeAnalyzer()
        self.code_reasoner = CodeReasoner(
            db=self.db,
            graph_store=self.graph_store,
            retriever=self.retriever,
        )
        self.code_recomposer = CodeRecomposer(
            db=self.db,
            graph_store=self.graph_store,
            reasoner=self.code_reasoner,
            llm=self.llm,
        )
        self.github_searcher = GitHubCodeSearcher()
        self.code_verifier = CodeOntologyVerifier(
            reasoner=self.code_reasoner,
            recomposer=self.code_recomposer,
            github_searcher=self.github_searcher,
        )
        self.drive_store = GoogleDriveCodeStore()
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
        report = ConstraintEvaluator().evaluate(
            scope="knowledge_base",
            title="Knowledge Base",
            entities=self.graph_store.list_entities(),
            constraints=constraints,
            links=self.graph_store.list_links(),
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
        llm_provider = type(unwrap_llm(self.llm)).__name__
        llm_model = str(getattr(self.llm, "model", self.settings.llm_model))
        return {
            **res,
            "reextracted_docs": reextracted_docs,
            "llm_provider": llm_provider,
            "llm_model": llm_model,
            "llm_source": "byok" if is_byok_active() else "server",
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
                "llm_provider": type(unwrap_llm(self.llm)).__name__,
                "llm_preset": self.settings.llm_preset,
                "llm_model": str(getattr(self.llm, "model", self.settings.llm_model))
                or self.settings.llm_model,
                "llm_source": "byok" if is_byok_active() else "server",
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

    # -- Python Code Ontology, Reasoning, Recomposition & Google Drive Sync --

    def ingest_python_repo(
        self,
        repo_path: Path,
        *,
        repo_name: str | None = None,
        include_tests: bool = True,
        push_to_drive: bool = False,
    ) -> dict[str, Any]:
        """Analyze a Python repository via AST, index AST chunks, and persist Code Ontology."""
        root = Path(repo_path).resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Repository directory not found: {root}")

        resolved_name = (repo_name or root.name).strip()
        collector = ProcessingLogCollector(
            self.db,
            source_label=f"repo:{resolved_name}",
            trigger="code_ingest",
        )
        try:
            self.ontology.seed_code_types()

            t0 = time.monotonic()
            analysis = self.code_analyzer.analyze_repository(
                root,
                repo_name=resolved_name,
                include_tests=include_tests,
            )
            collector.log(
                "code_ast_analyze",
                "info",
                (
                    f"Analyzed Python repo '{analysis.repo_name}': "
                    f"{analysis.stats['source_modules']} source module(s), "
                    f"{analysis.stats['test_modules']} test module(s), "
                    f"{analysis.stats['entities']} ontology entity(ies), "
                    f"{analysis.stats['links']} relation link(s)."
                ),
                {
                    **analysis.stats,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
            )

            # Refresh repo-scoped ontology entities cleanly so re-ingestion stays idempotent
            t0 = time.monotonic()
            removed_old = self.graph_store.delete_entities_by_scope(analysis.repo_name)
            id_remap: dict[str, str] = {}
            for ent in analysis.entities:
                persisted = self.graph_store.upsert_entity(ent)
                id_remap[ent.id] = persisted.id

            stored_links = 0
            for link in analysis.links:
                src_id = id_remap.get(link.source_entity_id)
                tgt_id = id_remap.get(link.target_entity_id)
                if not src_id or not tgt_id or src_id == tgt_id:
                    continue
                self.graph_store.add_link(
                    link.model_copy(update={"source_entity_id": src_id, "target_entity_id": tgt_id})
                )
                stored_links += 1

            collector.log(
                "code_ontology_store",
                "info",
                (
                    f"Stored Code Ontology for '{analysis.repo_name}': "
                    f"{len(id_remap)} entities ({removed_old} stale removed), "
                    f"{stored_links} links."
                ),
                {
                    "entities": len(id_remap),
                    "stale_removed": removed_old,
                    "links": stored_links,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
            )

            # Index documents, AST chunks, identifier FTS5, and embeddings
            t0 = time.monotonic()
            all_chunks_count = 0
            actual_dim: int | None = None
            for doc in analysis.documents:
                self.db.upsert_document(doc)
                chunks = analysis.chunks_by_doc.get(doc.id, [])
                self.db.replace_chunks(doc.id, chunks)
                self.fts.index_chunks(doc, chunks)
                if chunks:
                    vectors = self.embedder.embed([c.content for c in chunks])
                    self.vector_store.upsert(chunks, vectors)
                    if actual_dim is None and vectors:
                        actual_dim = len(vectors[0])
                all_chunks_count += len(chunks)
            if actual_dim is not None:
                self._record_embedding_meta(actual_dim)

            collector.log(
                "code_index",
                "info",
                (
                    f"Indexed {len(analysis.documents)} Python source file(s) "
                    f"and {all_chunks_count} AST chunk(s) into SQLite FTS5 & VectorStore."
                ),
                {
                    "documents": len(analysis.documents),
                    "chunks": all_chunks_count,
                    "embedding_dim": actual_dim,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
            )

            result: dict[str, Any] = {
                **analysis.stats,
                "links_stored": stored_links,
                "run_id": collector.run_id,
            }
            if push_to_drive:
                drive_repo = self.drive_store.push_repository(root, repo_name=analysis.repo_name)
                drive_snap = self.drive_store.push_snapshot(
                    self.settings.db_path,
                    ontology_export=self.graph_store.export_graph_dict(scope=analysis.repo_name),
                )
                result["drive"] = {"repo": drive_repo, "snapshot": drive_snap}
                collector.log(
                    "drive_sync",
                    "info",
                    f"Synced repo '{analysis.repo_name}' & snapshots to Google Drive.",
                    {"repo_folder_url": drive_repo.get("repo_folder_url", "")},
                )

            collector.finish("completed", result)
            return result
        except Exception as exc:
            collector.log("error", "error", f"Code ingestion failed: {exc}")
            collector.finish("failed", {"error": str(exc)})
            raise

    def locate_code(
        self,
        query: str,
        *,
        repo: str | None = None,
        entity_type: str | None = None,
        capability: str | None = None,
        min_maturity: float = 0.0,
        top_k: int = 10,
    ) -> list[dict[str, Any]]:
        return self.code_reasoner.locate(
            query,
            repo=repo,
            entity_type=entity_type,
            capability=capability,
            min_maturity=min_maturity,
            top_k=top_k,
        )

    def trace_code(
        self,
        source: str,
        target: str,
        *,
        max_depth: int = 6,
        repo: str | None = None,
    ) -> dict[str, Any]:
        return self.code_reasoner.trace_call_chain(source, target, max_depth=max_depth, repo=repo)

    def code_impact(
        self,
        symbol: str,
        *,
        max_depth: int = 4,
        repo: str | None = None,
    ) -> dict[str, Any]:
        return self.code_reasoner.impact_analysis(symbol, max_depth=max_depth, repo=repo)

    def code_closure(
        self,
        entries: list[str],
        *,
        max_depth: int = 8,
        repo: str | None = None,
    ) -> dict[str, Any]:
        return self.code_reasoner.dependency_closure(entries, max_depth=max_depth, repo=repo)

    def code_insights(self, *, repo: str | None = None) -> dict[str, Any]:
        return self.code_reasoner.architecture_insights(repo=repo)

    def recompose_code(
        self,
        requirement: str,
        *,
        entry_fqns: list[str] | None = None,
        capabilities: list[str] | None = None,
        repo: str | None = None,
        target_package: str = "recomposed_app",
        min_maturity: float = 0.45,
        max_components: int = 5,
        write_to: Path | None = None,
    ) -> dict[str, Any]:
        return self.code_recomposer.recompose(
            requirement,
            entry_fqns=entry_fqns,
            capabilities=capabilities,
            repo=repo,
            target_package=target_package,
            min_maturity=min_maturity,
            max_components=max_components,
            write_to=write_to,
        )

    def push_repo_to_drive(
        self,
        repo_path: Path,
        *,
        repo_name: str | None = None,
        include_snapshot: bool = True,
    ) -> dict[str, Any]:
        """Archive clean repo source tarball and optional SQLite/ontology snapshot to Drive."""
        repo_res = self.drive_store.push_repository(repo_path, repo_name=repo_name)
        out: dict[str, Any] = {"repo": repo_res}
        if include_snapshot:
            out["snapshot"] = self.drive_store.push_snapshot(
                self.settings.db_path,
                ontology_export=self.graph_store.export_graph_dict(),
            )
        return out

    def pull_repo_from_drive(
        self,
        repo_name: str,
        dest_dir: Path,
        *,
        auto_ingest: bool = False,
    ) -> dict[str, Any]:
        """Download and unpack a repository from Google Drive, optionally ingesting it."""
        extracted = self.drive_store.pull_repository(repo_name, dest_dir)
        res: dict[str, Any] = {"repo_name": repo_name, "extracted_path": str(extracted)}
        if auto_ingest:
            res["ingest"] = self.ingest_python_repo(extracted, repo_name=repo_name)
        return res

    def locate_code_with_confidence(
        self,
        query: str,
        *,
        repo: str | None = None,
        entity_type: str | None = None,
        capability: str | None = None,
        min_maturity: float = 0.0,
        top_k: int = 10,
        include_methods: bool = True,
    ) -> dict[str, Any]:
        return self.code_reasoner.locate_with_confidence(
            query,
            repo=repo,
            entity_type=entity_type,
            capability=capability,
            min_maturity=min_maturity,
            top_k=top_k,
            include_methods=include_methods,
        )

    def search_github_code(
        self,
        query: str,
        *,
        language: str = "python",
        limit: int = 5,
    ) -> dict[str, Any]:
        """Search public GitHub repositories & Python files as a fallback for local misses."""
        return self.github_searcher.search(query, language=language, limit=limit)

    def ingest_github_repo(
        self,
        owner_repo: str,
        *,
        repo_name: str | None = None,
        include_tests: bool = True,
        push_to_drive: bool = False,
    ) -> dict[str, Any]:
        """Shallow-clone a public GitHub Python repository and index it into the Code Ontology."""
        target_name = (repo_name or owner_repo.strip().replace("/", "__")).strip()
        with tempfile.TemporaryDirectory(prefix="doctor-gh-") as tmpdir:
            cloned = self.github_searcher.shallow_clone(owner_repo, Path(tmpdir) / target_name)
            stats = self.ingest_python_repo(
                cloned,
                repo_name=target_name,
                include_tests=include_tests,
                push_to_drive=push_to_drive,
            )
            stats["github_repo"] = owner_repo
            return stats

    def verify_code_ontology(
        self,
        goal: str,
        *,
        repo: str | None = None,
        target_package: str = "verified_pkg",
        github_fallback: bool = True,
        min_maturity: float = 0.45,
        run_isolated_import: bool = True,
        write_to: Path | None = None,
    ) -> dict[str, Any]:
        """Run the 4-stage iterative Code Ontology verification loop."""
        return self.code_verifier.verify(
            goal,
            repo=repo,
            target_package=target_package,
            github_fallback=github_fallback,
            min_maturity=min_maturity,
            run_isolated_import=run_isolated_import,
            write_to=write_to,
        )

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
            if (lk.evidence_chunk_id and lk.evidence_chunk_id in doc_chunk_ids)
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
        return DocumentDissection(
            document_id=doc.id,
            title=doc.title,
            format=doc.format.value,
            entities=formatted_entities,
            links=formatted_links,
            rules=rules,
            constraints=constraints,
            summary={
                "entity_count": len(formatted_entities),
                "entities_with_properties": sum(1 for e in doc_entities if e.properties),
                "link_count": len(formatted_links),
                "link_status_counts": link_status_counts,
                "rule_count": len(rules),
                "constraint_count": len(constraints),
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

        if use_llm:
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

        dissection = self.get_document_dissection(document_id)
        if dissection is None:
            return None
        return LinkMLSchemaBuilder().build_from_dissection(dissection)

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
        extraction = ExtractionResult(
            entities=self.graph_store.list_entities(),
            links=self.graph_store.list_links(),
            rules=self.graph_store.list_rules(),
            constraints=self.graph_store.list_constraints(),
        )
        return LinkMLSchemaBuilder().build(
            title=title,
            source_id="knowledge_base",
            extraction=extraction,
        )

    def import_linkml_package(
        self,
        *,
        schema_yaml: str,
        data_yaml: str,
        document_id: str | None = None,
        document_title: str = "",
        source_url: str = "",
        source_markdown: str | None = None,
        source_type: str = "document",
        tags: list[str] | None = None,
        source_drive_file_id: str = "",
        compile_wiki: bool = True,
        trigger: str = "linkml_import",
    ) -> dict[str, Any]:
        """Validate and idempotently import a paired LinkML schema + data YAML package."""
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

