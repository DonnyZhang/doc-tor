/* =====================================================================
   LinkML Schema View Normalizer & Query Helper
   Pure TypeScript (no YAML dependency) — merges backend dissection
   definitions with parsed LinkML schema_dict into clean view models.
   ===================================================================== */

import type {
  DissectEnum,
  DissectLinkType,
  DissectObjectType,
  DissectObjectTypeProperty,
  DissectSchemaRule,
  DocumentDissection,
  LinkMLBuildResult,
} from "@/types/api";

export const BOILERPLATE_LINKML_CLASSES = new Set([
  "DocumentOntologyModel",
  "OntologyEntity",
  "StatefulRelation",
]);

const PRIMITIVE_RANGES = new Set([
  "string",
  "str",
  "integer",
  "int",
  "float",
  "double",
  "decimal",
  "boolean",
  "bool",
  "date",
  "datetime",
  "time",
  "uri",
  "uriorcurie",
  "ncname",
  "objectidentifier",
  "nodeidentifier",
  "jsonpointer",
  "jsonpath",
  "sparqlpath",
  "any",
]);

export interface SchemaSlotItem {
  name: string;
  range: string;
  required: boolean;
  identifier: boolean;
  multivalued: boolean;
  minValue: string | null;
  maxValue: string | null;
  pattern: string;
  examples: string[];
  unit: string;
  enumValues: string[];
  description: string;
  isRelation: boolean;
  equalsConstraint: string;
  extraExpressions: string[];
}

export interface SchemaClassItem {
  name: string;
  displayName: string;
  isA: string;
  abstract: boolean;
  treeRoot: boolean;
  description: string;
  instanceCount: number;
  domainApiNames: string[];
  slots: SchemaSlotItem[];
  isBoilerplate: boolean;
  source: "dissection" | "schema_dict" | "merged";
}

export interface SchemaRelationItem {
  id: string;
  sourceClass: string;
  slotName: string;
  targetClass: string;
  cardinality: string;
  description: string;
  instanceCount: number;
  isBoilerplate: boolean;
  source: "dissection" | "schema_dict";
}

export interface SchemaEnumValueItem {
  text: string;
  description: string;
  meaning: string;
}

export interface SchemaEnumItem {
  name: string;
  description: string;
  values: SchemaEnumValueItem[];
}

export interface SchemaRuleItem {
  id: string;
  title: string;
  sourceLabel: string;
  constraintType: string;
  description: string;
  expression: string;
  kind: "rule" | "constraint" | "enum";
}

export interface LinkMLSchemaView {
  schemaSource: "imported" | "generated" | "unknown";
  hasImportedLinkml: boolean;
  classes: SchemaClassItem[];
  domainClasses: SchemaClassItem[];
  boilerplateClasses: SchemaClassItem[];
  relations: SchemaRelationItem[];
  domainRelations: SchemaRelationItem[];
  enums: SchemaEnumItem[];
  rules: SchemaRuleItem[];
  constraints: SchemaRuleItem[];
  totalSlotCount: number;
}

function asRecord(val: unknown): Record<string, unknown> | null {
  return val && typeof val === "object" && !Array.isArray(val)
    ? (val as Record<string, unknown>)
    : null;
}

function asString(val: unknown): string {
  if (typeof val === "string") return val.trim();
  if (typeof val === "number" || typeof val === "boolean") return String(val);
  return "";
}

function asScalarOrNull(val: unknown): string | null {
  if (val === null || val === undefined || val === "") return null;
  if (typeof val === "number" || typeof val === "string") {
    const s = String(val).trim();
    return s ? s : null;
  }
  return null;
}

function asExamples(val: unknown): string[] {
  if (!Array.isArray(val)) return [];
  const out: string[] = [];
  for (const item of val) {
    if (typeof item === "string" || typeof item === "number" || typeof item === "boolean") {
      const s = String(item).trim();
      if (s) out.push(s);
    } else {
      const rec = asRecord(item);
      if (rec) {
        const v = asString(rec.value) || asString(rec.description);
        if (v) out.push(v);
      }
    }
  }
  return out;
}

function extractUnit(slotDef: Record<string, unknown>): string {
  const unitVal = slotDef.unit;
  if (typeof unitVal === "string") return unitVal.trim();
  const unitRec = asRecord(unitVal);
  if (unitRec) {
    return (
      asString(unitRec.ucum_code) ||
      asString(unitRec.symbol) ||
      asString(unitRec.descriptive_name) ||
      asString(unitRec.abbreviation)
    );
  }
  const ann = asRecord(slotDef.annotations);
  if (ann) return asString(ann.unit);
  return "";
}

