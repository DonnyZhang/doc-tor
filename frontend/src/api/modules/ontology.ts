import { apiRequest } from "@/api/client";
import type {
  ComplianceReport,
  EntityInstance,
  EntityNeighborsResponse,
  LinkMLBuildResult,
  OntologyDiffReport,
  OntologyType,
  RelationLink,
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
  evaluateGlobal(): Promise<ComplianceReport> {
    return apiRequest<ComplianceReport>("/api/v1/ontology/evaluate");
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
};
