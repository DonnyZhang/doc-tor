# doc-tor 离线 Agent 协同本体建模主设计方案（系统架构 + 外部 Agent 协议合集）

> **文档定位**：本文档将原先拆分的**两份设计方案**完整归类合并为一份主蓝图：
> - **第一部分（系统侧重构方案）**：`doc-tor` 自身的采集、Google Drive 平铺队列、`manifest.json` 乐观锁、延迟本体抽取、LinkML 成对包幂等导入、REST/MCP API 与 Fluent 2 前端改造。
> - **第二部分（外部离线 Agent 协议方案）**：直接交给外部离线 Agent 的文档剖析与建模手册，涵盖真实业务域命名规范、6 步本体抽取（实体/属性/关系/状态/动作规则/约束）、成对 `schema.linkml.yaml` + `data.yaml` 标准格式、并发写入与自检清单。

---

## 一、全局架构与端到端数据流

```mermaid
flowchart LR
    U["用户在 Android X App 分享文章"] --> C["doc-tor 采集端\n(PWA Share Target / Web / API)"]
    C -->|"1. 无登录抓取全文\n2. 写入 <doc_id>.md\n3. 乐观锁登记 pending\n(不调免费 LLM, 不污染本体库)"| D["Google Drive 绑定根目录（平铺无子目录）\n• manifest.json\n• AGENT_PROTOCOL.md\n• <doc_id>.md\n• <doc_id>.schema.linkml.yaml\n• <doc_id>.data.yaml"]
    D -->|"4. 外部 Agent 拉取 pending"| A["外部离线 Agent\n(按 AGENT_PROTOCOL.md 执行 6 步建模)"]
    A -->|"5. 写回成对 LinkML 包\n6. 乐观锁标记 completed"| D
    D -->|"7. doc-tor 扫描并导入 LinkML 结果\n(含重启自愈：按需从 Drive 恢复原文)"| I["doc-tor LinkML Importer\n(校验 + 幂等 Upsert + 演进版本)"]
    I --> KB["OntologyGraphStore & 实体/规则/约束库\n(OSDK v2 Query / MCP / Fluent Workbench)"]
```

### 核心设计决策（已与需求方全部敲定）
1. **交接介质**：通过用户绑定的 **Google Drive 根目录**双向交接，同时开放直接 HTTP/MCP 导入接口。
2. **平铺目录结构（不建子目录）**：所有原文、协议、清单与 LinkML 回传文件都在同一个 Drive 根目录平铺存放，由 `manifest.json` 统一索引；同时 `doc-tor` 的常规 Drive 扫描器自动跳过 `manifest.json`、`AGENT_PROTOCOL.md`、`*.schema.linkml.yaml`、`*.data.yaml`，避免被误识别为普通文档。
3. **无免费 LLM 污染原则**：采集端在「离线 Agent 队列模式」下只抓取全文并写入 Drive + `manifest.json`（`status: "pending"`），**不调用不稳定的免费 LLM，也不写入启发式脏实体**；待外部 Agent 回传 LinkML 后再正式入本体库。
4. **成对标准包回传**：`<doc_id>.schema.linkml.yaml`（元模型：Domains / ObjectTypes / Slots / Enums）+ `<doc_id>.data.yaml`（结构化实例数据：Entities / Stateful Links / Rules / Constraints / Property Facts）。
5. **幂等合并（Upsert）**：按 `doc_id` + 实体标准化名称/别名幂等合并：属性互补合并、关系边去重保留最新状态与证据、规则与约束按文档内名称去重合并，并记录不可变的 `OntologyEvolutionEvent` 演进版本事件。
6. **单文件并发安全（乐观锁 + 字段分工）**：写入 `manifest.json` 前校验 Google Drive `headRevisionId` / `modifiedTime`；发生冲突时自动重读最新版本并按 `doc_id` 合并重放，不互相覆盖。
7. **Cloud Run 临时盘自愈**：Cloud Run 修订版本重启后本地 SQLite 清空，但用户 Google Drive 里保留了 `manifest.json` + `<doc_id>.md` + LinkML 成对包；点击「扫描并导入 LinkML 结果」时，若本地尚无对应原文，自动从 Drive 恢复 `<doc_id>.md` 并完成本体导入。

