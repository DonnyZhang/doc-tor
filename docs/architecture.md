# Architecture

`doc-tor` is organized as a modular, local-first Python package under `src/doc_tor/` with a single `KnowledgeBase` facade coordinating ingestion, hybrid indexing, ontology management, RAG retrieval, and LLM Wiki compilation.

## Module Overview

```mermaid
flowchart TD
    CLI["CLI (Typer)<br/>doc_tor.cli.main"] --> KB["KnowledgeBase Facade<br/>doc_tor.pipeline"]
    API["REST API (FastAPI)<br/>doc_tor.api"] --> KB

    KB --> ING["Ingestion Pipeline<br/>converter -> parser -> chunker"]
    KB --> ONT["Ontology Manager<br/>schema & extractor"]
    KB --> RET["Hybrid Retriever & RAG<br/>RRF + citations"]
    KB --> WIKI["LLM Wiki<br/>WikiStore & WikiCompiler"]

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

- **`doc_tor.config`**: `Settings` via `pydantic-settings` (`DOC_TOR_*` env vars).
- **`doc_tor.models`**: Pydantic v2 domain models (`Document`, `Chunk`, `OntologyType`, `EntityInstance`, `RelationLink`, `RetrievalHit`, `RAGResponse`, `WikiPage`, `WikiLintIssue`).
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
  - `WikiStore` writes Obsidian-compatible Markdown files with YAML frontmatter, Unicode/CJK-safe slugs, `index.md`, and append-only `log.md`.
  - `WikiCompiler` compiles source/entity pages, saves RAG concept notes, and lints for broken `[[wikilinks]]`, orphan pages, and missing frontmatter.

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
