/* =====================================================================
   TypeScript API Contracts (DTOs & ViewModels)
   ===================================================================== */

export type LangCode = "zh-CN" | "en";
export type ThemeMode = "light" | "dark";
export type ToastSeverity = "info" | "success" | "warning" | "error";

export interface HealthResponse {
  status: string;
  version: string;
}

export interface DocumentItem {
  id: string;
  title: string;
  source_path?: string | null;
  format: string;
  content_hash?: string;
  tags?: string[];
  chunk_count?: number;
  created_at: string;
  updated_at?: string;
  markdown?: string;
  metadata?: Record<string, unknown>;
}

export interface DriveSyncMeta {
  uploaded: boolean;
  reused?: boolean;
  folder_id?: string;
  folder_name?: string;
  file_id?: string;
  filename?: string;
  temp_file_deleted?: boolean;
  reason?: string | null;
}

export type CapturedPayloadKind =
  | "wechat_html"
  | "x_fxtwitter_json"
  | "x_html"
  | "markdown";

export interface CapturedImageAsset {
  original_url: string;
  drive_file_id: string;
  rel_path: string;
  mime_type: "image/png" | "image/jpeg" | "image/webp" | "image/gif" | "image/avif";
  sha256?: string;
  size_bytes?: number;
}

export interface CapturedIngestBasePayload {
  url: string;
  final_url?: string | null;
  title?: string | null;
  author?: string | null;
  published_time?: string | null;
  tags?: string[] | null;
  metadata?: Record<string, unknown>;
  image_assets?: CapturedImageAsset[];
  failed_image_urls?: string[];
  compile_wiki?: boolean;
  save_to_drive?: boolean | null;
  drive_folder_id?: string | null;
  drive_folder_name?: string | null;
  defer_ontology?: boolean;
}

export type CapturedIngestRequest =
  | (CapturedIngestBasePayload & {
      payload_kind: "wechat_html" | "x_html";
      html: string;
      x_payload?: never;
      markdown?: never;
    })
  | (CapturedIngestBasePayload & {
      payload_kind: "x_fxtwitter_json";
      x_payload: Record<string, unknown>;
      html?: never;
      markdown?: never;
    })
  | (CapturedIngestBasePayload & {
      payload_kind: "markdown";
      markdown: string;
      html?: never;
      x_payload?: never;
    });

export interface CapturedIngestResult extends IngestDocumentResult {
  images_saved: number;
  images_failed: number;
  canonical_url: string;
}

export interface IngestDocumentResult {
  document_id: string;
  title: string;
  format: string;
  chunks: number;
  entities: number;
  links: number;
  rules: number;
  constraints: number;
  domains: string[];
  ontology_revision: number;
  wiki_pages: string[];
  deduplicated: boolean;
  updated: boolean;
  run_id?: string | null;
  ontology_deferred?: boolean;
  drive_file?: Record<string, unknown>;
  drive_sync?: DriveSyncMeta;
}

export interface DocumentTagCount {
  tag: string;
  count: number;
}

export interface ProcessingLogEntry {
  id?: number | string;
  run_id?: string;
  document_id?: string | null;
  stage: string;
  level: "info" | "warning" | "error" | string;
  message: string;
  duration_ms?: number | null;
  details?: Record<string, unknown>;
  created_at?: string;
}

export interface ProcessingRunSummary {
  id: string;
  document_id?: string | null;
  source_label?: string;
  trigger?: string;
  status: string;
  summary?: Record<string, unknown>;
  log_count?: number;
  started_at?: string;
  finished_at?: string | null;
  logs?: ProcessingLogEntry[];
  // Optional legacy compat fields
  run_id?: string;
  document_title?: string;
  source?: string;
  duration_ms?: number | null;
  event_count?: number;
  error_count?: number;
  warning_count?: number;
}

export interface DocumentLogsResponse {
  document_id: string;
  runs: ProcessingRunSummary[];
}

export interface EntityInstance {
  id: string;
  name: string;
  entity_type: string;
  canonical_key?: string;
  scope?: string;
  aliases?: string[];
  summary?: string;
  properties: Record<string, unknown>;
  source_doc_ids?: string[];
  source_chunk_ids?: string[];
  source_document_ids?: string[];
  created_at?: string;
  updated_at?: string;
}

export type LinkStatus =
  | "active"
  | "required"
  | "conditional"
  | "prohibited"
  | "deprecated"
  | "planned"
  | "inactive"
  | "unknown"
  | "pending"
  | string;