---

## 二、第一部分：`doc-tor` 自身业务侧重构方案

### 2.1 核心模块改造清单

| 模块路径 | 职责与改动 |
| :--- | :--- |
| `src/doc_tor/ontology/linkml_importer.py` | 新增 `LinkMLImporter`：解析校验成对 `schema.linkml.yaml` + `data.yaml`（兼容外部 Agent 输出及 `doc-tor` 自身 `LinkMLSchemaBuilder` 导出往返）；过滤禁用渠道/存储域词；幂等 upsert `BusinessDomain`、`OntologyType`、`LinkTypeDefinition`、`EntityInstance`、`PropertyFact`、`RelationLink`、`OntologyRule`、`OntologyConstraint` 并记录 `OntologyEvolutionEvent`。 |
| `src/doc_tor/drive/protocol.py` | 定义 `MANIFEST_FILENAME`、`AGENT_PROTOCOL_FILENAME`、`is_agent_handoff_artifact()` 过滤器与 `render_agent_protocol_markdown()` 协议生成器。 |
| `src/doc_tor/storage/drive_providers.py` | 常规 `list_files` 自动忽略协议与回传产物；为 `GoogleDriveRestProvider` 与 `LocalMirrorDriveProvider` 增加平铺根目录原子操作：`find_root_file`、`read_root_file`、`upsert_root_file`（Drive REST 使用 `PATCH uploadType=media` 原地更新，绝不产生同名副本）。 |
| `src/doc_tor/drive/manifest.py` | 实现 `AgentManifest` / `ManifestItem` 模型、`DriveManifestManager`：`read_manifest`、`update_manifest_optimistic`（乐观锁重试合并）、`ensure_protocol_doc`、`enqueue_source_document`、`scan_and_import_completed`（支持 `completed` 条目及配对文件存在兜底发现）。 |
| `src/doc_tor/pipeline.py` | `_index_parsed` / `ingest_text` / `ingest_bytes` / `ingest_url` 增加 `defer_ontology: bool = False` 与 `forced_doc_id: str | None = None`；开启 `defer_ontology=True` 时仅存原文、切块、FTS 与向量，标记 `metadata.ontology_status = "pending_agent"`，**跳过 LLM 与启发式本体抽取**；新增 `kb.import_linkml_package(...)`（含重启原文自愈、实体向量化与合规评分刷新）。 |
| `src/doc_tor/drive/service.py` | 封装 `enqueue_agent_document`、`get_agent_manifest`、`sync_agent_protocol`、`import_agent_linkml_results`；并在 `setup_user_storage` 时自动同步 `AGENT_PROTOCOL.md`。 |
| `src/doc_tor/api/routes/documents.py` | 升级 `/api/v1/documents/ingest-url`（及 `/ingest`、`/upload`）支持 `save_to_drive` + `queue_for_agent` + `defer_ontology`；新增 `POST /api/v1/documents/import-linkml` 直传成对 LinkML 导入。 |
| `src/doc_tor/api/routes/drive.py` | 新增 `GET /api/v1/drive/manifest`、`GET /api/v1/drive/protocol`、`POST /api/v1/drive/protocol/sync`、`POST /api/v1/drive/import-linkml`。 |
| `src/doc_tor/mcp/server.py` | 新增 MCP 工具 `import_linkml_package`（支持外部 Agent 通过 MCP 直接回传成对 LinkML 包）。 |
| `frontend/src/composables/useShareIngest.ts` & `frontend/src/components/documents/AgentQueuePanel.vue` & `LinkMLImportDrawer.vue` | Android 分享与入库支持「离线 Agent 队列模式」（默认存 Drive + 记 `pending`，不调免费 LLM）；在 Drive 同步页新增「离线 Agent 队列与 LinkML 回传」Fluent 2 数据列表、「扫描并导入 LinkML 结果」按钮、登录态自动检查开关、「同步 `AGENT_PROTOCOL.md`」与右侧滑出手动导入/协议预览抽屉。 |

