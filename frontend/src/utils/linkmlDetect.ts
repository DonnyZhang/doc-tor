import type { DriveLinkMLArtifactKind } from "@/types/api";

export type ClientYamlKind = DriveLinkMLArtifactKind | "plain_yaml" | "not_yaml";

export interface LinkMLClientDetectionResult {
  isLinkML: boolean;
  kind: ClientYamlKind;
  reason: string;
}

const YAML_EXT_RE = /\.ya?ml$/i;
const SCHEMA_LINKML_EXT_RE = /\.schema\.linkml\.ya?ml$/i;
const LINKML_EXT_RE = /\.linkml\.ya?ml$/i;
const DATA_EXT_RE = /\.data\.ya?ml$/i;

const TOP_LEVEL_KEY_RE = /^([A-Za-z_][A-Za-z0-9_-]*)\s*:/gm;

const SCHEMA_SUPPORT_KEYS = new Set([
  "id",
  "prefixes",
  "slots",
  "enums",
  "default_prefix",
  "imports",
]);

const DATA_PRIMARY_KEYS = new Set([
  "entities",
  "stateful_links",
  "rules",
  "constraints",
]);

const DATA_SUPPORT_KEYS = new Set([
  "schema_id",
  "document_id",
  "source_document",
  "title",
]);

export function isYamlFilename(filename: string): boolean {
  return YAML_EXT_RE.test(filename.trim());
}

/**
 * 判断路径或文件名是否为离线任务控制清单 task-list.json / task_list.json（大小写不敏感）。
 */
export function isTaskListFile(pathOrName: string): boolean {
  const normalized = String(pathOrName ?? "").replace(/\\/g, "/").trim();
  if (!normalized) return false;
  const segments = normalized.split("/").filter(Boolean);
  if (!segments.length) return false;
  const base = (segments[segments.length - 1] ?? "").toLowerCase();
  return base === "task-list.json" || base === "task_list.json";
}

/**
 * 判断路径是否位于独立的 LinkML 子目录下（大小写不敏感目录段匹配）。
 */
export function isInsideLinkMLDir(pathOrName: string): boolean {
  const normalized = String(pathOrName ?? "").replace(/\\/g, "/").trim();
  if (!normalized) return false;
  const segments = normalized
    .split("/")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
  if (!segments.length) return false;
  const dirSegments = normalized.endsWith("/") ? segments : segments.slice(0, -1);
  return dirSegments.some((seg) => seg === "linkml");
}

/**
 * 从 LinkML 文件名推断文档 ID，支持剥离复合后缀与纯 .yaml/.yml 后缀。
 */
export function inferDocIdFromFilename(filename: string): string {
  return filename
    .trim()
    .replace(SCHEMA_LINKML_EXT_RE, "")
    .replace(LINKML_EXT_RE, "")
    .replace(DATA_EXT_RE, "")
    .replace(YAML_EXT_RE, "")
    .trim();
}

function collectTopLevelKeys(sampleText: string): Set<string> {
  const keys = new Set<string>();
  const cleaned = sampleText.replace(/^\uFEFF/, "");
  let match: RegExpExecArray | null;
  TOP_LEVEL_KEY_RE.lastIndex = 0;
  while ((match = TOP_LEVEL_KEY_RE.exec(cleaned)) !== null) {
    if (match[1]) keys.add(match[1]);
  }
  return keys;
}