export interface RelationLink {
  id: string;
  source_entity_id: string;
  target_entity_id: string;
  relation_type: string;
  status?: LinkStatus;
  condition?: string;
  evidence_excerpt?: string;
  properties?: Record<string, unknown>;
  weight?: number;
  source_doc_id?: string;
  source_document_id?: string;
  evidence_chunk_id?: string | null;
  created_at?: string;
}

export interface DissectionLink {
  id: string;
  source_id?: string;
  source?: string;
  target_id?: string;
  target?: string;
  source_entity_id?: string;
  target_entity_id?: string;
  relation_type: string;
  status?: LinkStatus;
  condition?: string;
  evidence_excerpt?: string;
  properties?: Record<string, unknown>;
  weight?: number;
  source_doc_id?: string;
}

export interface OntologyPropertySpec {
  name: string;
  type?: string;
  value_type?: string;
  description?: string;
  required?: boolean;
  unit?: string;
}

export interface OntologyType {
  name: string;
  description: string;
  properties?: OntologyPropertySpec[];
}

export interface EntityNeighborsResponse {
  entity: EntityInstance;
  neighbors: EntityInstance[];
  links: RelationLink[];
}

export interface OntologyRule {
  id: string;
  document_id: string;
  name: string;
  rule_type: string;
  modality: string;
  status?: string;
  condition?: string;
  action: string;
  subject_entities?: string[];
  subject_entity?: string;
  evidence_chunk_id?: string | null;
  evidence_excerpt?: string;
  confidence?: number;
  created_at?: string;
}

export interface OntologyConstraint {
  id: string;
  document_id: string;
  name: string;
  constraint_type: string;
  target_entity: string;
  target_property: string;
  operator: string;
  value: string;
  severity: string;
  status?: string;
  expression?: string;
  evidence_chunk_id?: string | null;
  evidence_excerpt?: string;
  confidence?: number;
  created_at?: string;
}

export interface DissectObjectTypeProperty {
  name: string;
  range?: string;
  type?: string;
  value_type?: string;
  description?: string;
  required?: boolean;
  identifier?: boolean;
  multivalued?: boolean;
  unit?: string;
  min_value?: number | string | null;
  max_value?: number | string | null;
  minimum_value?: number | string | null;
  maximum_value?: number | string | null;
  pattern?: string;
  examples?: unknown[];
  enum_values?: string[];
  observed_count?: number;
}

export interface DissectObjectType {
  api_name: string;
  display_name?: string;
  description?: string;
  properties?: DissectObjectTypeProperty[];
  allowed_relations?: string[];
  domain_api_names?: string[];
  instance_count?: number;
  is_a?: string;
  abstract?: boolean;
  tree_root?: boolean;
  identifier_slots?: string[];
}

export interface DissectLinkType {
  api_name: string;
  display_name?: string;
  description?: string;
  source_object_types?: string[];
  target_object_types?: string[];
  cardinality?: string;
  domain_api_names?: string[];
  instance_count?: number;
}

export interface DissectEnumValue {
  text: string;
  description?: string;
  meaning?: string;
}

export interface DissectEnum {
  name: string;
  description?: string;
  values?: DissectEnumValue[];
}

export interface DissectSchemaRule {
  class_name?: string;
  title: string;
  description?: string;
  expression?: string;
  preconditions?: unknown;
  postconditions?: unknown;
  elseconditions?: unknown;
  source?: string;
}

export interface DocumentDissection {
  document_id: string;
  title: string;
  format?: string;
  entities: EntityInstance[];
  links: DissectionLink[];
  rules: OntologyRule[];
  constraints: OntologyConstraint[];
  object_types?: DissectObjectType[];
  link_types?: DissectLinkType[];
  enums?: DissectEnum[];
  schema_rules?: DissectSchemaRule[];
  has_imported_linkml?: boolean;
  schema_source?: "imported_linkml" | "extracted" | string;
  summary?: Record<string, unknown>;
}

export interface ComplianceAlert {
  level: "critical" | "warning" | "watch" | string;
  entity?: string;
  property?: string;
  message: string;
}

export interface ConstraintCheckResult {
  constraint_id?: string;
  constraint_name?: string;
  constraint_type?: string;
  severity?: string;
  target_entity?: string;
  matched_entity?: string;
  target_property?: string;
  matched_property?: string;
  operator: string;
  expected_value?: string;
  actual_value?: string;
  status: "pass" | "warning" | "breach" | "missing" | "info" | string;
  margin?: number | null;
  margin_display?: string;
  headroom_pct?: number | null;
  explanation?: string;
  evidence_excerpt?: string;
}

export interface ComplianceReport {
  scope?: string;
  title?: string;
  score: number;
  grade: string;
  counts: {
    pass?: number;
    warning?: number;
    breach?: number;
    missing?: number;
    info?: number;
  };
  alerts: ComplianceAlert[];
  checks: ConstraintCheckResult[];
}

