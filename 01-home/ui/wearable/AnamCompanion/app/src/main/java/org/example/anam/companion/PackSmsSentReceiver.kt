package org.example.anam.companion

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlin.concurrent.thread

class PackSmsSentReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getIntExtra("id", 0)
        val part = intent.getIntExtra("part", 0)
        val parts = intent.getIntExtra("parts", 1)
        if (id <= 0) return
        val ok = resultCode == Activity.RESULT_OK

        if (ok && part != parts - 1) return
        val status = if (ok) "sent" else "failed"
        val detail = if (ok) "$parts part(s)" else "radio said code $resultCode on part ${part + 1}/$parts"
        val pending = goAsync()
        thread(name = "pack-sms-sent") {
            try {
                PackLine.report(id, status, detail)
            } finally {
                pending.finish()
            }
        }
    }
}
