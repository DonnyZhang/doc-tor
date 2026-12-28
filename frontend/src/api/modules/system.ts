import { apiRequest } from "@/api/client";
import type { DoctorReport, HealthResponse, PresetsResponse } from "@/types/api";

export const systemApi = {
  getHealth(): Promise<HealthResponse> {
    return apiRequest<HealthResponse>("/health");
  },
  getDoctor(checkNetwork = false): Promise<DoctorReport> {
    return apiRequest<DoctorReport>("/api/v1/doctor", {
      params: checkNetwork ? { check_network: true } : undefined,
    });
  },
  reindexVectors(): Promise<{ indexed?: number; chunks?: number; status?: string }> {
    return apiRequest("/api/v1/reindex", { method: "POST" });
  },
  getPresets(): Promise<PresetsResponse> {
    return apiRequest<PresetsResponse>("/api/v1/presets");
  },
};
