"""Flat Google Drive offline-agent LinkML handoff protocol constants and specification renderer."""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Any, Literal

import yaml

MANIFEST_FILENAME = "manifest.json"
AGENT_PROTOCOL_FILENAME = "AGENT_PROTOCOL.md"
TASK_LIST_FILENAME = "task-list.json"
TASK_LIST_FILENAMES: tuple[str, ...] = ("task-list.json", "task_list.json")
DEFAULT_DRIVE_FOLDER_NAME = "doc-tor-inbox"
MANIFEST_VERSION = "1.0"
LINKML_ARTIFACT_REJECT_MESSAGE = (
    "检测到 LinkML YAML 格式文件，该文件属于处理后的结果文件，"
    "不能作为待处理原文档上传或处理，请使用 LinkML 导入功能。"
)

YamlArtifactKind = Literal[
    "linkml_schema",
    "linkml_data",
    "linkml_bundle",
    "plain_yaml",
    "not_yaml",
]
LINKML_ARTIFACT_KINDS: frozenset[str] = frozenset(
    {"linkml_schema", "linkml_data", "linkml_bundle"}
)
_LINKML_OUTPUT_DIR_NAMES: frozenset[str] = frozenset({"linkml", "linklm"})

_EXACT_HANDOFF_FILENAMES: frozenset[str] = frozenset(
    {
        MANIFEST_FILENAME.lower(),
        AGENT_PROTOCOL_FILENAME.lower(),
        "task-list.json",
        "task_list.json",
    }
)
_LINKML_SCHEMA_SUFFIXES: tuple[str, ...] = (
    ".schema.linkml.yaml",
    ".schema.linkml.yml",
)
_LINKML_GENERIC_SUFFIXES: tuple[str, ...] = (
    ".linkml.yaml",
    ".linkml.yml",
)
_LINKML_DATA_SUFFIXES: tuple[str, ...] = (
    ".data.yaml",
    ".data.yml",
)
_HANDOFF_SUFFIXES: tuple[str, ...] = (
    *_LINKML_SCHEMA_SUFFIXES,
    *_LINKML_GENERIC_SUFFIXES,
    *_LINKML_DATA_SUFFIXES,
)
_EXTRA_LINKML_STRIP_SUFFIXES: tuple[str, ...] = (
    ".schema.yaml",
    ".schema.yml",
    "_schema.yaml",
    "_schema.yml",
    "-schema.yaml",
    "-schema.yml",
    "_linkml.yaml",
    "_linkml.yml",
    "_data.yaml",
    "_data.yml",
)
_YAML_EXTENSIONS: tuple[str, ...] = (".yaml", ".yml")
_LINKML_STRIP_SUFFIXES: tuple[str, ...] = tuple(
    sorted(
        (*_HANDOFF_SUFFIXES, *_EXTRA_LINKML_STRIP_SUFFIXES, *_YAML_EXTENSIONS),
        key=len,
        reverse=True,
    )
)
_MAX_YAML_SNIFF_BYTES = 256 * 1024
_SCHEMA_INDICATOR_KEYS: frozenset[str] = frozenset(
    {"id", "prefixes", "slots", "enums", "default_prefix", "imports"}
)
_DATA_PRIMARY_KEYS: tuple[str, ...] = ("entities", "stateful_links", "rules", "constraints")
_DATA_META_KEYS: frozenset[str] = frozenset(
    {"schema_id", "document_id", "source_document", "title"}
)
_DATA_ITEM_HINT_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "name",
        "type",
        "entity_type",
        "source_entity",
        "target_entity",
        "relation_type",
        "rule_type",
        "modality",
        "constraint_type",
        "operator",
        "expression",
    }
)


def is_task_list_file(name_or_path: str) -> bool:
    """Return True if ``name_or_path`` denotes ``task-list.json`` or ``task_list.json``."""
    raw = (name_or_path or "").strip().replace("\\", "/")
    if not raw:
        return False
    base = Path(raw).name.strip().lower()
    return base in TASK_LIST_FILENAMES


def is_handoff_control_file(name: str) -> bool:
    """Return True if ``name`` is a Drive handoff control file (manifest, protocol, task list)."""
    raw = (name or "").strip().replace("\\", "/")
    if not raw:
        return False
    base = Path(raw).name.strip().lower()
    return base in _EXACT_HANDOFF_FILENAMES


def is_linkml_output_dir(name: str) -> bool:
    """Return True if ``name`` (or its final path segment) denotes a ``LinkML``/``LinkLM`` dir."""
    raw = (name or "").strip().replace("\\", "/").strip("/")
    if not raw:
        return False
    tail = raw.rsplit("/", 1)[-1].strip().lower()
    return tail in _LINKML_OUTPUT_DIR_NAMES


def is_linkml_artifact_kind(kind: str) -> bool:
    """Return True if ``kind`` represents a LinkML schema, data, or bundle artifact."""
    return (kind or "").strip().lower() in LINKML_ARTIFACT_KINDS


def normalize_content_hash(value: str | None) -> str:
    """Normalize a content hash by stripping whitespace/case and any ``sha256:`` prefix."""
    cleaned = (value or "").strip().lower()
    if cleaned.startswith("sha256:"):
        return cleaned[len("sha256:") :].strip()
    return cleaned


