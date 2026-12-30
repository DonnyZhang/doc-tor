---
title: Architecture
type: concept
created_at: '2026-12-24T16:38:35.132902+00:00'
updated_at: '2026-12-30T13:45:28.671411+00:00'
revision: 22
body_hash: 1badf12cd6009355
updated_by: manual
origin: manual
sources:
- path: pyproject.toml
  content_hash: 545bf0e431f3b9df4937f07ea15f1a1ef5bc6beb15e4ff7a67748f6074f39c90
- path: src/doc_tor/pipeline.py
  content_hash: a24efaec15e9c5c775f57e46e2307602f270829809cdd9e545a2e0659375a8ff
- path: src/doc_tor/wiki/linter.py
  content_hash: 6a2182b965153054343ebfbfa7a8b07e3dcc4670b6bae0518d90e5aaab3b827d
changelog:
- rev: 3
  at: '2026-12-24T17:19:58.026413+00:00'
  by: doc-tor
  note: Add pluggable reranker, LLM/embedding presets, and Quartz 5 Pages workflow
  body_hash: 928fd60772d6a869
- rev: 4
  at: '2026-12-25T01:58:26.167700+00:00'
  by: doc-tor
  note: Add source_path upsert, Wiki delete sync, reindex_vectors, and doctor diagnostics
  body_hash: 928fd60772d6a869
- rev: 5
  at: '2026-12-25T02:01:14.308334+00:00'
  by: doc-tor
  note: Fix reindex batching, wikilink exact match, and empty reindex metadata
  body_hash: 928fd60772d6a869
- rev: 6
  at: '2026-12-25T05:06:42.395719+00:00'
  by: doc-tor
  note: Add per-document processing logs (schema v4) with ontology element and instance
    extraction tracing
  body_hash: 928fd60772d6a869
- rev: 7
  at: '2026-12-25T05:07:08.848353+00:00'
  by: doc-tor
  note: Refresh pipeline.py hash after line wrap
  body_hash: 928fd60772d6a869
- rev: 8
  at: '2026-12-28T15:57:05.206552+00:00'
  by: manual
  note: Add Python Code Ontology Engine (schema v5, MultiDiGraph, AST analyzer/reasoner/recomposer)
    and Google Drive sync
  body_hash: 7289b0fe68d10251
- rev: 9
  at: '2026-12-28T16:30:26.424586+00:00'
  by: manual
  note: Add GitHub public code fallback, AST local/factory call resolution, USES_TYPE
    closure, standalone import rewriting, and 4-step CodeOntologyVerifier
  body_hash: 7289b0fe68d10251
- rev: 10
  at: '2026-12-28T16:51:04.606492+00:00'
  by: manual
  note: 'Add DocumentOntologyDissector (schema v6: entity properties, link states,
    rules, constraints) and doc-tor dissect CLI/API'
  body_hash: 7289b0fe68d10251
- rev: 11
  at: '2026-12-28T16:57:17.962732+00:00'
  by: manual
  note: Document schema v6 (DocumentOntologyDissector, ontology_rules, ontology_constraints,
    stateful links)
  body_hash: b9b2fa5ffc40a1f2
- rev: 12
  at: '2026-12-28T17:40:13.239942+00:00'
  by: manual
  note: Add ConstraintEvaluator compliance scoring, unit-aware safety margin calculation,
    red-line alerts, and doc-tor evaluate CLI/API
  body_hash: b9b2fa5ffc40a1f2
- rev: 13
  at: '2026-12-28T18:00:36.064760+00:00'
  by: manual
  note: Add OntologyDiffEngine (doc-tor diff, /api/v1/ontology/diff) and Web UI dissection/compliance/diff
    views
  body_hash: b9b2fa5ffc40a1f2
- rev: 14
  at: '2026-12-28T23:51:21.497126+00:00'
  by: manual
  note: Add universal LinkML ontology modeling and typed data instance export
  body_hash: b9b2fa5ffc40a1f2
- rev: 15
  at: '2026-12-29T15:28:11.349787+00:00'
  by: manual
  note: Reposition doc-tor as Palantir-style Dynamic Document Ontology Engine (v7
    schema, REST v2 Query DSL, MCP, Fluent 2 Workbench)
  body_hash: b9b2fa5ffc40a1f2
