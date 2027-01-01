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
- **Grounded RAG & Governed LLM Wiki (`docs/`)**:
  - Produces cited answers (`[1]`, `[2]`, ...) enriched with ontology entities.
  - Stores the Obsidian-compatible Markdown LLM Wiki in `docs/` (`sources/`, `entities/`, `concepts/`, `schema.md`, `index.md`, `log.md`) so knowledge stays version-controlled alongside code.
  - Enforces 21 Lint rules across **Provenance** (防出处混乱), **Freshness/Sync** (防更新不及时), and **Change Tracking** (防缺少变更跟踪), plus `doc-tor wiki stamp` for stamping manual edits.
- **FastAPI Backend + Typer CLI**: Run locally with zero API keys (offline fallbacks) or plug in any OpenAI-compatible endpoint (OpenAI, DeepSeek, Ollama, vLLM).

## LLM Wiki (`docs/`)

The repository's `docs/` directory serves as the default LLM Wiki (`DOC_TOR_WIKI_DIR=docs`):

- [docs/index.md](docs/index.md) — Auto-compiled index of sources, entities, concepts, and operations
- [docs/schema.md](docs/schema.md) — Governance contract, frontmatter schema, and all 21 Lint rules
- [docs/log.md](docs/log.md) — Append-only activity log (`init`, `ingest`, `compile`, `rag_note`, `stamp`, `delete_document`)
- [docs/concepts/architecture.md](docs/concepts/architecture.md) — Architecture concept page backed by source file SHA-256 hashes

```bash
# Lint the Wiki across structure, provenance, freshness, and change tracking
uv run doc-tor wiki lint --strict

# Filter Lint by category: structure | provenance | freshness | change_tracking
uv run doc-tor wiki lint --category provenance

# Stamp a manually edited page (updates revision, body_hash, changelog, and log.md)
uv run doc-tor wiki stamp concepts/architecture --note "Update module diagram" --actor "your-name"
```

## Quickstart

```bash
# Install dependencies (including dev tools)
uv sync --dev

# Initialize local database (.doc-tor/) and LLM Wiki (docs/)
uv run doc-tor init

# Ingest a file or directory (docs/ and .doc-tor/ are automatically skipped)
uv run doc-tor ingest README.md

# Ingest a web URL via Jina Reader (also available as POST /api/v1/documents/ingest-url)
uv run doc-tor ingest-url https://example.com

# Search across full-text, vector, and graph channels
uv run doc-tor search "ontology" --mode hybrid

# Ask a grounded RAG question (optionally save to docs/concepts/)
uv run doc-tor ask "What is doc-tor?" --save-to-wiki

# Manage ontology and Wiki
uv run doc-tor ontology types
uv run doc-tor ontology entities
uv run doc-tor wiki build
uv run doc-tor wiki lint --strict

# List built-in free-tier & local LLM/embedding/reranker presets
uv run doc-tor presets

# Start the FastAPI server
uv run doc-tor serve --host 127.0.0.1 --port 8000
```

## Optional Extras

```bash
uv sync --extra pdf         # PDF support via pypdf
uv sync --extra office      # DOCX, PPTX, XLSX support
uv sync --extra markitdown  # Universal conversion via Microsoft MarkItDown
uv sync --extra lancedb     # Optional LanceDB vector backend
uv sync --extra all         # All optional extras
```

## Configuration

Copy `.env.example` to `.env` and adjust as needed. All variables use the `DOC_TOR_` prefix.

- `DOC_TOR_WIKI_DIR=docs` (default): version-controlled LLM Wiki location. Passing a custom `--data-dir <dir>` without `--wiki-dir` automatically isolates the Wiki under `<dir>/docs`.
- `DOC_TOR_WIKI_STALE_DAYS=30`: staleness TTL threshold for `SYNC006`.
- `DOC_TOR_PREFER_MARKITDOWN=false`: when `true` and the `markitdown` extra is installed, routes binary documents (PDF/DOCX/PPTX/XLSX) through MarkItDown instead of individual optional converters.
- `DOC_TOR_JINA_READER_BASE_URL=https://r.jina.ai`, `DOC_TOR_JINA_API_KEY`, `DOC_TOR_JINA_TIMEOUT=30.0`: configure Jina Reader for URL ingestion (`doc-tor ingest-url` and `POST /api/v1/documents/ingest-url`).
- `DOC_TOR_LLM_PRESET`: free-tier or local OpenAI-compatible preset (`gemini`, `openrouter`, `groq`, `cloudflare`, `siliconflow`, `ollama`, `lmstudio`). Run `doc-tor presets` (or `GET /api/v1/presets`) to view defaults and notes. Explicit `DOC_TOR_LLM_BASE_URL` / `DOC_TOR_LLM_MODEL` override preset values. (GitHub Models is intentionally excluded since it shut down on 2026-07-30.)
- `DOC_TOR_RERANKER_PROVIDER` (`none | auto | http | lexical`), `DOC_TOR_RERANKER_BASE_URL`, `DOC_TOR_RERANKER_API_KEY`, `DOC_TOR_RERANKER_MODEL`, `DOC_TOR_RERANKER_TIMEOUT`: optional reranking stage after hybrid RRF fusion (supports Jina AI, SiliconFlow, and Cohere-compatible `/rerank` endpoints, plus deterministic offline `lexical` mode). Toggle per request via `--rerank/--no-rerank` or `"rerank": false` in `POST /api/v1/search`.
- In `auto` mode (default), `doc-tor` uses deterministic local hashing embeddings and heuristic RAG synthesis when no API key or custom `base_url` is set.
- To connect **OpenAI / DeepSeek / Ollama / vLLM**, set `DOC_TOR_LLM_BASE_URL`, `DOC_TOR_LLM_MODEL`, and (if required) `DOC_TOR_LLM_API_KEY`.

## Publishing the Wiki (Quartz v4.5.2 + GitHub Pages)

The repository includes a GitHub Actions workflow ([`.github/workflows/pages.yml`](.github/workflows/pages.yml)) and Quartz config (`quartz/quartz.config.ts`, `quartz/quartz.layout.ts`, pinned to Quartz `v4.5.2`) to publish `docs/` with search, explorer, backlinks, and an interactive graph view. Enable **Settings → Pages → Source: GitHub Actions** to deploy automatically on pushes to `main`.

## Development

本项目已停用 GitHub Actions 的 `push` / `pull_request` 自动触发（[`.github/workflows/ci.yml`](.github/workflows/ci.yml) 仅保留 `workflow_dispatch` 手动触发），默认使用本地资源完成持续集成校验：

```powershell
# 启用仓库内 Git pre-push 钩子（每次执行 git push 前自动运行本地 CI）
git config core.hooksPath .githooks

# 手动运行完整本地 CI（含后端检查、测试、Wiki 检查及前端类型检查与构建）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/ci.ps1

# 使用本地已安装依赖快速运行
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/ci.ps1 -SkipInstall
```

如遇紧急情况需跳过推送前校验，可在单次推送时设置 `SKIP_LOCAL_CI=1`。

## License

MIT — see [LICENSE](LICENSE).
