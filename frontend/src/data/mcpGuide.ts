export interface McpToolDoc {
  name: string;
  params: string;
  descZh: string;
  descEn: string;
}

export interface McpResourceDoc {
  uri: string;
  mimeType: string;
  descZh: string;
  descEn: string;
}

export interface McpExampleDoc {
  id: string;
  titleZh: string;
  titleEn: string;
  toolName: string;
  args: Record<string, unknown>;
}

export const MCP_TOOLS_CATALOG: McpToolDoc[] = [
  {
    name: "ontology_query_domains",
    params: "query, domains, object_types, include_schema",
    descZh: "列出动态发现的业务域及文档/实体/边/规则统计",
    descEn: "List discovered business domains with counts and schemas",
  },
  {
    name: "ontology_query_objects",
    params: "domain, object_types, query, semantic, period, where, include, page_token",
    descZh: "统一实体查询，支持四路混合检索、报告期切片、单位感知 where 表达式与游标分页",
    descEn: "Unified object query with hybrid recall, period slice, unit-aware where tree, and cursor paging",
  },
  {
    name: "ontology_query_links",
    params: "domain, link_types, statuses, source_object_types, has_condition",
    descZh: "查询有向带状态关系边（required / conditional / prohibited）及触发条件",
    descEn: "Query directed stateful links, statuses, and trigger conditions",
  },
  {
    name: "ontology_search_around",
    params: "source_object_ids, source_query, link_types, direction, depth (1-4)",
    descZh: "从起点对象或查询集出发做 1-4 跳关系穿透",
    descEn: "Multi-hop object set traversal (1-4 hops) along filtered links",
  },
  {
    name: "ontology_query_paths",
    params: "source, target, link_types, statuses, max_depth, directed",
    descZh: "查找两个实体之间的最短或受约束关系路径",
    descEn: "Find shortest or constrained relationship paths between two objects",
  },
  {
    name: "ontology_query_rules",
    params: "domain, modalities, statuses, subject_entity, query",
    descZh: "查询文档抽取的业务规则（MUST / SHOULD / FORBIDDEN / IF_THEN）",
    descEn: "Query extracted business & workflow rules by modality or subject",
  },
  {
    name: "ontology_query_constraints",
    params: "domain, severities, evaluation_statuses, target_entity, query",
    descZh: "查询量化/红线约束及其合规评估状态（pass / warning / breach / missing）",
    descEn: "Query quantitative/policy constraints joined with compliance status",
  },
  {
    name: "ontology_get_schema",
    params: "domain, format (catalog | linkml), query, document_id, include_enums, include_hierarchy, include_packages",
    descZh: "查看动态演进元模型（含 is_a 继承与枚举），或导出标准 LinkML YAML 与数据实例",
    descEn: "Inspect dynamic TBox schema catalog (with is_a hierarchy & enums) or export LinkML YAML",
  },
  {
    name: "ontology_query_tbox",
    params: "kind (classes | slots | link_types | enums | packages | all), domain, document_id, object_type, query, include_inherited",
    descZh: "直接查询已导入 LinkML 模型的 TBox 定义（类继承树、有效槽位、关系类型、枚举与已导入模型包）",
    descEn: "Query imported LinkML TBox definitions (classes with inheritance, effective slots, link types, enums, and packages)",
  },
  {
    name: "ontology_reason_paths",
    params: "source_type, target_type, include_inheritance, directed, max_depth, max_paths, domain",
    descZh: "在元模型图（LinkType + is_a 继承）上执行多跳模式路径推理，支持零实例场景",
    descEn: "Reason multi-hop schema paths between ObjectTypes across LinkTypes and is_a inheritance (works with 0 instances)",
  },
  {
    name: "ontology_analyze_impact",
    params: "target, target_kind (auto | object_type | link_type | slot | enum), domain, max_depth",
    descZh: "分析类、关系类型、槽位或枚举变更对子类、关联边、约束规则及实例的上下游影响范围",
    descEn: "Analyze upstream/downstream schema & instance blast radius for an ObjectType, LinkType, Slot, or Enum",
  },
  {
    name: "ontology_reason_validate",
    params: "object_type, properties, links, domain, include_inherited",
    descZh: "基于导入的 LinkML TBox、继承约束与业务规则校验候选对象载荷（支持零实例推理）",
    descEn: "Validate & reason over a candidate object payload against imported LinkML TBox, inherited constraints, and rules",
  },
  {
    name: "ontology_diagnose_schema",
    params: "domain",
    descZh: "输出本体健康度与覆盖率诊断报告（已导入 LinkML 包、孤立类、未用枚举、跨模式冲突与覆盖率）",
    descEn: "Diagnose ontology schema health, LinkML package inventory, domain coverage, orphans, and cross-schema conflicts",
  },
  {
    name: "ontology_get_evolution",
    params: "domain, document_id, limit",
    descZh: "读取文档收录/更新/删除触发的本体演进审计历史",
    descEn: "Read schema evolution history triggered by document changes",
  },
  {
    name: "ontology_query_object_set",
    params: "base, steps (filter | search_around | union | intersect | subtract), include, page_size",
    descZh: "执行链式 ObjectSet 代数运算与多跳关系穿透管道（含每步输入/输出轨迹）",
    descEn: "Execute composable multi-step ObjectSet algebraic and search_around pipeline with step trace",
  },
  {
    name: "ontology_simulate_change",
    params: "entity, object_type, domain, set_properties, add_links, remove_links",
    descZh: "内存隔离的 Kinetic What-If 假设推演，核验量化红线、禁连/必连边与条件触发规则",
    descEn: "In-memory Kinetic What-If guardrail simulation over constraints, stateful links, and rules",
  },
  {
    name: "ontology_get_entity_timeline",
    params: "entity, property_key",
    descZh: "查询实体跨报告期的多期属性事实演化轨迹与环比增减",
    descEn: "Retrieve multi-period entity property fact trajectories and period-over-period deltas",
  },
  {
    name: "ontology_manage_entity_duplicates",
    params: "action (suggest | merge), min_score, limit, source_entity_id, target_entity_id",
    descZh: "扫描跨文档重复实体候选对或执行受治理的实体消歧合并",
    descEn: "Discover duplicate entity candidates or execute governed entity merges",
  },
  {
    name: "drive_list_watches",
    params: "enabled_only",
    descZh: "列出已配置的 Google Drive 同步监控目录、待处理文档统计与后台轮询状态",
    descEn: "List configured Google Drive watched folders, pending counts, and scheduler status",
  },
  {
    name: "drive_sync_linkml",
    params: "action (sync | list), folder_id, folder_name, watch_id, file_ids, include_subfolders, force_reimport, access_token",
    descZh: "通过 Google Drive API 直接从用户配置的同步目录列出或拉取并导入全部成对/独立 LinkML YAML 模型",
    descEn: "List or pull and import paired/standalone LinkML YAML files directly from the configured Google Drive sync folder",
  },
  {
    name: "drive_scan_pending",
    params: "watch_id, folder_id, status, limit, auto_import_linkml, access_token",
    descZh: "扫描 Google Drive 同步目录，自动识别新发现、云端已更新或云端已移除的文档与 LinkML 产物",
    descEn: "Scan watched Google Drive folders to discover new, modified, or removed documents and LinkML artifacts",
  },
  {
    name: "drive_process_pending",
    params: "watch_id, folder_id, item_ids, include_updated, retry_failed, wait, access_token",
    descZh: "对 Drive 待处理新文档/更新文档启动自动入库、向量化与动态本体剖析",
    descEn: "Automatically ingest and dissect pending new/updated Google Drive documents",
  },
  {
    name: "import_linkml_package",
    params: "schema_yaml, data_yaml (optional), document_id, document_title, source_url, source_markdown",
    descZh: "导入 LinkML 模型包（支持 schema+data 成对 YAML、单文件复合包或纯 schema-only YAML）并幂等合并入本体库",
    descEn: "Import a LinkML package (paired schema+data, single-file bundle, or schema-only YAML) idempotently into the ontology",
  },
];