function formatCardinality(raw?: string, required?: boolean, multivalued?: boolean): string {
  if (raw && raw.trim()) {
    const upper = raw.trim().toUpperCase();
    if (upper === "ONE_TO_ONE") return "1..1";
    if (upper === "ONE_TO_MANY") return "0..*";
    if (upper === "MANY_TO_ONE") return "*..1";
    if (upper === "MANY_TO_MANY") return "*..*";
    return raw.trim();
  }
  if (multivalued) return required ? "1..*" : "0..*";
  return required ? "1..1" : "0..1";
}

function formatConditionBlock(val: unknown): string {
  if (!val) return "";
  if (typeof val === "string") return val.trim();
  const rec = asRecord(val);
  if (rec) {
    const desc = asString(rec.description);
    if (desc) return desc;
    const parts: string[] = [];
    for (const [k, v] of Object.entries(rec)) {
      if (v === null || v === undefined || v === "") continue;
      if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") {
        parts.push(`${k}: ${v}`);
      } else {
        try {
          parts.push(`${k}: ${JSON.stringify(v)}`);
        } catch {
          // ignore unserializable values
        }
      }
    }
    return parts.join("; ");
  }
  if (Array.isArray(val)) {
    return val.map((item) => formatConditionBlock(item)).filter(Boolean).join("; ");
  }
  return "";
}

function formatRuleExpression(
  preconditions?: unknown,
  postconditions?: unknown,
  elseconditions?: unknown,
): string {
  const pre = formatConditionBlock(preconditions);
  const post = formatConditionBlock(postconditions);
  const els = formatConditionBlock(elseconditions);
  const segments: string[] = [];
  if (pre) segments.push(`IF (${pre})`);
  if (post) segments.push(pre ? `THEN ${post}` : post);
  if (els) segments.push(`ELSE ${els}`);
  return segments.join(" ");
}

function extractConstraintExpressions(slotDef: Record<string, unknown>): string[] {
  const ann = asRecord(slotDef.annotations);
  if (!ann) return [];
  const raw = ann.constraint_expressions ?? ann.constraints;
  if (!raw) return [];
  if (typeof raw === "string") return raw.trim() ? [raw.trim()] : [];
  if (Array.isArray(raw)) {
    return raw
      .map((item) => {
        if (typeof item === "string") return item.trim();
        const r = asRecord(item);
        return r ? asString(r.expression) || asString(r.description) || asString(r.name) : "";
      })
      .filter(Boolean);
  }
  return [];
}

function parseEnumsFromSchemaDict(schemaDict: Record<string, unknown> | null): SchemaEnumItem[] {
  if (!schemaDict) return [];
  const enumsRec = asRecord(schemaDict.enums);
  if (!enumsRec) return [];

  const result: SchemaEnumItem[] = [];
  for (const [name, rawDef] of Object.entries(enumsRec)) {
    const def = asRecord(rawDef) ?? {};
    const values: SchemaEnumValueItem[] = [];
    const pv = def.permissible_values;
    const pvRec = asRecord(pv);
    if (pvRec) {
      for (const [key, vRaw] of Object.entries(pvRec)) {
        if (typeof vRaw === "string") {
          values.push({ text: key, description: vRaw.trim(), meaning: "" });
        } else {
          const vRec = asRecord(vRaw);
          values.push({
            text: asString(vRec?.text) || key,
            description: asString(vRec?.description),
            meaning: asString(vRec?.meaning),
          });
        }
      }
    } else if (Array.isArray(pv)) {
      for (const item of pv) {
        if (typeof item === "string") {
          values.push({ text: item.trim(), description: "", meaning: "" });
        } else {
          const vRec = asRecord(item);
          const text = asString(vRec?.text) || asString(vRec?.name);
          if (text) {
            values.push({
              text,
              description: asString(vRec?.description),
              meaning: asString(vRec?.meaning),
            });
          }
        }
      }
    }
    result.push({
      name,
      description: asString(def.description),
      values,
    });
  }
  return result;
}

function normalizeDissectEnums(rawEnums?: DissectEnum[]): SchemaEnumItem[] {
  if (!Array.isArray(rawEnums)) return [];
  return rawEnums
    .filter((e) => e && typeof e.name === "string" && e.name.trim())
    .map((e) => ({
      name: e.name.trim(),
      description: asString(e.description),
      values: Array.isArray(e.values)
        ? e.values
            .map((v) => ({
              text: asString(v?.text),
              description: asString(v?.description),
              meaning: asString(v?.meaning),
            }))
            .filter((v) => Boolean(v.text))
        : [],
    }));
}