function hasYamlLinkMLKeywords(keys: Set<string>, sampleText: string): {
  hasSchema: boolean;
  hasData: boolean;
  matchedKeywords: string[];
} {
  const matched: string[] = [];
  const hasClasses = keys.has("classes");
  const schemaHits = Array.from(SCHEMA_SUPPORT_KEYS).filter((k) => keys.has(k));
  const dataHits = Array.from(DATA_PRIMARY_KEYS).filter((k) => keys.has(k));
  const dataSupportHits = Array.from(DATA_SUPPORT_KEYS).filter((k) => keys.has(k));

  const hasSchema =
    (hasClasses && schemaHits.length >= 1) ||
    (keys.has("prefixes") && (keys.has("slots") || keys.has("enums") || keys.has("classes")));
  const hasData =
    keys.has("stateful_links") ||
    keys.has("schema_id") ||
    (dataHits.length >= 1 && dataSupportHits.length >= 1) ||
    (keys.has("entities") && (keys.has("rules") || keys.has("constraints")));

  if (hasClasses) matched.push("classes:");
  for (const k of schemaHits) {
    if (k === "prefixes" || k === "slots" || k === "enums") matched.push(`${k}:`);
  }
  if (keys.has("schema_id")) matched.push("schema_id:");
  if (keys.has("stateful_links")) matched.push("stateful_links:");
  if (keys.has("entities") && dataHits.length >= 1 && !matched.includes("stateful_links:")) {
    matched.push("entities:");
  }

  // 兜底检查：兼容带缩进或行首空白的典型关键字组合
  if (!hasSchema && !hasData && /schema_id\s*:/i.test(sampleText) && /stateful_links\s*:/i.test(sampleText)) {
    matched.push("schema_id:", "stateful_links:");
    return { hasSchema: false, hasData: true, matchedKeywords: Array.from(new Set(matched)) };
  }

  return {
    hasSchema,
    hasData,
    matchedKeywords: Array.from(new Set(matched)),
  };
}

/**
 * 轻量预检文件是否为 LinkML YAML 产物文件（按文件名后缀与前 64KB 文本内容）。
 */
export function detectLinkMLYamlContent(
  filename: string,
  sampleText: string,
): LinkMLClientDetectionResult {
  const trimmedName = filename.trim();
  if (!isYamlFilename(trimmedName)) {
    return { isLinkML: false, kind: "not_yaml", reason: "" };
  }

  const keys = collectTopLevelKeys(sampleText);
  const { hasSchema, hasData, matchedKeywords } = hasYamlLinkMLKeywords(keys, sampleText);

  if (SCHEMA_LINKML_EXT_RE.test(trimmedName)) {
    return {
      isLinkML: true,
      kind: hasData ? "linkml_bundle" : "linkml_schema",
      reason: "文件名符合 .schema.linkml.yaml/.yml 产物命名规范",
    };
  }
  if (LINKML_EXT_RE.test(trimmedName)) {
    return {
      isLinkML: true,
      kind: hasData ? "linkml_bundle" : "linkml_schema",
      reason: "文件名符合 .linkml.yaml/.yml 产物命名规范",
    };
  }
  if (DATA_EXT_RE.test(trimmedName)) {
    return {
      isLinkML: true,
      kind: hasSchema ? "linkml_bundle" : "linkml_data",
      reason: "文件名符合 .data.yaml/.yml 产物命名规范",
    };
  }

  if (hasSchema && hasData) {
    return {
      isLinkML: true,
      kind: "linkml_bundle",
      reason: `文件内容包含 LinkML 关键字（${matchedKeywords.join("、")}）`,
    };
  }
  if (hasSchema) {
    return {
      isLinkML: true,
      kind: "linkml_schema",
      reason: `文件内容包含 LinkML 关键字（${matchedKeywords.join("、")}）`,
    };
  }
  if (hasData) {
    return {
      isLinkML: true,
      kind: "linkml_data",
      reason: `文件内容包含 LinkML 关键字（${matchedKeywords.join("、")}）`,
    };
  }

  return { isLinkML: false, kind: "plain_yaml", reason: "" };
}

/**
 * 读取文件前 maxBytes 字节并执行 LinkML YAML 预检。
 */
export async function inspectFileForLinkML(
  file: File,
  maxBytes = 64 * 1024,
): Promise<LinkMLClientDetectionResult> {
  if (!isYamlFilename(file.name)) {
    return { isLinkML: false, kind: "not_yaml", reason: "" };
  }
  const headBlob = file.slice(0, maxBytes);
  let sampleText = "";
  if (typeof headBlob.text === "function") {
    sampleText = await headBlob.text();
  } else {
    sampleText = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result ?? ""));
      reader.onerror = () => reject(reader.error ?? new Error("读取文件预览失败"));
      reader.readAsText(headBlob, "utf-8");
    });
  }
  return detectLinkMLYamlContent(file.name, sampleText);
}

export function getLinkMLArtifactKindLabel(
  kind: string | null | undefined,
  pick: (zh: string, en: string) => string,
): string {
  switch (kind) {
    case "linkml_schema":
      return pick("Schema", "Schema");
    case "linkml_data":
      return pick("数据", "Data");
    case "linkml_bundle":
      return pick("复合包", "Bundle");
    default:
      return "LinkML";
  }
}
