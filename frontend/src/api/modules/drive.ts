import { apiDownloadBlob, apiFetchText, apiRequest, type TextFetchResult } from "@/api/client";
import type {
  AgentManifestResponse,
  AgentProtocolResponse,
  AgentProtocolSyncResponse,
  CreateDriveWatchPayload,
  DriveConnectionTestResult,
  DriveEnqueuePendingResponse,
  DriveItemsResponse,
  DriveLinkMLImportResponse,
  DriveScanResponse,
  DriveStatusResponse,
  DriveStorageAboutResponse,
  DriveStorageFilesResponse,
  DriveStorageSetupResponse,
  DriveStorageSyncResponse,
  DriveSyncItem,
  DriveSyncJob,
  DriveWatchConfig,
  UpdateDriveWatchPayload,
} from "@/types/api";

function encodeArtifactRefPath(artifactRef: string): string {
  const normalized = artifactRef.replace(/\\/g, "/").trim();
  const segments = normalized.split("/").filter(Boolean);
  if (!segments.length || segments.some((seg) => seg === "." || seg === "..")) {
    throw new Error("Invalid artifact reference path");
  }
  return segments.map((seg) => encodeURIComponent(seg)).join("/");
}

export const driveApi = {
  getUserStorageAbout(): Promise<DriveStorageAboutResponse> {
    return apiRequest<DriveStorageAboutResponse>("/api/v1/drive/storage/about");
  },

  setupUserStorage(payload: {
    mode: "create" | "bind";
    folder_name?: string;
    folder_ref?: string;
    auto_process_mode?: string;
  }): Promise<DriveStorageSetupResponse> {
    return apiRequest<DriveStorageSetupResponse>("/api/v1/drive/storage/setup", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },

  listUserStorageFiles(folderId?: string): Promise<DriveStorageFilesResponse> {
    return apiRequest<DriveStorageFilesResponse>("/api/v1/drive/storage/files", {
      params: folderId ? { folder_id: folderId } : undefined,
    });
  },

  syncUserStorage(payload: {
    folder_id?: string;
    folder_name?: string;
    folder_url?: string;
    auto_process?: boolean | null;
    wait?: boolean;
  }): Promise<DriveStorageSyncResponse> {
    const body: Record<string, unknown> = {
      ...(payload.folder_id ? { folder_id: payload.folder_id } : {}),
      ...(payload.folder_name ? { folder_name: payload.folder_name } : {}),
      ...(payload.folder_url ? { folder_url: payload.folder_url } : {}),
      ...(payload.auto_process !== undefined && payload.auto_process !== null
        ? { auto_process: payload.auto_process }
        : {}),
      wait: payload.wait ?? false,
    };
    return apiRequest<DriveStorageSyncResponse>("/api/v1/drive/storage/sync", {
      method: "POST",
      body,
    });
  },

  downloadUserStorageFile(
    fileId: string,
    fallbackFilename: string,
    inline?: boolean,
  ): Promise<void> {
    return apiDownloadBlob(
      `/api/v1/drive/storage/files/${encodeURIComponent(fileId)}/download`,
      fallbackFilename,
      inline !== undefined ? { inline } : undefined,
    );
  },

  fetchDriveItemArtifactText(
    itemId: string,
    artifactRef: string,
    fallbackName = "artifact.yaml",
  ): Promise<TextFetchResult> {
    return apiFetchText(
      `/api/v1/drive/items/${encodeURIComponent(itemId)}/artifacts/${encodeArtifactRefPath(artifactRef)}`,
      fallbackName,
      { inline: true },
    );
  },

  downloadDriveItemArtifact(
    itemId: string,
    artifactRef: string,
    fallbackName: string,
  ): Promise<void> {
    return apiDownloadBlob(
      `/api/v1/drive/items/${encodeURIComponent(itemId)}/artifacts/${encodeArtifactRefPath(artifactRef)}`,
      fallbackName,
      { inline: false },
    );
  },

  trashUserStorageFile(fileId: string, permanent = false): Promise<{ file_id: string; trashed: boolean }> {
    return apiRequest<{ file_id: string; trashed: boolean }>(
      `/api/v1/drive/storage/files/${encodeURIComponent(fileId)}`,
      {
        method: "DELETE",
        params: permanent ? { permanent: true } : undefined,
      },
    );
  },

  getStatus(watchId?: string | null): Promise<DriveStatusResponse> {
    return apiRequest<DriveStatusResponse>("/api/v1/drive/status", {
      params: { watch_id: watchId || undefined },
    });
  },

  testConnection(folderRef: string, provider = "auto"): Promise<DriveConnectionTestResult> {
    return apiRequest<DriveConnectionTestResult>("/api/v1/drive/test-connection", {
      method: "POST",
      body: { folder_ref: folderRef, provider },
    });
  },

  async listWatches(enabledOnly = false): Promise<DriveWatchConfig[]> {
    const res = await apiRequest<{ data: DriveWatchConfig[] }>("/api/v1/drive/watches", {
      params: { enabled_only: enabledOnly || undefined },
    });
    return res.data ?? [];
  },

  createWatch(payload: CreateDriveWatchPayload): Promise<DriveWatchConfig> {
    return apiRequest<DriveWatchConfig>("/api/v1/drive/watches", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },

  updateWatch(watchId: string, payload: UpdateDriveWatchPayload): Promise<DriveWatchConfig> {
    return apiRequest<DriveWatchConfig>(`/api/v1/drive/watches/${encodeURIComponent(watchId)}`, {
      method: "PATCH",
      body: payload as unknown as Record<string, unknown>,
    });
  },

  deleteWatch(watchId: string, retractDocuments = false): Promise<{ deleted: boolean }> {
    return apiRequest<{ deleted: boolean }>(`/api/v1/drive/watches/${encodeURIComponent(watchId)}`, {
      method: "DELETE",
      params: { retract_documents: retractDocuments || undefined },
    });
  },

  uploadToWatch(watchId: string, file: File, relSubdir = ""): Promise<Record<string, unknown>> {
    const fd = new FormData();
    fd.append("file", file);
    if (relSubdir.trim()) fd.append("rel_subdir", relSubdir.trim());
    return apiRequest<Record<string, unknown>>(
      `/api/v1/drive/watches/${encodeURIComponent(watchId)}/upload`,
      { method: "POST", body: fd },
    );
  },

  scan(options?: { watch_id?: string | null; auto_process?: boolean | null }): Promise<DriveScanResponse> {
    return apiRequest<DriveScanResponse>("/api/v1/drive/scan", {
      method: "POST",
      body: {
        watch_id: options?.watch_id || null,
        auto_process: options?.auto_process ?? null,
      },
    });
  },

  listItems(params?: {
    watch_id?: string | null;
    status?: string | null;
    include_artifacts?: boolean;
    q?: string | null;
    limit?: number;
  }): Promise<DriveItemsResponse> {
    const includeArtifacts = params?.include_artifacts === true;
    return apiRequest<DriveItemsResponse>("/api/v1/drive/items", {
      params: {
        watch_id: params?.watch_id || undefined,
        status: params?.status && params.status !== "all" ? params.status : undefined,
        include_artifacts: includeArtifacts,
        q: params?.q?.trim() || undefined,
        limit: params?.limit ?? 500,
      },
    });
  },

  ignoreItem(itemId: string): Promise<DriveSyncItem> {
    return apiRequest<DriveSyncItem>(`/api/v1/drive/items/${encodeURIComponent(itemId)}/ignore`, {
      method: "POST",
    });
  },

  unignoreItem(itemId: string): Promise<DriveSyncItem> {
    return apiRequest<DriveSyncItem>(`/api/v1/drive/items/${encodeURIComponent(itemId)}/unignore`, {
      method: "POST",
    });
  },

  retractItem(itemId: string, removeRecord = true): Promise<Record<string, unknown>> {
    return apiRequest<Record<string, unknown>>(
      `/api/v1/drive/items/${encodeURIComponent(itemId)}/retract`,
      {
        method: "POST",
        params: { remove_record: removeRecord },
      },
    );
  },

  startProcessing(options?: {
    watch_id?: string | null;
    item_ids?: string[] | null;
    include_updated?: boolean;
    retry_failed?: boolean;
    wait?: boolean;
  }): Promise<DriveSyncJob> {
    return apiRequest<DriveSyncJob>("/api/v1/drive/process", {
      method: "POST",
      body: {
        watch_id: options?.watch_id || null,
        item_ids: options?.item_ids && options.item_ids.length ? options.item_ids : null,
        include_updated: options?.include_updated ?? true,
        retry_failed: options?.retry_failed ?? false,
        wait: options?.wait ?? false,
      },
    });
  },

  async listJobs(watchId?: string | null, limit = 20): Promise<DriveSyncJob[]> {
    const res = await apiRequest<{ data: DriveSyncJob[] }>("/api/v1/drive/jobs", {
      params: { watch_id: watchId || undefined, limit },
    });
    return res.data ?? [];
  },

  getJob(jobId: string): Promise<DriveSyncJob> {
    return apiRequest<DriveSyncJob>(`/api/v1/drive/jobs/${encodeURIComponent(jobId)}`);
  },

  cancelJob(jobId: string): Promise<DriveSyncJob> {
    return apiRequest<DriveSyncJob>(`/api/v1/drive/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
    });
  },

  getAgentManifest(options?: {
    folder_id?: string | null;
    watch_id?: string | null;
  }): Promise<AgentManifestResponse> {
    return apiRequest<AgentManifestResponse>("/api/v1/drive/manifest", {
      params: {
        folder_id: options?.folder_id || undefined,
        watch_id: options?.watch_id || undefined,
      },
    });
  },

  getAgentProtocol(): Promise<AgentProtocolResponse> {
    return apiRequest<AgentProtocolResponse>("/api/v1/drive/protocol");
  },

  syncAgentProtocol(payload?: {
    folder_id?: string;
    folder_name?: string;
    watch_id?: string;
  }): Promise<AgentProtocolSyncResponse> {
    return apiRequest<AgentProtocolSyncResponse>("/api/v1/drive/protocol/sync", {
      method: "POST",
      body: (payload ?? {}) as Record<string, unknown>,
    });
  },

  importDriveLinkML(payload?: {
    folder_id?: string;
    watch_id?: string;
    doc_ids?: string[];
    force_reimport?: boolean;
  }): Promise<DriveLinkMLImportResponse> {
    return apiRequest<DriveLinkMLImportResponse>("/api/v1/drive/import-linkml", {
      method: "POST",
      body: (payload ?? {}) as Record<string, unknown>,
    });
  },

  enqueuePending(payload?: {
    folder_id?: string;
    folder_name?: string;
    watch_id?: string;
    doc_ids?: string[];
  }): Promise<DriveEnqueuePendingResponse> {
    return apiRequest<DriveEnqueuePendingResponse>("/api/v1/drive/enqueue-pending", {
      method: "POST",
      body: (payload ?? {}) as Record<string, unknown>,
    });
  },
};
