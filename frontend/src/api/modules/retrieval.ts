import { apiRequest, apiStreamSse, type SseEvent } from "@/api/client";
import type {
  ConversationDetail,
  ConversationSummary,
  RagAnswer,
  SearchHit,
} from "@/types/api";

export interface AskPayload {
  query: string;
  channel?: string;
  top_k?: number;
  use_reranker?: boolean;
  save_to_wiki?: boolean;
  conversation_id?: string | null;
  tag?: string | null;
}

export interface SearchPayload {
  query: string;
  channel?: string;
  top_k?: number;
  use_reranker?: boolean;
  tag?: string | null;
}

export const retrievalApi = {
  ask(payload: AskPayload): Promise<RagAnswer> {
    return apiRequest<RagAnswer>("/api/v1/rag/ask", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  askStream(
    payload: AskPayload,
    onEvent: (evt: SseEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    return apiStreamSse(
      "/api/v1/rag/ask/stream",
      payload as unknown as Record<string, unknown>,
      onEvent,
      signal,
    );
  },
  search(payload: SearchPayload): Promise<SearchHit[]> {
    return apiRequest<SearchHit[]>("/api/v1/search", {
      method: "POST",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  listConversations(): Promise<ConversationSummary[]> {
    return apiRequest<ConversationSummary[]>("/api/v1/conversations");
  },
  getConversation(conversationId: string): Promise<ConversationDetail> {
    return apiRequest<ConversationDetail>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
    );
  },
  createConversation(title?: string): Promise<ConversationSummary> {
    return apiRequest<ConversationSummary>("/api/v1/conversations", {
      method: "POST",
      body: title ? { title } : {},
    });
  },
  deleteConversation(conversationId: string): Promise<void> {
    return apiRequest<void>(`/api/v1/conversations/${encodeURIComponent(conversationId)}`, {
      method: "DELETE",
    });
  },
};