function mergeEnums(
  dissectEnums: SchemaEnumItem[],
  schemaDictEnums: SchemaEnumItem[],
): SchemaEnumItem[] {
  const byName = new Map<string, SchemaEnumItem>();
  for (const e of dissectEnums) {
    byName.set(e.name.toLowerCase(), { ...e, values: [...e.values] });
  }
  for (const e of schemaDictEnums) {
    const key = e.name.toLowerCase();
    const existing = byName.get(key);
    if (!existing) {
      byName.set(key, { ...e, values: [...e.values] });
    } else {
      if (!existing.description && e.description) existing.description = e.description;
      if (existing.values.length === 0 && e.values.length > 0) {
        existing.values = [...e.values];
      } else if (e.values.length > 0) {
        const valMap = new Map(existing.values.map((v) => [v.text.toLowerCase(), v]));
        for (const v of e.values) {
          const found = valMap.get(v.text.toLowerCase());
          if (!found) {
            existing.values.push(v);
          } else {
            if (!found.description && v.description) found.description = v.description;
            if (!found.meaning && v.meaning) found.meaning = v.meaning;
          }
        }
      }
    }
  }
  return Array.from(byName.values());
}

function buildSlotFromDict(
  name: string,
  rawDef: Record<string, unknown>,
  defaultRange: string,
  classNamesLower: Set<string>,
  enumMap: Map<string, SchemaEnumItem>,
): SchemaSlotItem {
  const range = asString(rawDef.range) || defaultRange || "string";
  const rangeLower = range.toLowerCase();
  const enumDef = enumMap.get(rangeLower);
  const inlineEnumValues = Array.isArray(rawDef.enum_values)
    ? rawDef.enum_values.map((v) => asString(v)).filter(Boolean)
    : [];
  const enumValues = enumDef
    ? enumDef.values.map((v) => v.text)
    : inlineEnumValues;

  const isRelation =
    classNamesLower.has(rangeLower) &&
    !enumDef &&
    !PRIMITIVE_RANGES.has(rangeLower);

  const equalsParts: string[] = [];
  if (rawDef.equals_string !== undefined && rawDef.equals_string !== null) {
    equalsParts.push(`== "${rawDef.equals_string}"`);
  }
  if (rawDef.equals_number !== undefined && rawDef.equals_number !== null) {
    equalsParts.push(`== ${rawDef.equals_number}`);
  }
  if (rawDef.equals_expression !== undefined && rawDef.equals_expression !== null) {
    equalsParts.push(`== ${rawDef.equals_expression}`);
  }

  return {
    name,
    range,
    required: Boolean(rawDef.required),
    identifier: Boolean(rawDef.identifier || rawDef.key),
    multivalued: Boolean(rawDef.multivalued),
    minValue: asScalarOrNull(rawDef.minimum_value ?? rawDef.min_value),
    maxValue: asScalarOrNull(rawDef.maximum_value ?? rawDef.max_value),
    pattern: asString(rawDef.pattern),
    examples: asExamples(rawDef.examples),
    unit: extractUnit(rawDef),
    enumValues,
    description: asString(rawDef.description),
    isRelation,
    equalsConstraint: equalsParts.join("; "),
    extraExpressions: extractConstraintExpressions(rawDef),
  };
}

function buildSlotFromDissectProp(
  prop: DissectObjectTypeProperty,
  classNamesLower: Set<string>,
  enumMap: Map<string, SchemaEnumItem>,
): SchemaSlotItem {
  const range =
    asString(prop.range) ||
    asString(prop.value_type) ||
    asString(prop.type) ||
    "string";
  const rangeLower = range.toLowerCase();
  const enumDef = enumMap.get(rangeLower);
  const inlineEnums = Array.isArray(prop.enum_values)
    ? prop.enum_values.map((v) => asString(v)).filter(Boolean)
    : [];
  const enumValues = inlineEnums.length > 0
    ? inlineEnums
    : enumDef
      ? enumDef.values.map((v) => v.text)
      : [];

  return {
    name: prop.name,
    range,
    required: Boolean(prop.required),
    identifier: Boolean(prop.identifier),
    multivalued: Boolean(prop.multivalued),
    minValue: asScalarOrNull(prop.minimum_value ?? prop.min_value),
    maxValue: asScalarOrNull(prop.maximum_value ?? prop.max_value),
    pattern: asString(prop.pattern),
    examples: asExamples(prop.examples),
    unit: asString(prop.unit),
    enumValues,
    description: asString(prop.description),
    isRelation:
      classNamesLower.has(rangeLower) &&
      !enumDef &&
      !PRIMITIVE_RANGES.has(rangeLower),
    equalsConstraint: "",
    extraExpressions: [],
  };
}

