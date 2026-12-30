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
    params: "domain, format (catalog | linkml)",
    descZh: "查看动态演进元模型，或导出标准 LinkML YAML 与强类型数据实例",
    descEn: "Inspect dynamic schema catalog or export LinkML YAML + instances",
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
    name: "drive_scan_pending",
    params: "watch_id, status, limit",
    descZh: "扫描 Google Drive 同步目录，自动识别新发现、云端已更新或云端已移除的文档",
    descEn: "Scan watched Google Drive folders to discover new, modified, or removed documents",
  },
  {
    name: "drive_process_pending",
    params: "watch_id, item_ids, include_updated, retry_failed, wait",
    descZh: "对 Drive 待处理新文档/更新文档启动自动入库、向量化与动态本体剖析",
    descEn: "Automatically ingest and dissect pending new/updated Google Drive documents",
  },
  {
    name: "import_linkml_package",
    params: "schema_yaml, data_yaml, document_id, document_title, source_url, source_markdown",
    descZh: "直接导入外部离线 Agent 生成的成对 LinkML 模型包（schema.linkml.yaml + data.yaml）并幂等合并入动态本体库",
    descEn: "Import a paired LinkML schema + data YAML package produced by an offline Agent and idempotently upsert it into the ontology",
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
    id: "objects",
    titleZh: "2. 条件过滤实体（单位感知）",
    titleEn: "2. Unit-Aware Object Query",
    toolName: "ontology_query_objects",
    args: {
      where: { field: "cet1_ratio", op: "gte", value: 15 },
      include: ["constraints"],
      page_size: 10,
    },
  },
  {
    id: "links",
    titleZh: "3. 查询带条件关系边",
    titleEn: "3. Query Conditional Links",
    toolName: "ontology_query_links",
    args: { statuses: ["conditional", "prohibited"], page_size: 20 },
  },
  {
    id: "simulate",
    titleZh: "4. What-If 假设推演（Kinetic 合规护栏）",
    titleEn: "4. Kinetic What-If Guardrail Simulation",
    toolName: "ontology_simulate_change",
    args: {
      entity: "PaymentGateway",
      set_properties: { 支付延迟: "240ms" },
      add_links: [{ relation_type: "ACCESSES", target: "CoreLedgerDB" }],
    },
  },
  {
    id: "drive-scan",
    titleZh: "5. 扫描 Google Drive 待处理新文档",
    titleEn: "5. Scan Google Drive Pending Documents",
    toolName: "drive_scan_pending",
    args: { status: "pending", limit: 20 },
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
