import { apiDownloadBlob, apiRequest } from "@/api/client";
import type {
  ComplianceReport,
  DocumentDissection,
  DocumentItem,
  DocumentLogsResponse,
  DocumentQueueDriveResponse,
  DocumentTagCount,
  IngestDocumentResult,
  LinkMLBuildResult,
  LinkMLImportResult,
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
  saveToDrive?: boolean;
  queueForAgent?: boolean;
  deferOntology?: boolean;
  fallbackLocalIfNoDriveToken?: boolean;
}

export interface IngestUrlPayload {
  url: string;
  title?: string;
  tags?: string[];
  saveToDrive?: boolean;
  queueForAgent?: boolean;
  deferOntology?: boolean;
  fallbackLocalIfNoDriveToken?: boolean;
}

export interface ImportLinkMLPayload {
  schema_yaml: string;
  data_yaml: string;
  document_id?: string;
  document_title?: string;
  source_url?: string;
}

export const documentsApi = {
  list(): Promise<DocumentItem[]> {
    return apiRequest<DocumentItem[]>("/api/v1/documents");
  },
  get(docId: string): Promise<DocumentItem> {
    return apiRequest<DocumentItem>(`/api/v1/documents/${encodeURIComponent(docId)}`);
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
  remove(docId: string, deleteFromDrive = false): Promise<{ deleted: boolean; drive_trashed?: boolean }> {
    return apiRequest<{ deleted: boolean; drive_trashed?: boolean }>(
      `/api/v1/documents/${encodeURIComponent(docId)}`,
      {
        method: "DELETE",
        params: deleteFromDrive ? { delete_from_drive: true } : undefined,
      },
    );
  },
  downloadFromDrive(docId: string, fallbackFilename: string): Promise<void> {
    return apiDownloadBlob(
      `/api/v1/documents/${encodeURIComponent(docId)}/drive-download`,
      fallbackFilename,
    );
  },
  downloadMarkdown(docId: string, fallbackFilename: string): Promise<void> {
    return apiDownloadBlob(
      `/api/v1/documents/${encodeURIComponent(docId)}/markdown?download=true`,
      fallbackFilename,
    );
  },
  uploadFile(
    file: File,
    tags: string[],
    options?: {
      saveToDrive?: boolean;
      queueForAgent?: boolean;
      deferOntology?: boolean;
    },
  ): Promise<IngestDocumentResult> {
    const fd = new FormData();
    fd.append("file", file);
    if (tags.length) fd.append("tags", tags.join(","));
    if (options?.saveToDrive !== undefined) {
      fd.append("save_to_drive", String(options.saveToDrive));
    }
    if (options?.queueForAgent !== undefined) {
      fd.append("queue_for_agent", String(options.queueForAgent));
    }
    if (options?.deferOntology !== undefined) {
      fd.append("defer_ontology", String(options.deferOntology));
    }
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
      ...(payload.saveToDrive !== undefined ? { save_to_drive: payload.saveToDrive } : {}),
      ...(payload.queueForAgent !== undefined ? { queue_for_agent: payload.queueForAgent } : {}),
      ...(payload.deferOntology !== undefined ? { defer_ontology: payload.deferOntology } : {}),
      ...(payload.fallbackLocalIfNoDriveToken !== undefined
        ? { fallback_local_if_no_drive_token: payload.fallbackLocalIfNoDriveToken }
        : {}),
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
      ...(payload.saveToDrive !== undefined ? { save_to_drive: payload.saveToDrive } : {}),
      ...(payload.queueForAgent !== undefined ? { queue_for_agent: payload.queueForAgent } : {}),
      ...(payload.deferOntology !== undefined ? { defer_ontology: payload.deferOntology } : {}),
      ...(payload.fallbackLocalIfNoDriveToken !== undefined
        ? { fallback_local_if_no_drive_token: payload.fallbackLocalIfNoDriveToken }
        : {}),
    };
    return apiRequest<IngestDocumentResult>("/api/v1/documents/ingest", {
      method: "POST",
      body,
    });
  },
  queueToDrive(
    docId: string,
    options?: { driveFolderId?: string; driveFolderName?: string },
  ): Promise<DocumentQueueDriveResponse> {
    const body: Record<string, unknown> = {
      ...(options?.driveFolderId ? { drive_folder_id: options.driveFolderId } : {}),
      ...(options?.driveFolderName ? { drive_folder_name: options.driveFolderName } : {}),
    };
    return apiRequest<DocumentQueueDriveResponse>(
      `/api/v1/documents/${encodeURIComponent(docId)}/queue-drive`,
      {
        method: "POST",
        body,
      },
    );
  },
  importLinkML(payload: ImportLinkMLPayload): Promise<LinkMLImportResult> {
    const body: Record<string, unknown> = {
      schema_yaml: payload.schema_yaml,
      data_yaml: payload.data_yaml,
      ...(payload.document_id?.trim() ? { document_id: payload.document_id.trim() } : {}),
      ...(payload.document_title?.trim() ? { document_title: payload.document_title.trim() } : {}),
      ...(payload.source_url?.trim() ? { source_url: payload.source_url.trim() } : {}),
    };
    return apiRequest<LinkMLImportResult>("/api/v1/documents/import-linkml", {
      method: "POST",
      body,
    });
  },
  getLogs(docId: string, runId?: string | null): Promise<DocumentLogsResponse> {
    return apiRequest<DocumentLogsResponse>(
      `/api/v1/documents/${encodeURIComponent(docId)}/logs`,
      { params: runId ? { run_id: runId } : undefined },
    );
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