export const MCP_RESOURCES_CATALOG: McpResourceDoc[] = [
  {
    uri: "ontology://summary",
    mimeType: "application/json",
    descZh: "当前全局本体修订号、统计计数与活跃业务域概览",
    descEn: "Global ontology revision, counts, and active business domains",
  },
  {
    uri: "ontology://domains",
    mimeType: "application/json",
    descZh: "全部业务域目录及其关联的 ObjectType / LinkType 元模型",
    descEn: "All business domains with embedded ObjectType & LinkType schemas",
  },
  {
    uri: "ontology://tbox",
    mimeType: "application/json",
    descZh: "合并后的完整 LinkML TBox（含 is_a 继承层次、有效槽位、LinkType、枚举及已导入模型包）",
    descEn: "Merged LinkML TBox JSON (classes with is_a hierarchy, effective slots, link types, enums, and imported packages)",
  },
  {
    uri: "ontology://diagnostics",
    mimeType: "application/json",
    descZh: "本体模式健康度、LinkML 导入覆盖率、孤立类及跨模式冲突诊断报告",
    descEn: "Ontology schema health, LinkML coverage, orphan classes, and cross-schema conflict diagnostics",
  },
  {
    uri: "ontology://linkml",
    mimeType: "application/yaml",
    descZh: "从当前动态本体实时编译的标准 LinkML YAML 模型文件",
    descEn: "Live standards-compliant LinkML YAML compiled from the ontology",
  },
  {
    uri: "drive://inbox",
    mimeType: "application/json",
    descZh: "Google Drive 同步监控目录列表、待处理新文档收件箱与最近批处理进度",
    descEn: "Google Drive watched folders, pending sync inbox items, and recent batch job status",
  },
];

