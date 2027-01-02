package com.doctor.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import org.json.JSONObject
import org.json.JSONTokener
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 采集完成的页面 DOM 结果（通过同进程内存桥回传，规避 Intent Binder 1 MiB 限制）。
 */
data class CaptureWebViewResult(
    val html: String,
    val finalUrl: String
)

/**
 * `CaptureWebViewActivity` 与 `GoogleOAuthPlugin` 之间的同进程一次性结果暂存桥。
 */
object CaptureWebViewResultBridge {
    private val results = ConcurrentHashMap<String, CaptureWebViewResult>()

    fun put(requestId: String, result: CaptureWebViewResult) {
        results[requestId] = result
    }

    fun take(requestId: String?): CaptureWebViewResult? {
        if (requestId.isNullOrBlank()) {
            return null
        }
        return results.remove(requestId)
    }

    fun discard(requestId: String?) {
        if (!requestId.isNullOrBlank()) {
            results.remove(requestId)
        }
    }
}

/**
 * 原生受控 WebView 兜底采集页面。
 *
 * 用于微信公众号安全验证或 X 长文/登录态加载，复用本机 Cookie，并在自动探测到正文 DOM
 * 或用户点击「完成并继续收录」后抽取完整 `document.documentElement.outerHTML` 与当前地址。
 */
class CaptureWebViewActivity : AppCompatActivity() {
    private lateinit var webView: WebView
    private lateinit var progressBar: ProgressBar
    private lateinit var doneButton: Button
    private lateinit var cancelButton: Button

    private val handler = Handler(Looper.getMainLooper())
    private val completed = AtomicBoolean(false)
    private val extracting = AtomicBoolean(false)

    private var reason: String = REASON_WECHAT_CAPTCHA
    private var requestId: String? = null
    private var autoExtractScheduled = false

    private val probeRunnable = object : Runnable {
        override fun run() {
            if (completed.get() || extracting.get() || isFinishing || isDestroyed) {
                return
            }
            probeContentReady()
            handler.postDelayed(this, PROBE_INTERVAL_MS)
        }
    }

