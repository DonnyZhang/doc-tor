import { apiDownloadBlob, apiRequest } from "@/api/client";
import type { WikiLintIssue, WikiPageDetail, WikiPageSummary } from "@/types/api";

export interface SaveWikiPagePayload {
  title: string;
  body: string;
  page_type?: string;
  note?: string;
}

function encodeWikiSlug(slug: string): string {
  return slug
    .trim()
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
}

export const wikiApi = {
  listPages(): Promise<WikiPageSummary[]> {
    return apiRequest<WikiPageSummary[]>("/api/v1/wiki/pages");
  },
  getPage(slug: string): Promise<WikiPageDetail> {
    return apiRequest<WikiPageDetail>(`/api/v1/wiki/pages/${encodeWikiSlug(slug)}`);
  },
  savePage(slug: string, payload: SaveWikiPagePayload): Promise<WikiPageDetail> {
    return apiRequest<WikiPageDetail>(`/api/v1/wiki/pages/${encodeWikiSlug(slug)}`, {
      method: "PUT",
      body: payload as unknown as Record<string, unknown>,
    });
  },
  deletePage(slug: string): Promise<void> {
    return apiRequest<void>(`/api/v1/wiki/pages/${encodeWikiSlug(slug)}`, {
      method: "DELETE",
    });
  },
  lint(): Promise<WikiLintIssue[]> {
    return apiRequest<WikiLintIssue[]>("/api/v1/wiki/lint");
  },
  stamp(slug: string, note: string): Promise<WikiPageDetail> {
    return apiRequest<WikiPageDetail>("/api/v1/wiki/stamp", {
      method: "POST",
      body: { slug, note },
    });
  },
  compile(): Promise<{ compiled: number }> {
    return apiRequest<{ compiled: number }>("/api/v1/wiki/compile", {
      method: "POST",
    });
  },
  exportZip(): Promise<void> {
    return apiDownloadBlob("/api/v1/wiki/export", "doc-tor-wiki.zip");
  },
};
