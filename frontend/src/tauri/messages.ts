/**
 * 移动端原生鉴权与双源分享收录的统一用户文案与安全错误映射。
 *
 * 所有面向界面的文案均经由 `useI18n().pick(zh, en)` 输出，中文措辞严格对齐规格书 v3 第 1.2 节，
 * 并统一拦截内部错误码、命令名与异常堆栈，避免向界面泄露工程术语。
 */

import { ApiError, getGatewayAuthMode } from "@/api/client";
import { type CaptureWebviewReason, isTauriBridgeError } from "@/tauri/bridge";

export type PickFn = (zh: string, en: string) => string;

export type ShareCaptureKind = "wechat" | "x" | "url" | "text";

export type ShareActionHint =
  | "none"
  | "bind_folder"
  | "relogin"
  | "acknowledge"
  | "network"
  | "retry";

export interface CaptureErrorPresentation {
  message: string;
  actionHint: ShareActionHint;
}

export interface CaptureSuccessMessageOptions {
  title: string;
  folderName: string;
  uploadedToDrive: boolean;
  deduplicated: boolean;
  imagesSaved: number;
  imagesFailed: number;
}

export function getCaptureProgressMessage(kind: ShareCaptureKind, pick: PickFn): string {
  switch (kind) {
    case "wechat":
      return pick(
        "正在本机获取微信公众号文章与图片...",
        "Capturing WeChat Official Account article and images...",
      );
    case "x":
      return pick("正在本机获取 X 文章与图片...", "Capturing X article and images...");
    case "url":
      return pick("正在免登录抓取分享全文...", "Fetching shared link content...");
    case "text":
      return pick("正在保存分享文本...", "Saving shared text...");
  }
}

export function formatImageSyncProgress(done: number, total: number, pick: PickFn): string {
  return pick(
    `正在转存正文图片至 Google Drive（已处理 ${done}/${total} 张）...`,
    `Saving article images to Google Drive (${done}/${total})...`,
  );
}

export function getWebviewPromptMessage(reason: CaptureWebviewReason, pick: PickFn): string {
  if (reason === "wechat_captcha") {
    return pick(
      "微信需要短暂安全验证，请在下方页面完成验证后自动继续收录",
      "WeChat requires a quick verification. Complete it below to continue saving automatically.",
    );
  }
  return pick(
    "该 X 文章需要在页面中完成加载或登录，请在下方页面打开正文后自动继续收录",
    "This X article needs to finish loading or signing in below to continue saving automatically.",
  );
}

export function getCaptureSuccessMessage(
  options: CaptureSuccessMessageOptions,
  pick: PickFn,
): string {
  const { title, folderName, uploadedToDrive, deduplicated, imagesSaved, imagesFailed } = options;
  if (deduplicated) {
    return pick(
      `文章「${title}」此前已收录，未重复保存`,
      `'${title}' was already saved and was not duplicated.`,
    );
  }
  if (imagesFailed > 0) {
    const totalImages = imagesSaved + imagesFailed;
    return pick(
      `已收录「${title}」（已转存 ${imagesSaved}/${totalImages} 张图片，另有 ${imagesFailed} 张未能保存）`,
      `Saved '${title}' (${imagesSaved}/${totalImages} images saved, ${imagesFailed} failed).`,
    );
  }
  if (uploadedToDrive && folderName && imagesSaved > 0) {
    return pick(
      `已收录「${title}」，并同步保存正文及 ${imagesSaved} 张图片至 Google Drive「${folderName}」`,
      `Saved '${title}' and ${imagesSaved} images to Google Drive '${folderName}'.`,
    );
  }
  if (uploadedToDrive && folderName) {
    return pick(
      `已收录「${title}」，并同步保存至 Google Drive「${folderName}」`,
      `Saved '${title}' to Google Drive '${folderName}'.`,
    );
  }
  return pick(`已收录「${title}」`, `Ingested '${title}'.`);
}

export function getDriveFolderUnboundMessage(pick: PickFn): string {
  return pick(
    "尚未绑定 Google Drive 同步目录，请先完成目录绑定后再收藏图文",
    "No Google Drive sync folder is bound yet. Bind a folder before saving articles.",
  );
}

