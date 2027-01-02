import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { ApiError } from "@/api/client";
import {
  isTauriBridgeError,
  openCaptureWebview,
  TAURI_COMMANDS,
  TauriBridgeError,
  tauriBridge,
} from "@/tauri/bridge";
import {
  getTauriSetupStatus,
  isValidAndroidOAuthClientId,
} from "@/tauri/config";
import {
  getAndroidOAuthConfigMissingMessage,
  getArticleDeletedMessage,
  getAuthExpiredMessage,
  getCaptureCanceledMessage,
  getCaptureProgressMessage,
  getCaptureSuccessMessage,
  getCloudServiceUnconfiguredMessage,
  getDriveFolderUnboundMessage,
  getNetworkFailureMessage,
  getWebviewPromptMessage,
  mapAuthErrorToUserMessage,
  mapCaptureErrorToUserMessage,
} from "@/tauri/messages";
import { assertNoInternalCodeLeak, createZhPick, installTestEnv } from "./test-env";

const pick = createZhPick();

describe("Tauri 桥接契约与第 6 命令 open_capture_webview", () => {
  it("暴露全部 6 个命令名并正确转发 open_capture_webview 参数与返回值", async () => {
    const env = installTestEnv();
    env.setTauriRuntime(true);

    assert.equal(TAURI_COMMANDS.oauthSignInGoogle, "oauth_sign_in_google");
    assert.equal(TAURI_COMMANDS.oauthGetValidAccessToken, "oauth_get_valid_access_token");
    assert.equal(TAURI_COMMANDS.oauthSignOutGoogle, "oauth_sign_out_google");
    assert.equal(TAURI_COMMANDS.consumePendingShare, "consume_pending_share");
    assert.equal(TAURI_COMMANDS.captureAndSyncSharedContent, "capture_and_sync_shared_content");
    assert.equal(TAURI_COMMANDS.openCaptureWebview, "open_capture_webview");
    assert.equal(typeof tauriBridge.openCaptureWebview, "function");

    env.setInvokeHandler(async (command, args) => {
      assert.equal(command, "open_capture_webview");
      assert.deepEqual(args, {
        url: "https://mp.weixin.qq.com/s/demo",
        reason: "wechat_captcha",
      });
      return {
        status: "captured",
        html: "<html><body>ok</body></html>",
        finalUrl: "https://mp.weixin.qq.com/s/demo-final",
      };
    });

    const result = await openCaptureWebview({
      url: "https://mp.weixin.qq.com/s/demo",
      reason: "wechat_captcha",
    });

    assert.deepEqual(result, {
      status: "captured",
      html: "<html><body>ok</body></html>",
      finalUrl: "https://mp.weixin.qq.com/s/demo-final",
    });
    assert.equal(env.invokeCalls.length, 1);
  });

  it("非 Tauri 运行时调用原生命令抛出 runtime_unavailable 并归一化结构化异常", async () => {
    const env = installTestEnv();
    env.setTauriRuntime(false);

    await assert.rejects(
      () => tauriBridge.openCaptureWebview({ url: "https://x.com/a/status/1", reason: "x_login_or_article" }),
      (err: unknown) => {
        if (!isTauriBridgeError(err)) {
          return false;
        }
        assert.equal(err.code, "runtime_unavailable");
        return true;
      },
    );

    env.setTauriRuntime(true);
    env.setInvokeHandler(async () => {
      throw JSON.stringify({ code: "unauthorized", message: "oauth_error: expired" });
    });

    await assert.rejects(
      () => tauriBridge.oauthGetValidAccessToken({ forceRefresh: false }),
      (err: unknown) => {
        if (!isTauriBridgeError(err)) {
          return false;
        }
        assert.equal(err.code, "unauthorized");
        return true;
      },
    );
  });
});