function mergeSlot(primary: SchemaSlotItem, fallback?: SchemaSlotItem): SchemaSlotItem {
  if (!fallback) return primary;
  const primaryRangeLower = primary.range.trim().toLowerCase();
  const useFallbackRange =
    !primaryRangeLower ||
    primaryRangeLower === "string" ||
    primaryRangeLower === "enum";
  return {
    name: primary.name,
    range: useFallbackRange ? fallback.range || primary.range : primary.range,
    required: primary.required || fallback.required,
    identifier: primary.identifier || fallback.identifier,
    multivalued: primary.multivalued || fallback.multivalued,
    minValue: primary.minValue ?? fallback.minValue,
    maxValue: primary.maxValue ?? fallback.maxValue,
    pattern: primary.pattern || fallback.pattern,
    examples: primary.examples.length ? primary.examples : fallback.examples,
    unit: primary.unit || fallback.unit,
    enumValues: primary.enumValues.length ? primary.enumValues : fallback.enumValues,
    description: primary.description || fallback.description,
    isRelation: primary.isRelation || fallback.isRelation,
    equalsConstraint: primary.equalsConstraint || fallback.equalsConstraint,
    extraExpressions: primary.extraExpressions.length
      ? primary.extraExpressions
      : fallback.extraExpressions,
  };
}

function parseClassesFromSchemaDict(
  schemaDict: Record<string, unknown> | null,
  classNamesLower: Set<string>,
  enumMap: Map<string, SchemaEnumItem>,
): SchemaClassItem[] {
  if (!schemaDict) return [];
  const classesRec = asRecord(schemaDict.classes);
  if (!classesRec) return [];

  const topSlotsRec = asRecord(schemaDict.slots) ?? {};
  const defaultRange = asString(schemaDict.default_range) || "string";
  const result: SchemaClassItem[] = [];

  for (const [clsName, rawCls] of Object.entries(classesRec)) {
    const cls = asRecord(rawCls) ?? {};
    const slotMap = new Map<string, Record<string, unknown>>();

    // 1. Class `slots` referencing top-level `slots`
    if (Array.isArray(cls.slots)) {
      for (const sNameRaw of cls.slots) {
        const sName = asString(sNameRaw);
        if (!sName) continue;
        const topDef = asRecord(topSlotsRec[sName]) ?? {};
        slotMap.set(sName, { ...topDef });
      }
    }

    // 2. Class inline `attributes`
    const attrsRec = asRecord(cls.attributes);
    if (attrsRec) {
      for (const [attrName, rawAttr] of Object.entries(attrsRec)) {
        const prev = slotMap.get(attrName) ?? {};
        const attrDef = asRecord(rawAttr) ?? {};
        slotMap.set(attrName, { ...prev, ...attrDef });
      }
    }

    // 3. Class `slot_usage` overrides
    const usageRec = asRecord(cls.slot_usage);
    if (usageRec) {
      for (const [usageName, rawUsage] of Object.entries(usageRec)) {
        const prev = slotMap.get(usageName) ?? asRecord(topSlotsRec[usageName]) ?? {};
        const usageDef = asRecord(rawUsage) ?? {};
        slotMap.set(usageName, { ...prev, ...usageDef });
      }
    }

    const slots = Array.from(slotMap.entries()).map(([sName, def]) =>
      buildSlotFromDict(sName, def, defaultRange, classNamesLower, enumMap),
    );

    result.push({
      name: clsName,
      displayName: asString(cls.title) || clsName,
      isA: asString(cls.is_a),
      abstract: Boolean(cls.abstract),
      treeRoot: Boolean(cls.tree_root),
      description: asString(cls.description),
      instanceCount: 0,
      domainApiNames: [],
      slots,
      isBoilerplate: BOILERPLATE_LINKML_CLASSES.has(clsName),
      source: "schema_dict",
    });
  }

  return result;
}