def extract_source_stem_for_linkml(filename: str) -> str:
    """Extract normalized NFC lowercase stem from a source filename for LinkML matching.

    Preserves Chinese characters, spaces, and multiple dots (e.g. ``2026.01.报告.pdf`` ->
    ``2026.01.报告``).
    """
    raw = (filename or "").strip().replace("\\", "/")
    if not raw:
        return ""
    base = unicodedata.normalize("NFC", Path(raw).name).strip()
    if not base:
        return ""
    stem = Path(base).stem if Path(base).suffix else base
    return stem.strip().lower()


def extract_linkml_artifact_stem(filename: str) -> str:
    """Extract normalized NFC lowercase stem from a LinkML YAML artifact filename."""
    raw = (filename or "").strip().replace("\\", "/")
    if not raw:
        return ""
    base = unicodedata.normalize("NFC", Path(raw).name).strip()
    if not base:
        return ""
    lowered = base.lower()
    for suffix in _LINKML_STRIP_SUFFIXES:
        if lowered.endswith(suffix) and len(base) > len(suffix):
            return base[: -len(suffix)].strip().lower()
    return lowered


def _in_linkml_subdir(parent_dir_name: str | None, rel_path: str | None) -> bool:
    if parent_dir_name and is_linkml_output_dir(parent_dir_name):
        return True
    if rel_path:
        parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
        for seg in parts[:-1]:
            if is_linkml_output_dir(seg):
                return True
    return False


def _sniff_yaml_mapping(raw_bytes: bytes) -> dict[str, Any] | None:
    if not raw_bytes:
        return None
    truncated = len(raw_bytes) > _MAX_YAML_SNIFF_BYTES
    sample = raw_bytes[:_MAX_YAML_SNIFF_BYTES]
    text = ""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = sample.decode(encoding, errors="ignore" if truncated else "strict")
            break
        except UnicodeDecodeError:
            continue
    if not text.strip():
        return None
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        if not truncated or "\n" not in text:
            return None
        trimmed = text.rsplit("\n", 1)[0]
        try:
            loaded = yaml.safe_load(trimmed)
        except yaml.YAMLError:
            return None
    return loaded if isinstance(loaded, dict) else None


def _has_linkml_data_structure(payload: dict[str, Any]) -> bool:
    present_keys = [k for k in _DATA_PRIMARY_KEYS if k in payload]
    if not present_keys:
        return False
    if any(k in payload and payload.get(k) not in (None, "") for k in _DATA_META_KEYS):
        return True
    for key in present_keys:
        val = payload.get(key)
        if not isinstance(val, list) or not val:
            continue
        if any(
            isinstance(item, dict) and any(hk in item for hk in _DATA_ITEM_HINT_KEYS)
            for item in val
        ):
            return True
    return False


def _classify_yaml_mapping(
    payload: dict[str, Any],
) -> Literal["linkml_schema", "linkml_data", "linkml_bundle", "plain_yaml"]:
    is_schema = isinstance(payload.get("classes"), dict) and any(
        key in payload for key in _SCHEMA_INDICATOR_KEYS
    )
    is_data = _has_linkml_data_structure(payload)
    if is_schema and is_data:
        return "linkml_bundle"
    if is_schema:
        return "linkml_schema"
    if is_data:
        return "linkml_data"
    return "plain_yaml"


def classify_yaml_artifact(
    filename: str,
    raw_bytes: bytes | None = None,
    *,
    parent_dir_name: str | None = None,
    rel_path: str | None = None,
) -> YamlArtifactKind:
    """Classify a filename (and optional raw YAML bytes) as LinkML schema/data/bundle or plain.

    Returns one of ``linkml_schema``, ``linkml_data``, ``linkml_bundle``, ``plain_yaml``, or
    ``not_yaml``.
    """
    raw = (filename or "").strip().replace("\\", "/")
    base = Path(raw).name.strip().lower() if raw else ""
    if not base or not any(base.endswith(ext) for ext in _YAML_EXTENSIONS):
        return "not_yaml"

    in_linkml_dir = _in_linkml_subdir(parent_dir_name, rel_path)
    sniffed: Literal["linkml_schema", "linkml_data", "linkml_bundle", "plain_yaml"] | None = None
    if raw_bytes is not None:
        mapping = _sniff_yaml_mapping(raw_bytes)
        if mapping is not None:
            sniffed = _classify_yaml_mapping(mapping)

    if any(base.endswith(s) for s in _LINKML_SCHEMA_SUFFIXES):
        return "linkml_bundle" if sniffed == "linkml_bundle" else "linkml_schema"
    if any(base.endswith(s) for s in _LINKML_DATA_SUFFIXES):
        return "linkml_bundle" if sniffed == "linkml_bundle" else "linkml_data"
    if any(base.endswith(s) for s in _LINKML_GENERIC_SUFFIXES):
        if sniffed in {"linkml_bundle", "linkml_data"}:
            return sniffed
        return "linkml_schema"

    if sniffed is not None:
        return sniffed

    if in_linkml_dir:
        return "linkml_data" if ".data." in base else "linkml_schema"
    return "plain_yaml"


def is_agent_handoff_artifact(name: str) -> bool:
    """Return True if ``name`` is a Drive handoff control file or LinkML result artifact.

    Case-insensitive check covering ``manifest.json``, ``AGENT_PROTOCOL.md``, and files ending
    with ``.schema.linkml.(yaml|yml)``, ``.linkml.(yaml|yml)``, or ``.data.(yaml|yml)``.
    """
    raw = (name or "").strip().replace("\\", "/")
    if not raw:
        return False
    base = Path(raw).name.strip().lower()
    if not base:
        return False
    if base in _EXACT_HANDOFF_FILENAMES:
        return True
    return any(base.endswith(suffix) for suffix in _HANDOFF_SUFFIXES)


