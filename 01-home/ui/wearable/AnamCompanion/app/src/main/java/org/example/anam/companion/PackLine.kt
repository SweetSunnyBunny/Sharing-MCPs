package org.example.anam.companion

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.telephony.SmsManager
import android.telephony.SubscriptionInfo
import android.telephony.SubscriptionManager
import android.util.Log
import androidx.core.content.ContextCompat
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.net.HttpURLConnection
import java.net.URL

object PackLine {
    private const val TAG = "AnamPackLine"
    private const val PREF_SUB_ID = "pack_sub_id"
    private const val PREF_LAST_ID = "pack_last_outbox_id"
    private const val PREF_PENDING_IN = "pack_pending_incoming"
    private const val PREF_HELLO_AT = "pack_hello_at"
    private const val PREF_HELLO_VERSION = "pack_hello_version"
    private val BASE = "${AnamConfig.BASE_URL}/api/pack-sms"

    // Phone numbers are compared by their last 10 digits, which assumes North
    // American (+1) numbers: "+1 212 555 0142", "(212) 555-0142" and
    // "2125550142" all match. Numbers with fewer than 10 digits are dropped
    // from the allowlist. The server makes the same assumption (api/pack_sms.py)
    // and sends texts to "+1" followed by those 10 digits, so other countries'
    // numbers need changes on both sides.
    val ALLOWED: Set<String> = BuildConfig.PACK_ALLOWED_NUMBERS.split(",").map { n -> n.filter { it.isDigit() }.takeLast(10) }.filter { it.length == 10 }.toSet()

    fun digits10(n: String?): String {
        val d = (n ?: "").filter { it.isDigit() }
        return if (d.length >= 10) d.takeLast(10) else d
    }

    private fun prefs(ctx: Context) =
        ctx.getSharedPreferences(AnamConfig.PREFS_NAME, Context.MODE_PRIVATE)

    fun subId(ctx: Context): Int = prefs(ctx).getInt(PREF_SUB_ID, -1)

    fun setSubId(ctx: Context, id: Int) {
        prefs(ctx).edit().putInt(PREF_SUB_ID, id).putLong(PREF_HELLO_AT, 0L).apply()
    }

    fun has(ctx: Context, perm: String) =
        ContextCompat.checkSelfPermission(ctx, perm) == PackageManager.PERMISSION_GRANTED

    fun activeSims(ctx: Context): List<SubscriptionInfo> = try {
        ctx.getSystemService(SubscriptionManager::class.java)
            ?.activeSubscriptionInfoList.orEmpty()
    } catch (e: SecurityException) {
        emptyList()
    }

    fun numberOf(ctx: Context, info: SubscriptionInfo): String = try {
        if (Build.VERSION.SDK_INT >= 33) {
            ctx.getSystemService(SubscriptionManager::class.java)
                .getPhoneNumber(info.subscriptionId)
        } else {
            @Suppress("DEPRECATION") info.number ?: ""
        }
    } catch (e: Exception) {
        ""
    }

    fun describe(ctx: Context, info: SubscriptionInfo): String {
        val num = numberOf(ctx, info).ifBlank { "number hidden" }
        return "${info.displayName} · ${info.carrierName} · $num"
    }

    fun http(method: String, path: String, body: JSONObject? = null): JSONObject? {
        val conn = URL("$BASE$path").openConnection() as HttpURLConnection
        return try {
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            if (AnamConfig.API_KEY.isNotEmpty()) {
                conn.setRequestProperty("Authorization", "Bearer ${AnamConfig.API_KEY}")
            }
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            if (conn.responseCode !in 200..299) {
                Log.w(TAG, "$method $path -> HTTP ${conn.responseCode}")
                return null
            }
            JSONObject(conn.inputStream.bufferedReader().use(BufferedReader::readText))
        } catch (e: Exception) {
            Log.w(TAG, "$method $path failed: ${e.javaClass.simpleName}: ${e.message}")
            null
        } finally {
            conn.disconnect()
        }
    }

