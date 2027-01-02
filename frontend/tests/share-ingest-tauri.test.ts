import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { createPinia, setActivePinia } from "pinia";
import { registerDriveContextProvider } from "@/api/client";
import {
  resetShareIngestForTests,
  useShareIngest,
} from "@/composables/useShareIngest";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDocumentsStore } from "@/stores/documents";
import { useDriveStore } from "@/stores/drive";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import type { CapturedIngestRequest } from "@/types/api";
import {
  assertNoInternalCodeLeak,
  installTestEnv,
  jsonResponse,
  type TestEnvController,
} from "./test-env";

let env: TestEnvController;

function bindSignedInDriveFolder(authStore: ReturnType<typeof useAuthStore>): void {
  authStore.user = {
    uid: "uid-native-1",
    displayName: "测试用户",
    email: "native@example.com",
    photoURL: "",
  };
  authStore.authReady = true;
  authStore.storageProfile = {
    uid: "uid-native-1",
    displayName: "测试用户",
    photoURL: "",
    driveStorageConfigured: true,
    driveStorageEnabled: true,
    driveOnboardingSkipped: false,
    driveFolderId: "folder_sync_1",
    driveFolderName: "投资笔记",
    driveFolderUrl: "https://drive.google.com/drive/folders/folder_sync_1",
    driveAutoSync: true,
    driveScopeMode: "drive",
  };
}

function makeSampleBundle(url: string, withImages = false): CapturedIngestRequest {
  return {
    url,
    payload_kind: "wechat_html",
    html: "<html><body><h1>样本文章</h1><p>正文内容</p></body></html>",
    ...(withImages
      ? {
          image_assets: [
            {
              original_url: "https://mmbiz.qpic.cn/demo1",
              drive_file_id: "1AbCdEfGhIjKlMnOp",
              rel_path: "assets/img_1111222233334444.jpg",
              mime_type: "image/jpeg" as const,
            },
          ],
        }
      : {}),
  };
}

function installStoreOrderSpies(): string[] {
  const events: string[] = [];
  const docsStore = useDocumentsStore();
  const driveStore = useDriveStore();
  const ontologyStore = useOntologyStore();
  const wikiStore = useWikiStore();

  docsStore.fetchAll = async () => {
    events.push("docs:start");
    await new Promise((resolve) => setTimeout(resolve, 15));
    events.push("docs:end");
  };
  driveStore.fetchStatus = async () => {
    events.push("driveStatus:start");
    return null;
  };
  driveStore.fetchWatches = async () => {
    events.push("driveWatches:start");
    return [];
  };
  driveStore.fetchItems = async () => {
    events.push("driveItems:start");
    return [];
  };
  ontologyStore.fetchAll = async () => {
    events.push("ontology:start");
  };
  wikiStore.fetchAll = async () => {
    events.push("wiki:start");
  };
  return events;
}

beforeEach(() => {
  registerDriveContextProvider(null);
  resetShareIngestForTests();
  useToast().clearAll();
  env = installTestEnv();
  env.setTauriRuntime(true);
  env.setEnv({
    VITE_API_BASE_URL: "https://cloudrun.example.com",
  });
  setActivePinia(createPinia());
});

afterEach(() => {
  resetShareIngestForTests();
  useToast().clearAll();
});

