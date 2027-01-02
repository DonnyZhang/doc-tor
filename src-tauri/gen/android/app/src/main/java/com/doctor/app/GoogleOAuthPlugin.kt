package com.doctor.app

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.activity.result.ActivityResult
import androidx.appcompat.app.AppCompatActivity
import androidx.browser.customtabs.CustomTabsIntent
import app.tauri.annotation.ActivityCallback
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.util.UUID

// Tauri 2.13.1 Jackson 未引入 Kotlin 模块，所有 @InvokeArg 必须使用带无参构造函数的可空 var 属性类。
@InvokeArg
class LaunchCustomTabArgs {
    var authUrl: String? = null
    var expectedScheme: String? = null
    var expectedPath: String? = null
}

@InvokeArg
class StoreRefreshTokenArgs {
    var refreshToken: String? = null
    var clientId: String? = null
    var email: String? = null
}

@InvokeArg
class OpenCaptureWebviewArgs {
    var url: String? = null
    var reason: String? = null
}

/**
 * Doc-Tor Android 原生桥接插件。
 *
 * 提供 Custom Tabs Google OAuth PKCE 授权跳转与单次回调消费、
 * Android Keystore `refresh_token` 加密读写清理、分享意图原子消费以及受控 WebView 兜底采集。
 */
@TauriPlugin
class GoogleOAuthPlugin(private val activity: Activity) : Plugin(activity) {
    private val tokenStore = KeystoreTokenStore(activity)
    private val mainHandler = Handler(Looper.getMainLooper())
    private val uiStateLock = Any()
    private val webviewLock = Any()

    @Volatile
    private var pausedDuringOAuth = false
    @Volatile
    private var cancelCheckRunnable: Runnable? = null

    private var activeCaptureWebviewRequestId: String? = null
    private var activeCaptureWebviewInvoke: Invoke? = null

    @Command
    fun launchCustomTab(invoke: Invoke) {
        val args = invoke.parseArgs(LaunchCustomTabArgs::class.java)
        val authUrl = args.authUrl?.trim().orEmpty()
        val expectedScheme = args.expectedScheme?.trim()?.lowercase().orEmpty()
        val expectedPath = args.expectedPath?.trim().orEmpty().ifEmpty { OAUTH_REDIRECT_PATH }

        if (!authUrl.startsWith("https://")) {
            invoke.reject("Google 授权页面地址必须使用 HTTPS 协议", "INVALID_AUTH_URL")
            return
        }
        if (expectedScheme.isEmpty()) {
            invoke.reject("缺少预期的 OAuth 回调协议前缀", "INVALID_SCHEME")
            return
        }

        val pending = PendingOAuthRequest(
            invoke = invoke,
            expectedScheme = expectedScheme,
            expectedPath = expectedPath
        )

        val previous = synchronized(callbackLock) {
            val prev = pendingOAuth
            pendingOAuth = pending
            prev
        }
        previous?.invoke?.reject("新的登录请求已覆盖未完成的授权会话", "OAUTH_SUPERSEDED")

        runOnMainThread {
            synchronized(uiStateLock) {
                pausedDuringOAuth = false
                clearCancelCheckLocked()
            }
            try {
                val customTabsIntent = CustomTabsIntent.Builder()
                    .setShowTitle(true)
                    .build()
                customTabsIntent.launchUrl(activity, Uri.parse(authUrl))
            } catch (_: Exception) {
                val removed = synchronized(callbackLock) {
                    if (pendingOAuth === pending) {
                        pendingOAuth = null
                        true
                    } else {
                        false
                    }
                }
                if (removed) {
                    invoke.reject("无法唤起系统浏览器完成 Google 登录，请确认已安装浏览器", "CUSTOM_TAB_FAILED")
                }
            }
        }
    }

    @Command
    fun storeRefreshToken(invoke: Invoke) {
        val args = invoke.parseArgs(StoreRefreshTokenArgs::class.java)
        val refreshToken = args.refreshToken.orEmpty()
        val clientId = args.clientId.orEmpty()
        val email = args.email.orEmpty()
        if (refreshToken.isBlank() || clientId.isBlank()) {
            invoke.reject("保存凭据失败：缺少必要的授权字段", "INVALID_ARGUMENT")
            return
        }
        try {
            tokenStore.saveSession(
                StoredOAuthSession(
                    refreshToken = refreshToken,
                    clientId = clientId,
                    email = email
                )
            )
            invoke.resolve(JSObject().put("stored", true))
        } catch (_: Exception) {
            invoke.reject("Android Keystore 加密保存授权凭据失败", "KEYSTORE_WRITE_FAILED")
        }
    }