describe("移动端配置占位值校验与纯中文错误映射", () => {
  it("严格拦截空值与各类占位 OAuth Client ID", () => {
    const env = installTestEnv();
    env.setTauriRuntime(true);

    assert.equal(isValidAndroidOAuthClientId(""), false);
    assert.equal(isValidAndroidOAuthClientId("YOUR_ANDROID_CLIENT_ID.apps.googleusercontent.com"), false);
    assert.equal(isValidAndroidOAuthClientId("<placeholder>.apps.googleusercontent.com"), false);
    assert.equal(isValidAndroidOAuthClientId("00000000-demo.apps.googleusercontent.com"), false);
    assert.equal(isValidAndroidOAuthClientId("1234567890-abcdef123456.apps.googleusercontent.com"), true);

    env.setEnv({
      VITE_GOOGLE_ANDROID_OAUTH_CLIENT_ID: "placeholder.apps.googleusercontent.com",
      VITE_API_BASE_URL: "",
    });
    const status = getTauriSetupStatus();
    assert.deepEqual(status, {
      inTauri: true,
      apiBaseUrlConfigured: false,
      oauthClientConfigured: false,
    });
  });

  it("所有规格书第 1.2 节定稿纯中文文案与异常映射均不泄露内部错误码", () => {
    const fixedMessages = [
      getCaptureProgressMessage("wechat", pick),
      getCaptureProgressMessage("x", pick),
      getWebviewPromptMessage("wechat_captcha", pick),
      getWebviewPromptMessage("x_login_or_article", pick),
      getDriveFolderUnboundMessage(pick),
      getAuthExpiredMessage(pick),
      getArticleDeletedMessage(pick),
      getNetworkFailureMessage(pick),
      getCaptureCanceledMessage(pick),
      getAndroidOAuthConfigMissingMessage(pick),
      getCloudServiceUnconfiguredMessage(pick),
      getCaptureSuccessMessage(
        {
          title: "深度研报",
          folderName: "投资笔记",
          uploadedToDrive: true,
          deduplicated: false,
          imagesSaved: 3,
          imagesFailed: 0,
        },
        pick,
      ),
      getCaptureSuccessMessage(
        {
          title: "深度研报",
          folderName: "投资笔记",
          uploadedToDrive: true,
          deduplicated: false,
          imagesSaved: 2,
          imagesFailed: 1,
        },
        pick,
      ),
      getCaptureSuccessMessage(
        {
          title: "深度研报",
          folderName: "投资笔记",
          uploadedToDrive: true,
          deduplicated: true,
          imagesSaved: 0,
          imagesFailed: 0,
        },
        pick,
      ),
    ];

    for (const msg of fixedMessages) {
      assertNoInternalCodeLeak(msg);
    }

    const authErrorCodes = [
      "not_implemented",
      "invalid_argument",
      "unauthorized",
      "network",
      "native_bridge_unavailable",
      "runtime_unavailable",
      "internal",
      "unknown",
    ] as const;

    for (const code of authErrorCodes) {
      const bridgeErr = new TauriBridgeError(code, `oauth_error: ${code}`);
      assertNoInternalCodeLeak(mapAuthErrorToUserMessage(bridgeErr, pick));
      assertNoInternalCodeLeak(mapCaptureErrorToUserMessage(bridgeErr, pick).message);
    }

    const deleted = mapCaptureErrorToUserMessage(
      new ApiError("wechat_article_deleted", 422, { code: "wechat_article_deleted" }),
      pick,
    );
    assert.equal(deleted.message, "该文章已被删除或暂不可访问，无法完成收录");
    assert.equal(deleted.actionHint, "acknowledge");
    assertNoInternalCodeLeak(deleted.message);

    const networkErr = mapCaptureErrorToUserMessage(new TypeError("Failed to fetch"), pick);
    assert.equal(networkErr.message, "无法连接云端服务，请检查网络及服务地址配置后重试");
    assert.equal(networkErr.actionHint, "network");
    assertNoInternalCodeLeak(networkErr.message);
  });
});