function parseDissectObjectTypes(
  objectTypes: DissectObjectType[] | undefined,
  classNamesLower: Set<string>,
  enumMap: Map<string, SchemaEnumItem>,
): SchemaClassItem[] {
  if (!Array.isArray(objectTypes)) return [];
  return objectTypes
    .filter((ot) => ot && typeof ot.api_name === "string" && ot.api_name.trim())
    .map((ot) => {
      const name = ot.api_name.trim();
      const idSet = new Set(
        Array.isArray(ot.identifier_slots)
          ? ot.identifier_slots.map((s) => asString(s).toLowerCase()).filter(Boolean)
          : [],
      );
      const slots = Array.isArray(ot.properties)
        ? ot.properties
            .filter((p) => p && typeof p.name === "string" && p.name.trim())
            .map((p) => {
              const slot = buildSlotFromDissectProp(p, classNamesLower, enumMap);
              if (idSet.has(slot.name.trim().toLowerCase())) {
                slot.identifier = true;
              }
              return slot;
            })
        : [];
      return {
        name,
        displayName: asString(ot.display_name) || name,
        isA: asString(ot.is_a),
        abstract: Boolean(ot.abstract),
        treeRoot: Boolean(ot.tree_root),
        description: asString(ot.description),
        instanceCount: typeof ot.instance_count === "number" ? ot.instance_count : 0,
        domainApiNames: Array.isArray(ot.domain_api_names)
          ? ot.domain_api_names.map((d) => asString(d)).filter(Boolean)
          : [],
        slots,
        isBoilerplate: BOILERPLATE_LINKML_CLASSES.has(name),
        source: "dissection",
      };
    });
}

function mergeClasses(
  dissectClasses: SchemaClassItem[],
  dictClasses: SchemaClassItem[],
): SchemaClassItem[] {
  const byName = new Map<string, SchemaClassItem>();
  const dictMap = new Map(dictClasses.map((c) => [c.name.toLowerCase(), c]));

  for (const dc of dissectClasses) {
    const key = dc.name.toLowerCase();
    const fallback = dictMap.get(key);
    if (!fallback) {
      byName.set(key, dc);
      continue;
    }
    const mergedSlotsMap = new Map<string, SchemaSlotItem>();
    const fbSlotMap = new Map(fallback.slots.map((s) => [s.name.toLowerCase(), s]));
    for (const s of dc.slots) {
      mergedSlotsMap.set(s.name.toLowerCase(), mergeSlot(s, fbSlotMap.get(s.name.toLowerCase())));
    }
    for (const fs of fallback.slots) {
      const sk = fs.name.toLowerCase();
      if (!mergedSlotsMap.has(sk)) {
        mergedSlotsMap.set(sk, fs);
      }
    }
    byName.set(key, {
      ...dc,
      isA: dc.isA || fallback.isA,
      abstract: dc.abstract || fallback.abstract,
      treeRoot: dc.treeRoot || fallback.treeRoot,
      description: dc.description || fallback.description,
      slots: Array.from(mergedSlotsMap.values()),
      source: "merged",
    });
  }

  for (const fc of dictClasses) {
    const key = fc.name.toLowerCase();
    if (!byName.has(key)) {
      byName.set(key, fc);
    }
  }

  return Array.from(byName.values());
}

function parseDissectLinkTypes(linkTypes?: DissectLinkType[]): SchemaRelationItem[] {
  if (!Array.isArray(linkTypes)) return [];
  const out: SchemaRelationItem[] = [];
  for (const lt of linkTypes) {
    if (!lt || !lt.api_name) continue;
    const sources = Array.isArray(lt.source_object_types) && lt.source_object_types.length
      ? lt.source_object_types
      : ["*"];
    const targets = Array.isArray(lt.target_object_types) && lt.target_object_types.length
      ? lt.target_object_types
      : ["*"];
    const srcLabel = sources.join(" / ");
    const tgtLabel = targets.join(" / ");
    const isBoilerplate =
      sources.some((s) => BOILERPLATE_LINKML_CLASSES.has(s)) ||
      targets.some((t) => BOILERPLATE_LINKML_CLASSES.has(t));
    out.push({
      id: `dissect::${srcLabel}::${lt.api_name}::${tgtLabel}`,
      sourceClass: srcLabel,
      slotName: lt.api_name,
      targetClass: tgtLabel,
      cardinality: formatCardinality(lt.cardinality),
      description: asString(lt.description),
      instanceCount: typeof lt.instance_count === "number" ? lt.instance_count : 0,
      isBoilerplate,
      source: "dissection",
    });
  }
  return out;
}

function extractRelationsFromClasses(classes: SchemaClassItem[]): SchemaRelationItem[] {
  const out: SchemaRelationItem[] = [];
  for (const cls of classes) {
    for (const slot of cls.slots) {
      if (!slot.isRelation) continue;
      out.push({
        id: `schema::${cls.name}::${slot.name}::${slot.range}`,
        sourceClass: cls.name,
        slotName: slot.name,
        targetClass: slot.range,
        cardinality: formatCardinality(undefined, slot.required, slot.multivalued),
        description: slot.description,
        instanceCount: 0,
        isBoilerplate: cls.isBoilerplate || BOILERPLATE_LINKML_CLASSES.has(slot.range),
        source: "schema_dict",
      });
    }
  }
  return out;
}