- rev: 16
  at: '2026-12-29T15:38:28.418031+00:00'
  by: manual
  note: Sync pyproject.toml bump for v0.2.0 release
  body_hash: b9b2fa5ffc40a1f2
- rev: 17
  at: '2026-12-29T16:13:59.292105+00:00'
  by: manual
  note: 'v0.2.1: fix conditional trigger constraint extraction, mobile DataList vertical
    stack, clean UI headers, add MCP Agent integration guide'
  body_hash: b9b2fa5ffc40a1f2
- rev: 18
  at: '2026-12-29T18:37:37.537965+00:00'
  by: manual
  note: 'v0.3.0: dynamic multi-period ontology facts, unsupervised domain clustering,
    hybrid SQL query, ObjectSet pipeline, Kinetic What-If simulation & MCP Streamable
    HTTP'
  body_hash: 78835ae02b4130d0
- rev: 19
  at: '2026-12-30T00:12:26.891380+00:00'
  by: manual
  note: 'v0.4.0: Google Drive watched folder discovery, 6-state sync inbox, automated
    batch & background ontology processing'
  body_hash: 1badf12cd6009355
- rev: 20
  at: '2026-12-30T02:17:03.421121+00:00'
  by: manual
  note: 'v0.4.1: fix gdrive CLI Google Workspace export flags and self-heal legacy
    entity_links columns'
  body_hash: 1badf12cd6009355
- rev: 21
  at: '2026-12-30T07:28:09.942163+00:00'
  by: manual
  note: 'v0.4.2: full web UI user-operation E2E audit fixes across Ask, Documents,
    Wiki, Doctor, Docs, Ontology, and mobile'
  body_hash: 1badf12cd6009355
- rev: 22
  at: '2026-12-30T13:45:28.671411+00:00'
  by: manual
  note: 'v0.5.0: Google Sign-In, first-time Google Drive storage onboarding, and Google
    Drive REST API v3 persistent upload storage'
  body_hash: 1badf12cd6009355
---

# Architecture

`doc-tor` is organized as a modular, local-first Python package under `src/doc_tor/` with a single `KnowledgeBase` facade coordinating ingestion, hybrid indexing, ontology management, RAG retrieval, and the governed LLM Wiki in `docs/`.

See [[schema|LLM Wiki Governance & Lint Schema]] for directory layout, metadata contracts, and the 21 Lint rules protecting provenance, freshness, and change tracking.

## Module Overview

```mermaid
flowchart TD
    CLI["CLI (Typer)<br/>doc_tor.cli.main"] --> KB["KnowledgeBase Facade<br/>doc_tor.pipeline"]
    API["REST API (FastAPI)<br/>doc_tor.api"] --> KB

    KB --> ING["Ingestion Pipeline<br/>converter -> parser -> chunker"]
    KB --> GSYNC["Google Drive Sync<br/>DriveSyncService + Providers"]
    KB --> CODE["Python Code Ontology<br/>AST analyzer, reasoner, recomposer"]
    KB --> ONT["Ontology Manager<br/>schema & extractor"]
    KB --> RET["Hybrid Retriever & RAG<br/>RRF + citations"]
    KB --> WIKI["LLM Wiki (docs/)<br/>WikiStore, WikiCompiler, WikiLinter"]

    ING --> DB["SQLite Database (v9)<br/>docs, drive_sync, facts, domains, rules"]
    GSYNC --> DB
    GSYNC --> ING
    ING --> FTS["SQLite FTS5<br/>chunks_fts + entities_fts"]
    ING --> VEC["VectorStore<br/>chunk_vectors + entity_vectors"]
    ONT --> GRAPH["OntologyGraphStore<br/>PropertyFact ledger + MultiDiGraph"]
    CODE --> DB
    CODE --> GRAPH
    CODE --> RET
    CODE --> DRIVE["GoogleDriveCodeStore<br/>repo archives & DB snapshots"]

    RET --> FTS
    RET --> VEC
    RET --> GRAPH
    RET --> LLM["LLM / Embedding Providers<br/>OpenAI-compat or Local fallback"]
    ONT --> LLM
    WIKI --> GRAPH
    WIKI --> DB
```