export interface PropertyDelta {
  entity_name: string;
  property_key: string;
  change_type: "changed" | "added" | "removed" | string;
  base_value?: string;
  target_value?: string;
  numeric_delta?: number | null;
  delta_display?: string;
  pct_change?: number | null;
  trend?: "up" | "down" | "flat" | string;
  alert?: string;
}

export interface LinkStateChange {
  source: string;
  relation_type: string;
  target: string;
  change_type: "status_changed" | "added" | "removed" | string;
  base_status?: string;
  target_status?: string;
  base_condition?: string;
  target_condition?: string;
}

export interface RuleChange {
  change_type: "added" | "removed" | string;
  name: string;
  rule_type?: string;
  modality?: string;
  base_summary?: string;
  target_summary?: string;
}

export interface ConstraintChange {
  change_type: "modified" | "added" | "removed" | string;
  entity: string;
  property_name: string;
  operator: string;
  base_value?: string;
  target_value?: string;
  expression?: string;
}

export interface TrendAlert {
  level: string;
  category?: string;
  entity?: string;
  property?: string;
  delta?: string;
  message: string;
}

export interface OntologyDiffReport {
  base_document_id: string;
  base_title: string;
  target_document_id: string;
  target_title: string;
  summary: {
    properties_changed?: number;
    properties_added?: number;
    properties_removed?: number;
    links_status_changed?: number;
    links_added?: number;
    links_removed?: number;
    rules_added?: number;
    rules_removed?: number;
    constraints_modified?: number;
    constraints_added?: number;
    constraints_removed?: number;
    trend_alerts?: number;
  };
  property_deltas: PropertyDelta[];
  link_changes: LinkStateChange[];
  rule_changes: RuleChange[];
  constraint_changes: ConstraintChange[];
  trend_alerts: TrendAlert[];
}

export interface SearchHit {
  chunk_id: string;
  document_id: string;
  document_title?: string;
  heading?: string;
  heading_path?: string[];
  matched_entities?: string[];
  location?: Record<string, unknown> | null;
  content: string;
  score: number;
  scores_by_channel?: Record<string, number>;
  channel?: string;
  channels?: string[];
}

export interface RagCitation {
  index?: number;
  document_id?: string;
  document_title?: string;
  chunk_id?: string;
  heading?: string;
  excerpt?: string;
  score?: number;
  location?: Record<string, unknown> | null;
}

export interface RagAnswer {
  question?: string;
  query?: string;
  answer: string;
  citations: RagCitation[];
  hits?: SearchHit[];
  related_entities?: EntityInstance[];
  grounded?: boolean;
  abstained?: boolean;
  invalid_citations?: number[];
  conversation_id?: string | null;
  saved_wiki_slug?: string | null;
  error?: string | null;
  streaming?: boolean;
}

export interface ConversationMessage {
  id?: string;
  conversation_id?: string;
  role: "user" | "assistant" | "system" | string;
  content: string;
  citations?: RagCitation[];
  meta?: Record<string, unknown>;
  created_at?: string;
}

export interface ConversationSummary {
  id: string;
  title: string;
  message_count?: number;
  updated_at?: string;
  created_at?: string;
}

export interface ConversationDetail extends ConversationSummary {
  messages: ConversationMessage[];
}

export interface WikiPageSummary {
  slug: string;
  title: string;
  page_type: string;
  body?: string;
  frontmatter?: Record<string, unknown>;
  links?: string[];
  updated_at?: string;
  // Optional legacy compat fields
  content?: string;
  revision?: number;
  sources?: string[];
  tags?: string[];
}

export interface WikiPageDetail extends WikiPageSummary {
  body: string;
  content?: string;
  frontmatter?: Record<string, unknown>;
  links?: string[];
}

export interface WikiLintIssue {
  severity: "error" | "warning" | string;
  rule_id?: string;
  category: string;
  code?: string;
  page_slug: string;
  message: string;
  suggestion?: string;
  slug?: string;
}

export interface DoctorCheck {
  name: string;
  status: string;
  detail: string;
}

export interface DoctorNetworkProbe {
  url: string;
  ok: boolean;
  status?: number;
  error?: string;
}

export interface DoctorEmbeddingFingerprint {
  status: "ok" | "empty" | "mismatch" | string;
  stored?: {
    provider?: string | null;
    model?: string | null;
    dim?: number | null;
    dims?: number[];
  };
  current?: {
    provider?: string | null;
    model?: string | null;
    dim?: number | null;
  };
  reason?: string | null;
  // Optional legacy compat fields
  model?: string;
  dim?: number;
  stored_dim?: number;
  chunk_count?: number;
  vector_count?: number;
  detail?: string;
}

