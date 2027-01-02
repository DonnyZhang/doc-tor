package com.doctor.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.enableEdgeToEdge

class MainActivity : TauriActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    enableEdgeToEdge()
    super.onCreate(savedInstanceState)
    dispatchIncomingIntent(intent)
  }

  override fun onNewIntent(intent: Intent) {
    setIntent(intent)
    dispatchIncomingIntent(intent)
    super.onNewIntent(intent)
  }

  private fun dispatchIncomingIntent(incoming: Intent?) {
    if (incoming == null) {
      return
    }
    if (GoogleOAuthPlugin.isOAuthRedirectIntent(incoming)) {
      GoogleOAuthPlugin.handleOAuthCallbackIntent(incoming)
      return
    }
    ShareIntentStore.captureFromIntent(incoming)
  }
}