### 2.2 字段分工与状态机（防并发冲突）

| 状态 | 写入方 | 含义 |
| :--- | :--- | :--- |
| `pending` | `doc-tor` | 原文 `<doc_id>.md` 已写入 Drive，等待外部 Agent 认领 |
| `processing` | 外部 Agent | 外部 Agent 正在剖析建模（可选中间态） |
| `completed` | 外部 Agent | `<doc_id>.schema.linkml.yaml` 与 `<doc_id>.data.yaml` 已写回 Drive，等待 `doc-tor` 导入 |
| `imported` | `doc-tor` | `doc-tor` 已完成校验与幂等合并入本体库，记录 `imported_at` 与 `ontology_revision` |
| `failed` | 任一方 | 剖析或导入失败，在 `error` 字段写明原因 |

---

## 三、第二部分：外部离线 Agent 文档剖析与回传协议（`AGENT_PROTOCOL.md` 源规范）

> 本部分会自动同步为 Google Drive 根目录下的 `AGENT_PROTOCOL.md`，外部离线 Agent 读取后即可零额外沟通直接开工。

### 3.1 6 步文档本体分析与建模方法论

#### 第 1 步：真实业务域归类与起名（`domains`）
- **严禁黑名单**：禁止使用任何技术、存储、渠道或格式词作为业务域，包括但不限于：`gdrive`、`drive`、`drive_sync`、`google_drive`、`x-post`、`x_post`、`x-article`、`x_article`、`shared`、`inbox`、`imported`、`sync`、`file`、`web`、`markdown`、`text`、`auto`、`general`、`document`。
- **命名标准**：
  1. 提炼 1–3 个真实世界行业/业务领域（宁精勿杂）。
  2. `api_name`：小写 `snake_case` 英文（如 `ai_agent_orchestration`、`hk_retail_banking`、`developer_tooling`）。
  3. `display_name`：与文档主语言一致的简洁中文/英文名称（中文 4–12 字，如 `AI智能体协作平台`、`香港零售银行业务`）。
  4. `description`：1–2 句界定该业务域边界与核心对象。
  5. `keywords`：5–8 个真实领域高频术语（禁止双字碎片和章节编号）。
  6. `confidence`：`0.0–1.0`。

#### 第 2 步：对象类型定义（`ObjectType` / LinkML `classes`）
- 类名使用 **`PascalCase`**（如 `Organization`、`Product`、`Service`、`Technology`、`Person`、`Event`、`FinancialMetric`、`Policy`、`Document`）。
- **禁止**把 Markdown 标题、编号列表（如 `1. 背景`、`3.2 方案`）或整句 prose 当作实体或类名。
- 每个类标注：`description`、`slots`、`annotations.doc_tor_domain`、`annotations.doc_tor_display_name`。

#### 第 3 步：实体属性与数据类型（`slots` & `enums`）
- 槽位名使用小写 `snake_case`（如 `cet1_ratio`、`pricing_model`、`supports_mcp`）。
- 仅抽取事实性结构化属性，避免大段描述。
- 标注 `range`（`string|integer|float|boolean|date|datetime` 或自定义枚举名）、`required`、`description`、`annotations.unit`（如 `%`、`HKD billion`、`ms`）以及明确的 `minimum_value` / `maximum_value`。