export interface DoctorReport {
  data_dir?: string;
  db_path?: string;
  wiki_dir?: string;
  counts?: {
    documents: number;
    chunks: number;
    entities: number;
    links: number;
    wiki_pages: number;
  };
  wiki_lint?: {
    errors: number;
    warnings: number;
    total: number;
  };
  embedding?: DoctorEmbeddingFingerprint;
  optional_extras?: Record<string, boolean>;
  providers?: {
    llm_provider?: string;
    llm_preset?: string | null;
    llm_model?: string;
    embedding_provider?: string;
    embedding_model?: string;
    reranker_provider?: string;
    jina_api_key_set?: boolean;
    [key: string]: unknown;
  };
  network?: Record<string, DoctorNetworkProbe>;
  // Optional legacy compat fields
  status?: string;
  checks?: DoctorCheck[];
  config?: Record<string, unknown>;
}

export interface ReindexResponse {
  documents: number;
  chunks: number;
  embedding_provider: string;
  embedding_model: string;
  embedding_dim: number | null;
  // Optional legacy compat fields
  indexed?: number;
  status?: string;
}

export interface ProviderPreset {
  name: string;
  display_name: string;
  base_url: string;
  default_llm_model: string;
  default_embedding_model: string | null;
  requires_api_key: boolean;
  free_tier_note: string;
  env_key_hint: string;
}

export interface RerankerPreset {
  display_name: string;
  base_url: string;
  default_model: string;
  env_key_hint: string;
  free_tier_note: string;
}

export interface PresetInfo {
  name: string;
  label?: string;
  description?: string;
  llm_base_url?: string;
  llm_model?: string;
  embedding_model?: string;
  embedding_dim?: number;
}

export interface PresetsResponse {
  llm: ProviderPreset[];
  reranker: Record<string, RerankerPreset>;
  // Optional legacy compat fields
  active?: Record<string, unknown>;
  presets?: PresetInfo[];
}

export interface LinkMLValidationIssue {
  severity: "error" | "warning" | string;
  path: string;
  message: string;
}

export interface LinkMLBuildResult {
  schema_id: string;
  schema_name: string;
  title: string;
  yaml_text: string;
  schema_dict: Record<string, unknown>;
  data_instances: Array<Record<string, unknown>>;
  data_model: {
    entities?: Array<Record<string, unknown>>;
    stateful_links?: Array<Record<string, unknown>>;
  };
  data_yaml_text: string;
  stats: Record<string, number>;
  valid: boolean;
  validation_issues: LinkMLValidationIssue[];
  schema_source?: "imported" | string;
}

/* ---------- Palantir OSDK v2 Dynamic Ontology Query Types ---------- */

export interface WhereFilterNode {
  and?: WhereFilterNode[];
  or?: WhereFilterNode[];
  not?: WhereFilterNode;
  field?: string;
  op?: string;
  value?: unknown;
}

export interface AggregationSpec {
  name?: string;
  type: "count" | "terms" | "avg" | "min" | "max" | "sum" | string;
  field?: string;
  group_by?: string;
}

export interface BusinessDomainRecord {
  rid: string;
  api_name: string;
  display_name: string;
  description: string;
  keywords: string[];
  locked: boolean;
  version: number;
  document_count: number;
  object_count: number;
  link_count: number;
  rule_count: number;
  constraint_count: number;
  object_type_count: number;
  link_type_count: number;
  object_types: string[];
  link_types: string[];
  documents: Array<{ document_id: string; title: string }>;
  updated_at: string;
}

export interface ObjectTypeView extends OntologyType {
  rid?: string;
  api_name?: string;
  display_name?: string;
  domain_api_names?: string[];
  source_doc_ids?: string[];
  status?: string;
  locked?: boolean;
  version?: number;
  instance_count: number;
  outgoing_link_count: number;
}

export interface LinkTypeView {
  rid?: string;
  api_name: string;
  display_name: string;
  description: string;
  source_object_types: string[];
  target_object_types: string[];
  cardinality: string;
  allowed_statuses: string[];
  domain_api_names: string[];
  locked: boolean;
  version: number;
  link_count: number;
  status_distribution: Record<string, number>;
}

export interface OntologyObjectRecord {
  rid: string;
  id: string;
  object_type: string;
  name: string;
  canonical_key?: string;
  domains: string[];
  aliases: string[];
  summary: string;
  properties: Record<string, unknown>;
  typed_properties?: Record<string, { raw: unknown; slot: string; numeric?: number; unit?: string }>;
  periods?: string[];
  property_facts?: Array<Record<string, unknown>>;
  search_score?: number;
  source_doc_ids: string[];
  provenance: Array<{ document_id: string; title: string }>;
  hop_distance?: number;
  updated_at?: string;
}

