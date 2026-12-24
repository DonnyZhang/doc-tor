# doc-tor

A hybrid document knowledge base that can convert formats, parse, chunk, and index files of different formats, extract ontology entities and properties, add links and instances, and provide RAG-based retrieval and LLM Wiki functionality.

## Features

- **Pluggable Format Conversion & Ingestion**: Built-in converters for Markdown (with YAML frontmatter), TXT, HTML, JSON, and CSV. Optional extras add PDF (`pypdf`) and Office formats (`python-docx`, `python-pptx`, `openpyxl`).
- **Structure-Aware Parsing & Chunking**: Extracts heading hierarchies into sections, computes SHA-256 content hashes for deduplication, and splits long sections along paragraph/sentence boundaries with overlap.
- **Local-First Hybrid Storage & Retrieval**:
  - SQLite **FTS5** BM25 full-text search (with safe query escaping and CJK substring fallback).
  - Embedded **SQLite + NumPy** cosine vector store (plus optional `lancedb` adapter).
  - **Ontology Graph** persisted in SQLite and traversed via NetworkX.
  - **Reciprocal Rank Fusion (RRF)** blending full-text, vector, and graph channels.
- **Ontology Management & Extraction**: Default starter schema (`Concept`, `Person`, `Organization`, `Technology`, `Document`, `Event`), custom types, entity instances with properties/aliases, typed directed links, LLM JSON extraction, and deterministic offline heuristic extraction.
- **Grounded RAG & LLM Wiki**: Produces cited answers (`[1]`, `[2]`, ...) enriched with ontology entities, compiles cross-linked Obsidian-compatible Markdown Wiki pages (`sources/`, `entities/`, `concepts/`, `index.md`, `log.md`), and includes a Wiki linter.
- **FastAPI Backend + Typer CLI**: Run locally with zero API keys (offline fallbacks) or plug in any OpenAI-compatible endpoint (OpenAI, DeepSeek, Ollama, vLLM).

## Quickstart

```bash
# Install dependencies (including dev tools)
uv sync --dev

# Initialize a local knowledge base (.doc-tor/ by default)
uv run doc-tor init

# Ingest a file or directory
uv run doc-tor ingest README.md

# Search across full-text, vector, and graph channels
uv run doc-tor search "ontology" --mode hybrid

# Ask a grounded RAG question (optionally save to Wiki)
uv run doc-tor ask "What is doc-tor?" --save-to-wiki

# Manage ontology and Wiki
uv run doc-tor ontology types
uv run doc-tor ontology entities
uv run doc-tor wiki build
uv run doc-tor wiki lint

# Start the FastAPI server
uv run doc-tor serve --host 127.0.0.1 --port 8000
```

## Optional Extras

```bash
uv sync --extra pdf       # PDF support via pypdf
uv sync --extra office    # DOCX, PPTX, XLSX support
uv sync --extra lancedb   # Optional LanceDB vector backend
uv sync --extra all       # All optional extras
```

## Configuration

Copy `.env.example` to `.env` and adjust as needed. All variables use the `DOC_TOR_` prefix.

- In `auto` mode (default), `doc-tor` uses deterministic local hashing embeddings and heuristic RAG synthesis when no API key or custom `base_url` is set.
- To connect **OpenAI / DeepSeek / Ollama / vLLM**, set `DOC_TOR_LLM_BASE_URL`, `DOC_TOR_LLM_MODEL`, and (if required) `DOC_TOR_LLM_API_KEY`.

See [docs/architecture.md](docs/architecture.md) for module layout and extension points.

## Development

```bash
uv run ruff check src tests
uv run pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