#### 第 4 步：有向关系与生命周期状态（`LinkType` & `LinkStatus`）
- `relation_type`：小写 `snake_case` 动词短语（如 `develops`、`depends_on`、`regulates`、`integrates_with`、`competes_with`）。
- `link_status`（严格白名单）：`active` | `required` | `conditional` | `prohibited` | `deprecated` | `planned` | `inactive` | `unknown`。
- `condition`：条件关系填写触发前提。
- `evidence_excerpt`：原文依据摘录（≤ 200 字符）。

#### 第 5 步：动作规则抽取（`rules`）
对应 `OntologyRule`：
- `name`：简洁动宾短语
- `rule_type`：`business_rule` | `workflow` | `validation` | `policy`
- `modality`：`must` | `must_not` | `should` | `may` | `if_then` | `state_transition`
- `status`：`active` | `conditional` | `deprecated` | `draft` | `planned`
- `condition`：触发条件
- `action`：动作或状态迁移
- `subject_entities`：涉及的实体名称列表（与 `entities[].name` 对齐）
- `evidence_excerpt`（≤ 200 字符）、`confidence`（`0.0–1.0`）

#### 第 6 步：量化约束抽取（`constraints`）
对应 `OntologyConstraint`：
- `name`：约束短名
- `constraint_type`：`threshold` | `range` | `temporal` | `uniqueness` | `enum` | `prohibition`
- `target_entity`、`target_property`（`snake_case`）
- `operator`：`<=` | `>=` | `<` | `>` | `==` | `between` | `within` | `unique` | `required` | `in` | `forbidden`
- `value`、`expression`
- `severity`：`hard` | `soft` | `warning`
- `status`：`active` | `conditional` | `deprecated`
- `evidence_excerpt`（≤ 200 字符）、`confidence`（`0.0–1.0`）

---

### 3.2 成对标准包输出格式

#### A. `<doc_id>.schema.linkml.yaml`（元模型）
```yaml
id: https://doc-tor.local/ontology/doc_888499c5
name: doc_888499c5
title: AI 智能体协作平台分析
description: 由外部离线 Agent 基于原文剖析生成的标准 LinkML 本体模型。
version: "1.0.0"
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
  schema: http://schema.org/
  rdfs: http://www.w3.org/2000/01/rdf-schema#
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types

annotations:
  doc_tor_document_id: "888499c5-1ced-4914-97d7-60a1e59ef528"
  doc_tor_source_url: "https://x.com/guyu_inst/status/2138226337370558527"
  doc_tor_domains:
    - api_name: ai_agent_orchestration
      display_name: AI智能体协作平台
      description: 聚焦多智能体编排、上下文共享、任务委派与执行引擎。
      keywords: ["多智能体", "工作流编排", "MCP", "上下文工程", "工具调用"]
      confidence: 0.92

enums:
  LinkStatusEnum:
    permissible_values:
      active: {}
      required: {}
      conditional: {}
      prohibited: {}
      deprecated: {}
      planned: {}
      inactive: {}
      unknown: {}

slots:
  name:
    range: string
    required: true
  summary:
    range: string
  aliases:
    range: string
    multivalued: true
  pricing_model:
    range: string
    description: 计费或开源授权模式
  supports_mcp:
    range: boolean
    description: 是否支持 Model Context Protocol

classes:
  Product:
    description: 面向用户或开发者的软件产品/平台
    annotations:
      doc_tor_domain: ai_agent_orchestration
      doc_tor_display_name: 产品
    slots:
      - name
      - summary
      - aliases
      - pricing_model
      - supports_mcp

  Organization:
    description: 组织、公司或开源团队
    annotations:
      doc_tor_domain: ai_agent_orchestration
      doc_tor_display_name: 组织
    slots:
      - name
      - summary
      - aliases
```