export interface OntologyLinkRecord {
  rid: string;
  id: string;
  relation_type: string;
  link_type: string;
  source_entity_id: string;
  source_name: string;
  source_object_type: string;
  target_entity_id: string;
  target_name: string;
  target_object_type: string;
  status: string;
  condition: string;
  evidence_excerpt: string;
  weight: number;
  domains: string[];
  properties?: Record<string, unknown>;
}

export interface OntologyEvolutionEvent {
  id: string;
  schema_version: number;
  trigger: string;
  document_id?: string | null;
  document_title: string;
  domain_api_name: string;
  event_type: string;
  target_api_name: string;
  summary: string;
  diff: Record<string, unknown>;
  created_at: string;
}

export interface PagedOntologyResponse<T> {
  ontology_revision: number;
  total_count: number;
  offset: number;
  page_size: number;
  next_offset: number | null;
  next_page_token?: string | null;
  snapshot_warning?: string | null;
  data: T[];
  aggregations?: Record<string, { buckets?: Array<{ key: string; count: number; value?: unknown }>; value?: unknown }>;
  status_counts?: Record<string, number>;
  link_type_counts?: Record<string, number>;
  modality_counts?: Record<string, number>;
  evaluation_counts?: Record<string, number>;
}

export interface SearchAroundResponse {
  ontology_revision: number;
  depth: number;
  direction: string;
  source_count: number;
  target_count: number;
  traversed_link_count: number;
  source_objects: OntologyObjectRecord[];
  target_objects: OntologyObjectRecord[];
  traversed_links: OntologyLinkRecord[];
  hops: Array<{
    hop: number;
    from_id: string;
    from_name: string;
    relation_type: string;
    status: string;
    to_id: string;
    to_name: string;
    edge_direction?: "outgoing" | "incoming" | string;
    source_id?: string;
    target_id?: string;
  }>;
}

export interface PathQueryPayload {
  source: string;
  target: string;
  link_types?: string[];
  statuses?: string[];
  max_depth?: number;
  directed?: boolean;
  max_paths?: number;
}

export interface PathStepRecord {
  from_id: string;
  from_name: string;
  to_id: string;
  to_name: string;
  links: OntologyLinkRecord[];
}

export interface PathRecord {
  hop_count: number;
  nodes: OntologyObjectRecord[];
  steps: PathStepRecord[];
}

export interface PathQueryResponse {
  ontology_revision: number;
  found: boolean;
  source: OntologyObjectRecord | string | null;
  target: OntologyObjectRecord | string | null;
  path_count?: number;
  paths: PathRecord[];
}

export interface OntologySummaryV2 {
  ontology_revision: number;
  counts: {
    documents: number;
    domains: number;
    object_types: number;
    link_types: number;
    interfaces?: number;
    value_types?: number;
    objects: number;
    links: number;
    rules: number;
    constraints: number;
  };
  domains: BusinessDomainRecord[];
}

export interface RuleQueryRecord extends OntologyRule {
  rid?: string;
  domains?: string[];
  document_title?: string;
}

export interface ConstraintQueryRecord extends OntologyConstraint {
  rid?: string;
  domains?: string[];
  document_title?: string;
  evaluation_status?: string;
  evaluation?: ConstraintCheckResult | null;
}

/* ---------- Wave 3: Multi-Period Timeline, ObjectSet Pipeline, Kinetic Simulation & Resolution ---------- */

export interface EntityTimelinePoint {
  fact_id?: string;
  property_key?: string;
  effective_period?: string;
  period?: string;
  as_of?: string;
  value: unknown;
  text_value?: string;
  num_value?: number | null;
  unit?: string;
  canonical_metric?: string;
  confidence?: number;
  source_doc_id?: string;
  source_chunk_id?: string;
  delta?: number | null;
  pct_change?: number | null;
  delta_pct?: number | null;
}

export interface EntityPropertyTrajectory {
  property_key: string;
  canonical_metric?: string;
  unit?: string;
  periods: string[];
  latest_value: unknown;
  net_delta?: number | null;
  points: EntityTimelinePoint[];
}

export interface EntityTimelineResponse {
  ontology_revision: number;
  found?: boolean;
  entity?: OntologyObjectRecord | null;
  entity_id: string | null;
  entity_name?: string | null;
  name?: string | null;
  object_type?: string;
  periods: string[];
  series?: Record<string, EntityTimelinePoint[]>;
  properties?: Record<string, EntityTimelinePoint[]>;
  trajectories?: EntityPropertyTrajectory[];
  facts?: Array<Record<string, unknown>>;
}