## Key Subsystems

- **`doc_tor.config`**: `Settings` via `pydantic-settings` (`DOC_TOR_*` env vars), defaulting `wiki_dir` to `docs/` and supporting `DOC_TOR_DRIVE_*` watched folder sync configuration.
- **`doc_tor.models`**: Pydantic v2 domain models (`Document`, `Chunk`, `DriveWatchConfig`, `DriveSyncItem`, `DriveSyncJob`, `BusinessDomain`, `OntologyType`, `LinkTypeDefinition`, `PropertyFact`, `EntityInstance` with `canonical_key`/`scope`, stateful `RelationLink` + `LinkStatus` + `source_doc_id`, `OntologyRule`, `OntologyConstraint`, `OntologyEvolutionEvent`, `DocumentDissection`, `RetrievalHit`/`Citation`, `RAGResponse`, `WikiPage`, `WikiLintCategory`, `WikiLintIssue`).
- **`doc_tor.drive`**:
  - `DriveSyncService` coordinates watched Google Drive folders, connection testing, recursive discovery, a 6-state inbox diff engine (`pending_new`, `pending_updated`, `processed`, `ignored`, `failed`, `missing_remote`), synchronous/background batch auto-processing (`gdrive://<watch_id>/<remote_file_id>` stable in-place document & ontology updates), remote deletion retraction, and a daemon background polling scheduler.
- **`doc_tor.ingestion`**:
  - `ConverterRegistry` maps extensions to `FormatConverter` implementations returning `(canonical_markdown, metadata)`.
  - `DocumentParser` extracts heading hierarchy (`Section`) and SHA-256 `content_hash`.
  - `HeadingAwareChunker` splits long sections with overlap while preserving `heading_path`.
- **`doc_tor.storage`**:
  - `Database` manages SQLite (schema v9) with WAL mode, `PRAGMA foreign_keys = ON`, `drive_watch_configs`/`drive_sync_items`/`drive_sync_jobs`, `entity_property_facts` multi-period provenance ledger, `entities_fts` & `entity_vectors` hybrid entity indexes, `ontology_domains`/`ontology_link_types`/`ontology_evolution_events`, `constraint_evaluations` cache, and WAL-safe `backup_to()`.
  - `drive_providers.py` provides `GoogleDriveRestProvider` (Drive REST API v3 over `httpx` with OAuth2 token/refresh, RS256 Service Account JWT, Shared Drives, and native Google Docs/Sheets/Slides export), `LocalMirrorDriveProvider` (Drive Desktop / rclone synced folders), and `GDriveCliFolderProvider`.
  - `SQLiteFTSIndex` provides BM25 search with CJK unigram/bigram segmentation, camelCase/snake_case code identifier splitting, safe FTS5 quoting, and a parameterized `LIKE` fallback.
  - `SQLiteVectorStore` stores `float32` BLOBs and runs vectorized NumPy cosine similarity; `LanceDBVectorStore` provides an optional drop-in backend.
  - `OntologyGraphStore` persists evolving `BusinessDomain`s, `OntologyType`s, `LinkTypeDefinition`s, multi-period `PropertyFact`s (rematerializing latest period values while supporting exact document retraction and orphan entity/link garbage collection), SQL-pushdown numeric/text fact queries, and a NetworkX `MultiDiGraph`.
  - `GoogleDriveCodeStore` archives clean repository tarballs and syncs atomic SQLite + ontology JSON snapshots to Google Drive.
- **`doc_tor.code`**:
  - `schema.py`: Code Ontology types (`Repository`, `CodeModule`, `CodeClass`, `CodeFunction`, `CodeMethod`, `DataSchema`, `ApiEndpoint`, `ExternalDep`, `Capability`) and bilingual capability classification rules.
  - `PythonCodeAnalyzer`: Pure-Python `ast` + `tomllib` two-pass analyzer extracting symbols, cross-file `IMPORTS`/`INHERITS`/`CALLS`/`USES_TYPE`/`EXPOSES`/`USES_DEP`/`TESTED_BY`/`PROVIDES_CAPABILITY` edges, transparent maturity scores, and AST-aligned code chunks.
  - `CodeReasoner`: Semantic + capability `locate`, directed `trace_call_chain`, reverse `impact_analysis`, topological `dependency_closure`, and `architecture_insights`.
  - `CodeRecomposer` & `CodeOntologyVerifier`: Selects mature building blocks (with GitHub public code fallback), rewrites internal imports into a standalone runnable Python package, and runs the 4-step iterative verification loop (`query -> reason -> recompose -> improve`).