    private val autoExtractRunnable = Runnable {
        if (!completed.get() && !isFinishing && !isDestroyed) {
            extractAndFinish()
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)

        val targetUrl = intent.getStringExtra(EXTRA_URL)?.trim().orEmpty()
        reason = intent.getStringExtra(EXTRA_REASON)?.trim().orEmpty()
        requestId = intent.getStringExtra(EXTRA_REQUEST_ID)

        if (!isAllowedHttpUrl(targetUrl)) {
            finishCanceled()
            return
        }

        val rootView = buildContentView()
        setContentView(rootView)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                finishCanceled()
            }
        })

        configureWebView()
        webView.loadUrl(targetUrl)
        handler.postDelayed(probeRunnable, PROBE_INTERVAL_MS)
    }

    private fun buildContentView(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        val banner = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F7FA"))
            val padH = dp(16)
            val padV = dp(12)
            setPadding(padH, padV, padH, padV)
        }

        val hintText = TextView(this).apply {
            text = if (reason == REASON_X_LOGIN_OR_ARTICLE) {
                HINT_X_LOGIN_OR_ARTICLE
            } else {
                HINT_WECHAT_CAPTCHA
            }
            setTextColor(Color.parseColor("#1F2937"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            typeface = Typeface.DEFAULT_BOLD
            setLineSpacing(dp(2).toFloat(), 1.0f)
        }
        banner.addView(
            hintText,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        )

        val buttonRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
            val topMargin = dp(10)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                this.topMargin = topMargin
            }
        }

        cancelButton = Button(this).apply {
            text = LABEL_CANCEL
            isAllCaps = false
            setOnClickListener { finishCanceled() }
        }
        doneButton = Button(this).apply {
            text = LABEL_DONE
            isAllCaps = false
            setOnClickListener { extractAndFinish() }
        }

        buttonRow.addView(
            cancelButton,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                marginEnd = dp(8)
            }
        )
        buttonRow.addView(
            doneButton,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        )
        banner.addView(buttonRow)

        progressBar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            progress = 0
            visibility = View.VISIBLE
        }

        webView = WebView(this)

        root.addView(
            banner,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        )
        root.addView(
            progressBar,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                dp(3)
            )
        )
        root.addView(
            webView,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        )

        return root
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun configureWebView() {
        val cookieManager = CookieManager.getInstance()
        cookieManager.setAcceptCookie(true)
        cookieManager.setAcceptThirdPartyCookies(webView, true)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            useWideViewPort = true
            loadWithOverviewMode = true
            builtInZoomControls = true
            displayZoomControls = false
            // 去除默认 "; wv" 标记，避免部分站点登录页拦截内置 WebView。
            userAgentString = userAgentString
                ?.replace("; wv", "")
                ?.replace(Regex("""\bVersion/\d+(\.\d+)?\s*"""), "")
                ?.trim()
                ?: userAgentString
        }

        webView.webChromeClient = object : WebChromeClient() {
            override fun onProgressChanged(view: WebView?, newProgress: Int) {
                progressBar.progress = newProgress
                progressBar.visibility = if (newProgress >= 100) View.GONE else View.VISIBLE
            }
        }

        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(
                view: WebView?,
                request: WebResourceRequest?
            ): Boolean {
                val url = request?.url?.toString().orEmpty()
                return !isAllowedHttpUrl(url)
            }

            override fun onPageFinished(view: WebView?, url: String?) {
                super.onPageFinished(view, url)
                CookieManager.getInstance().flush()
                if (!completed.get() && !extracting.get()) {
                    probeContentReady()
                }
            }
        }
    }

    private fun probeContentReady() {
        if (!::webView.isInitialized || completed.get() || extracting.get()) {
            return
        }
        val script = if (reason == REASON_X_LOGIN_OR_ARTICLE) {
            X_CONTENT_PROBE_JS
        } else {
            WECHAT_CONTENT_PROBE_JS
        }
        webView.evaluateJavascript(script) { rawResult ->
            if (completed.get() || extracting.get() || autoExtractScheduled) {
                return@evaluateJavascript
            }
            if (rawResult?.trim() == "true") {
                autoExtractScheduled = true
                handler.postDelayed(autoExtractRunnable, AUTO_EXTRACT_DELAY_MS)
            }
        }
    }

    private fun extractAndFinish() {
        if (!::webView.isInitialized || completed.get() || !extracting.compareAndSet(false, true)) {
            return
        }
        doneButton.isEnabled = false
        handler.removeCallbacks(probeRunnable)
        handler.removeCallbacks(autoExtractRunnable)
        CookieManager.getInstance().flush()

        webView.evaluateJavascript(EXTRACT_PAGE_JS) { raw ->
            if (completed.get()) {
                return@evaluateJavascript
            }
            val parsed = parseExtractedPayload(raw)
            if (parsed == null || parsed.html.isBlank()) {
                extracting.set(false)
                doneButton.isEnabled = true
                autoExtractScheduled = false
                handler.postDelayed(probeRunnable, PROBE_INTERVAL_MS)
                return@evaluateJavascript
            }
            val reqId = requestId
            if (!reqId.isNullOrBlank()) {
                CaptureWebViewResultBridge.put(reqId, parsed)
            }
            if (completed.compareAndSet(false, true)) {
                val data = Intent().putExtra(EXTRA_REQUEST_ID, reqId)
                setResult(Activity.RESULT_OK, data)
                finish()
            }
        }
    }

    private fun parseExtractedPayload(raw: String?): CaptureWebViewResult? {
        if (raw.isNullOrBlank() || raw == "null") {
            return null
        }
        return try {
            val unwrapped = JSONTokener(raw).nextValue() as? String ?: return null
            val obj = JSONObject(unwrapped)
            val html = obj.optString("html", "")
            val finalUrl = obj.optString("finalUrl", "")
            CaptureWebViewResult(html = html, finalUrl = finalUrl)
        } catch (_: Exception) {
            null
        }
    }

    private fun finishCanceled() {
        if (!completed.compareAndSet(false, true)) {
            return
        }
        handler.removeCallbacks(probeRunnable)
        handler.removeCallbacks(autoExtractRunnable)
        CaptureWebViewResultBridge.discard(requestId)
        setResult(Activity.RESULT_CANCELED)
        finish()
    }

    private fun isAllowedHttpUrl(rawUrl: String): Boolean {
        val lowered = rawUrl.trim().lowercase()
        return lowered.startsWith("https://") || lowered.startsWith("http://")
    }

    private fun dp(value: Int): Int {
        return TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            resources.displayMetrics
        ).toInt()
    }

    override fun onPause() {
        CookieManager.getInstance().flush()
        super.onPause()
    }

    override fun onDestroy() {
        handler.removeCallbacksAndMessages(null)
        if (!completed.get()) {
            CaptureWebViewResultBridge.discard(requestId)
        }
        if (::webView.isInitialized) {
            (webView.parent as? ViewGroup)?.removeView(webView)
            webView.stopLoading()
            webView.destroy()
        }
        super.onDestroy()
    }

    companion object {
        const val EXTRA_URL = "extra_url"
        const val EXTRA_REASON = "extra_reason"
        const val EXTRA_REQUEST_ID = "extra_request_id"

        const val REASON_WECHAT_CAPTCHA = "wechat_captcha"
        const val REASON_X_LOGIN_OR_ARTICLE = "x_login_or_article"

        private const val HINT_WECHAT_CAPTCHA =
            "微信需要短暂安全验证，请在下方页面完成验证后自动继续收录"
        private const val HINT_X_LOGIN_OR_ARTICLE =
            "该 X 文章需要在页面中完成加载或登录，请在下方页面打开正文后自动继续收录"
        private const val LABEL_DONE = "完成并继续收录"
        private const val LABEL_CANCEL = "取消收录"

        private const val PROBE_INTERVAL_MS = 1200L
        private const val AUTO_EXTRACT_DELAY_MS = 500L

        private const val EXTRACT_PAGE_JS =
            "(function(){try{return JSON.stringify({html:document.documentElement?document.documentElement.outerHTML:'',finalUrl:window.location.href||''});}catch(e){return '';}})();"

        private const val WECHAT_CONTENT_PROBE_JS =
            """(function(){try{var u=(window.location.href||'').toLowerCase();if(u.indexOf('wappoc_appmsgcaptcha')>=0||u.indexOf('secitptpage')>=0||u.indexOf('appmsgcaptcha')>=0){return false;}var t=(document.body&&document.body.innerText)||'';var bad=['环境异常','当前环境异常','完成验证后即可继续访问','去验证'];for(var i=0;i<bad.length;i++){if(t.indexOf(bad[i])>=0){return false;}}var c=document.querySelector('#js_content');if(c){var ct=(c.innerText||'').trim();if(ct.length>=20||c.querySelector('img')!==null){return true;}}var d=document.querySelector('#js_image_desc');if(d&&((d.innerText||'').trim().length>=10)){return true;}return false;}catch(e){return false;}})();"""

        private const val X_CONTENT_PROBE_JS =
            """(function(){try{var u=(window.location.href||'').toLowerCase();if(u.indexOf('/i/flow/login')>=0||u.indexOf('/login')>=0||u.indexOf('/account/access')>=0){return false;}var a=document.querySelector('[data-testid="twitterArticleReadView"],[data-testid="longformRichTextComponent"]');var l=document.querySelector('input[autocomplete="username"],form[action*="login"]');if(l&&!a){return false;}var root=a||document.querySelector('article[data-testid="tweet"]');if(!root){return false;}var rt=(root.innerText||'').trim();var low=rt.toLowerCase();var blocked=['log in to x','sign in to x','登录 x','立即登录'];if(rt.length<120){for(var i=0;i<blocked.length;i++){if(low.indexOf(blocked[i])>=0){return false;}}}var imgs=root.querySelectorAll('img');var hasMedia=false;for(var j=0;j<imgs.length;j++){var s=(imgs[j].getAttribute('src')||'').toLowerCase();if(s&&s.indexOf('profile_images/')<0&&s.indexOf('emoji/')<0){hasMedia=true;break;}}return rt.length>=20||hasMedia;}catch(e){return false;}})();"""
    }
}