export interface ObjectSetStep {
  op: "filter" | "search_around" | "union" | "intersect" | "subtract" | string;
  where?: WhereFilterNode | null;
  object_types?: string[];
  domain?: string | null;
  domains?: string[];
  query?: string | null;
  period?: string | null;
  link_types?: string[];
  statuses?: string[];
  direction?: "outgoing" | "incoming" | "both";
  depth?: number;
  target_object_types?: string[];
  target_where?: WhereFilterNode | null;
  other?: Record<string, unknown> | null;
}

export interface ObjectSetStepTrace {
  step: number;
  op: string;
  input_count: number;
  output_count: number;
}

export interface ObjectSetPipelineResponse {
  ontology_revision: number;
  total_count: number;
  offset?: number;
  page_size?: number;
  next_offset?: number | null;
  next_page_token?: string | null;
  snapshot_warning?: string | null;
  data: OntologyObjectRecord[];
  step_trace: ObjectSetStepTrace[];
  aggregations?: Record<string, { buckets?: Array<{ key: string; count: number; value?: unknown }>; value?: unknown }>;
}

export interface SimulateLinkChange {
  source?: string;
  relation_type: string;
  target: string;
  status?: string;
  condition?: string;
  properties?: Record<string, unknown>;
}

export interface SimulatedTriggeredRule {
  rule_id: string;
  name: string;
  rule_type: string;
  modality: string;
  condition: string;
  action: string;
  matched_property: string;
  simulated_value: unknown;
  operator: string;
  threshold: string;
  evidence_excerpt?: string;
}

export interface SimulatedLinkViolation {
  type: "prohibited_link_violation" | "broken_required_link" | string;
  source: string;
  relation_type: string;
  target: string;
  matched_guardrail_type: string;
  matched_guardrail_id: string;
  matched_relation_type: string;
  evidence_excerpt?: string;
  message: string;
}

export interface SimulatedConstraintBreach extends ConstraintCheckResult {
  baseline_status?: string;
  baseline_actual_value?: string;
  baseline_margin?: number | null;
  baseline_margin_display?: string;
}

export interface SimulateComplianceSummary {
  score: number;
  grade: string;
  counts: Record<string, number>;
}

export interface SimulateChangeResponse {
  ontology_revision: number;
  mode?: "existing_object" | "new_object" | string;
  verdict: "allow" | "warn" | "block" | string;
  valid?: boolean;
  passed?: boolean;
  allowed?: boolean;
  summary: string;
  baseline_score?: number;
  simulated_score?: number;
  baseline_compliance?: SimulateComplianceSummary;
  simulated_compliance?: SimulateComplianceSummary;
  object?: {
    id: string | null;
    name: string | null;
    object_type: string;
    implements?: string[];
    parent_type?: string | null;
    hypothetical: boolean;
    baseline_properties: Record<string, unknown>;
    simulated_properties: Record<string, unknown>;
  };
  entity?: {
    id: string | null;
    name: string | null;
    object_type: string;
    implements?: string[];
    parent_type?: string | null;
    hypothetical: boolean;
    baseline_properties: Record<string, unknown>;
    simulated_properties: Record<string, unknown>;
  };
  violations?: Array<Record<string, unknown>>;
  warnings?: Array<Record<string, unknown>>;
  newly_breached_constraints: SimulatedConstraintBreach[];
  all_breached_constraints: SimulatedConstraintBreach[];
  soft_warnings?: SimulatedConstraintBreach[];
  degraded_margins?: Array<Record<string, unknown>>;
  prohibited_link_violations: SimulatedLinkViolation[];
  broken_required_links: SimulatedLinkViolation[];
  link_violations?: SimulatedLinkViolation[];
  triggered_rules: SimulatedTriggeredRule[];
  reasons?: string[];
}

export interface EntityDuplicateCandidate {
  source_id: string;
  source_name: string;
  source_type: string;
  target_id: string;
  target_name: string;
  target_type: string;
  recommended_type: string;
  score: number;
  reason: string;
}

export interface EntityDuplicatesResponse {
  ontology_revision: number;
  total_count: number;
  data: EntityDuplicateCandidate[];
}

/* ---------- Wave 4 (v0.4.0): Google Drive Watched Folder Discovery & Automated Processing ---------- */

export type DriveProviderKind = "auto" | "drive_api" | "gdrive_cli" | "local_mirror";
export type DriveAutoProcessMode = "manual_confirm" | "auto_on_scan" | "scheduled_background";
export type DriveFileRole = "source" | "linkml_artifact";
export type DriveLinkMLArtifactKind = "linkml_schema" | "linkml_data" | "linkml_bundle";
export type DriveLinkMLCompletionSource =
  | "linkml_subdir"
  | "manifest_flat"
  | "manual_import"
  | "llm_pipeline";