- **`doc_tor.llm`**:
  - `OpenAICompatibleLLM` / `OpenAICompatibleEmbedding` work with OpenAI, DeepSeek, Ollama, and vLLM.
  - `HashingEmbeddingProvider` and `HeuristicLLMProvider` run completely offline with zero external dependencies.
- **`doc_tor.ontology` & `doc_tor.mcp`**:
  - `schema.py` & `dissector.py`: 12 fine-grained Palantir `OntologyType`s (`Organization`, `Regulation`, `Service`, `DataStore`, `FinancialReport`, `Product`, etc.), primary business subject & reporting period (`effective_period`/`as_of`) grounding, strict slot hygiene, 6-state links, business rules, and constraints.
  - `resolution.py`: 4-tier cross-document entity resolution (1,983-char CJK Traditional-to-Simplified folding, PDF whitespace normalization, corporate suffix stemming, n-gram & vector cosine matching with numeric/period non-collision guards) and duplicate merge governance.
  - `evolution.py`: Dynamic `BusinessDomain`, `ObjectType`, and `LinkType` evolution, dead-slot/empty-domain pruning on document update/delete, and unsupervised semantic domain clustering (`auto_cluster`).
  - `query.py`, `kinetic.py`, & `linkml.py`: Unified Palantir OSDK v2-style Query Engine with SQL index pushdown, 4-channel Hybrid RRF entity search, multi-period timelines, `ontology_revision` snapshot cursor pagination (`page_token`), chained `ObjectSet` algebraic pipelines, in-memory Kinetic What-If guardrail simulation (`simulate_change`), LinkML schema/instance export, and MCP 2025-03-26 Streamable HTTP / stdio server exposing 16 standard tools (13 ontology + 3 Google Drive sync tools) and 4 resources (`drive://inbox`).
- **`doc_tor.retrieval`**:
  - `HybridRetriever` fuses `fulltext`, `vector`, and `graph` channels via Reciprocal Rank Fusion (`k = 60`) while preserving code provenance (`location`).
  - `RAGEngine` synthesizes cited responses with ontology entity context.
- **`doc_tor.wiki`**:
  - `WikiStore` writes Obsidian-compatible Markdown files in `docs/` with YAML frontmatter, Unicode/CJK-safe slugs, `body_hash`, `revision`, `changelog`, `schema.md`, `index.md`, and append-only `log.md`.
  - `WikiCompiler` compiles source/entity pages and RAG concept notes with structured `sources` provenance.
  - `WikiLinter` enforces 21 governance rules across `structure`, `provenance`, `freshness`, and `change_tracking`.

## Extension Points

### Adding a Custom Format Converter

Implement the `FormatConverter` protocol and register it on `ConverterRegistry`:

```python
from doc_tor.ingestion import ConverterRegistry
from doc_tor.models import DocumentFormat

class CustomConverter:
    supported_formats = (DocumentFormat.TEXT,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict]:
        return data.decode("utf-8"), {"custom": True}

registry = ConverterRegistry()
registry.register(CustomConverter())
```

### Swapping the Vector Backend

Set `DOC_TOR_VECTOR_BACKEND=lancedb` (after `uv sync --extra lancedb`) or pass any `VectorStore` implementation directly to `KnowledgeBase(vector_store=...)`.

### Configuring OpenAI / DeepSeek / Ollama

```bash
export DOC_TOR_LLM_BASE_URL=http://localhost:11434/v1
export DOC_TOR_LLM_MODEL=qwen2.5:7b
export DOC_TOR_EMBEDDING_BASE_URL=http://localhost:11434/v1
export DOC_TOR_EMBEDDING_MODEL=nomic-embed-text
```

## Provenance Sources

- `pyproject.toml`
- `src/doc_tor/pipeline.py`
- `src/doc_tor/wiki/linter.py`
