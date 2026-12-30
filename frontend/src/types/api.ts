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
  source_path: string;
  format: string;
  tags: string[];
  chunk_count?: number;
  created_at: string;
  updated_at?: string;
  markdown?: string;
  metadata?: Record<string, unknown>;
}

export interface DocumentTagCount {
  tag: string;
  count: number;
}

export interface ProcessingLogEntry {
  id?: string;
  stage: string;
  level: "info" | "warning" | "error" | string;
  message: string;
  duration_ms?: number | null;
  details?: Record<string, unknown>;
  created_at?: string;
}

export interface ProcessingRunSummary {
  run_id: string;
  document_id?: string | null;
  document_title?: string;
  source?: string;
  status: string;
  started_at?: string;
  finished_at?: string;
  duration_ms?: number | null;
  event_count?: number;
  error_count?: number;
  warning_count?: number;
  logs?: ProcessingLogEntry[];
}

export interface DocumentLogsResponse {
  document_id: string;
  runs: ProcessingRunSummary[];
}

export interface EntityInstance {
  id: string;
  name: string;
  entity_type: string;
  aliases?: string[];
  summary?: string;
  properties: Record<string, unknown>;
  source_document_ids?: string[];
}

export type LinkStatus =
  | "active"
  | "conditional"
  | "deprecated"
  | "required"
  | "prohibited"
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
  weight?: number;
  source_document_id?: string;
}

export interface OntologyPropertySpec {
  name: string;
  type?: string;
  description?: string;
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
  condition?: string;
  action: string;
  subject_entity?: string;
  evidence_excerpt?: string;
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
  expression?: string;
  evidence_excerpt?: string;
}

export interface DocumentDissection {
  document_id: string;
  title: string;
  entities: EntityInstance[];
  links: RelationLink[];
  rules: OntologyRule[];
  constraints: OntologyConstraint[];
  summary?: Record<string, number>;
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
  content: string;
  score: number;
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
}

export interface RagAnswer {
  query: string;
  answer: string;
  citations: RagCitation[];
  grounded?: boolean;
  abstained?: boolean;
  invalid_citations?: number[];
  conversation_id?: string;
  saved_wiki_slug?: string;
  error?: string | null;
  streaming?: boolean;
}

export interface ConversationMessage {
  id?: string;
  role: "user" | "assistant" | string;
  content: string;
  citations?: RagCitation[];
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
  revision?: number;
  updated_at?: string;
  sources?: string[];
  tags?: string[];
}

export interface WikiPageDetail extends WikiPageSummary {
  content: string;
  frontmatter?: Record<string, unknown>;
}

export interface WikiLintIssue {
  slug: string;
  severity: "error" | "warning" | string;
  category: string;
  message: string;
}

export interface DoctorCheck {
  name: string;
  status: string;
  detail: string;
}

export interface DoctorReport {
  status?: string;
  checks?: DoctorCheck[];
  embedding?: {
    status?: string;
    model?: string;
    dim?: number;
    stored_dim?: number;
    chunk_count?: number;
    vector_count?: number;
    detail?: string;
  };
  config?: Record<string, unknown>;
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
  }>;
}

export interface OntologySummaryV2 {
  ontology_revision: number;
  counts: {
    documents: number;
    domains: number;
    object_types: number;
    link_types: number;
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
  verdict: "allow" | "warn" | "block" | string;
  allowed?: boolean;
  summary: string;
  baseline_score?: number;
  simulated_score?: number;
  baseline_compliance?: SimulateComplianceSummary;
  simulated_compliance?: SimulateComplianceSummary;
  entity?: {
    id: string | null;
    name: string | null;
    object_type: string;
    hypothetical: boolean;
    baseline_properties: Record<string, unknown>;
    simulated_properties: Record<string, unknown>;
  };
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
export type DriveItemStatus =
  | "pending_new"
  | "pending_updated"
  | "queued"
  | "processing"
  | "processed"
  | "failed"
  | "ignored"
  | "missing_remote";

export interface DriveExtractedSummary {
  chunks?: number;
  entities?: number;
  links?: number;
  rules?: number;
  constraints?: number;
  domains?: string[];
  ontology_revision?: number;
  updated?: boolean;
  deduplicated?: boolean;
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
  errors: Array<{ watch_id: string; watch_name: string; error: string }>;
  auto_job: DriveSyncJob | null;
  status_counts: DriveStatusCounts;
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