export type DriveItemStatus =
  | "pending_new"
  | "pending_updated"
  | "queued"
  | "processing"
  | "linkml_completed"
  | "linkml_artifact"
  | "processed"
  | "failed"
  | "ignored"
  | "missing_remote";
export type DriveSyncItemStatus = DriveItemStatus;

export interface DriveExtractedSummary {
  chunks?: number;
  entities?: number;
  links?: number;
  rules?: number;
  constraints?: number;
  object_types?: number;
  domains?: string[];
  ontology_revision?: number;
  updated?: boolean;
  deduplicated?: boolean;
  handed_off_to_agent?: boolean;
  ontology_status?: string;
  auto_import_status?: "imported" | "failed" | string;
  auto_import_mode?: "schema_only" | "paired" | "bundle" | string;
  auto_import_error?: string;
}

export interface DriveWatchConfig {
  id: string;
  name: string;
  folder_ref: string;
  resolved_folder_id: string;
  folder_url: string;
  provider: DriveProviderKind | string;
  include_subfolders: boolean;
  allowed_extensions: string[];
  default_domain: string;
  default_tags: string[];
  auto_process_mode: DriveAutoProcessMode | string;
  poll_interval_seconds: number;
  compile_wiki: boolean;
  retract_on_remote_delete: boolean;
  enabled: boolean;
  last_scanned_at: string | null;
  last_synced_at: string | null;
  last_error: string;
  created_at: string;
  updated_at: string;
}

export interface LinkMLArtifactRef {
  remote_file_id: string;
  name: string;
  rel_path: string;
  kind: string;
  web_view_link?: string;
  size_bytes?: number;
  modified_at?: string;
}

export interface DriveSyncItem {
  id: string;
  watch_id: string;
  watch_name: string;
  remote_file_id: string;
  name: string;
  rel_path: string;
  mime_type: string;
  detected_format: string;
  size_bytes: number;
  remote_checksum: string;
  remote_modified_at: string;
  remote_version: string;
  web_view_link: string;
  is_google_workspace_doc: boolean;
  export_mime_type: string;
  export_extension: string;
  subfolder_tags: string[];
  sync_status: DriveItemStatus | string;
  file_role?: DriveFileRole | string;
  linkml_artifact_detected?: boolean;
  linkml_artifact_files?: string[];
  linkml_artifact_remote_ids?: string[];
  linkml_artifacts?: LinkMLArtifactRef[];
  linkml_completion_source?: DriveLinkMLCompletionSource | string | null;
  linkml_artifact_kind?: DriveLinkMLArtifactKind | string | null;
  task_list_status?: string;
  task_list_progress?: number | null;
  task_list_error?: string;
  is_processed_complete?: boolean;
  current_stage: string;
  document_id: string | null;
  last_run_id: string | null;
  last_processed_checksum: string;
  last_processed_modified_at: string;
  last_processed_at: string | null;
  extracted_summary: DriveExtractedSummary;
  last_error: string;
  retry_count: number;
  discovered_at: string;
  updated_at: string;
}

export interface DriveSyncJob {
  id: string;
  watch_id: string | null;
  trigger: string;
  status: "running" | "completed" | "partial_failed" | "failed" | "cancelled" | string;
  total_items: number;
  completed_items: number;
  failed_items: number;
  skipped_items: number;
  current_item_id: string;
  current_item_name: string;
  current_stage: string;
  ontology_revision_before: number;
  ontology_revision_after: number;
  item_results: Array<Record<string, unknown>>;
  error: string;
  started_at: string;
  finished_at: string | null;
}

export interface DriveStatusCounts {
  pending_new: number;
  pending_updated: number;
  pending_total: number;
  queued: number;
  processing: number;
  linkml_completed: number;
  linkml_artifacts: number;
  processed: number;
  failed: number;
  ignored: number;
  missing_remote: number;
  total: number;
}

export interface DriveStatusResponse {
  watches_count: number;
  enabled_watches_count: number;
  counts: DriveStatusCounts;
  active_job: DriveSyncJob | null;
  recent_job: DriveSyncJob | null;
  scheduler_running: boolean;
  ontology_revision: number;
}

export interface DriveConnectionTestResult {
  ok: boolean;
  provider: string;
  resolved_folder_id: string;
  folder_name: string;
  folder_url: string;
  sample_file_count: number;
  sample_files?: string[];
  message: string;
}

