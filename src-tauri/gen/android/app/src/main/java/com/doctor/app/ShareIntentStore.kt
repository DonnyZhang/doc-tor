package com.doctor.app

import android.content.Intent
import java.net.URI
import java.util.concurrent.atomic.AtomicReference

/**
 * 原生侧暂存的完整分享意图载荷（不执行任何长度截断）。
 */
data class PendingShareRecord(
    val url: String?,
    val text: String?,
    val title: String?,
    val sourceAction: String
)

/**
 * 负责在冷启动 `onCreate` 与热启动 `onNewIntent` 中原子捕获分享意图，
 * 并通过 `consume()` 确保单次分享意图仅被消费一次。
 */
object ShareIntentStore {
    private val pending = AtomicReference<PendingShareRecord?>(null)

    private val urlPattern = Regex("""https?://[^\s<>"'，。；：！？（）【】]+""", RegexOption.IGNORE_CASE)

    private val preferredHosts = setOf(
        "mp.weixin.qq.com",
        "x.com",
        "www.x.com",
        "m.x.com",
        "mobile.x.com",
        "twitter.com",
        "www.twitter.com",
        "m.twitter.com",
        "mobile.twitter.com",
        "t.co"
    )

    /**
     * 解析并原子暂存传入的分享意图；返回 `true` 表示已成功捕获新载荷。
     */
    fun captureFromIntent(intent: Intent?): Boolean {
        if (intent == null) {
            return false
        }
        // 忽略系统任务恢复产生的历史重放意图，防止重复导入旧链接。
        if ((intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) {
            return false
        }
        // OAuth 回调意图由 GoogleOAuthPlugin 独立处理，不得误记为分享载荷。
        if (GoogleOAuthPlugin.isOAuthRedirectIntent(intent)) {
            return false
        }

        val record = when (intent.action) {
            Intent.ACTION_VIEW -> extractFromViewIntent(intent)
            Intent.ACTION_SEND -> extractFromSendIntent(intent)
            else -> null
        } ?: return false

        pending.set(record)
        return true
    }

    /**
     * 原子取出并清空当前暂存的分享载荷。
     */
    fun consume(): PendingShareRecord? = pending.getAndSet(null)

    private fun extractFromViewIntent(intent: Intent): PendingShareRecord? {
        val rawUrl = intent.dataString?.trim().orEmpty()
        if (rawUrl.isEmpty()) {
            return null
        }
        val scheme = intent.data?.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") {
            return null
        }
        val title = readExtraAsString(intent, Intent.EXTRA_SUBJECT)?.trim()?.takeIf { it.isNotEmpty() }
        return PendingShareRecord(
            url = rawUrl,
            text = null,
            title = title,
            sourceAction = "view"
        )
    }

    private fun extractFromSendIntent(intent: Intent): PendingShareRecord? {
        val mimeType = intent.type?.lowercase()
        if (mimeType != null && !mimeType.startsWith("text/")) {
            return null
        }
        val rawText = readExtraAsString(intent, Intent.EXTRA_TEXT)
            ?.takeIf { it.isNotBlank() }
        val rawTitle = readExtraAsString(intent, Intent.EXTRA_SUBJECT)
            ?.trim()
            ?.takeIf { it.isNotEmpty() }

        if (rawText == null && rawTitle == null) {
            return null
        }

        val extractedUrl = rawText?.let(::extractPreferredUrl)
        return PendingShareRecord(
            url = extractedUrl,
            text = rawText,
            title = rawTitle,
            sourceAction = "send"
        )
    }

    private fun readExtraAsString(intent: Intent, key: String): String? {
        // 优先以 CharSequence 读取，避免微信或系统应用传入 SpannableString 时丢失内容。
        return intent.getCharSequenceExtra(key)?.toString() ?: intent.getStringExtra(key)
    }

    private fun extractPreferredUrl(text: String): String? {
        val candidates = urlPattern.findAll(text)
            .map { match -> trimTrailingPunctuation(match.value) }
            .filter { candidate ->
                val lower = candidate.lowercase()
                lower.startsWith("http://") || lower.startsWith("https://")
            }
            .toList()
        if (candidates.isEmpty()) {
            return null
        }
        return candidates.firstOrNull { candidate ->
            val host = try {
                URI(candidate).host?.lowercase()
            } catch (_: Exception) {
                null
            }
            host != null && preferredHosts.contains(host)
        } ?: candidates.first()
    }

    private fun trimTrailingPunctuation(raw: String): String {
        var result = raw
        while (result.isNotEmpty() && result.last() in charArrayOf('.', ',', ';', ')', ']', '}', '>')) {
            result = result.dropLast(1)
        }
        return result
    }
}