    @Command
    fun loadRefreshToken(invoke: Invoke) {
        try {
            val session = tokenStore.loadSession()
            if (session == null) {
                invoke.resolve(JSObject().put("hasToken", false))
            } else {
                invoke.resolve(
                    JSObject()
                        .put("hasToken", true)
                        .put("refreshToken", session.refreshToken)
                        .put("clientId", session.clientId)
                        .put("email", session.email)
                )
            }
        } catch (ex: Exception) {
            val msg = ex.message?.takeIf { it.isNotBlank() } ?: "读取 Android Keystore 凭据失败"
            invoke.reject(msg, "KEYSTORE_READ_FAILED")
        }
    }

    @Command
    fun clearRefreshToken(invoke: Invoke) {
        try {
            val cleared = tokenStore.clearSession()
            invoke.resolve(JSObject().put("cleared", cleared))
        } catch (_: Exception) {
            invoke.reject("清理 Android Keystore 凭据失败", "KEYSTORE_CLEAR_FAILED")
        }
    }

    @Command
    fun consumePendingShare(invoke: Invoke) {
        val record = ShareIntentStore.consume()
        if (record == null) {
            invoke.resolve(JSObject().put("hasShare", false))
            return
        }
        val payload = JSObject()
            .put("hasShare", true)
            .put("sourceAction", record.sourceAction)
        if (record.url != null) {
            payload.put("url", record.url)
        }
        if (record.text != null) {
            payload.put("text", record.text)
        }
        if (record.title != null) {
            payload.put("title", record.title)
        }
        invoke.resolve(payload)
    }

    @Command
    fun openCaptureWebview(invoke: Invoke) {
        val args = invoke.parseArgs(OpenCaptureWebviewArgs::class.java)
        val url = args.url?.trim().orEmpty()
        val reason = args.reason?.trim().orEmpty()
        if (reason != CaptureWebViewActivity.REASON_WECHAT_CAPTCHA &&
            reason != CaptureWebViewActivity.REASON_X_LOGIN_OR_ARTICLE
        ) {
            invoke.reject("不支持的受控网页视图原因参数", "INVALID_REASON")
            return
        }
        if (!CaptureWebViewActivity.isAllowedInitialUrl(url, reason)) {
            invoke.reject("受控网页视图目标地址不在允许范围内", "INVALID_URL")
            return
        }

        val requestId = UUID.randomUUID().toString()
        val acquired = synchronized(webviewLock) {
            if (activeCaptureWebviewRequestId != null) {
                false
            } else {
                activeCaptureWebviewRequestId = requestId
                activeCaptureWebviewInvoke = invoke
                true
            }
        }
        if (!acquired) {
            invoke.reject("已有正在进行的网页采集页面，请先完成或取消当前操作", "WEBVIEW_IN_FLIGHT")
            return
        }

        val intent = Intent(activity, CaptureWebViewActivity::class.java).apply {
            putExtra(CaptureWebViewActivity.EXTRA_URL, url)
            putExtra(CaptureWebViewActivity.EXTRA_REASON, reason)
            putExtra(CaptureWebViewActivity.EXTRA_REQUEST_ID, requestId)
        }

        runOnMainThread {
            try {
                startActivityForResult(invoke, intent, "handleCaptureWebviewResult")
            } catch (_: Exception) {
                releaseCaptureWebviewSlot(requestId)
                CaptureWebViewResultBridge.discard(requestId)
                invoke.reject("启动受控网页视图失败", "WEBVIEW_LAUNCH_FAILED")
            }
        }
    }

    @ActivityCallback
    private fun handleCaptureWebviewResult(invoke: Invoke, result: ActivityResult) {
        val clearedRequestId = synchronized(webviewLock) {
            val prevId = activeCaptureWebviewRequestId
            activeCaptureWebviewRequestId = null
            activeCaptureWebviewInvoke = null
            prevId
        }
        val requestId = result.data?.getStringExtra(CaptureWebViewActivity.EXTRA_REQUEST_ID)
            ?: clearedRequestId

        if (result.resultCode == CaptureWebViewActivity.RESULT_HTML_TOO_LARGE) {
            CaptureWebViewResultBridge.discard(requestId)
            invoke.reject("页面内容体积超过 16 MiB 上限，无法完成收录", "HTML_TOO_LARGE")
            return
        }

        if (result.resultCode == Activity.RESULT_OK) {
            val captured = CaptureWebViewResultBridge.take(requestId)
            if (captured != null && captured.html.isNotBlank()) {
                invoke.resolve(
                    JSObject()
                        .put("status", "captured")
                        .put("html", captured.html)
                        .put("finalUrl", captured.finalUrl)
                )
                return
            }
        }
        CaptureWebViewResultBridge.discard(requestId)
        invoke.resolve(JSObject().put("status", "canceled"))
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (!isOAuthRedirectIntent(intent)) {
            return
        }
        // 回调意图抵达时立即撤销挂起的取消定时器，避免误判 OAUTH_CANCELED。
        resetOAuthCancelTimerOnly()

        val uri = intent.data ?: return
        val callbackUri = uri.toString()
        val actualScheme = uri.scheme?.lowercase().orEmpty()
        val actualPath = uri.path.orEmpty()

        val matched = synchronized(callbackLock) {
            val pending = pendingOAuth ?: return@synchronized null
            if (actualScheme == pending.expectedScheme && actualPath == pending.expectedPath) {
                pendingOAuth = null
                pending
            } else {
                null
            }
        } ?: return

        resetOAuthLifecycleState()
        matched.invoke.resolve(JSObject().put("callbackUri", callbackUri))
    }

