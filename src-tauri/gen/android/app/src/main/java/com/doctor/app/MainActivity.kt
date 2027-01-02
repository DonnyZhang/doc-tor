package com.doctor.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.enableEdgeToEdge

class MainActivity : TauriActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    enableEdgeToEdge()
    super.onCreate(savedInstanceState)
    // OAuth 回调意图由 ShareIntentStore 内部忽略，分享意图在此原子暂存。
    ShareIntentStore.captureFromIntent(intent)
  }

  override fun onNewIntent(intent: Intent) {
    setIntent(intent)
    // OAuth 回调统一经 TauriActivity -> PluginManager -> GoogleOAuthPlugin.onNewIntent 单一入口消费。
    super.onNewIntent(intent)
    ShareIntentStore.captureFromIntent(intent)
  }
}