export function getAuthExpiredMessage(pick: PickFn): string {
  return pick(
    "Google 账号授权已失效，请重新登录后继续保存至 Google Drive",
    "Google authorization has expired. Please sign in again to continue saving to Google Drive.",
  );
}

export function getGatewayForbiddenMessage(pick: PickFn): string {
  return pick(
    "当前 Google 账号邮箱未通过验证，或不在本实例允许访问的白名单内，请切换授权账号后重试。",
    "This Google account email is either unverified or not in the allowlist for this instance. Please switch accounts and try again.",
  );
}

export function getGatewayReauthMessage(pick: PickFn): string {
  return pick(
    "当前登录会话已失效，请重新使用 Google 账号登录后继续访问。",
    "Your sign-in session has expired. Please sign in again with Google to continue.",
  );
}

export function getGatewayAuthRequiredMessage(pick: PickFn): string {
  return pick(
    "当前服务需要身份认证后方可访问，请先登录或填写有效的接口访问令牌。",
    "Authentication is required to access this service. Please sign in or enter a valid API access token.",
  );
}

export function getGatewayTokenInvalidMessage(pick: PickFn): string {
  return pick(
    "接口访问令牌无效或已过期，请重新输入有效的接口访问令牌。",
    "The API access token is invalid or expired. Please enter a valid API access token.",
  );
}

export function getGatewayAuthProbeErrorMessage(pick: PickFn): string {
  return pick(
    "未能获取服务端鉴权状态，请检查网络连接与服务地址配置。",
    "Unable to reach the server authentication status endpoint. Check your network and service URL.",
  );
}

export function getArticleDeletedMessage(pick: PickFn): string {
  return pick(
    "该文章已被删除或暂不可访问，无法完成收录",
    "This article has been deleted or is currently unavailable.",
  );
}

export function getNetworkFailureMessage(pick: PickFn): string {
  return pick(
    "无法连接云端服务，请检查网络及服务地址配置后重试",
    "Unable to reach the cloud service. Check your network and service URL, then retry.",
  );
}

export function getCaptureCanceledMessage(pick: PickFn): string {
  return pick("已取消本次收录", "Capture canceled.");
}

export function getAndroidOAuthConfigMissingMessage(pick: PickFn): string {
  return pick(
    "当前应用尚未配置有效的 Google 登录客户端标识，请先完成配置或前往设置检查云端服务地址后重试",
    "This app build does not have a valid Google sign-in client configured yet. Please complete setup or check your cloud service URL in Settings.",
  );
}

export function getCloudServiceUnconfiguredMessage(pick: PickFn): string {
  return pick(
    "尚未配置云端服务地址，请先前往设置填写部署在 Google Cloud Run 的完整访问地址",
    "Cloud service URL is not configured yet. Open Settings to enter your full Cloud Run service URL.",
  );
}

function extractErrorCodeProperty(err: unknown): string {
  if (
    err &&
    typeof err === "object" &&
    "code" in err &&
    typeof (err as { code?: unknown }).code === "string"
  ) {
    return (err as { code: string }).code;
  }
  return "";
}

function isCanceledText(text: string): boolean {
  const lowered = text.toLowerCase();
  return lowered.includes("cancel") || text.includes("取消");
}

function isPayloadTooLargeText(text: string): boolean {
  const lowered = text.toLowerCase();
  return lowered.includes("16 mib") || text.includes("超过上限") || text.includes("体积超过");
}

function isNetworkErrorLike(err: unknown): boolean {
  if (err instanceof TypeError) return true;
  if (err instanceof Error) {
    if (err.name === "AbortError") return true;
    const lowered = err.message.toLowerCase();
    return (
      lowered.includes("failed to fetch") ||
      lowered.includes("networkerror") ||
      lowered.includes("network request failed") ||
      lowered.includes("load failed") ||
      lowered.includes("timeout") ||
      lowered.includes("timed out")
    );
  }
  return false;
}

