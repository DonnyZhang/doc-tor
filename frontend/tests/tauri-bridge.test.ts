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

  it("所有规格书第 1.2 节定稿纯中文文案与异常映射均不泄露内部错误码", async () => {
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
      "unsupported_platform",
      "oauth_error",
      "share_error",
      "webview_error",
      "internal",
      "unknown",
    ] as const;

    for (const code of authErrorCodes) {
      const bridgeErr = new TauriBridgeError(code, `${code}: ya29.secret-token-demo Bearer abc`);
      assertNoInternalCodeLeak(mapAuthErrorToUserMessage(bridgeErr, pick));
      assertNoInternalCodeLeak(mapCaptureErrorToUserMessage(bridgeErr, pick).message);
    }

    const addedCodeCases = [
      {
        code: "unsupported_platform",
        expectedAuth: "当前设备或运行环境暂不支持本机 Google 账号授权，请在 Android 客户端中操作",
        expectedCapture: "当前设备或运行环境暂不支持本机原生采集能力，请在 Android 客户端中使用",
        expectedHint: "acknowledge",
      },
      {
        code: "oauth_error",
        expectedAuth: "Google 账号授权流程未能完成，请重新尝试登录",
        expectedCapture: "Google 账号登录授权出现异常，请重新登录后再试",
        expectedHint: "relogin",
      },
      {
        code: "share_error",
        expectedAuth: "未能读取系统分享内容，请重新发起分享或登录操作",
        expectedCapture: "未能读取系统分享传入的内容，请重新从微信或 X 发起分享后重试",
        expectedHint: "retry",
      },
      {
        code: "webview_error",
        expectedAuth: "内置授权或验证页面加载异常，请稍后重试",
        expectedCapture: "内置验证或正文加载页面出现异常，请检查网络后重试",
        expectedHint: "retry",
      },
    ] as const;

    const env = installTestEnv();
    env.setTauriRuntime(true);
    for (const item of addedCodeCases) {
      env.setInvokeHandler(async () => {
        throw {
          code: item.code,
          message: `raw ${item.code} ya29.secret-token-demo Bearer demo`,
        };
      });
      await assert.rejects(
        () => tauriBridge.consumePendingShare(),
        (err: unknown) => {
          if (!isTauriBridgeError(err)) {
            return false;
          }
          assert.equal(err.code, item.code);
          const authMsg = mapAuthErrorToUserMessage(err, pick);
          assert.equal(authMsg, item.expectedAuth);
          assertNoInternalCodeLeak(authMsg);

          const captureRes = mapCaptureErrorToUserMessage(err, pick);
          assert.equal(captureRes.message, item.expectedCapture);
          assert.equal(captureRes.actionHint, item.expectedHint);
          assertNoInternalCodeLeak(captureRes.message);
          return true;
        },
      );
    }

    const cancelCases = [
      "用户已取消授权或未收到回调结果",
      "User canceled OAuth",
      "Capture canceled",
    ] as const;
    for (const cancelMessage of cancelCases) {
      for (const code of ["oauth_error", "webview_error"] as const) {
        const cancelErr = new TauriBridgeError(code, cancelMessage);
        const authCancelMsg = mapAuthErrorToUserMessage(cancelErr, pick);
        assert.equal(authCancelMsg, "已取消 Google 账号登录");
        assertNoInternalCodeLeak(authCancelMsg);

        const captureCancel = mapCaptureErrorToUserMessage(cancelErr, pick);
        assert.equal(captureCancel.message, "已取消本次收录");
        assert.equal(captureCancel.actionHint, "none");
        assertNoInternalCodeLeak(captureCancel.message);
      }
    }

    // network / invalid_argument 文本偶含 cancel 或 取消 时绝不能误判为取消提示。
    const networkWithCancel = new TauriBridgeError("network", "upstream request canceled by proxy");
    assert.equal(
      mapAuthErrorToUserMessage(networkWithCancel, pick),
      "无法连接云端服务，请检查网络及服务地址配置后重试",
    );
    assert.deepEqual(mapCaptureErrorToUserMessage(networkWithCancel, pick), {
      message: "无法连接云端服务，请检查网络及服务地址配置后重试",
      actionHint: "network",
    });

    const invalidWithCancel = new TauriBridgeError("invalid_argument", "链接包含取消参数异常");
    assert.equal(
      mapAuthErrorToUserMessage(invalidWithCancel, pick),
      getAndroidOAuthConfigMissingMessage(pick),
    );
    assert.deepEqual(mapCaptureErrorToUserMessage(invalidWithCancel, pick), {
      message: "分享链接格式无效，请检查内容后重试",
      actionHint: "retry",
    });

    const oversizeWebviewErr = new TauriBridgeError(
      "webview_error",
      "页面内容体积超过 16 MiB 上限，无法完成收录",
    );
    const oversizeRes = mapCaptureErrorToUserMessage(oversizeWebviewErr, pick);
    assert.equal(oversizeRes.message, "页面内容体积超过 16 MiB 上限，无法完成收录");
    assert.equal(oversizeRes.actionHint, "retry");
    assertNoInternalCodeLeak(oversizeRes.message);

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