function normalizeIdentKey(raw: string): string {
  return raw.trim().toLowerCase().replace(/[^a-z0-9]+/g, "");
}

function mergeRelations(
  dissectRels: SchemaRelationItem[],
  dictRels: SchemaRelationItem[],
): SchemaRelationItem[] {
  const seen = new Set<string>();
  const out: SchemaRelationItem[] = [];

  const keysFor = (r: SchemaRelationItem): string[] => {
    const sources = r.sourceClass
      .split(/\s*\/\s*/)
      .map(normalizeIdentKey)
      .filter(Boolean);
    const targets = r.targetClass
      .split(/\s*\/\s*/)
      .map(normalizeIdentKey)
      .filter(Boolean);
    const relKey = normalizeIdentKey(r.slotName);
    const keys: string[] = [];
    for (const s of sources.length ? sources : ["*"]) {
      for (const t of targets.length ? targets : ["*"]) {
        keys.push(`${s}::${relKey}::${t}`);
      }
    }
    return keys;
  };

  for (const r of dissectRels) {
    out.push(r);
    for (const k of keysFor(r)) seen.add(k);
  }
  for (const r of dictRels) {
    const ks = keysFor(r);
    if (ks.some((k) => seen.has(k))) continue;
    out.push(r);
    for (const k of ks) seen.add(k);
  }
  return out;
}

function normalizeSchemaRuleSource(sourceLabel: string): string {
  const low = sourceLabel.trim().toLowerCase();
  if (!low || low === "schema_rules" || low === "schema_dict" || low === "schema") {
    return "schema";
  }
  return sourceLabel.trim();
}

function parseDissectSchemaRules(rawRules?: DissectSchemaRule[]): SchemaRuleItem[] {
  if (!Array.isArray(rawRules)) return [];
  return rawRules
    .filter((r) => r && (r.title || r.description || r.expression))
    .map((r, idx) => {
      const rawSrc = asString(r.source).toLowerCase();
      const isInvariant = rawSrc === "invariant" || rawSrc === "invariants";
      const sourceLabel = normalizeSchemaRuleSource(
        asString(r.class_name) || (isInvariant ? "" : asString(r.source)) || "schema",
      );
      const expr =
        asString(r.expression) ||
        formatRuleExpression(r.preconditions, r.postconditions, r.elseconditions);
      return {
        id: `drule::${idx}::${sourceLabel}::${r.title}`,
        title: asString(r.title) || (isInvariant ? `Invariant ${idx + 1}` : `Rule ${idx + 1}`),
        sourceLabel,
        constraintType: isInvariant ? "invariant" : "rule",
        description: asString(r.description),
        expression: expr,
        kind: "rule",
      };
    });
}

