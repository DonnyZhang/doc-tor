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
    params: "domain, object_types, query, where, include, order_by, aggregations",
    descZh: "统一实体查询，支持单位感知 where 表达式（如 cet1_ratio >= 15）与聚合",
    descEn: "Unified object query with unit-aware where tree and aggregations",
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
