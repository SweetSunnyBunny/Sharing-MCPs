package org.example.anam.companion

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import android.telephony.SubscriptionManager
import android.util.Log
import kotlin.concurrent.thread

class PackSmsReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        val packSub = PackLine.subId(context)
        if (packSub < 0) return
        val arrivedOn = intent.getIntExtra(
            SubscriptionManager.EXTRA_SUBSCRIPTION_INDEX,
            intent.getIntExtra("subscription", -1)
        )
        if (arrivedOn != packSub) return

        val parts = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
        if (parts.isEmpty()) return
        val from = parts[0].displayOriginatingAddress ?: return
        val text = parts.joinToString("") { it.displayMessageBody ?: "" }.trim()
        val sentAt = parts[0].timestampMillis
        if (text.isEmpty()) return

        val pending = goAsync()
        thread(name = "pack-sms-in") {
            try {
                PackLine.deliverIncoming(context, from, text, sentAt)
                Log.i(TAG, "text line: passed an incoming text to the server")
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        private const val TAG = "AnamPackSmsIn"
    }
}