function parseRulesFromSchemaDict(schemaDict: Record<string, unknown> | null): SchemaRuleItem[] {
  if (!schemaDict) return [];
  const out: SchemaRuleItem[] = [];

  const pushRuleEntry = (sourceLabel: string, fallbackTitle: string, raw: unknown) => {
    const normSource = normalizeSchemaRuleSource(sourceLabel);
    if (typeof raw === "string") {
      if (raw.trim()) {
        out.push({
          id: `srule::${normSource}::${fallbackTitle}::${raw.slice(0, 24)}`,
          title: fallbackTitle,
          sourceLabel: normSource,
          constraintType: "rule",
          description: raw.trim(),
          expression: "",
          kind: "rule",
        });
      }
      return;
    }
    const rec = asRecord(raw);
    if (!rec) return;
    const title = asString(rec.title) || asString(rec.name) || fallbackTitle;
    const description = asString(rec.description);
    const expression =
      formatRuleExpression(rec.preconditions, rec.postconditions, rec.elseconditions) ||
      asString(rec.expression);
    if (!title && !description && !expression) return;
    out.push({
      id: `srule::${normSource}::${title}`,
      title,
      sourceLabel: normSource,
      constraintType: "rule",
      description,
      expression,
      kind: "rule",
    });
  };

  const pushInvariantEntry = (clsName: string, fallbackTitle: string, raw: unknown) => {
    const rec = asRecord(raw);
    const expr = typeof raw === "string" ? raw.trim() : asString(rec?.expression);
    const desc = rec ? asString(rec.description) : "";
    const title = (rec ? asString(rec.title) || asString(rec.name) : "") || fallbackTitle;
    if (expr || desc) {
      out.push({
        id: `inv::${clsName}::${title}`,
        title,
        sourceLabel: normalizeSchemaRuleSource(clsName),
        constraintType: "invariant",
        description: desc,
        expression: expr,
        kind: "rule",
      });
    }
  };

  // Top-level schema rules
  const topRules = schemaDict.rules;
  if (Array.isArray(topRules)) {
    topRules.forEach((r, idx) => pushRuleEntry("schema", `Rule ${idx + 1}`, r));
  } else {
    const topRulesRec = asRecord(topRules);
    if (topRulesRec) {
      for (const [key, r] of Object.entries(topRulesRec)) {
        pushRuleEntry("schema", key, r);
      }
    }
  }

  // Class-level rules & invariants
  const classesRec = asRecord(schemaDict.classes);
  if (classesRec) {
    for (const [clsName, rawCls] of Object.entries(classesRec)) {
      if (BOILERPLATE_LINKML_CLASSES.has(clsName)) continue;
      const cls = asRecord(rawCls);
      if (!cls) continue;

      if (Array.isArray(cls.rules)) {
        cls.rules.forEach((r, idx) => pushRuleEntry(clsName, `${clsName} rule ${idx + 1}`, r));
      } else {
        const rulesRec = asRecord(cls.rules);
        if (rulesRec) {
          for (const [key, r] of Object.entries(rulesRec)) {
            pushRuleEntry(clsName, key, r);
          }
        }
      }

      if (Array.isArray(cls.invariants)) {
        cls.invariants.forEach((inv, idx) =>
          pushInvariantEntry(clsName, `Invariant ${idx + 1}`, inv),
        );
      } else {
        const invRec = asRecord(cls.invariants);
        if (invRec) {
          for (const [key, inv] of Object.entries(invRec)) {
            pushInvariantEntry(clsName, key, inv);
          }
        }
      }
    }
  }

  return out;
}

function deriveConstraintsFromClasses(classes: SchemaClassItem[]): SchemaRuleItem[] {
  const out: SchemaRuleItem[] = [];
  for (const cls of classes) {
    if (cls.isBoilerplate) continue;
    for (const slot of cls.slots) {
      const target = `${cls.name}.${slot.name}`;
      if (slot.required) {
        out.push({
          id: `c::req::${target}`,
          title: target,
          sourceLabel: cls.name,
          constraintType: "required",
          description: slot.description,
          expression: "required",
          kind: "constraint",
        });
      }
      if (slot.minValue !== null) {
        out.push({
          id: `c::min::${target}::${slot.minValue}`,
          title: target,
          sourceLabel: cls.name,
          constraintType: "min",
          description: slot.description,
          expression: `>= ${slot.minValue}${slot.unit ? ` ${slot.unit}` : ""}`,
          kind: "constraint",
        });
      }
      if (slot.maxValue !== null) {
        out.push({
          id: `c::max::${target}::${slot.maxValue}`,
          title: target,
          sourceLabel: cls.name,
          constraintType: "max",
          description: slot.description,
          expression: `<= ${slot.maxValue}${slot.unit ? ` ${slot.unit}` : ""}`,
          kind: "constraint",
        });
      }
      if (slot.pattern) {
        out.push({
          id: `c::pat::${target}::${slot.pattern}`,
          title: target,
          sourceLabel: cls.name,
          constraintType: "pattern",
          description: slot.description,
          expression: `/${slot.pattern}/`,
          kind: "constraint",
        });
      }
      if (slot.equalsConstraint) {
        out.push({
          id: `c::eq::${target}::${slot.equalsConstraint}`,
          title: target,
          sourceLabel: cls.name,
          constraintType: "equals",
          description: slot.description,
          expression: slot.equalsConstraint,
          kind: "constraint",
        });
      }
      for (const expr of slot.extraExpressions) {
        out.push({
          id: `c::expr::${target}::${expr}`,
          title: target,
          sourceLabel: cls.name,
          constraintType: "expression",
          description: slot.description,
          expression: expr,
          kind: "constraint",
        });
      }
      if (slot.enumValues.length > 0) {
        const preview = slot.enumValues.slice(0, 8).join(" | ");
        const suffix = slot.enumValues.length > 8 ? ` | +${slot.enumValues.length - 8}` : "";
        out.push({
          id: `c::enum::${target}::${slot.range}`,
          title: target,
          sourceLabel: cls.name,
          constraintType: "enum",
          description: slot.range,
          expression: `in [${preview}${suffix}]`,
          kind: "enum",
        });
      }
    }
  }
  return out;
}

