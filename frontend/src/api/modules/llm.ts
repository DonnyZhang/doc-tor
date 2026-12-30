import { apiRequest } from "@/api/client";

export interface LlmTestResponse {
  ok: boolean;
  source: "byok" | "server";
  provider: string;
  model: string;
  base_url: string;
  latency_ms: number;
  reply: string;
  error: string | null;
}

export const llmApi = {
  testConnection(headers?: Record<string, string>) {
    return apiRequest<LlmTestResponse>("/api/v1/llm/test", {
      method: "POST",
      headers,
    });
  },
};
