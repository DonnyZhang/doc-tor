---
title: Architecture
type: concept
created_at: '2026-12-24T16:38:35.132902+00:00'
updated_at: '2026-12-25T13:36:10.306907+00:00'
revision: 8
body_hash: 928fd60772d6a869
updated_by: doc-tor
origin: manual
sources:
- path: pyproject.toml
  content_hash: 8449f4a8eb76d93f95122c55b4990663f8bba3cf6ef2dab4bfe7dc534aafd25e
- path: src/doc_tor/pipeline.py
  content_hash: 50eeef9d823c8393cd4d9a4f96dae120d61f191d178ca32bcc533f1a51313cd2
- path: src/doc_tor/wiki/linter.py
  content_hash: 6a2182b965153054343ebfbfa7a8b07e3dcc4670b6bae0518d90e5aaab3b827d
changelog:
- rev: 1
  at: '2026-12-24T16:38:35.132902+00:00'
  by: doc-tor
  note: Migrate architecture documentation into governed docs/concepts/architecture.md.
  body_hash: 928fd60772d6a869
- rev: 2
  at: '2026-12-24T17:15:25.916175+00:00'
  by: doc-tor
  note: Add MarkItDown extra and Jina Reader URL ingestion
  body_hash: 928fd60772d6a869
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
  at: '2026-12-25T13:36:10.306907+00:00'
  by: doc-tor
  note: Remove dead _NoRerankRetriever and unify API/facade kb.ask path
  body_hash: 928fd60772d6a869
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
    KB --> ONT["Ontology Manager<br/>schema & extractor"]
    KB --> RET["Hybrid Retriever & RAG<br/>RRF + citations"]
    KB --> WIKI["LLM Wiki (docs/)<br/>WikiStore, WikiCompiler, WikiLinter"]

    ING --> DB["SQLite Database<br/>documents & chunks"]
    ING --> FTS["SQLite FTS5<br/>BM25 full-text"]
    ING --> VEC["VectorStore<br/>SQLite/NumPy or LanceDB"]
    ONT --> GRAPH["OntologyGraphStore<br/>SQLite + NetworkX"]

    RET --> FTS
    RET --> VEC
    RET --> GRAPH
    RET --> LLM["LLM / Embedding Providers<br/>OpenAI-compat or Local fallback"]
    ONT --> LLM
    WIKI --> GRAPH
    WIKI --> DB
```

## Key Subsystems

- **`doc_tor.config`**: `Settings` via `pydantic-settings` (`DOC_TOR_*` env vars), defaulting `wiki_dir` to `docs/`.
- **`doc_tor.models`**: Pydantic v2 domain models (`Document`, `Chunk`, `OntologyType`, `EntityInstance`, `RelationLink`, `RetrievalHit`, `RAGResponse`, `WikiPage`, `WikiLintCategory`, `WikiLintIssue`).
- **`doc_tor.ingestion`**:
  - `ConverterRegistry` maps extensions to `FormatConverter` implementations returning `(canonical_markdown, metadata)`.
  - `DocumentParser` extracts heading hierarchy (`Section`) and SHA-256 `content_hash`.
  - `HeadingAwareChunker` splits long sections with overlap while preserving `heading_path`.
- **`doc_tor.storage`**:
  - `Database` manages SQLite with WAL mode and `PRAGMA foreign_keys = ON`.
  - `SQLiteFTSIndex` provides BM25 search with safe FTS5 quoting and a parameterized `LIKE` fallback for unsegmented CJK substrings.
  - `SQLiteVectorStore` stores `float32` BLOBs and runs vectorized NumPy cosine similarity; `LanceDBVectorStore` provides an optional drop-in backend.
  - `OntologyGraphStore` persists schema types, merged entity instances, and typed directed links, building a NetworkX `DiGraph` for multi-hop neighbor traversal.
- **`doc_tor.llm`**:
  - `OpenAICompatibleLLM` / `OpenAICompatibleEmbedding` work with OpenAI, DeepSeek, Ollama, and vLLM.
  - `HashingEmbeddingProvider` and `HeuristicLLMProvider` run completely offline with zero external dependencies.
- **`doc_tor.ontology`**:
  - Starter schema in `schema.py`, dual-mode extractor in `extractor.py`, facade in `manager.py`.
- **`doc_tor.retrieval`**:
  - `HybridRetriever` fuses `fulltext`, `vector`, and `graph` channels via Reciprocal Rank Fusion (`k = 60`).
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
