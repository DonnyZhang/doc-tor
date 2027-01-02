package com.doctor.app

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * 加密保存在 Android Keystore 保护区域中的 OAuth 会话凭据。
 */
data class StoredOAuthSession(
    val refreshToken: String,
    val clientId: String,
    val email: String
)

/**
 * 基于 `AndroidKeyStore`（AES/GCM/NoPadding 256-bit 密钥 + 每次随机 12 字节 IV）的
 * `refresh_token` 加密存储组件。密文仅写入应用私有 `SharedPreferences`，严禁明文落盘或输出日志。
 */
class KeystoreTokenStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(
        PREFS_NAME,
        Context.MODE_PRIVATE
    )
    private val lock = Any()

    /**
     * 加密保存 `refresh_token` 与必要会话元数据。
     */
    fun saveSession(session: StoredOAuthSession) {
        require(session.refreshToken.isNotBlank()) { "refresh_token 不得为空" }
        require(session.clientId.isNotBlank()) { "clientId 不得为空" }

        val plainBytes = JSONObject()
            .put(FIELD_REFRESH_TOKEN, session.refreshToken)
            .put(FIELD_CLIENT_ID, session.clientId)
            .put(FIELD_EMAIL, session.email)
            .toString()
            .toByteArray(Charsets.UTF_8)

        synchronized(lock) {
            val secretKey = getOrCreateSecretKey()
            val cipher = Cipher.getInstance(TRANSFORMATION)
            // 启用 randomizedEncryptionRequired 时不得手动传入 IV，由 Keystore 自动生成随机 12 字节 IV。
            cipher.init(Cipher.ENCRYPT_MODE, secretKey)
            val iv = cipher.iv
            check(iv != null && iv.size == GCM_IV_LENGTH_BYTES) {
                "Android Keystore 生成的 GCM 随机向量长度异常"
            }
            val ciphertext = cipher.doFinal(plainBytes)

            val saved = prefs.edit()
                .putString(KEY_IV, Base64.encodeToString(iv, Base64.NO_WRAP))
                .putString(KEY_CIPHERTEXT, Base64.encodeToString(ciphertext, Base64.NO_WRAP))
                .commit()
            check(saved) { "写入私有加密存储失败" }
        }
    }

    /**
     * 解密并读取当前保存的会话；若无记录则返回 `null`。
     */
    fun loadSession(): StoredOAuthSession? {
        synchronized(lock) {
            val ivB64 = prefs.getString(KEY_IV, null)
            val ctB64 = prefs.getString(KEY_CIPHERTEXT, null)
            if (ivB64.isNullOrBlank() || ctB64.isNullOrBlank()) {
                return null
            }

            val iv = try {
                Base64.decode(ivB64, Base64.NO_WRAP)
            } catch (_: IllegalArgumentException) {
                clearPrefsLocked()
                throw IllegalStateException("本地加密向量损坏，已自动清理，请重新登录")
            }
            val ciphertext = try {
                Base64.decode(ctB64, Base64.NO_WRAP)
            } catch (_: IllegalArgumentException) {
                clearPrefsLocked()
                throw IllegalStateException("本地加密凭据损坏，已自动清理，请重新登录")
            }
            if (iv.size != GCM_IV_LENGTH_BYTES) {
                clearPrefsLocked()
                throw IllegalStateException("本地加密向量长度无效，已自动清理，请重新登录")
            }

            val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
            val secretKey = keyStore.getKey(KEY_ALIAS, null) as? SecretKey
            if (secretKey == null) {
                clearPrefsLocked()
                return null
            }

            val plainBytes = try {
                val cipher = Cipher.getInstance(TRANSFORMATION)
                cipher.init(Cipher.DECRYPT_MODE, secretKey, GCMParameterSpec(GCM_TAG_LENGTH_BITS, iv))
                cipher.doFinal(ciphertext)
            } catch (_: KeyPermanentlyInvalidatedException) {
                clearPrefsLocked()
                throw IllegalStateException("系统密钥已失效，已自动清理本地凭据，请重新登录")
            } catch (_: AEADBadTagException) {
                clearPrefsLocked()
                throw IllegalStateException("本地加密凭据完整性校验失败，已自动清理，请重新登录")
            }

            val json = JSONObject(String(plainBytes, Charsets.UTF_8))
            val refreshToken = json.optString(FIELD_REFRESH_TOKEN, "")
            val clientId = json.optString(FIELD_CLIENT_ID, "")
            val email = json.optString(FIELD_EMAIL, "")
            if (refreshToken.isBlank() || clientId.isBlank()) {
                clearPrefsLocked()
                return null
            }
            return StoredOAuthSession(
                refreshToken = refreshToken,
                clientId = clientId,
                email = email
            )
        }
    }

    /**
     * 立即清空私有加密存储中的会话记录。
     */
    fun clearSession(): Boolean {
        synchronized(lock) {
            return clearPrefsLocked()
        }
    }

    private fun clearPrefsLocked(): Boolean {
        return prefs.edit().clear().commit()
    }

    private fun getOrCreateSecretKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = keyStore.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) {
            return existing
        }

        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setRandomizedEncryptionRequired(true)
            .build()
        generator.init(spec)
        return generator.generateKey()
    }

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "com.doctor.app.oauth.refresh_token.aes256gcm"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val GCM_IV_LENGTH_BYTES = 12
        private const val GCM_TAG_LENGTH_BITS = 128

        private const val PREFS_NAME = "doc_tor_oauth_keystore_prefs"
        private const val KEY_IV = "v1_iv"
        private const val KEY_CIPHERTEXT = "v1_ct"

        private const val FIELD_REFRESH_TOKEN = "refreshToken"
        private const val FIELD_CLIENT_ID = "clientId"
        private const val FIELD_EMAIL = "email"
    }
}
