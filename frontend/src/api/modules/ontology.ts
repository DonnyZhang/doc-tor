import { apiRequest } from "@/api/client";
import type {
  AggregationSpec,
  BusinessDomainRecord,
  ComplianceReport,
  ConstraintQueryRecord,
  EntityDuplicatesResponse,
  EntityInstance,
  EntityNeighborsResponse,
  EntityTimelineResponse,
  LinkMLBuildResult,
  LinkTypeView,
  ObjectSetPipelineResponse,
  ObjectSetStep,
  ObjectTypeView,
  OntologyDiffReport,
  OntologyEvolutionEvent,
  OntologyLinkRecord,
  OntologyObjectRecord,
  OntologySummaryV2,
  OntologyType,
  PagedOntologyResponse,
  PathQueryPayload,
  PathQueryResponse,
  RelationLink,
  RuleQueryRecord,
  SearchAroundResponse,
  SimulateChangeResponse,
  SimulateLinkChange,
  WhereFilterNode,
} from "@/types/api";

export interface CreateEntityPayload {
  name: string;
  entity_type: string;
  summary?: string;
  aliases?: string[];
  properties?: Record<string, unknown>;
}

export interface CreateLinkPayload {
  source_entity_id: string;
  relation_type: string;
  target_entity_id: string;
  status?: string;
  condition?: string;
  evidence_excerpt?: string;
}

export interface ObjectQueryPayload {
  domain?: string | null;
  domains?: string[];
  object_types?: string[];
  query?: string | null;
  semantic?: boolean;
  period?: string | null;
  where?: WhereFilterNode | null;
  include?: string[];
  aggregations?: AggregationSpec[];
  page_size?: number;
  offset?: number;
  page_token?: string | null;
  strict_revision?: boolean;
}

export interface ObjectSetPipelinePayload {
  base: ObjectQueryPayload;
  steps: ObjectSetStep[];
  include?: string[];
  aggregations?: AggregationSpec[];
  page_size?: number;
  offset?: number;
  page_token?: string | null;
  strict_revision?: boolean;
}

export interface SimulateChangePayload {
  entity?: string | null;
  object_type?: string;
  domain?: string | null;
  set_properties?: Record<string, unknown>;
  add_links?: SimulateLinkChange[];
  remove_links?: SimulateLinkChange[];
}

export interface LinkQueryPayload {
  domain?: string | null;
  link_types?: string[];
  statuses?: string[];
  source_object_types?: string[];
  target_object_types?: string[];
  has_condition?: boolean | null;
  query?: string | null;
  aggregations?: AggregationSpec[];
  page_size?: number;
  offset?: number;
  page_token?: string | null;
  strict_revision?: boolean;
}

export interface SearchAroundPayload {
  source_object_ids?: string[];
  source_query?: ObjectQueryPayload | null;
  link_types?: string[];
  statuses?: string[];
  direction?: "outgoing" | "incoming" | "both";
  depth?: number;
  target_object_types?: string[];
  page_size?: number;
}

