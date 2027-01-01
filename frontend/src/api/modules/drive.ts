import { apiDownloadBlob, apiFetchText, apiRequest, type TextFetchResult } from "@/api/client";
import type {
  CreateDriveWatchPayload,
  DriveConnectionTestResult,
  DriveImportItemLinkMLResponse,
  DriveItemsResponse,
  DriveLinkMLFilesResponse,
  DriveLinkMLSyncResponse,
  DriveScanResponse,
  DriveStatusResponse,
  DriveStorageAboutResponse,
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

export interface DriveOAuthStatusResponse {
  configured: boolean;
  authorized: boolean;
  has_client_id: boolean;
  has_client_secret: boolean;
  has_refresh_token: boolean;
  client_id: string;
  client_secret_masked: string;
  refresh_token_masked: string;
  email: string;
  scope: string;
  source: "none" | "file" | "env";
  authorized_at: string;
  redirect_uri: string;
  store_path: string;
}

export interface DriveOAuthStartResponse {
  auth_url: string;
  state: string;
  redirect_uri: string;
  scope: string;
}

export const driveApi = {
  getOAuthStatus(): Promise<DriveOAuthStatusResponse> {
    return apiRequest<DriveOAuthStatusResponse>("/api/v1/drive/oauth/status");
  },

  saveOAuthConfig(payload: {
    client_id: string;
    client_secret?: string;
  }): Promise<DriveOAuthStatusResponse> {
    return apiRequest<DriveOAuthStatusResponse>("/api/v1/drive/oauth/config", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },

  startOAuth(params?: { redirect_uri?: string; scope?: string }): Promise<DriveOAuthStartResponse> {
    return apiRequest<DriveOAuthStartResponse>("/api/v1/drive/oauth/start", {
      params: {
        redirect_uri: params?.redirect_uri || undefined,
        scope: params?.scope || undefined,
      },
    });
  },

  clearOAuthToken(clearClient = false): Promise<DriveOAuthStatusResponse> {
    return apiRequest<DriveOAuthStatusResponse>("/api/v1/drive/oauth/token", {
      method: "DELETE",
      params: { clear_client: clearClient },
    });
  },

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

  syncUserStorage(payload: {
    folder_id?: string;
    folder_name?: string;
    folder_url?: string;
    auto_process?: boolean | null;
    auto_import_linkml?: boolean;
    wait?: boolean;
  }): Promise<DriveStorageSyncResponse> {
    const body: Record<string, unknown> = {
      ...(payload.folder_id ? { folder_id: payload.folder_id } : {}),
      ...(payload.folder_name ? { folder_name: payload.folder_name } : {}),
      ...(payload.folder_url ? { folder_url: payload.folder_url } : {}),
      ...(payload.auto_process !== undefined && payload.auto_process !== null
        ? { auto_process: payload.auto_process }
        : {}),
      ...(payload.auto_import_linkml !== undefined
        ? { auto_import_linkml: payload.auto_import_linkml }
        : {}),
      wait: payload.wait ?? false,
    };
    return apiRequest<DriveStorageSyncResponse>("/api/v1/drive/storage/sync", {
      method: "POST",
      body,
    });
  },

  syncLinkML(payload?: {
    folder_id?: string;
    folder_name?: string;
    watch_id?: string | null;
    file_ids?: string[];
    include_subfolders?: boolean;
    force_reimport?: boolean;
  }): Promise<DriveLinkMLSyncResponse> {
    const body: Record<string, unknown> = {
      ...(payload?.folder_id ? { folder_id: payload.folder_id } : {}),
      ...(payload?.folder_name ? { folder_name: payload.folder_name } : {}),
      ...(payload?.watch_id ? { watch_id: payload.watch_id } : {}),
      ...(payload?.file_ids?.length ? { file_ids: payload.file_ids } : {}),
      include_subfolders: payload?.include_subfolders ?? true,
      force_reimport: payload?.force_reimport ?? false,
    };
    return apiRequest<DriveLinkMLSyncResponse>("/api/v1/drive/linkml/sync", {
      method: "POST",
      body,
    });
  },

  listLinkMLFiles(params?: {
    folder_id?: string;
    watch_id?: string | null;
    include_subfolders?: boolean;
  }): Promise<DriveLinkMLFilesResponse> {
    return apiRequest<DriveLinkMLFilesResponse>("/api/v1/drive/linkml/files", {
      params: {
        folder_id: params?.folder_id || undefined,
        watch_id: params?.watch_id || undefined,
        include_subfolders: params?.include_subfolders,
      },
    });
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

  scan(options?: {
    watch_id?: string | null;
    auto_process?: boolean | null;
    auto_import_linkml?: boolean;
  }): Promise<DriveScanResponse> {
    const body: Record<string, unknown> = {
      watch_id: options?.watch_id || null,
      auto_process: options?.auto_process ?? null,
    };
    if (options?.auto_import_linkml !== undefined) {
      body.auto_import_linkml = options.auto_import_linkml;
    }
    return apiRequest<DriveScanResponse>("/api/v1/drive/scan", {
      method: "POST",
      body,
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

  importItemLinkML(itemId: string): Promise<DriveImportItemLinkMLResponse> {
    return apiRequest<DriveImportItemLinkMLResponse>(
      `/api/v1/drive/items/${encodeURIComponent(itemId)}/import-linkml`,
      {
        method: "POST",
      },
    );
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
};