export const MCP_CALL_EXAMPLES: McpExampleDoc[] = [
  {
    id: "domains",
    titleZh: "1. 发现业务域",
    titleEn: "1. Discover Business Domains",
    toolName: "ontology_query_domains",
    args: { include_schema: true, page_size: 20 },
  },
  {
    id: "tbox-diagnose",
    titleZh: "2. 本体模式诊断与 TBox 覆盖分析",
    titleEn: "2. Ontology Schema Diagnostics & TBox Coverage",
    toolName: "ontology_diagnose_schema",
    args: {},
  },
  {
    id: "tbox-query",
    titleZh: "3. 查询导入的 LinkML TBox（含继承槽位与枚举）",
    titleEn: "3. Query Imported LinkML TBox (Classes, Slots & Enums)",
    toolName: "ontology_query_tbox",
    args: { kind: "all", include_inherited: true },
  },
  {
    id: "objects",
    titleZh: "4. 条件过滤实体（单位感知）",
    titleEn: "4. Unit-Aware Object Query",
    toolName: "ontology_query_objects",
    args: {
      where: { field: "cet1_ratio", op: "gte", value: 15 },
      include: ["constraints"],
      page_size: 10,
    },
  },
  {
    id: "links",
    titleZh: "5. 查询带条件关系边",
    titleEn: "5. Query Conditional Links",
    toolName: "ontology_query_links",
    args: { statuses: ["conditional", "prohibited"], page_size: 20 },
  },
  {
    id: "reason-validate",
    titleZh: "6. 零实例模式推理校验（TBox + 规则 + 约束）",
    titleEn: "6. Zero-ABox Schema & Constraint Reasoning Validation",
    toolName: "ontology_reason_validate",
    args: {
      object_type: "Loan",
      properties: { ltv: 85, currency: "HKD" },
      include_inherited: true,
    },
  },
  {
    id: "simulate",
    titleZh: "7. What-If 假设推演（Kinetic 合规护栏）",
    titleEn: "7. Kinetic What-If Guardrail Simulation",
    toolName: "ontology_simulate_change",
    args: {
      entity: "PaymentGateway",
      set_properties: { 支付延迟: "240ms" },
      add_links: [{ relation_type: "ACCESSES", target: "CoreLedgerDB" }],
    },
  },
  {
    id: "drive-sync-linkml",
    titleZh: "8. 从 Google Drive 同步目录拉取并导入 LinkML",
    titleEn: "8. Pull & Import LinkML from Google Drive Folder",
    toolName: "drive_sync_linkml",
    args: { include_subfolders: true, force_reimport: false },
  },
];

export function buildStdioConfig(): string {
  return JSON.stringify(
    {
      mcpServers: {
        "doc-tor-ontology": {
          command: "uv",
          args: ["run", "doc-tor", "mcp", "--data-dir", "/path/to/.doc-tor"],
        },
      },
    },
    null,
    2,
  );
}

export function buildHttpConfig(origin: string): string {
  return JSON.stringify(
    {
      mcpServers: {
        "doc-tor-ontology": {
          url: `${origin}/mcp`,
          headers: {
            "Content-Type": "application/json",
            Authorization: "Bearer <DOC_TOR_API_TOKEN>",
            "X-DocTor-Drive-Token": "<OPTIONAL_GOOGLE_DRIVE_OAUTH_TOKEN>",
            "X-DocTor-Drive-Folder-Id": "<OPTIONAL_USER_DRIVE_FOLDER_ID>",
          },
        },
      },
    },
    null,
    2,
  );
}

export function buildCurlSnippet(origin: string): string {
  return [
    `curl -sS -X POST ${origin}/mcp \\`,
    `  -H 'Content-Type: application/json' \\`,
    `  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'`,
  ].join("\n");
}

export function buildJsonRpcPayload(toolName: string, args: Record<string, unknown>): string {
  return JSON.stringify(
    {
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: {
        name: toolName,
        arguments: args,
      },
    },
    null,
    2,
  );
}