export function mapAuthErrorToUserMessage(err: unknown, pick: PickFn): string {
  if (isTauriBridgeError(err)) {
    switch (err.code) {
      case "unauthorized":
        return getAuthExpiredMessage(pick);
      case "network":
        return getNetworkFailureMessage(pick);
      case "not_implemented":
      case "native_bridge_unavailable":
      case "runtime_unavailable":
        return pick(
          "当前客户端暂不支持本机 Google 账号授权，请更新应用后重试",
          "Native Google sign-in is unavailable in this client build. Please update and retry.",
        );
      case "invalid_argument":
        return getAndroidOAuthConfigMissingMessage(pick);
      case "unsupported_platform":
        return pick(
          "当前设备或运行环境暂不支持本机 Google 账号授权，请在 Android 客户端中操作",
          "Native Google sign-in is not supported in this environment. Please use the Android app.",
        );
      case "oauth_error":
        if (isCanceledText(err.message)) {
          return pick("已取消 Google 账号登录", "Google sign-in was canceled.");
        }
        return pick(
          "Google 账号授权流程未能完成，请重新尝试登录",
          "Google sign-in could not be completed. Please try signing in again.",
        );
      case "share_error":
        return pick(
          "未能读取系统分享内容，请重新发起分享或登录操作",
          "Unable to read shared content from the system. Please try again.",
        );
      case "webview_error":
        if (isCanceledText(err.message)) {
          return pick("已取消 Google 账号登录", "Google sign-in was canceled.");
        }
        return pick(
          "内置授权或验证页面加载异常，请稍后重试",
          "The built-in page could not be loaded properly. Please try again.",
        );
      default:
        return pick(
          "Google 账号授权未完成，请稍后重试",
          "Google authorization could not be completed. Please try again.",
        );
    }
  }

  const fbCode = extractErrorCodeProperty(err);
  if (fbCode === "auth/popup-closed-by-user" || fbCode === "auth/cancelled-popup-request") {
    return pick("已取消 Google 账号登录", "Google sign-in was canceled.");
  }
  if (fbCode === "auth/popup-blocked") {
    return pick(
      "浏览器拦截了登录弹窗，请允许弹窗或在新标签页打开后重试",
      "Sign-in popup was blocked. Allow popups or open in a new tab and retry.",
    );
  }
  if (fbCode === "auth/network-request-failed" || isNetworkErrorLike(err)) {
    return getNetworkFailureMessage(pick);
  }
  if (fbCode === "auth/invalid-credential" || fbCode === "auth/user-token-expired") {
    return getAuthExpiredMessage(pick);
  }
  if (fbCode === "auth/unauthorized-domain") {
    return pick(
      "当前访问域名尚未获得 Google 登录授权，请检查应用配置后重试",
      "This domain is not authorized for Google sign-in yet. Check the app configuration and retry.",
    );
  }
  return pick(
    "Google 账号授权未完成，请稍后重试",
    "Google authorization could not be completed. Please try again.",
  );
}