export interface DriveScanResponse {
  scanned_watches: number;
  total_discovered: number;
  pending_new: number;
  pending_updated: number;
  unchanged: number;
  missing_remote: number;
  auto_imported_count?: number;
  auto_import_failed_count?: number;
  errors: Array<{ watch_id: string; watch_name: string; error: string }>;
  auto_job: DriveSyncJob | null;
  status_counts: DriveStatusCounts;
}

export interface DriveImportItemLinkMLResponse {
  item: DriveSyncItem;
  import_result: LinkMLImportResult;
}

export interface DriveItemsResponse {
  counts: DriveStatusCounts;
  data: DriveSyncItem[];
}

export interface CreateDriveWatchPayload {
  name?: string;
  folder_ref: string;
  provider?: string;
  include_subfolders?: boolean;
  allowed_extensions?: string[];
  default_domain?: string;
  default_tags?: string[];
  auto_process_mode?: string;
  poll_interval_seconds?: number;
  compile_wiki?: boolean;
  retract_on_remote_delete?: boolean;
  enabled?: boolean;
}

export type UpdateDriveWatchPayload = Partial<CreateDriveWatchPayload>;

export interface DriveStorageQuota {
  limit_bytes: number;
  usage_bytes: number;
  usage_in_drive_bytes: number;
  usage_in_trash_bytes: number;
  unlimited: boolean;
}

export interface DriveStorageAboutResponse {
  user: {
    display_name: string;
    email: string;
    photo_link: string;
  };
  quota: DriveStorageQuota;
}

export interface DriveStorageSetupResponse {
  ok: boolean;
  folder_id: string;
  folder_name: string;
  folder_url: string;
  created: boolean;
  watch_id: string;
  existing_file_count: number;
  about: DriveStorageAboutResponse | null;
}

export interface DriveStorageFileRecord {
  remote_file_id: string;
  name: string;
  rel_path: string;
  mime_type: string;
  size_bytes: number;
  modified_at: string;
  web_view_link: string;
  indexed_document_id: string | null;
  sync_status?: string;
  linkml_artifacts?: LinkMLArtifactRef[];
  linkml_artifact_files?: string[];
  linkml_artifact_remote_ids?: string[];
  task_list_status?: string;
  task_list_progress?: number | null;
  task_list_error?: string;
  is_processed_complete?: boolean;
}

export interface DriveStorageFilesResponse {
  folder_id: string;
  folder_url: string;
  total: number;
  indexed_count: number;
  task_list_found?: boolean;
  task_list_count?: number;
  hidden_artifact_count?: number;
  files: DriveStorageFileRecord[];
}

export interface DriveStorageSyncResponse extends DriveScanResponse {
  watch_id: string;
  folder_id: string;
  folder_name: string;
}

export interface UserDriveStorageProfile {
  uid: string;
  displayName: string;
  photoURL?: string;
  driveStorageConfigured: boolean;
  driveStorageEnabled: boolean;
  driveOnboardingSkipped: boolean;
  driveFolderId: string;
  driveFolderName: string;
  driveFolderUrl: string;
  driveAutoSync: boolean;
  driveScopeMode: "drive.file" | "drive";
}

/* ---------- Wave 5: Offline Agent Manifest Queue & LinkML Return ---------- */

export interface LinkMLImportResult {
  document_id: string;
  schema_id: string;
  schema_name: string;
  domains: string[];
  domains_created: number;
  object_types_upserted: number;
  link_types_upserted: number;
  entities_upserted: number;
  entities_merged: number;
  property_facts_recorded: number;
  links_upserted: number;
  rules_upserted: number;
  constraints_upserted: number;
  ontology_revision: number;
  validation_warnings: string[];
  event_ids: string[];
  document_restored?: boolean;
}

export interface DriveLinkMLFileRecord {
  file_id: string;
  name: string;
  rel_path: string;
  kind: DriveLinkMLArtifactKind | string;
  mode: "paired" | "standalone" | string;
  paired_source_name?: string | null;
  paired_source_file_id?: string | null;
  import_status: "imported" | "pending" | "updated" | "failed" | string;
  document_id?: string | null;
  size_bytes?: number;
  modified_at?: string;
  web_view_link?: string;
}

export interface DriveLinkMLFilesResponse {
  folder_id: string;
  folder_name: string;
  watch_id: string;
  total_count: number;
  imported_count: number;
  pending_count: number;
  files: DriveLinkMLFileRecord[];
}

export interface DriveLinkMLSyncResponse {
  folder_id: string;
  folder_name: string;
  watch_id: string;
  discovered_count: number;
  imported_count: number;
  unchanged_count: number;
  failed_count: number;
  ontology_revision: number;
  results: Array<Record<string, unknown>>;
  errors: Array<Record<string, unknown>>;
}