#### B. `<doc_id>.data.yaml`（结构化实例与关系/规则/约束数据）
```yaml
schema_id: https://doc-tor.local/ontology/doc_888499c5
document_id: "888499c5-1ced-4914-97d7-60a1e59ef528"
source_url: "https://x.com/guyu_inst/status/2138226337370558527"
generated_by: "offline-agent/<model-name>"
generated_at: "2026-12-30T21:10:00Z"

domains:
  - api_name: ai_agent_orchestration
    display_name: AI智能体协作平台
    confidence: 0.92

entities:
  - id: ent_antigravity
    name: Antigravity
    entity_type: Product
    aliases: ["AGY"]
    summary: 支持多智能体协作与远程开发环境的 AI 编程平台。
    properties:
      pricing_model: "freemium"
      supports_mcp: true
    evidence_excerpt: "支持多智能体协作与 MCP 工具调用……"

  - id: ent_google_deepmind
    name: Google DeepMind
    entity_type: Organization
    aliases: ["DeepMind"]
    summary: 负责研发该平台的 AI 团队。
    properties: {}

stateful_links:
  - source_entity: Google DeepMind
    relation_type: develops
    target_entity: Antigravity
    link_status: active
    condition: ""
    evidence_excerpt: "由 Google DeepMind 团队推出的……"

rules:
  - name: 禁止无版本校验覆盖共享清单
    rule_type: policy
    modality: must_not
    status: active
    condition: "多方并发更新 manifest.json"
    action: "必须比对 headRevisionId/modifiedTime，冲突时重读合并后再写"
    subject_entities: ["Antigravity"]
    evidence_excerpt: "写入前校验 modifiedTime……"
    confidence: 0.9

constraints:
  - name: 证据摘要长度上限
    constraint_type: threshold
    target_entity: Antigravity
    target_property: evidence_excerpt
    operator: "<="
    value: "200 chars"
    expression: "len(evidence_excerpt) <= 200"
    severity: hard
    status: active
    evidence_excerpt: "evidence_excerpt 不超过 200 字符"
    confidence: 0.95
```

#### C. `manifest.json`（平铺根目录单清单）
```json
{
  "version": "1.0",
  "updated_at": "2026-12-30T21:10:00Z",
  "items": [
    {
      "doc_id": "888499c5-1ced-4914-97d7-60a1e59ef528",
      "title": "X 帖子标题",
      "source_type": "x_post",
      "source_url": "https://x.com/guyu_inst/status/2138226337370558527",
      "source_file": "888499c5-1ced-4914-97d7-60a1e59ef528.md",
      "source_drive_file_id": "1abc...",
      "content_hash": "sha256:...",
      "tags": ["x-post", "shared"],
      "created_at": "2026-12-30T21:00:00Z",
      "status": "completed",
      "result_files": {
        "schema": "888499c5-1ced-4914-97d7-60a1e59ef528.schema.linkml.yaml",
        "data": "888499c5-1ced-4914-97d7-60a1e59ef528.data.yaml"
      },
      "agent_model": "offline-agent/<model-name>",
      "processed_at": "2026-12-30T21:10:00Z",
      "imported_at": null,
      "ontology_revision": null,
      "error": null
    }
  ]
}
```

### 3.3 外部 Agent 提交前 6 项自检清单
1. `domains` 不含任何技术/渠道/格式黑名单词（`gdrive`、`x-post`、`shared`、`markdown` 等）。
2. 所有 `entities[].entity_type` 均已在 `schema.linkml.yaml` 的 `classes` 中声明。
3. 所有 `stateful_links` 的 `source_entity` 和 `target_entity` 均能在 `entities[].name` 或 `aliases` 中精确匹配。
4. 所有 `link_status`、`modality`、`operator`、`severity` 均属于规定枚举白名单。
5. 每条 `stateful_links`、`rules`、`constraints` 均带 ≤ 200 字的 `evidence_excerpt` 原文溯源摘录。
6. 写回 `manifest.json` 前重新读取并比对 `headRevisionId` / `modifiedTime`，冲突时按 `doc_id` 合并后再写，严禁覆盖其他条目。