    fun hello(ctx: Context) {
        val id = subId(ctx)
        if (id < 0) return
        val info = activeSims(ctx).firstOrNull { it.subscriptionId == id }
        val body = JSONObject()
            .put("sub_id", id)
            .put("number", info?.let { numberOf(ctx, it) } ?: "")
            .put("carrier", info?.carrierName?.toString() ?: "")
            .put("app_version", BuildConfig.VERSION_NAME)
        if (http("POST", "/hello", body) != null) {
            prefs(ctx).edit().putLong(PREF_HELLO_AT, System.currentTimeMillis())
                .putString(PREF_HELLO_VERSION, BuildConfig.VERSION_NAME).apply()
        }
    }

    fun report(id: Int, status: String, detail: String = "") {
        http("POST", "/sent", JSONObject().put("id", id).put("status", status).put("detail", detail))
    }

    fun deliverIncoming(ctx: Context, from: String, text: String, sentAt: Long) {
        val item = JSONObject().put("from", from).put("text", text).put("sent_at", sentAt)
        if (http("POST", "/incoming", item) == null) {
            // The server could not be reached. Keep the text and try again on the next tick.
            val p = prefs(ctx)
            val q = JSONArray(p.getString(PREF_PENDING_IN, "[]"))
            q.put(item)
            p.edit().putString(PREF_PENDING_IN, q.toString()).apply()
        }
    }

    private fun flushIncoming(ctx: Context) {
        val p = prefs(ctx)
        val q = JSONArray(p.getString(PREF_PENDING_IN, "[]"))
        if (q.length() == 0) return
        val still = JSONArray()
        for (i in 0 until q.length()) {
            if (http("POST", "/incoming", q.getJSONObject(i)) == null) still.put(q.getJSONObject(i))
        }
        p.edit().putString(PREF_PENDING_IN, still.toString()).apply()
    }

    fun tick(ctx: Context) {
        val id = subId(ctx)
        if (id < 0) return
        val p = prefs(ctx)
        // Tell the server about this SIM every six hours, and right after an app update.
        if (System.currentTimeMillis() - p.getLong(PREF_HELLO_AT, 0L) > 6 * 3600_000L ||
            p.getString(PREF_HELLO_VERSION, "") != BuildConfig.VERSION_NAME) hello(ctx)
        flushIncoming(ctx)
        if (!has(ctx, android.Manifest.permission.SEND_SMS)) return

        val lastId = p.getInt(PREF_LAST_ID, 0)
        val res = http("GET", "/outbox?since_id=$lastId") ?: return
        val msgs = res.optJSONArray("messages") ?: return
        for (i in 0 until msgs.length()) {
            val m = msgs.getJSONObject(i)
            val mid = m.optInt("id", 0)
            val to = m.optString("to", "")
            val text = m.optString("text", "")
            if (mid <= p.getInt(PREF_LAST_ID, 0) || text.isEmpty()) continue
            // Save the id before sending, so a crash mid-send never sends the same text twice.
            p.edit().putInt(PREF_LAST_ID, mid).apply()
            if (digits10(to) !in ALLOWED) {
                report(mid, "refused_by_phone", "not on the phone's allowlist")
                continue
            }

            val mediaUrl = m.optString("media_url", "")
            if (mediaUrl.isNotEmpty()) {
                PackMms.send(ctx, id, mid, to, m.optString("mms_text", text), mediaUrl, text)
            } else {
                sendSms(ctx, id, mid, to, text)
            }
        }
    }

    fun sendSms(ctx: Context, subId: Int, mid: Int, to: String, text: String) {
        try {
            val mgr: SmsManager = if (Build.VERSION.SDK_INT >= 31) {
                ctx.getSystemService(SmsManager::class.java).createForSubscriptionId(subId)
            } else {
                @Suppress("DEPRECATION") SmsManager.getSmsManagerForSubscriptionId(subId)
            }
            val parts = mgr.divideMessage(text)
            val sent = ArrayList<PendingIntent>()
            for (i in parts.indices) {
                val intent = Intent(ctx, PackSmsSentReceiver::class.java)
                    .putExtra("id", mid).putExtra("part", i).putExtra("parts", parts.size)
                sent.add(PendingIntent.getBroadcast(
                    ctx, mid * 100 + i, intent,
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
                ))
            }
            mgr.sendMultipartTextMessage(to, null, parts, sent, null)
            Log.i(TAG, "text #$mid handed to the radio (${parts.size} part(s))")
        } catch (e: Exception) {
            report(mid, "failed", "${e.javaClass.simpleName}: ${e.message}")
        }
    }
}
