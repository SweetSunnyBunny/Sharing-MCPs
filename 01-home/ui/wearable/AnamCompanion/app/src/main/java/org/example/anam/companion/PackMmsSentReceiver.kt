package org.example.anam.companion

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import java.io.File
import kotlin.concurrent.thread

class PackMmsSentReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getIntExtra("id", 0)
        if (id <= 0) return
        val code = resultCode
        val ok = code == Activity.RESULT_OK
        val subId = intent.getIntExtra("sub_id", -1)
        val to = intent.getStringExtra("to") ?: ""
        val fallback = intent.getStringExtra("fallback") ?: ""
        intent.getStringExtra("file")?.let { File(it).delete() }
        val pending = goAsync()
        thread(name = "pack-mms-sent") {
            try {
                if (ok) {
                    PackLine.report(id, "sent", "picture text")
                } else {
                    PackLine.report(id, "mms_failed", "radio said code $code; sending the link by SMS instead")
                    if (subId >= 0 && to.isNotEmpty() && fallback.isNotEmpty()) {
                        PackLine.sendSms(context, subId, id, to, fallback)
                    }
                }
            } finally {
                pending.finish()
            }
        }
    }
}