    override fun onPause(activity: AppCompatActivity) {
        super.onPause(activity)
        val hasPending = synchronized(callbackLock) { pendingOAuth != null }
        if (hasPending) {
            runOnMainThread {
                synchronized(uiStateLock) {
                    pausedDuringOAuth = true
                    clearCancelCheckLocked()
                }
            }
        }
    }

    override fun onResume(activity: AppCompatActivity) {
        super.onResume(activity)
        val snapshot = synchronized(callbackLock) { pendingOAuth } ?: return
        runOnMainThread {
            synchronized(uiStateLock) {
                if (!pausedDuringOAuth) {
                    return@runOnMainThread
                }
                clearCancelCheckLocked()
                val runnable = Runnable {
                    val canceled = synchronized(callbackLock) {
                        if (pendingOAuth === snapshot) {
                            pendingOAuth = null
                            true
                        } else {
                            false
                        }
                    }
                    if (canceled) {
                        synchronized(uiStateLock) {
                            pausedDuringOAuth = false
                            cancelCheckRunnable = null
                        }
                        snapshot.invoke.reject("用户已取消授权或未收到回调结果", "OAUTH_CANCELED")
                    }
                }
                cancelCheckRunnable = runnable
                mainHandler.postDelayed(runnable, OAUTH_CANCEL_GRACE_MS)
            }
        }
    }

    override fun onDestroy(activity: AppCompatActivity) {
        resetOAuthLifecycleState()
        val pending = synchronized(callbackLock) {
            val current = pendingOAuth
            pendingOAuth = null
            current
        }
        pending?.invoke?.reject("应用页面已关闭，授权流程已中止", "OAUTH_ABORTED")

        val pendingWebview = synchronized(webviewLock) {
            val reqId = activeCaptureWebviewRequestId
            val inv = activeCaptureWebviewInvoke
            activeCaptureWebviewRequestId = null
            activeCaptureWebviewInvoke = null
            if (reqId == null && inv == null) null else Pair(reqId, inv)
        }
        pendingWebview?.let { (reqId, inv) ->
            CaptureWebViewResultBridge.discard(reqId)
            inv?.reject("应用页面已关闭，受控网页采集已中止", "WEBVIEW_ABORTED")
        }
        super.onDestroy(activity)
    }

    private fun releaseCaptureWebviewSlot(requestId: String) {
        synchronized(webviewLock) {
            if (activeCaptureWebviewRequestId == requestId) {
                activeCaptureWebviewRequestId = null
                activeCaptureWebviewInvoke = null
            }
        }
    }

    private fun runOnMainThread(action: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            action()
        } else {
            mainHandler.post(action)
        }
    }

    private fun clearCancelCheckLocked() {
        cancelCheckRunnable?.let { mainHandler.removeCallbacks(it) }
        cancelCheckRunnable = null
    }

    private fun resetOAuthCancelTimerOnly() {
        runOnMainThread {
            synchronized(uiStateLock) {
                clearCancelCheckLocked()
            }
        }
    }

    private fun resetOAuthLifecycleState() {
        runOnMainThread {
            synchronized(uiStateLock) {
                clearCancelCheckLocked()
                pausedDuringOAuth = false
            }
        }
    }

    private class PendingOAuthRequest(
        val invoke: Invoke,
        val expectedScheme: String,
        val expectedPath: String
    )

    companion object {
        private const val OAUTH_REDIRECT_PATH = "/oauth2redirect"
        private const val OAUTH_CANCEL_GRACE_MS = 2000L

        private val callbackLock = Any()
        private var pendingOAuth: PendingOAuthRequest? = null

        /**
         * 判断 Intent 是否为 Google OAuth 反转客户端 ID 回调意图。
         */
        fun isOAuthRedirectIntent(intent: Intent?): Boolean {
            if (intent == null || intent.action != Intent.ACTION_VIEW) {
                return false
            }
            val data = intent.data ?: return false
            val scheme = data.scheme?.lowercase() ?: return false
            val path = data.path ?: return false
            if (path != OAUTH_REDIRECT_PATH) {
                return false
            }
            val configuredScheme = BuildConfig.GOOGLE_OAUTH_SCHEME.lowercase()
            return scheme == configuredScheme || scheme.startsWith("com.googleusercontent.apps.")
        }
    }
}