describe("useShareIngest 双源采集适配器、WebView 兜底与精确 6 项刷新", () => {
  it("冷启动并发消费防重入，且 visibilitychange 在抓取期间触发时延迟回查不漏刷第二条分享", async () => {
    const authStore = useAuthStore();
    bindSignedInDriveFolder(authStore);
    const events = installStoreOrderSpies();

    const shareQueue: Array<{ url: string; title: string } | null> = [
      { url: "https://mp.weixin.qq.com/s/first", title: "第一篇" },
      { url: "https://x.com/demo/status/222", title: "第二篇" },
      null,
    ];

    let releaseFirstCapture: (() => void) | null = null;
    const setReleaseFirstCapture = (fn: () => void): void => {
      releaseFirstCapture = fn;
    };
    const capturedUrls: string[] = [];

    env.setInvokeHandler(async (command, args) => {
      if (command === "consume_pending_share") {
        return shareQueue.shift() ?? null;
      }
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok-1", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        const url = String(args.url ?? "");
        capturedUrls.push(url);
        if (url.includes("first")) {
          await new Promise<void>((resolve) => {
            setReleaseFirstCapture(resolve);
          });
        }
        return {
          status: "ok",
          resolvedUrl: url,
          bundle: makeSampleBundle(url, false),
        };
      }
      throw { code: "unknown", message: command };
    });

    env.setFetchHandler(async () =>
      jsonResponse({
        document_id: `doc-${capturedUrls.length}`,
        title: capturedUrls.length === 1 ? "第一篇" : "第二篇",
        format: "markdown",
        chunks: 1,
        entities: 0,
        links: 0,
        rules: 0,
        constraints: 0,
        domains: [],
        ontology_revision: 1,
        wiki_pages: [],
        deduplicated: false,
        updated: false,
        images_saved: 0,
        images_failed: 0,
        canonical_url: capturedUrls[capturedUrls.length - 1] ?? "",
        drive_sync: { uploaded: true, folder_name: "投资笔记" },
      }),
    );

    const ingest = useShareIngest();

    // 并发调用仅发起一次 consume_pending_share
    const p1 = ingest.consumeNativePendingShare();
    const p2 = ingest.consumeNativePendingShare();
    assert.equal(await p2, false);
    assert.equal(
      env.invokeCalls.filter((c) => c.command === "consume_pending_share").length,
      1,
    );

    // 抓取第一条期间切回前台触发 visibilitychange，应标记稍后回查而不丢失第二条
    await new Promise((resolve) => setTimeout(resolve, 10));
    env.setVisibilityState("visible");
    env.emitVisibilityChange();

    const release = releaseFirstCapture as (() => void) | null;
    if (release) {
      release();
    }
    await p1;
    await new Promise((resolve) => setTimeout(resolve, 40));

    assert.deepEqual(capturedUrls, [
      "https://mp.weixin.qq.com/s/first",
      "https://x.com/demo/status/222",
    ]);
    // 验证精确 6 项刷新顺序：docs:start -> docs:end -> 其余 5 项
    const firstDocsEnd = events.indexOf("docs:end");
    assert.ok(firstDocsEnd > events.indexOf("docs:start"));
    for (const key of [
      "driveStatus:start",
      "driveWatches:start",
      "driveItems:start",
      "ontology:start",
      "wiki:start",
    ]) {
      assert.ok(events.indexOf(key) > firstDocsEnd, `${key} 应在 docsStore.fetchAll() 之后启动`);
    }
  });

  it("微信 webview_required -> open_capture_webview -> captured 带 HTML 重试仅 1 轮并精确刷新 6 项 Store", async () => {
    const authStore = useAuthStore();
    bindSignedInDriveFolder(authStore);
    const events = installStoreOrderSpies();

    const observedStages: string[] = [];
    let captureAttempts = 0;
    let seenOverride: unknown = undefined;

    env.setInvokeHandler(async (command, args) => {
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok-wx", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        captureAttempts += 1;
        if (captureAttempts === 1) {
          return {
            status: "webview_required",
            webviewReason: "wechat_captcha",
            resolvedUrl: "https://mp.weixin.qq.com/s/captcha-doc",
          };
        }
        seenOverride = args.webviewHtmlOverride;
        return {
          status: "ok",
          resolvedUrl: "https://mp.weixin.qq.com/s/captcha-doc",
          bundle: makeSampleBundle("https://mp.weixin.qq.com/s/captcha-doc", true),
        };
      }
      if (command === "open_capture_webview") {
        observedStages.push(ingest.shareState.stage);
        assert.deepEqual(args, {
          url: "https://mp.weixin.qq.com/s/captcha-doc",
          reason: "wechat_captcha",
        });
        return {
          status: "captured",
          html: "<html><body><div id='js_content'>验证后全文</div></body></html>",
          finalUrl: "https://mp.weixin.qq.com/s/captcha-doc",
        };
      }
      throw { code: "unknown", message: command };
    });

    env.setFetchHandler(async () =>
      jsonResponse({
        document_id: "doc-wx-1",
        title: "微信长文",
        format: "markdown",
        chunks: 3,
        entities: 1,
        links: 0,
        rules: 0,
        constraints: 0,
        domains: [],
        ontology_revision: 2,
        wiki_pages: [],
        deduplicated: false,
        updated: false,
        images_saved: 2,
        images_failed: 0,
        canonical_url: "https://mp.weixin.qq.com/s/captcha-doc",
        drive_sync: { uploaded: true, folder_name: "投资笔记" },
      }),
    );

    const ingest = useShareIngest();
    await ingest.submitExternalShare({
      url: "https://mp.weixin.qq.com/s/captcha-doc",
      title: "微信长文",
    });

    assert.equal(captureAttempts, 2);
    assert.equal(seenOverride, "<html><body><div id='js_content'>验证后全文</div></body></html>");
    assert.equal(
      observedStages[0],
      "微信需要短暂安全验证，请在下方页面完成验证后自动继续收录",
    );
    assert.equal(
      ingest.shareState.stage,
      "已收录「微信长文」，并同步保存正文及 2 张图片至 Google Drive「投资笔记」",
    );
    assertNoInternalCodeLeak(ingest.shareState.stage);

    assert.deepEqual(events.slice(0, 2), ["docs:start", "docs:end"]);
    assert.equal(events.length, 7);
    assert.ok(events.includes("driveStatus:start"));
    assert.ok(events.includes("driveWatches:start"));
    assert.ok(events.includes("driveItems:start"));
    assert.ok(events.includes("ontology:start"));
    assert.ok(events.includes("wiki:start"));
  });

  it("X 文章第 2 轮仍返回 webview_required 时严禁二次唤起 WebView 形成死循环", async () => {
    const authStore = useAuthStore();
    bindSignedInDriveFolder(authStore);

    env.setInvokeHandler(async (command) => {
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok-x", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        return {
          status: "webview_required",
          webviewReason: "x_login_or_article",
          resolvedUrl: "https://x.com/user/article/123",
        };
      }
      if (command === "open_capture_webview") {
        return {
          status: "captured",
          html: "<html><body>仍需登录</body></html>",
        };
      }
      throw { code: "unknown", message: command };
    });

    const ingest = useShareIngest();
    await ingest.submitExternalShare({
      url: "https://x.com/user/article/123",
    });

    assert.equal(
      env.invokeCalls.filter((c) => c.command === "open_capture_webview").length,
      1,
    );
    assert.equal(
      env.invokeCalls.filter((c) => c.command === "capture_and_sync_shared_content").length,
      2,
    );
    assert.equal(ingest.shareState.status, "error");
    assert.equal(
      ingest.shareState.error,
      "该 X 文章需要在页面中完成加载或登录，请在下方页面打开正文后自动继续收录",
    );
    assertNoInternalCodeLeak(ingest.shareState.error ?? "");
  });

  it("覆盖取消、已删除、部分图片失败、重复命中、未绑定目录与 IPC 错误纯中文文案", async () => {
    const authStore = useAuthStore();
    const toast = useToast();

    // 1. 未绑定目录
    const ingest = useShareIngest();
    await ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/unbound" });
    assert.equal(ingest.shareState.actionHint, "bind_folder");
    assert.equal(
      ingest.shareState.error,
      "尚未绑定 Google Drive 同步目录，请先完成目录绑定后再收藏图文",
    );
    assertNoInternalCodeLeak(ingest.shareState.error ?? "");

    // 绑定目录后依次验证其余分支
    bindSignedInDriveFolder(authStore);

    // 2. WebView 取消
    env.setInvokeHandler(async (command) => {
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        return { status: "webview_required", webviewReason: "wechat_captcha" };
      }
      if (command === "open_capture_webview") {
        return { status: "canceled" };
      }
      throw { code: "unknown", message: command };
    });
    await ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/cancel-me" });
    assert.equal(ingest.shareState.status, "idle");
    assert.equal(
      toast.toasts.value.some((t) => t.message === "已取消本次收录"),
      true,
    );

    // 3. 文章已删除
    env.setInvokeHandler(async (command) => {
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        return { status: "deleted" };
      }
      throw { code: "unknown", message: command };
    });
    await ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/deleted-me" });
    assert.equal(ingest.shareState.status, "error");
    assert.equal(ingest.shareState.actionHint, "acknowledge");
    assert.equal(
      ingest.shareState.error,
      "该文章已被删除或暂不可访问，无法完成收录",
    );
    assertNoInternalCodeLeak(ingest.shareState.error ?? "");

    // 4. 部分图片转存失败
    env.setInvokeHandler(async (command) => {
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        return { status: "ok", bundle: makeSampleBundle("https://mp.weixin.qq.com/s/partial", true) };
      }
      throw { code: "unknown", message: command };
    });
    env.setFetchHandler(async () =>
      jsonResponse({
        document_id: "doc-partial",
        title: "图集文章",
        format: "markdown",
        chunks: 2,
        entities: 0,
        links: 0,
        rules: 0,
        constraints: 0,
        domains: [],
        ontology_revision: 1,
        wiki_pages: [],
        deduplicated: false,
        updated: false,
        images_saved: 2,
        images_failed: 1,
        canonical_url: "https://mp.weixin.qq.com/s/partial",
        drive_sync: { uploaded: true, folder_name: "投资笔记" },
      }),
    );
    await ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/partial" });
    assert.equal(
      ingest.shareState.stage,
      "已收录「图集文章」（已转存 2/3 张图片，另有 1 张未能保存）",
    );
    assertNoInternalCodeLeak(ingest.shareState.stage);

    // 5. 重复文章去重命中（匹配后端真实契约：uploaded: false, reused: true）
    env.setFetchHandler(async () =>
      jsonResponse({
        document_id: "doc-dup",
        title: "图集文章",
        format: "markdown",
        chunks: 2,
        entities: 0,
        links: 0,
        rules: 0,
        constraints: 0,
        domains: [],
        ontology_revision: 1,
        wiki_pages: [],
        deduplicated: true,
        updated: false,
        images_saved: 0,
        images_failed: 0,
        canonical_url: "https://mp.weixin.qq.com/s/dup",
        drive_sync: { uploaded: false, reused: true, folder_name: "投资笔记" },
      }),
    );
    await ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/dup" });
    assert.equal(ingest.shareState.driveUploaded, true);
    assert.equal(ingest.shareState.driveReason, null);
    assert.equal(ingest.shareState.driveFolderName, "投资笔记");
    assert.equal(
      ingest.shareState.stage,
      "文章「图集文章」此前已收录，未重复保存",
    );
    assertNoInternalCodeLeak(ingest.shareState.stage);

    // 6. IPC 返回英文内部错误码时映射为友好中文
    env.setInvokeHandler(async (command) => {
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok", expiresAtMs: Date.now() + 3600_000 };
      }
      throw { code: "not_implemented", message: "oauth_error not_implemented" };
    });
    await ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/ipc-err" });
    assert.equal(ingest.shareState.status, "error");
    assertNoInternalCodeLeak(ingest.shareState.error ?? "");
  });

  it("验证码页、登录墙或非文章页 finalUrl 不得覆写兜底重试的 targetUrl", async () => {
    const authStore = useAuthStore();
    bindSignedInDriveFolder(authStore);

    const cases = [
      {
        reason: "wechat_captcha" as const,
        targetUrl: "https://mp.weixin.qq.com/s/real-wx-article",
        badFinalUrl: "https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=123",
      },
      {
        reason: "wechat_captcha" as const,
        targetUrl: "https://mp.weixin.qq.com/s/real-wx-article-2",
        badFinalUrl: "https://mp.weixin.qq.com/mp/secitptpage?foo=bar",
      },
      {
        reason: "wechat_captcha" as const,
        targetUrl: "https://mp.weixin.qq.com/s/real-wx-article-3",
        badFinalUrl: "https://mp.weixin.qq.com/profile/index",
      },
      {
        reason: "x_login_or_article" as const,
        targetUrl: "https://x.com/user/article/778899",
        badFinalUrl: "https://x.com/i/flow/login",
      },
    ];

    const ingest = useShareIngest();
    for (const item of cases) {
      let attempt = 0;
      const seenRetryUrls: string[] = [];
      env.setInvokeHandler(async (command, args) => {
        if (command === "oauth_get_valid_access_token") {
          return { accessToken: "tok-guard", expiresAtMs: Date.now() + 3600_000 };
        }
        if (command === "capture_and_sync_shared_content") {
          attempt += 1;
          if (attempt === 1) {
            return {
              status: "webview_required",
              webviewReason: item.reason,
              resolvedUrl: item.targetUrl,
            };
          }
          seenRetryUrls.push(String(args.url ?? ""));
          return {
            status: "webview_required",
            webviewReason: item.reason,
            resolvedUrl: item.targetUrl,
          };
        }
        if (command === "open_capture_webview") {
          return {
            status: "captured",
            html: "<html><body>placeholder</body></html>",
            finalUrl: item.badFinalUrl,
          };
        }
        throw { code: "unknown", message: command };
      });

      await ingest.submitExternalShare({ url: item.targetUrl });
      assert.deepEqual(seenRetryUrls, [item.targetUrl]);
    }
  });

  it("跨 router.push 连续两条原生分享与并发 submitExternalShare 均严格串行且不丢失", async () => {
    const authStore = useAuthStore();
    bindSignedInDriveFolder(authStore);
    env.setRoute("/ontology");

    let releasePush: (() => void) | null = null;
    const setReleasePush = (fn: () => void): void => {
      releasePush = fn;
    };
    env.setRouterPushHandler(async (_target, defaultPush) => {
      await new Promise<void>((resolve) => {
        setReleasePush(resolve);
      });
      await defaultPush();
    });

    const nativeQueue: Array<{ url: string; title: string } | null> = [
      { url: "https://mp.weixin.qq.com/s/nav-a", title: "导航A" },
      { url: "https://mp.weixin.qq.com/s/nav-b", title: "导航B" },
      null,
    ];
    const processedUrls: string[] = [];

    env.setInvokeHandler(async (command, args) => {
      if (command === "consume_pending_share") {
        return nativeQueue.shift() ?? null;
      }
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok-seq", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        const url = String(args.url ?? "");
        processedUrls.push(url);
        return {
          status: "ok",
          resolvedUrl: url,
          bundle: makeSampleBundle(url, false),
        };
      }
      throw { code: "unknown", message: command };
    });

    env.setFetchHandler(async () =>
      jsonResponse({
        document_id: `doc-${processedUrls.length}`,
        title: "串行测试",
        format: "markdown",
        chunks: 1,
        entities: 0,
        links: 0,
        rules: 0,
        constraints: 0,
        domains: [],
        ontology_revision: 1,
        wiki_pages: [],
        deduplicated: false,
        updated: false,
        images_saved: 0,
        images_failed: 0,
        canonical_url: processedUrls[processedUrls.length - 1] ?? "",
        drive_sync: { uploaded: true, folder_name: "投资笔记" },
      }),
    );

    const ingest = useShareIngest();
    const pFirst = ingest.consumeNativePendingShare();
    await new Promise((resolve) => setTimeout(resolve, 10));

    // router.push 挂起期间再次触发消费，应保持 nativeConsumeInFlight 锁不提前出队丢失 B。
    const pSecondDuringPush = ingest.consumeNativePendingShare();
    assert.equal(await pSecondDuringPush, false);
    assert.equal(
      env.invokeCalls.filter((c) => c.command === "consume_pending_share").length,
      1,
    );

    const release = releasePush as (() => void) | null;
    if (release) {
      release();
    }
    await pFirst;
    await new Promise((resolve) => setTimeout(resolve, 50));

    assert.deepEqual(processedUrls, [
      "https://mp.weixin.qq.com/s/nav-a",
      "https://mp.weixin.qq.com/s/nav-b",
    ]);

    // 验证并发 submitExternalShare FIFO 串行排队与相同 key 去重。
    const fifoOrder: string[] = [];
    let activeCount = 0;
    let maxActive = 0;
    env.setInvokeHandler(async (command, args) => {
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok-fifo", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        const url = String(args.url ?? "");
        activeCount += 1;
        maxActive = Math.max(maxActive, activeCount);
        fifoOrder.push(url);
        await new Promise((resolve) => setTimeout(resolve, 15));
        activeCount -= 1;
        return {
          status: "ok",
          resolvedUrl: url,
          bundle: makeSampleBundle(url, false),
        };
      }
      throw { code: "unknown", message: command };
    });

    const f1 = ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/fifo-1" });
    const f2 = ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/fifo-2" });
    const f2Dup = ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/fifo-2" });
    const f3 = ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/fifo-3" });
    await Promise.all([f1, f2, f2Dup, f3]);

    assert.equal(maxActive, 1);
    assert.deepEqual(fifoOrder, [
      "https://mp.weixin.qq.com/s/fifo-1",
      "https://mp.weixin.qq.com/s/fifo-2",
      "https://mp.weixin.qq.com/s/fifo-3",
    ]);
  });

  it("capturing 态下 visibilitychange 切回前台不提前触发 6 项 Store 刷新", async () => {
    const authStore = useAuthStore();
    bindSignedInDriveFolder(authStore);
    const events = installStoreOrderSpies();

    let releaseCapture: (() => void) | null = null;
    const setReleaseCapture = (fn: () => void): void => {
      releaseCapture = fn;
    };

    env.setInvokeHandler(async (command, args) => {
      if (command === "consume_pending_share") {
        return null;
      }
      if (command === "oauth_get_valid_access_token") {
        return { accessToken: "tok-vis", expiresAtMs: Date.now() + 3600_000 };
      }
      if (command === "capture_and_sync_shared_content") {
        await new Promise<void>((resolve) => {
          setReleaseCapture(resolve);
        });
        const url = String(args.url ?? "");
        return {
          status: "ok",
          resolvedUrl: url,
          bundle: makeSampleBundle(url, false),
        };
      }
      throw { code: "unknown", message: command };
    });

    env.setFetchHandler(async () =>
      jsonResponse({
        document_id: "doc-vis",
        title: "可见性测试",
        format: "markdown",
        chunks: 1,
        entities: 0,
        links: 0,
        rules: 0,
        constraints: 0,
        domains: [],
        ontology_revision: 1,
        wiki_pages: [],
        deduplicated: false,
        updated: false,
        images_saved: 0,
        images_failed: 0,
        canonical_url: "https://mp.weixin.qq.com/s/vis-1",
        drive_sync: { uploaded: true, folder_name: "投资笔记" },
      }),
    );

    const ingest = useShareIngest();
    const pending = ingest.submitExternalShare({ url: "https://mp.weixin.qq.com/s/vis-1" });
    await new Promise((resolve) => setTimeout(resolve, 10));

    env.setVisibilityState("hidden");
    env.emitVisibilityChange();
    env.setVisibilityState("visible");
    env.emitVisibilityChange();
    await new Promise((resolve) => setTimeout(resolve, 10));

    assert.equal(events.length, 0, "capturing 态期间不应提前触发 Store 刷新");

    const release = releaseCapture as (() => void) | null;
    if (release) {
      release();
    }
    await pending;
    assert.deepEqual(events.slice(0, 2), ["docs:start", "docs:end"]);
    assert.equal(events.length, 7);
  });
});
