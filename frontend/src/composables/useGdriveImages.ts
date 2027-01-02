import { onBeforeUnmount } from "vue";
import { apiDownloadBlob } from "@/api/client";
import { useI18n } from "@/composables/useI18n";

const GDRIVE_FILE_ID_PATTERN = /^[A-Za-z0-9_-]{8,128}$/;
const UNSAFE_INLINE_IMAGE_MIMES = new Set([
  "image/svg+xml",
  "text/html",
  "application/xhtml+xml",
  "application/javascript",
  "text/javascript",
  "application/xml",
  "text/xml",
]);

function createFallbackPlaceholder(
  messageText: string,
  reloadText: string,
  onRetry?: () => void,
): HTMLSpanElement {
  const wrap = document.createElement("span");
  wrap.className = "f-gdrive-img-fallback";
  wrap.setAttribute("role", "status");

  const label = document.createElement("span");
  label.className = "f-gdrive-img-fallback-text";
  label.textContent = messageText;
  wrap.appendChild(label);

  if (onRetry) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "f-gdrive-img-retry-btn";
    btn.textContent = reloadText;
    btn.addEventListener("click", (evt) => {
      evt.preventDefault();
      evt.stopPropagation();
      if (btn.disabled) return;
      btn.disabled = true;
      onRetry();
    });
    wrap.appendChild(btn);
  }

  return wrap;
}

/**
 * 鉴权加载 Markdown 内私有 Google Drive 图片（gdrive://file/<id>），
 * 并在重渲染或组件卸载时彻底释放已创建的 ObjectURL。
 */
export function useGdriveImages() {
  const { pick } = useI18n();
  const activeUrls = new Set<string>();
  const urlByFileId = new Map<string, string>();
  const retryingImgs = new WeakSet<HTMLImageElement>();
  let generation = 0;
  let activeController: AbortController | null = null;

  function loadFailedText(): string {
    return pick(
      "图片加载失败，请确认 Google Drive 授权有效后刷新重试",
      "Failed to load image. Verify Google Drive authorization and retry.",
    );
  }

  function reloadButtonText(): string {
    return pick("重新加载", "Reload");
  }

  function revokeAll(): void {
    generation += 1;
    if (activeController) {
      activeController.abort();
      activeController = null;
    }
    for (const objectUrl of activeUrls) {
      URL.revokeObjectURL(objectUrl);
    }
    activeUrls.clear();
    urlByFileId.clear();
  }

  async function fetchImageObjectUrl(
    fileId: string,
    signal: AbortSignal,
    forceRefetch = false,
  ): Promise<string> {
    if (!forceRefetch) {
      const existing = urlByFileId.get(fileId);
      if (existing) return existing;
    }

    const result = await apiDownloadBlob(
      `/api/v1/drive/storage/files/${encodeURIComponent(fileId)}/download`,
      fileId,
      { inline: true },
      { triggerDownload: false, signal },
    );
    const baseMime = result.contentType.split(";", 1)[0]?.trim().toLowerCase() ?? "";
    const blobMime = result.blob.type.split(";", 1)[0]?.trim().toLowerCase() ?? "";
    if (UNSAFE_INLINE_IMAGE_MIMES.has(baseMime) || UNSAFE_INLINE_IMAGE_MIMES.has(blobMime)) {
      throw new Error("Unsupported inline image type");
    }
    const objectUrl = URL.createObjectURL(result.blob);
    if (signal.aborted) {
      URL.revokeObjectURL(objectUrl);
      throw new DOMException("Aborted", "AbortError");
    }
    activeUrls.add(objectUrl);
    urlByFileId.set(fileId, objectUrl);
    return objectUrl;
  }

  function clearImageFallback(img: HTMLImageElement): void {
    const next = img.nextElementSibling;
    if (next && next.classList.contains("f-gdrive-img-fallback")) {
      next.remove();
    }
    img.hidden = false;
  }

  function showImageFallback(img: HTMLImageElement, retry?: () => void): void {
    clearImageFallback(img);
    img.removeAttribute("src");
    img.hidden = true;
    img.insertAdjacentElement(
      "afterend",
      createFallbackPlaceholder(loadFailedText(), reloadButtonText(), retry),
    );
  }

  async function loadSingleImage(
    img: HTMLImageElement,
    fileId: string,
    gen: number,
    signal: AbortSignal,
    forceRefetch = false,
  ): Promise<void> {
    if (retryingImgs.has(img)) return;
    retryingImgs.add(img);
    try {
      const objectUrl = await fetchImageObjectUrl(fileId, signal, forceRefetch);
      if (gen !== generation || signal.aborted || !img.isConnected) return;
      clearImageFallback(img);
      img.src = objectUrl;
    } catch (err) {
      if (gen !== generation || signal.aborted || !img.isConnected) return;
      if (err instanceof DOMException && err.name === "AbortError") return;
      showImageFallback(img, () => {
        if (gen !== generation || signal.aborted || !img.isConnected) return;
        clearImageFallback(img);
        // 仅跳过缓存重新拉取，不立刻撤销可能仍被同文档其他节点引用的旧 ObjectURL；
        // 旧 URL 仍保留在 activeUrls 中，于重渲染或卸载时统一 revokeAll() 释放。
        void loadSingleImage(img, fileId, gen, signal, true);
      });
    } finally {
      retryingImgs.delete(img);
    }
  }

  async function hydrateGdriveImages(container: HTMLElement | null): Promise<void> {
    revokeAll();
    if (!container) return;

    const imgs = Array.from(
      container.querySelectorAll<HTMLImageElement>("img[data-gdrive-file-id]"),
    );
    if (!imgs.length) return;

    const currentGen = generation;
    const controller = new AbortController();
    activeController = controller;

    // 按 fileId 去重，避免同篇文档重复引用同一私有图片时发出多余下载请求。
    const byFileId = new Map<string, HTMLImageElement[]>();
    for (const img of imgs) {
      const fileId = (img.dataset.gdriveFileId ?? "").trim();
      if (!GDRIVE_FILE_ID_PATTERN.test(fileId)) {
        showImageFallback(img);
        continue;
      }
      const group = byFileId.get(fileId) ?? [];
      group.push(img);
      byFileId.set(fileId, group);
    }

    const tasks = Array.from(byFileId.entries()).map(async ([fileId, group]) => {
      try {
        const objectUrl = await fetchImageObjectUrl(fileId, controller.signal);
        if (currentGen !== generation || controller.signal.aborted) return;
        for (const img of group) {
          if (!img.isConnected) continue;
          clearImageFallback(img);
          img.src = objectUrl;
        }
      } catch (err) {
        if (currentGen !== generation || controller.signal.aborted) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        for (const img of group) {
          if (!img.isConnected) continue;
          showImageFallback(img, () => {
            if (currentGen !== generation || controller.signal.aborted || !img.isConnected) return;
            clearImageFallback(img);
            void loadSingleImage(img, fileId, currentGen, controller.signal, true);
          });
        }
      }
    });

    await Promise.all(tasks);
  }

  onBeforeUnmount(() => {
    revokeAll();
  });

  return {
    hydrateGdriveImages,
    revokeAll,
  };
}
