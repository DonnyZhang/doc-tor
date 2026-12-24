---
title: LLM Wiki Governance & Lint Schema
type: schema
created_at: '2026-12-24T16:38:35.127128+00:00'
updated_at: '2026-12-24T16:38:35.127128+00:00'
revision: 1
body_hash: af5f7ff71763cd60
updated_by: doc-tor
version: 1
changelog:
- rev: 1
  at: '2026-12-24T16:38:35.127128+00:00'
  by: doc-tor
  note: Initialize LLM Wiki governance and lint schema.
  body_hash: af5f7ff71763cd60
---

# LLM Wiki Governance & Lint Schema

本文件定义 `docs/` LLM Wiki 的目录规范、元数据契约、治理规则与 Lint 检查清单，用于避免：

- **出处混乱（Provenance）**：无来源、失效引用、正文引用编号与出处列表不一致、重复绑定。
- **更新不及时（Freshness / Sync）**：上游文档或代码哈希变化未同步、索引过期、页面超期未复核。
- **缺少变更跟踪（Change Tracking）**：直接改写正文未更新版本号与哈希、缺少变更记录或活动日志。

## 目录结构

| 路径 | 页面类型 (`type`) | 说明 |
| --- | --- | --- |
| `docs/index.md` | `index` | Wiki 总索引（由 `WikiStore.rebuild_index()` 维护） |
| `docs/schema.md` | `schema` | 本治理规范与 Lint 规则契约 |
| `docs/log.md` | `log` | 只追加活动日志（不使用 `[[wikilink]]`，避免删除历史页面产生断链） |
| `docs/sources/*.md` | `source` | 与知识库文档 1:1 对应的来源摘要页 |
| `docs/entities/*.md` | `entity` | 与本体图谱实体对应的实体百科页 |
| `docs/concepts/*.md` | `concept` | 手工维护或由 RAG 问答沉淀的概念与架构文档 |

## Frontmatter 契约

除 `log` 页面外，所有页面均由 `WikiStore` 自动维护以下变更跟踪字段：

- `title`：页面标题
- `type`：`index` / `schema` / `log` / `source` / `entity` / `concept`
- `created_at`：首次创建 ISO-8601 UTC 时间戳
- `updated_at`：最近一次变更 ISO-8601 UTC 时间戳
- `revision`：从 `1` 开始单调递增的整数版本号
- `body_hash`：归一化正文 SHA-256 前 16 位指纹
- `updated_by`：最近变更执行者（如 `doc-tor/compiler`、`doc-tor/rag`、`manual`）
- `changelog`：最近 20 条变更记录（`rev`、`at`、`by`、`note`、`body_hash`）

### 出处字段约定

- `source` 页：`origin: ingested`、`doc_id`、`source_ref`、`format`、`content_hash`
- `entity` 页：`origin: compiled | manual`、`entity_id`、`entity_type`、`sources`
- `concept` 页：`origin: manual | rag`、`sources`（含 `slug`/`path`/`doc_id` 与 `content_hash`）

## 日常维护工作流

1. 自动编译变更：`doc-tor wiki build`
2. 手工修改任意页面后盖章登记变更：
   `doc-tor wiki stamp <slug> --note "更新说明" --actor "your-name"`
3. 批量修复并刷新哈希：`doc-tor wiki stamp --all --note "sync hashes"`
4. 运行治理检查：`doc-tor wiki lint --strict`
5. 按类别检查：`doc-tor wiki lint --category provenance`

## Lint 规则清单

### Structure (`structure`)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `STRUCT001` | `missing_frontmatter` | error | 缺少 `title` / `type` 或 `type` 非法 |
| `STRUCT002` | `broken_link` | error | 正文 `[[wikilink]]` 指向不存在的页面 |
| `STRUCT003` | `orphan_page` | warning | `source`/`entity` 无入链，或 `concept` 无入链且无出链 |

### Provenance (`provenance` — 防出处混乱)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `PROV001` | `missing_provenance` | error | 缺少必填来源声明（`doc_id`/`source_ref`/`sources`） |
| `PROV002` | `unverified_source_ref` | error | `sources` 中的 `slug`/`path`/`doc_id` 无法核验 |
| `PROV003` | `missing_source_hash` | warning | `source` 页或 `sources` 条目缺少 `content_hash` |
| `PROV004` | `unmatched_inline_citation` | error | 正文引用 `[n]` 越界或 RAG 页缺少引用列表 |
| `PROV005` | `provenance_link_mismatch` | warning | `sources` 声明与正文来源 wikilink 不一致 |
| `PROV006` | `duplicate_source_binding` | error | 多个 `source` 页重复绑定同一 `doc_id` |

### Freshness / Sync (`freshness` — 防更新不及时)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `SYNC001` | `stale_source_hash` | error | 上游文档或本地文件哈希已变，页面未同步 |
| `SYNC002` | `uncompiled_record` | warning | 数据库中存在未编译为 Wiki 的文档或实体 |
| `SYNC003` | `outdated_entity_page` | warning | 本体实体更新时间晚于 `entity` 页面 |
| `SYNC004` | `orphaned_source_page` | warning | 来源文档已删除，但 `source` 页面仍保留 |
| `SYNC005` | `index_out_of_sync` | warning | `index.md` 缺失或未收录全部内容页面 |
| `SYNC006` | `stale_page_ttl` | warning | 内容页超过 `DOC_TOR_WIKI_STALE_DAYS`（默认30天） |
| `SYNC007` | `older_than_upstream` | warning | 实体/概念页更新时间早于引用的上游 `source` 页 |

### Change Tracking (`change_tracking` — 防缺少变更跟踪)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `CHG001` | `missing_change_tracking` | error | 缺少时间/版本/`body_hash`/`changelog` 字段 |
| `CHG002` | `untracked_body_modification` | error | 正文与 `body_hash` 不一致（未登记改动） |
| `CHG003` | `invalid_changelog_sequence` | warning | 时间戳倒序或 `changelog` 版本未递增 |
| `CHG004` | `missing_activity_log` | error | `log.md` 缺失或无活动记录 |
| `CHG005` | `unlogged_page_change` | warning | 内容页未在 `log.md` 留下活动记录 |

返回索引：[[index|Knowledge Base Wiki]]