export function mapCaptureErrorToUserMessage(
  err: unknown,
  pick: PickFn,
): CaptureErrorPresentation {
  if (isTauriBridgeError(err)) {
    switch (err.code) {
      case "unauthorized":
        return {
          message: getAuthExpiredMessage(pick),
          actionHint: "relogin",
        };
      case "network":
        return {
          message: getNetworkFailureMessage(pick),
          actionHint: "network",
        };
      case "not_implemented":
      case "native_bridge_unavailable":
      case "runtime_unavailable":
        return {
          message: pick(
            "当前客户端暂不支持本机收录功能，请更新应用后重试",
            "Native capture is unavailable in this client. Please update and retry.",
          ),
          actionHint: "retry",
        };
      case "invalid_argument":
        if (isPayloadTooLargeText(err.message)) {
          return {
            message: pick(
              "页面内容体积超过 16 MiB 上限，无法完成收录",
              "The captured page exceeds the 16 MiB limit and cannot be saved.",
            ),
            actionHint: "retry",
          };
        }
        return {
          message: pick(
            "分享链接格式无效，请检查内容后重试",
            "The shared link appears invalid. Please check and try again.",
          ),
          actionHint: "retry",
        };
      case "unsupported_platform":
        return {
          message: pick(
            "当前设备或运行环境暂不支持本机原生采集能力，请在 Android 客户端中使用",
            "Native capture is not supported in this environment. Please use the Android app.",
          ),
          actionHint: "acknowledge",
        };
      case "oauth_error":
        if (isCanceledText(err.message)) {
          return {
            message: getCaptureCanceledMessage(pick),
            actionHint: "none",
          };
        }
        return {
          message: pick(
            "Google 账号登录授权出现异常，请重新登录后再试",
            "Google authorization failed. Please sign in again and retry.",
          ),
          actionHint: "relogin",
        };
      case "share_error":
        return {
          message: pick(
            "未能读取系统分享传入的内容，请重新从微信或 X 发起分享后重试",
            "Unable to read the shared content from the system. Please share again from WeChat or X.",
          ),
          actionHint: "retry",
        };
      case "webview_error":
        if (isCanceledText(err.message)) {
          return {
            message: getCaptureCanceledMessage(pick),
            actionHint: "none",
          };
        }
        if (isPayloadTooLargeText(err.message)) {
          return {
            message: pick(
              "页面内容体积超过 16 MiB 上限，无法完成收录",
              "The captured page exceeds the 16 MiB limit and cannot be saved.",
            ),
            actionHint: "retry",
          };
        }
        return {
          message: pick(
            "内置验证或正文加载页面出现异常，请检查网络后重试",
            "The built-in verification or article page failed to load. Check your connection and retry.",
          ),
          actionHint: "retry",
        };
      default:
        return {
          message: pick(
            "本机获取文章内容失败，请检查网络连接后重试",
            "Failed to capture content locally. Please check your connection and retry.",
          ),
          actionHint: "network",
        };
    }
  }

  if (err instanceof ApiError) {
    if (err.status === 403 && err.code?.toLowerCase() === "firebase_user_forbidden") {
      return {
        message: getGatewayForbiddenMessage(pick),
        actionHint: "relogin",
      };
    }
    if (err.status === 401) {
      const loweredCode = err.code?.toLowerCase() ?? "";
      if (loweredCode === "firebase_token_expired") {
        return {
          message: getGatewayReauthMessage(pick),
          actionHint: "relogin",
        };
      }
      if (loweredCode === "api_auth_required") {
        const mode = getGatewayAuthMode();
        if (mode === "api_token") {
          return {
            message: getGatewayTokenInvalidMessage(pick),
            actionHint: "relogin",
          };
        }
        if (mode === "firebase_id_token") {
          return {
            message: getGatewayReauthMessage(pick),
            actionHint: "relogin",
          };
        }
        return {
          message: getGatewayAuthRequiredMessage(pick),
          actionHint: "relogin",
        };
      }
      return {
        message: getAuthExpiredMessage(pick),
        actionHint: "relogin",
      };
    }
    if (err.status === 422) {
      if (err.code === "wechat_article_deleted") {
        return {
          message: getArticleDeletedMessage(pick),
          actionHint: "acknowledge",
        };
      }
      if (err.code === "wechat_captcha_required") {
        return {
          message: getWebviewPromptMessage("wechat_captcha", pick),
          actionHint: "retry",
        };
      }
      if (err.code === "x_login_wall_required") {
        return {
          message: getWebviewPromptMessage("x_login_or_article", pick),
          actionHint: "retry",
        };
      }
      return {
        message: pick(
          "文章内容未能通过校验，请重试或改用手动粘贴收录",
          "The captured content could not be validated. Please retry or paste manually.",
        ),
        actionHint: "retry",
      };
    }
    if (err.status === 0 || err.status >= 500) {
      return {
        message: getNetworkFailureMessage(pick),
        actionHint: "network",
      };
    }
    return {
      message: pick(
        "提交收录内容时发生异常，请稍后重试",
        "An error occurred while saving the document. Please try again.",
      ),
      actionHint: "retry",
    };
  }

  if (isNetworkErrorLike(err)) {
    return {
      message: getNetworkFailureMessage(pick),
      actionHint: "network",
    };
  }

  return {
    message: pick(
      "收录未能完成，请检查网络连接后重试",
      "Capture failed. Please check your connection and retry.",
    ),
    actionHint: "retry",
  };
}