function dedupeRuleItems(items: SchemaRuleItem[]): SchemaRuleItem[] {
  const byKey = new Map<string, SchemaRuleItem>();
  for (const item of items) {
    const srcNorm = normalizeSchemaRuleSource(item.sourceLabel).toLowerCase();
    const titleNorm = item.title.trim().toLowerCase().replace(/\s+/g, " ");
    const k =
      item.kind === "rule"
        ? `rule::${srcNorm}::${titleNorm}`
        : `${item.kind}::${srcNorm}::${titleNorm}::${item.constraintType.toLowerCase()}::${item.expression.toLowerCase()}`;
    const existing = byKey.get(k);
    if (!existing) {
      byKey.set(k, { ...item });
      continue;
    }
    if (!existing.expression && item.expression) {
      existing.expression = item.expression;
    }
    if (!existing.description && item.description) {
      existing.description = item.description;
    }
    if (existing.constraintType === "rule" && item.constraintType === "invariant") {
      existing.constraintType = "invariant";
    }
  }
  return Array.from(byKey.values());
}

/**
 * Multi-token, case-insensitive search matcher across arbitrary text fragments.
 */
export function matchesSchemaQuery(
  textParts: Array<string | number | boolean | null | undefined>,
  query: string,
): boolean {
  const normalizedQuery = query.trim().toLowerCase();
  if (!normalizedQuery) return true;
  const tokens = normalizedQuery.split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return true;
  const haystack = textParts
    .filter((p) => p !== null && p !== undefined && p !== "")
    .map((p) => String(p).toLowerCase())
    .join(" ");
  return tokens.every((tok) => haystack.includes(tok));
}

export function buildLinkMLSchemaView(
  dissection: DocumentDissection | null | undefined,
  linkmlModel: LinkMLBuildResult | null | undefined,
): LinkMLSchemaView {
  const schemaDict = asRecord(linkmlModel?.schema_dict);

  const schemaSource: "imported" | "generated" | "unknown" =
    linkmlModel?.schema_source === "imported" ||
    dissection?.schema_source === "imported_linkml" ||
    dissection?.has_imported_linkml === true ||
    Boolean(dissection?.summary?.has_imported_linkml)
      ? "imported"
      : linkmlModel?.schema_source === "generated" || dissection?.schema_source === "extracted"
        ? "generated"
        : "unknown";

  const enums = mergeEnums(
    normalizeDissectEnums(dissection?.enums),
    parseEnumsFromSchemaDict(schemaDict),
  );
  const enumMap = new Map(enums.map((e) => [e.name.toLowerCase(), e]));

  // Collect all known class names (case-insensitive) for relation slot detection
  const classNamesLower = new Set<string>();
  const classesRec = asRecord(schemaDict?.classes);
  if (classesRec) {
    for (const clsName of Object.keys(classesRec)) {
      classNamesLower.add(clsName.toLowerCase());
    }
  }
  if (Array.isArray(dissection?.object_types)) {
    for (const ot of dissection.object_types) {
      if (ot?.api_name) classNamesLower.add(ot.api_name.trim().toLowerCase());
    }
  }

  const dissectClasses = parseDissectObjectTypes(dissection?.object_types, classNamesLower, enumMap);
  const dictClasses = parseClassesFromSchemaDict(schemaDict, classNamesLower, enumMap);
  const classes = mergeClasses(dissectClasses, dictClasses);

  const domainClasses = classes.filter((c) => !c.isBoilerplate);
  const boilerplateClasses = classes.filter((c) => c.isBoilerplate);

  const relations = mergeRelations(
    parseDissectLinkTypes(dissection?.link_types),
    extractRelationsFromClasses(classes),
  );
  const domainRelations = relations.filter((r) => !r.isBoilerplate);

  const rules = dedupeRuleItems([
    ...parseDissectSchemaRules(dissection?.schema_rules),
    ...parseRulesFromSchemaDict(schemaDict),
  ]);

  const constraints = dedupeRuleItems(deriveConstraintsFromClasses(classes));

  const totalSlotCount = domainClasses.reduce((sum, cls) => sum + cls.slots.length, 0);

  return {
    schemaSource,
    hasImportedLinkml: schemaSource === "imported",
    classes,
    domainClasses,
    boilerplateClasses,
    relations,
    domainRelations,
    enums,
    rules,
    constraints,
    totalSlotCount,
  };
}