export const ontologyApi = {
  listEntities(): Promise<EntityInstance[]> {
    return apiRequest<EntityInstance[]>("/api/v1/ontology/entities");
  },
  listLinks(): Promise<RelationLink[]> {
    return apiRequest<RelationLink[]>("/api/v1/ontology/links");
  },
  listTypes(): Promise<OntologyType[]> {
    return apiRequest<OntologyType[]>("/api/v1/ontology/types");
  },
  createEntity(payload: CreateEntityPayload): Promise<EntityInstance> {
    return apiRequest<EntityInstance>("/api/v1/ontology/entities", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  updateEntity(entityId: string, payload: Partial<CreateEntityPayload>): Promise<EntityInstance> {
    return apiRequest<EntityInstance>(`/api/v1/ontology/entities/${encodeURIComponent(entityId)}`, {
      method: "PATCH",
      body: payload as Record<string, unknown>,
    });
  },
  deleteEntity(entityId: string): Promise<void> {
    return apiRequest<void>(`/api/v1/ontology/entities/${encodeURIComponent(entityId)}`, {
      method: "DELETE",
    });
  },
  getNeighbors(entityId: string, depth = 2): Promise<EntityNeighborsResponse> {
    return apiRequest<EntityNeighborsResponse>(
      `/api/v1/ontology/entities/${encodeURIComponent(entityId)}/neighbors?depth=${depth}`,
    );
  },
  createLink(payload: CreateLinkPayload): Promise<RelationLink> {
    return apiRequest<RelationLink>("/api/v1/ontology/links", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  deleteLink(linkId: string): Promise<void> {
    return apiRequest<void>(`/api/v1/ontology/links/${encodeURIComponent(linkId)}`, {
      method: "DELETE",
    });
  },
  evaluateGlobal(domain?: string): Promise<ComplianceReport> {
    return apiRequest<ComplianceReport>("/api/v1/ontology/evaluate", {
      params: domain ? { domain } : undefined,
    });
  },
  diffDocuments(baseDocId: string, targetDocId: string): Promise<OntologyDiffReport> {
    return apiRequest<OntologyDiffReport>("/api/v1/ontology/diff", {
      params: { base_doc_id: baseDocId, target_doc_id: targetDocId },
    });
  },
  exportLinkML(): Promise<LinkMLBuildResult> {
    return apiRequest<LinkMLBuildResult>("/api/v1/ontology/linkml");
  },
  downloadLinkMLUrl(kind: "schema" | "data" = "schema"): string {
    return `/api/v1/ontology/linkml?download=${kind}`;
  },

  /* ---------- Palantir OSDK v2 Unified Dynamic Ontology APIs ---------- */

  summaryV2(): Promise<OntologySummaryV2> {
    return apiRequest<OntologySummaryV2>("/api/v2/ontologies/summary");
  },
  queryDomains(payload: Record<string, unknown> = {}): Promise<PagedOntologyResponse<BusinessDomainRecord>> {
    return apiRequest<PagedOntologyResponse<BusinessDomainRecord>>("/api/v2/ontologies/domains/query", {
      method: "POST",
      body: payload,
    });
  },
  updateDomain(apiName: string, payload: Record<string, unknown>): Promise<BusinessDomainRecord> {
    return apiRequest<BusinessDomainRecord>(`/api/v2/ontologies/domains/${encodeURIComponent(apiName)}`, {
      method: "PATCH",
      body: payload,
    });
  },
  mergeDomains(sourceDomain: string, targetDomain: string): Promise<BusinessDomainRecord> {
    return apiRequest<BusinessDomainRecord>("/api/v2/ontologies/domains/merge", {
      method: "POST",
      body: { source_domain: sourceDomain, target_domain: targetDomain },
    });
  },
  listObjectTypesV2(domain?: string): Promise<{ ontology_revision: number; data: ObjectTypeView[] }> {
    return apiRequest<{ ontology_revision: number; data: ObjectTypeView[] }>("/api/v2/ontologies/objectTypes", {
      params: domain ? { domain } : undefined,
    });
  },
  updateObjectType(apiName: string, payload: Record<string, unknown>): Promise<ObjectTypeView> {
    return apiRequest<ObjectTypeView>(`/api/v2/ontologies/objectTypes/${encodeURIComponent(apiName)}`, {
      method: "PATCH",
      body: payload,
    });
  },
  listLinkTypesV2(domain?: string): Promise<{ ontology_revision: number; data: LinkTypeView[] }> {
    return apiRequest<{ ontology_revision: number; data: LinkTypeView[] }>("/api/v2/ontologies/linkTypes", {
      params: domain ? { domain } : undefined,
    });
  },
  queryObjects(payload: ObjectQueryPayload): Promise<PagedOntologyResponse<OntologyObjectRecord>> {
    return apiRequest<PagedOntologyResponse<OntologyObjectRecord>>("/api/v2/ontologies/objects/query", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  getObjectTimeline(entityIdOrName: string, propertyKey?: string): Promise<EntityTimelineResponse> {
    return apiRequest<EntityTimelineResponse>(
      `/api/v2/ontologies/objects/${encodeURIComponent(entityIdOrName)}/timeline`,
      {
        params: propertyKey ? { property_key: propertyKey } : undefined,
      },
    );
  },
  queryObjectSet(payload: ObjectSetPipelinePayload): Promise<ObjectSetPipelineResponse> {
    return apiRequest<ObjectSetPipelineResponse>("/api/v2/ontologies/objectSets/query", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  simulateChange(payload: SimulateChangePayload): Promise<SimulateChangeResponse> {
    return apiRequest<SimulateChangeResponse>("/api/v2/ontologies/simulate", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  listEntityDuplicates(minScore = 0.78, limit = 50): Promise<EntityDuplicatesResponse> {
    return apiRequest<EntityDuplicatesResponse>("/api/v2/ontologies/entities/duplicates", {
      params: { min_score: minScore, limit },
    });
  },
  mergeEntities(sourceEntityId: string, targetEntityId: string): Promise<EntityInstance> {
    return apiRequest<EntityInstance>("/api/v2/ontologies/entities/merge", {
      method: "POST",
      body: { source_entity_id: sourceEntityId, target_entity_id: targetEntityId },
    });
  },
  queryLinks(payload: LinkQueryPayload): Promise<PagedOntologyResponse<OntologyLinkRecord>> {
    return apiRequest<PagedOntologyResponse<OntologyLinkRecord>>("/api/v2/ontologies/links/query", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  searchAround(payload: SearchAroundPayload): Promise<SearchAroundResponse> {
    return apiRequest<SearchAroundResponse>("/api/v2/ontologies/objects/searchAround", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  queryPaths(payload: PathQueryPayload): Promise<PathQueryResponse> {
    return apiRequest<PathQueryResponse>("/api/v2/ontologies/paths/query", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  queryRules(payload: Record<string, unknown>): Promise<PagedOntologyResponse<RuleQueryRecord>> {
    return apiRequest<PagedOntologyResponse<RuleQueryRecord>>("/api/v2/ontologies/rules/query", {
      method: "POST",
      body: payload,
    });
  },
  queryConstraints(payload: Record<string, unknown>): Promise<PagedOntologyResponse<ConstraintQueryRecord>> {
    return apiRequest<PagedOntologyResponse<ConstraintQueryRecord>>("/api/v2/ontologies/constraints/query", {
      method: "POST",
      body: payload,
    });
  },
  listEvolution(domain?: string, limit = 50): Promise<{ ontology_revision: number; data: OntologyEvolutionEvent[] }> {
    return apiRequest<{ ontology_revision: number; data: OntologyEvolutionEvent[] }>("/api/v2/ontologies/evolution", {
      params: { ...(domain ? { domain } : {}), limit },
    });
  },
  rebuildDynamic(
    useLlm = false,
    reextract = false,
  ): Promise<{
    ontology_revision: number;
    documents_processed?: number;
    reextracted_docs?: number;
    domains: number;
    object_types: number;
    link_types: number;
    llm_available?: boolean;
    llm_used?: boolean;
    llm_provider?: string;
    llm_model?: string;
    llm_error?: string | null;
  }> {
    return apiRequest("/api/v2/ontologies/rebuild", {
      method: "POST",
      body: { use_llm: useLlm, reextract },
    });
  },
  exportDomainLinkML(domainApiName: string): Promise<LinkMLBuildResult> {
    return apiRequest<LinkMLBuildResult>(
      `/api/v2/ontologies/domains/${encodeURIComponent(domainApiName)}/linkml`,
    );
  },
  downloadDomainLinkMLUrl(domainApiName: string, kind: "schema" | "data" = "schema"): string {
    return `/api/v2/ontologies/domains/${encodeURIComponent(domainApiName)}/linkml?download=${kind}`;
  },
};