def render_agent_protocol_markdown(folder_name: str = "") -> str:
    """Render the standalone Simplified Chinese ``AGENT_PROTOCOL.md`` specification."""
    clean_folder = (folder_name or "").strip()
    folder_banner = (
        f"> 当前协同 Google Drive 根目录：`{clean_folder}`（单一扁平根目录，严禁创建子目录）\n\n"
        if clean_folder
        else "> 协同目录形态：单一扁平 Google Drive 根目录（严禁创建任何子目录）\n\n"
    )

    return (
        "# doc-tor 离线 Agent 本体分析与 LinkML 协同交接规范 (`AGENT_PROTOCOL.md`)\n\n"
        f"{folder_banner}"
        f"协议版本：`{MANIFEST_VERSION}`  \n"
        "适用对象：读取本目录并执行离线深度本体建模的外部 Agent"
        "（如 Claude / Codex / Gemini / 本地推理管线）与 `doc-tor` 服务。\n\n"
        "---\n\n"
        "## 1. 扁平目录布局概览（无子目录）\n\n"
        "为降低 Google Drive API 权限与路径复杂度，所有源文档、LinkML 建模结果"
        "与状态清单均**平铺存放在同一个 Drive 根目录**中，**严禁新建任何子目录**：\n\n"
        "| 文件名模式 | 维护方 | 用途说明 |\n"
        "| --- | --- | --- |\n"
        "| `<doc_id>.md` | `doc-tor` | "
        "清洗后的源文档 Markdown（只读，外部 Agent 不得修改或删除） |\n"
        "| `<doc_id>.schema.linkml.yaml` | 外部 Agent | "
        "标准 LinkML Schema（TBox：业务域声明、对象类 `classes`、槽位 `slots`、"
        "枚举 `enums`、约束边界） |\n"
        "| `<doc_id>.data.yaml` | 外部 Agent | "
        "与 Schema 配对的数据与知识包（ABox：`domains`、`entities`、"
        "`stateful_links`、`rules`、`constraints`） |\n"
        "| `manifest.json` | 双方协同（乐观锁） | "
        "单一共享任务队列与状态清单，按 `doc_id` 合并字段，严禁产生同名副本 |\n"
        "| `AGENT_PROTOCOL.md` | `doc-tor` | 本规范文档，每次启动任务前请核对最新版本 |\n\n"
        "> 说明：`doc-tor` 的常规 Drive 文档同步扫描会自动忽略 `manifest.json`、"
        "`AGENT_PROTOCOL.md`、`*.schema.linkml.yaml`、`*.linkml.yaml` 与 "
        "`*.data.yaml`，不会将交接产物误导入为普通文档。\n\n"
        "---\n\n"
        "## 2. `manifest.json` 结构、状态机、字段所有权与乐观锁协议\n\n"
        "### 2.1 状态生命周期（`status`）\n\n"
        "```text\n"
        "pending ──(Agent 抢占)──▶ processing ──(Agent 产完双 YAML)──▶ completed "
        "──(doc-tor 导入)──▶ imported\n"
        "                               │                                    │\n"
        "                               └────────────(解析/导入失败)─────────┴"
        "──────────────────────▶ failed\n"
        "```\n\n"
        "- `pending`：由 `doc-tor` 入队，等待离线 Agent 领取。\n"
        "- `processing`：外部 Agent 已开始分析处理该 `<doc_id>.md`。\n"
        "- `completed`：外部 Agent 已将 `<doc_id>.schema.linkml.yaml` 与 "
        "`<doc_id>.data.yaml` 上传至根目录并校验通过，等待 `doc-tor` 扫描导入。\n"
        "- `imported`：`doc-tor` 已成功校验并幂等合并进 `OntologyGraphStore`，"
        "记录 `imported_at` 与 `ontology_revision`。\n"
        "- `failed`：Agent 分析失败或 `doc-tor` 导入失败，错误原因记录在 `error` 字段中。\n\n"
        "### 2.2 字段所有权规则（Field Ownership）\n\n"
        "为防止双方互相覆盖，各字段归属严格划分如下：\n\n"
        "| 字段 | 所有方 | 说明 |\n"
        "| --- | --- | --- |\n"
        "| `doc_id`, `title`, `source_type`, `source_url`, `source_file`, "
        "`source_drive_file_id`, `content_hash`, `tags`, `created_at` | `doc-tor` | "
        "文档元数据与源文件引用；外部 Agent 仅可只读参考，严禁篡改或删除条目 |\n"
        "| `status`（`pending` -> `processing` -> `completed` / `failed`） | "
        "外部 Agent | 处理阶段状态推进 |\n"
        "| `result_files`（`{\"schema\": \"<doc_id>.schema.linkml.yaml\", "
        "\"data\": \"<doc_id>.data.yaml\"}`） | 外部 Agent | "
        "产出文件名映射（相对于根目录的纯文件名） |\n"
        "| `agent_model`, `processed_at` | 外部 Agent | "
        "推理模型标识与完成时间（UTC ISO-8601） |\n"
        "| `status`（`completed` -> `imported` / `failed`）, "
        "`imported_at`, `ontology_revision` | `doc-tor` | "
        "导入结果状态、导入时间与全局本体修订号 |\n"
        "| `error` | 当前失败操作方 | "
        "失败原因摘要（不超过 500 字符）；成功流转时重置为 `null` |\n\n"
        "### 2.3 乐观锁并发写入协议（Optimistic Locking）\n\n"
        "`doc-tor` 与外部 Agent 可能同时读写 `manifest.json`，必须严格执行以下流程：\n\n"
        "1. **带版本读取**：读取 `manifest.json` 内容时，同时记录 Drive 文件元数据"
        "中的版本令牌（优先 `headRevisionId`，其次 `modifiedTime` / `version`）以及 `file_id`。\n"
        "2. **先落产物、后改清单**：分析完成后，**务必先原地上传 `<doc_id>.schema.linkml.yaml` "
        "与 `<doc_id>.data.yaml` 并确认成功**，再准备更新 `manifest.json`。\n"
        "3. **写前复检版本**：在写回 `manifest.json` 之前，"
        "再次查询根目录下 `manifest.json` 元数据：\n"
        "   - 若 `headRevisionId` / `modifiedTime` 未变化：使用**原地覆盖**"
        "（Google Drive API `PATCH /upload/drive/v3/files/{file_id}?uploadType=media`），"
        "**严禁创建第二个同名 `manifest.json`**。\n"
        "   - 若版本已变化（发生并发冲突）：放弃本次写入，重新拉取最新 `manifest.json`，"
        "**按 `doc_id` 合并**当前 Agent 对目标条目的更新（完整保留其他 `doc_id` 条目与 "
        "`doc-tor` 拥有的字段），然后重试（建议最多重试 4 次）。\n"
        "4. **兜底扫描兼容**：即便 Agent 尚未将 `status` 改为 `completed`，"
        "只要根目录下已同时存在 `<doc_id>.schema.linkml.yaml` 与 `<doc_id>.data.yaml`，"
        "`doc-tor` 扫描导入时也会自动发现并处理；但仍强烈建议规范更新 `manifest.json`。\n\n"
        "---\n\n"
        "## 3. 6 步本体深度分析与 LinkML 建模方法论\n\n"
        "请对 `<doc_id>.md` 进行完整的语义拆解，产出高质量、可执行、可回溯原文证据的本体模型。\n\n"
        "### 步骤 1：真实世界业务域命名（`BusinessDomain`）\n\n"
        "- 为文档归属 1–3 个真实业务域，每个业务域包含：\n"
        "  - `api_name`：小写英文 `snake_case`（仅允许 `[a-z0-9_]`），表达真实行业/业务主题"
        "（如 `banking_capital_regulation`、`payment_microservices`、"
        "`semiconductor_lithography`）。\n"
        "  - `display_name`：**与源文档语言保持一致**"
        "（中文文档用中文业务名，英文文档用英文业务名）。\n"
        "  - `description`：1–2 句清晰业务域边界说明。\n"
        "  - `keywords`：3–8 个核心领域术语列表。\n"
        "  - `confidence`：置信度浮点数（`0.0`–`1.0`）。\n"
        "- **严格禁止黑名单**"
        "（严禁将传输渠道、存储来源、文件格式或泛化词用作业务域 `api_name`）：\n"
        "  `gdrive`, `drive`, `drive_sync`, `google_drive`, `google-drive`, `google_drive_rest`, "
        "`x_post`, `x-post`, `x_article`, `x-article`, `shared`, `inbox`, `imported`, `sync`, "
        "`file`, `web`, `markdown`, `md`, `pdf`, `txt`, `html`, `docx`, `url`, `upload`, "
        "`text`, `auto`, `general`, `document`, `unknown`。\n"
        "- 业务域同时声明在 `<doc_id>.schema.linkml.yaml` 的顶层 `annotations.doc_tor_domains` "
        "与 `<doc_id>.data.yaml` 的顶层 `domains`。\n\n"
        "### 步骤 2：对象类型 / LinkML 类（`ObjectTypes` / `classes`）\n\n"
        "- 所有领域对象类使用标准 **`PascalCase`** 合法 LinkML NCName"
        "（如 `FinancialInstitution`、`PaymentGateway`、"
        "`RegulatoryFramework`、`RiskControlPolicy`），"
        "继承 `is_a: OntologyEntity`。\n"
        "- **严禁**将 Markdown 章节标题（如 `Section1`、`Chapter2`、`Overview`、`第一章`、"
        "`附录`）或编号列表条目（如 `Item1`、`Rule_01`、`Bullet3`）建模为对象类。\n"
        "- 每个业务类必须附带以下注解：\n"
        "  - `annotations.doc_tor_domain`：所属主业务域的 `api_name`。\n"
        "  - `annotations.doc_tor_display_name`：与源文档语言一致的对象类型展示名称。\n\n"
        "### 步骤 3：槽位与实体属性（`slots` / `PropertySpec`）\n\n"
        "- 所有业务属性槽位使用小写 **`snake_case`**"
        "（合法 LinkML NCName，避免覆盖 `id`/`name`/`type`/`aliases`/`summary`/"
        "`source_document_id` 等基类槽位）。\n"
        "- 每个槽位明确声明：\n"
        "  - `range`：LinkML 内置类型（`string` | `integer` | `float` | `double` | "
        "`decimal` | `boolean` | `date` | `datetime`）或已定义的枚举/类名。\n"
        "  - `required`：`true` 或 `false`。\n"
        "  - `description`：属性语义说明。\n"
        "  - `annotations.unit`：物理或业务度量单位"
        "（如 `%`、`ms`、`HKD`、`USD`、`nm`、`days`）。\n"
        "  - `minimum_value` / `maximum_value`：定量阈值上下界"
        "（可在 `slots` 或类的 `slot_usage` 中定义，"
        "且必须满足 `minimum_value <= maximum_value`）。\n"
        "  - `enums`：对有限离散取值定义枚举及其 `permissible_values`。\n"
        "- 在 `<doc_id>.data.yaml` 的每个实体中，使用 `properties` 字典记录当前核心属性值，"
        "并可在 `property_facts` 中附带多周期/带单位/带 `effective_period` 的属性观测事实。\n\n"
        "### 步骤 4：有状态有向关系（`stateful_links` / `RelationLink`）\n\n"
        "- 抽取实体间的有向业务关系，放入 `<doc_id>.data.yaml` 的 `stateful_links` 列表：\n"
        "  - `source_entity` / `target_entity`：引用 `entities` 中已存在的实体 `id` 或规范 "
        "`name`；**禁止自环**（`source_entity != target_entity`）。\n"
        "  - `relation_type`：小写动词短语 `snake_case`"
        "（如 `must_comply_with`、`routes_payment_to`、"
        "`prohibits_direct_access`、`depends_on`）。\n"
        "  - `link_status`（或 `status`）：**必须严格属于 `LinkStatus` 白名单**：\n"
        "    `active` | `required` | `conditional` | `prohibited` | `deprecated` | "
        "`planned` | `inactive` | `unknown`\n"
        "  - `condition`：触发或生效条件（无条件时为 `\"\"`）。\n"
        "  - `evidence_excerpt`：来自 `<doc_id>.md` 的原文证据摘录，**严格 `<= 200` 字符**。\n\n"
        "### 步骤 5：行动与业务规则（`rules` / `OntologyRule`）\n\n"
        "- 抽取文档中的义务、禁止、流程流转、校验与治理规则，"
        "放入 `<doc_id>.data.yaml` 的 `rules` 列表：\n"
        "  - `name`：简洁明确的规则标题。\n"
        "  - `rule_type`：`business_rule` | `workflow` | `validation` | `policy`\n"
        "  - `modality`：`must` | `must_not` | `should` | `may` | `if_then` | `state_transition`\n"
        "  - `status`：`active` | `conditional` | `deprecated` | `draft` | `planned`\n"
        "  - `condition`：规则触发前提条件。\n"
        "  - `action`：规定的执行动作或禁止事项。\n"
        "  - `subject_entities`：涉及的主体实体名称列表（`list[str]`）。\n"
        "  - `evidence_excerpt`：原文证据摘录（`<= 200` 字符）。\n"
        "  - `confidence`：置信度浮点数（`0.0`–`1.0`）。\n\n"
        "### 步骤 6：定量与合规约束（`constraints` / `OntologyConstraint`）\n\n"
        "- 抽取可计算/可核验的红线阈值、区间、时效、唯一性、枚举与禁止约束，"
        "放入 `<doc_id>.data.yaml` 的 `constraints` 列表：\n"
        "  - `name`：约束名称。\n"
        "  - `constraint_type`：`threshold` | `range` | `temporal` | "
        "`uniqueness` | `enum` | `prohibition`\n"
        "  - `target_entity`：目标实体规范名称。\n"
        "  - `target_property`：目标属性键名（与 `properties` / `slots` 对齐）。\n"
        "  - `operator`：`<=` | `>=` | `<` | `>` | `==` | `between` | "
        "`within` | `unique` | `required` | `in` | `forbidden`\n"
        "  - `value`：目标阈值/范围/枚举字符串"
        "（例如 `\"10.5%\"`、`\"200ms\"`、`\"10~50\"`、`\"tier_1,tier_2\"`）。\n"
        "  - `expression`：完整可读表达式（例如 `\"cet1_ratio >= 10.5%\"`）。\n"
        "  - `severity`：`hard` | `soft` | `warning`\n"
        "  - `status`：`active` | `conditional` | `deprecated` | `planned`\n"
        "  - `evidence_excerpt`：原文证据摘录（`<= 200` 字符）。\n"
        "  - `confidence`：置信度浮点数（`0.0`–`1.0`）。\n\n"
        "---\n\n"
        "## 4. 完整产物示例\n\n"
        "以下以 `doc_id = doc_hsbc_2026_q2` 为例，"
        "给出可直接通过 `doc-tor` 校验与导入的完整三件套示例。\n\n"
        "### 4.1 `<doc_id>.schema.linkml.yaml` 示例（`doc_hsbc_2026_q2.schema.linkml.yaml`）\n\n"
        "```yaml\n"
        "id: https://doc-tor.local/schemas/doc_hsbc_2026_q2\n"
        "name: doc_hsbc_2026_q2\n"
        "title: 香港上海汇丰银行 2026Q2 资本与风控规范\n"
        "description: 基于 2026Q2 中期财务与资本充足率报告构建的银行业资本合规 LinkML 本体模型。\n"
        "version: \"1.0.0\"\n"
        "prefixes:\n"
        "  linkml: https://w3id.org/linkml/\n"
        "  doc_tor: https://doc-tor.local/ontology/\n"
        "  schema: http://schema.org/\n"
        "  rdfs: http://www.w3.org/2000/01/rdf-schema#\n"
        "default_prefix: doc_tor\n"
        "default_range: string\n"
        "imports:\n"
        "  - linkml:types\n"
        "annotations:\n"
        "  doc_tor_document_id: doc_hsbc_2026_q2\n"
        "  doc_tor_domains:\n"
        "    - api_name: banking_capital_regulation\n"
        "      display_name: 银行业资本与合规监管\n"
        "      description: 涵盖商业银行资本充足率、流动性覆盖率及巴塞尔协议监管合规要求。\n"
        "      keywords:\n"
        "        - CET1\n"
        "        - 资本充足率\n"
        "        - 流动性覆盖率\n"
        "        - 巴塞尔协议\n"
        "      confidence: 0.96\n"
        "classes:\n"
        "  DocumentOntologyModel:\n"
        "    tree_root: true\n"
        "    description: 文档级 LinkML 根容器。\n"
        "    slots:\n"
        "      - entities\n"
        "      - stateful_links\n"
        "  OntologyEntity:\n"
        "    abstract: true\n"
        "    description: 所有业务实体类型的抽象基类。\n"
        "    slots:\n"
        "      - id\n"
        "      - type\n"
        "      - name\n"
        "      - aliases\n"
        "      - summary\n"
        "      - source_document_id\n"
        "  StatefulRelation:\n"
        "    description: 携带生命周期状态、前提条件与原文证据的有向关系。\n"
        "    slots:\n"
        "      - source_entity\n"
        "      - relation_type\n"
        "      - target_entity\n"
        "      - link_status\n"
        "      - condition\n"
        "      - evidence_excerpt\n"
        "  FinancialInstitution:\n"
        "    is_a: OntologyEntity\n"
        "    description: 受审慎资本与流动性监管约束的持牌银行或金融机构。\n"
        "    annotations:\n"
        "      doc_tor_domain: banking_capital_regulation\n"
        "      doc_tor_display_name: 金融机构\n"
        "    slots:\n"
        "      - cet1_ratio\n"
        "      - lcr_ratio\n"
        "      - compliance_tier\n"
        "      - must_comply_with\n"
        "    slot_usage:\n"
        "      cet1_ratio:\n"
        "        required: true\n"
        "        minimum_value: 10.5\n"
        "        maximum_value: 100.0\n"
        "      lcr_ratio:\n"
        "        required: true\n"
        "        minimum_value: 100.0\n"
        "  RegulatoryFramework:\n"
        "    is_a: OntologyEntity\n"
        "    description: 银行资本及审慎风险管理适用的法律法规或监管指引框架。\n"
        "    annotations:\n"
        "      doc_tor_domain: banking_capital_regulation\n"
        "      doc_tor_display_name: 监管框架\n"
        "    slots:\n"
        "      - jurisdiction\n"
        "slots:\n"
        "  id:\n"
        "    identifier: true\n"
        "    range: string\n"
        "    required: true\n"
        "    description: 实体唯一标识符（推荐 doc_tor:<slug>）。\n"
        "  type:\n"
        "    designates_type: true\n"
        "    range: string\n"
        "    description: 具体 LinkML 对象类名。\n"
        "  name:\n"
        "    range: string\n"
        "    required: true\n"
        "    description: 实体规范名称。\n"
        "  aliases:\n"
        "    range: string\n"
        "    multivalued: true\n"
        "    description: 别名或缩写列表。\n"
        "  summary:\n"
        "    range: string\n"
        "    description: 实体简明摘要。\n"
        "  source_document_id:\n"
        "    range: string\n"
        "    description: 溯源文档 ID。\n"
        "  entities:\n"
        "    range: OntologyEntity\n"
        "    multivalued: true\n"
        "    inlined_as_list: true\n"
        "    description: 文档抽取出的全部实体实例列表。\n"
        "  stateful_links:\n"
        "    range: StatefulRelation\n"
        "    multivalued: true\n"
        "    inlined_as_list: true\n"
        "    description: 文档抽取出的全部有状态关系列表。\n"
        "  source_entity:\n"
        "    range: OntologyEntity\n"
        "    required: true\n"
        "    description: 有向关系主语实体。\n"
        "  target_entity:\n"
        "    range: OntologyEntity\n"
        "    required: true\n"
        "    description: 有向关系宾语实体。\n"
        "  relation_type:\n"
        "    range: string\n"
        "    required: true\n"
        "    description: 关系谓词（snake_case）。\n"
        "  link_status:\n"
        "    range: LinkStatusEnum\n"
        "    required: true\n"
        "    description: 关系生命周期/道义状态。\n"
        "  condition:\n"
        "    range: string\n"
        "    description: 关系触发前提或限制条件。\n"
        "  evidence_excerpt:\n"
        "    range: string\n"
        "    description: 原文证据摘录（不超过 200 字符）。\n"
        "  cet1_ratio:\n"
        "    range: float\n"
        "    required: true\n"
        "    description: 普通股权一级资本比率（Common Equity Tier 1 Ratio）。\n"
        "    minimum_value: 0.0\n"
        "    maximum_value: 100.0\n"
        "    annotations:\n"
        "      unit: \"%\"\n"
        "  lcr_ratio:\n"
        "    range: float\n"
        "    required: false\n"
        "    description: 流动性覆盖率（Liquidity Coverage Ratio）。\n"
        "    minimum_value: 0.0\n"
        "    annotations:\n"
        "      unit: \"%\"\n"
        "  compliance_tier:\n"
        "    range: ComplianceTierEnum\n"
        "    required: false\n"
        "    description: 资本充足性合规分层等级。\n"
        "  jurisdiction:\n"
        "    range: string\n"
        "    required: false\n"
        "    description: 监管框架适用司法辖区。\n"
        "  must_comply_with:\n"
        "    range: RegulatoryFramework\n"
        "    multivalued: true\n"
        "    inlined: false\n"
        "    description: 金融机构必须遵守的监管框架。\n"
        "enums:\n"
        "  LinkStatusEnum:\n"
        "    description: 有向关系合法状态白名单。\n"
        "    permissible_values:\n"
        "      active:\n"
        "        description: 当前生效\n"
        "      required:\n"
        "        description: 强制要求\n"
        "      conditional:\n"
        "        description: 满足条件时生效\n"
        "      prohibited:\n"
        "        description: 明确禁止\n"
        "      deprecated:\n"
        "        description: 已废止\n"
        "      planned:\n"
        "        description: 规划中\n"
        "      inactive:\n"
        "        description: 未启用\n"
        "      unknown:\n"
        "        description: 状态未知\n"
        "  ComplianceTierEnum:\n"
        "    description: 资本合规等级枚举。\n"
        "    permissible_values:\n"
        "      tier_1:\n"
        "        description: 一级稳健合规\n"
        "      tier_2:\n"
        "        description: 关注预警区间\n"
        "      restricted:\n"
        "        description: 资本受限状态\n"
        "```\n\n"
        "### 4.2 `<doc_id>.data.yaml` 示例（`doc_hsbc_2026_q2.data.yaml`）\n\n"
        "```yaml\n"
        "document_id: doc_hsbc_2026_q2\n"
        "domains:\n"
        "  - api_name: banking_capital_regulation\n"
        "    display_name: 银行业资本与合规监管\n"
        "    description: 涵盖商业银行资本充足率、流动性覆盖率及巴塞尔协议监管合规要求。\n"
        "    keywords:\n"
        "      - CET1\n"
        "      - 资本充足率\n"
        "      - 流动性覆盖率\n"
        "      - 巴塞尔协议\n"
        "    confidence: 0.96\n"
        "entities:\n"
        "  - id: doc_tor:hsbc_hk\n"
        "    entity_type: FinancialInstitution\n"
        "    type: FinancialInstitution\n"
        "    name: 香港上海汇丰银行有限公司\n"
        "    aliases:\n"
        "      - HSBC HK\n"
        "      - 汇丰香港\n"
        "    summary: 香港主要持牌银行，2026Q2 CET1 比率为 16.5%，流动性覆盖率为 148.2%。\n"
        "    properties:\n"
        "      cet1_ratio: \"16.5%\"\n"
        "      lcr_ratio: \"148.2%\"\n"
        "      compliance_tier: tier_1\n"
        "    property_facts:\n"
        "      - property_key: cet1_ratio\n"
        "        value: 16.5\n"
        "        unit: \"%\"\n"
        "        effective_period: 2026-Q2\n"
        "        confidence: 0.98\n"
        "      - property_key: lcr_ratio\n"
        "        value: 148.2\n"
        "        unit: \"%\"\n"
        "        effective_period: 2026-Q2\n"
        "        confidence: 0.97\n"
        "  - id: doc_tor:hkma_basel_iii\n"
        "    entity_type: RegulatoryFramework\n"
        "    type: RegulatoryFramework\n"
        "    name: 银行业（资本）规则（HKMA Basel III）\n"
        "    aliases:\n"
        "      - Banking (Capital) Rules\n"
        "    summary: 香港金融管理局颁布的巴塞尔协议 III 资本充足与缓冲要求框架。\n"
        "    properties:\n"
        "      jurisdiction: Hong Kong SAR\n"
        "stateful_links:\n"
        "  - source_entity: doc_tor:hsbc_hk\n"
        "    relation_type: must_comply_with\n"
        "    target_entity: doc_tor:hkma_basel_iii\n"
        "    link_status: required\n"
        "    condition: 作为香港认可持牌银行持续运营期间\n"
        "    evidence_excerpt: 香港上海汇丰银行有限公司必须持续遵守银行业（资本）规则"
        "下不低于 10.5% 的 CET1 监管要求。\n"
        "rules:\n"
        "  - name: CET1 跌破预警线触发资本分派限制\n"
        "    rule_type: policy\n"
        "    modality: if_then\n"
        "    status: active\n"
        "    condition: 当 CET1 比率低于 11.5% 内部预警线时\n"
        "    action: 启动资本留存计划并暂停非核心股息派发审批\n"
        "    subject_entities:\n"
        "      - 香港上海汇丰银行有限公司\n"
        "    evidence_excerpt: 若普通股权一级资本比率低于 11.5%，"
        "须立即启动资本留存计划并暂停非核心股息派发。\n"
        "    confidence: 0.94\n"
        "constraints:\n"
        "  - name: CET1 最低监管红线\n"
        "    constraint_type: threshold\n"
        "    target_entity: 香港上海汇丰银行有限公司\n"
        "    target_property: cet1_ratio\n"
        "    operator: \">=\"\n"
        "    value: \"10.5%\"\n"
        "    expression: cet1_ratio >= 10.5%\n"
        "    severity: hard\n"
        "    status: active\n"
        "    evidence_excerpt: 根据银行业（资本）规则，CET1 比率不得低于 10.5%。\n"
        "    confidence: 0.98\n"
        "  - name: 流动性覆盖率达标下限\n"
        "    constraint_type: threshold\n"
        "    target_entity: 香港上海汇丰银行有限公司\n"
        "    target_property: lcr_ratio\n"
        "    operator: \">=\"\n"
        "    value: \"100%\"\n"
        "    expression: lcr_ratio >= 100%\n"
        "    severity: hard\n"
        "    status: active\n"
        "    evidence_excerpt: 流动性覆盖率（LCR）须持续保持在 100% 或以上。\n"
        "    confidence: 0.97\n"
        "```\n\n"
        "### 4.3 `manifest.json` 示例\n\n"
        "```json\n"
        "{\n"
        "  \"version\": \"1.0\",\n"
        "  \"updated_at\": \"2026-12-30T12:00:00Z\",\n"
        "  \"items\": [\n"
        "    {\n"
        "      \"doc_id\": \"doc_hsbc_2026_q2\",\n"
        "      \"title\": \"香港上海汇丰银行 2026Q2 资本与风控规范\",\n"
        "      \"source_type\": \"document\",\n"
        "      \"source_url\": \"https://example.com/reports/hsbc-2026-q2\",\n"
        "      \"source_file\": \"doc_hsbc_2026_q2.md\",\n"
        "      \"source_drive_file_id\": \"1AbCdEfGhIjKlMnOpQrStUvWxYz\",\n"
        "      \"content_hash\": \"sha256:9b74c9897bac770ffc029102a200c5de\",\n"
        "      \"tags\": [\"finance\", \"basel3\"],\n"
        "      \"created_at\": \"2026-12-30T11:30:00Z\",\n"
        "      \"status\": \"completed\",\n"
        "      \"result_files\": {\n"
        "        \"schema\": \"doc_hsbc_2026_q2.schema.linkml.yaml\",\n"
        "        \"data\": \"doc_hsbc_2026_q2.data.yaml\"\n"
        "      },\n"
        "      \"agent_model\": \"claude-opus-4-6\",\n"
        "      \"processed_at\": \"2026-12-30T11:58:00Z\",\n"
        "      \"imported_at\": null,\n"
        "      \"ontology_revision\": null,\n"
        "      \"error\": null\n"
        "    },\n"
        "    {\n"
        "      \"doc_id\": \"doc_payment_sla_v2\",\n"
        "      \"title\": \"PaymentGateway 微服务 SLA 与风控红线\",\n"
        "      \"source_type\": \"document\",\n"
        "      \"source_url\": \"\",\n"
        "      \"source_file\": \"doc_payment_sla_v2.md\",\n"
        "      \"source_drive_file_id\": \"1ZyXwVuTsRqPoNmLkJiHgFeDcBa\",\n"
        "      \"content_hash\": \"sha256:4f2a8c1e7b09d3512a6c9e8f1b2d3c4e\",\n"
        "      \"tags\": [\"architecture\", \"sla\"],\n"
        "      \"created_at\": \"2026-12-30T11:59:00Z\",\n"
        "      \"status\": \"pending\",\n"
        "      \"result_files\": null,\n"
        "      \"agent_model\": \"\",\n"
        "      \"processed_at\": null,\n"
        "      \"imported_at\": null,\n"
        "      \"ontology_revision\": null,\n"
        "      \"error\": null\n"
        "    }\n"
        "  ]\n"
        "}\n"
        "```\n\n"
        "---\n\n"
        "## 5. 提交前 6 项自检清单（Pre-Submission Self-Check）\n\n"
        "外部 Agent 将任务标记为 `completed` 前，必须逐项确认：\n\n"
        "1. **扁平目录与合法 YAML**：`<doc_id>.schema.linkml.yaml` 与 `<doc_id>.data.yaml` "
        "均位于根目录（无子目录），UTF-8 编码，能被 `yaml.safe_load` 解析为顶层映射（dict），"
        "无语法错误或 Tab 缩进错误。\n"
        "2. **LinkML Schema 结构完整性**：包含顶层 `id`、`name`、`prefixes`、`classes`、"
        "`slots`、`enums`；所有类/槽位/枚举标识符符合 NCName 规范；`is_a`、`slots`、"
        "`slot_usage`、`range` 无未定义引用；数值边界满足 `minimum_value <= maximum_value`。\n"
        "3. **业务域与对象类纯净度**：所有业务域 `api_name` 均为真实领域 `snake_case` "
        "且不在传输/存储黑名单中；所有对象类均为业务 `PascalCase`，"
        "不含任何章节标题、目录编号或纯格式噪音。\n"
        "4. **枚举与状态白名单合规**：`stateful_links` 中 `link_status` 严格属于 8 项 "
        "`LinkStatus` 白名单且无自环或悬空实体引用；`rules.modality`、`rules.rule_type`、"
        "`constraints.operator`、`constraints.severity` 均使用协议白名单值。\n"
        "5. **证据可追溯与数值保真**：每条关系、规则和约束均携带源自 `<doc_id>.md` 的真实 "
        "`evidence_excerpt`（`<= 200` 字符），数值与单位完全忠实于原文，严禁编造。\n"
        "6. **先产物后清单与乐观锁写回**：确认两个 YAML 文件已在 Drive 根目录写入成功，"
        "随后校验 `manifest.json` 的 `headRevisionId` / `modifiedTime` 并原地更新对应 "
        "`doc_id` 条目（冲突时重新读取按 `doc_id` 合并重试，严禁产生重复 `manifest.json`）。\n"
    )
