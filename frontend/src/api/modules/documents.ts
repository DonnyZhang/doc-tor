import { apiRequest } from "@/api/client";
import type {
  ComplianceReport,
  DocumentDissection,
  DocumentItem,
  DocumentLogsResponse,
  DocumentTagCount,
  IngestDocumentResult,
  LinkMLBuildResult,
  ProcessingRunSummary,
} from "@/types/api";

export interface UpdateDocumentPayload {
  title?: string;
  tags?: string[];
}

export interface IngestTextPayload {
  title: string;
  content: string;
  tags?: string[];
}

export interface IngestUrlPayload {
  url: string;
  title?: string;
  tags?: string[];
}

export const documentsApi = {
  list(): Promise<DocumentItem[]> {
    return apiRequest<DocumentItem[]>("/api/v1/documents");
  },
  listTags(): Promise<DocumentTagCount[]> {
    return apiRequest<DocumentTagCount[]>("/api/v1/documents/tags");
  },
  update(docId: string, payload: UpdateDocumentPayload): Promise<DocumentItem> {
    return apiRequest<DocumentItem>(`/api/v1/documents/${encodeURIComponent(docId)}`, {
      method: "PATCH",
      body: payload as Record<string, unknown>,
    });
  },
  remove(docId: string): Promise<void> {
    return apiRequest<void>(`/api/v1/documents/${encodeURIComponent(docId)}`, {
      method: "DELETE",
    });
  },
  uploadFile(file: File, tags: string[]): Promise<IngestDocumentResult> {
    const fd = new FormData();
    fd.append("file", file);
    if (tags.length) fd.append("tags", tags.join(","));
    return apiRequest<IngestDocumentResult>("/api/v1/documents/upload", {
      method: "POST",
      body: fd,
    });
  },
  ingestUrl(payload: IngestUrlPayload): Promise<IngestDocumentResult> {
    const body: Record<string, unknown> = {
      url: payload.url,
      title: payload.title,
      metadata: payload.tags?.length ? { tags: payload.tags } : {},
      ...(payload.tags?.length ? { tags: payload.tags } : {}),
    };
    return apiRequest<IngestDocumentResult>("/api/v1/documents/ingest-url", {
      method: "POST",
      body,
    });
  },
  ingestText(payload: IngestTextPayload): Promise<IngestDocumentResult> {
    const body: Record<string, unknown> = {
      title: payload.title,
      content: payload.content,
      metadata: payload.tags?.length ? { tags: payload.tags } : {},
      ...(payload.tags?.length ? { tags: payload.tags } : {}),
    };
    return apiRequest<IngestDocumentResult>("/api/v1/documents/ingest", {
      method: "POST",
      body,
    });
  },
  getLogs(docId: string): Promise<DocumentLogsResponse> {
    return apiRequest<DocumentLogsResponse>(`/api/v1/documents/${encodeURIComponent(docId)}/logs`);
  },
  getRecentRuns(limit = 50): Promise<ProcessingRunSummary[]> {
    return apiRequest<ProcessingRunSummary[]>("/api/v1/documents/runs/recent", {
      params: { limit },
    });
  },
  getRunDetail(runId: string): Promise<ProcessingRunSummary> {
    return apiRequest<ProcessingRunSummary>(`/api/v1/documents/runs/${encodeURIComponent(runId)}`);
  },
  getDissection(docId: string): Promise<DocumentDissection> {
    return apiRequest<DocumentDissection>(
      `/api/v1/documents/${encodeURIComponent(docId)}/dissection`,
    );
  },
  evaluateDocument(docId: string): Promise<ComplianceReport> {
    return apiRequest<ComplianceReport>(
      `/api/v1/documents/${encodeURIComponent(docId)}/evaluate`,
    );
  },
  getLinkML(docId: string, useLlm = false): Promise<LinkMLBuildResult> {
    return apiRequest<LinkMLBuildResult>(
      `/api/v1/documents/${encodeURIComponent(docId)}/linkml`,
      { params: useLlm ? { use_llm: true } : undefined },
    );
  },
  downloadLinkMLUrl(docId: string, kind: "schema" | "data" = "schema"): string {
    return `/api/v1/documents/${encodeURIComponent(docId)}/linkml?download=${kind}`;
  },
};
