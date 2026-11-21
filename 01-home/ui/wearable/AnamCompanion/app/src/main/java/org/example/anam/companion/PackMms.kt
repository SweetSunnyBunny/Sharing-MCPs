package org.example.anam.companion

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.telephony.SmsManager
import android.util.Log
import androidx.core.content.FileProvider
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

object PackMms {
    private const val TAG = "AnamPackMms"
    const val AUTHORITY_SUFFIX = ".packmms"
    private const val MAX_DOWNLOAD = 1_500_000
    private const val DEFAULT_CARRIER_MAX = 300 * 1024

    fun send(ctx: Context, subId: Int, mid: Int, to: String, text: String, mediaUrl: String,
             fallback: String) {
        try {
            val jpeg = download(mediaUrl)
            if (jpeg.size < 4 || jpeg[0] != 0xFF.toByte() || jpeg[1] != 0xD8.toByte()) {
                throw IOException("the picture didn't come back as a JPEG")
            }
            val mgr = manager(ctx, subId)
            val pdu = MmsPdu.sendRequest(to, text, jpeg, "T${System.currentTimeMillis().toString(16)}$mid")
            val carrierMax = try {
                mgr.carrierConfigValues?.getInt(SmsManager.MMS_CONFIG_MAX_MESSAGE_SIZE, DEFAULT_CARRIER_MAX)
            } catch (e: Exception) {
                null
            } ?: DEFAULT_CARRIER_MAX
            if (carrierMax > 0 && pdu.size > carrierMax) {
                throw IOException("picture text is ${pdu.size / 1024} KB, carrier allows ${carrierMax / 1024} KB")
            }

            val dir = File(ctx.cacheDir, "mms").apply { mkdirs() }
            sweep(dir)
            val file = File(dir, "pack_$mid.pdu")
            file.writeBytes(pdu)
            val uri = FileProvider.getUriForFile(ctx, ctx.packageName + AUTHORITY_SUFFIX, file)

            try {
                ctx.grantUriPermission("com.android.phone", uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            } catch (e: Exception) {
                Log.d(TAG, "grantUriPermission skipped: ${e.message}")
            }

            val intent = Intent(ctx, PackMmsSentReceiver::class.java)
                .putExtra("id", mid).putExtra("sub_id", subId).putExtra("to", to)
                .putExtra("fallback", fallback).putExtra("file", file.absolutePath)
            val sent = PendingIntent.getBroadcast(
                ctx, mid * 100 + 99, intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )
            mgr.sendMultimediaMessage(ctx, uri, null, null, sent)
            Log.i(TAG, "picture text #$mid handed to the radio (${pdu.size / 1024} KB)")
        } catch (e: Exception) {
            Log.w(TAG, "picture text #$mid failed before the radio: ${e.javaClass.simpleName}: ${e.message}")
            PackLine.report(mid, "mms_failed", "${e.message ?: e.javaClass.simpleName}; sending the link by SMS instead")
            PackLine.sendSms(ctx, subId, mid, to, fallback)
        }
    }

    private fun manager(ctx: Context, subId: Int): SmsManager =
        if (Build.VERSION.SDK_INT >= 31) {
            ctx.getSystemService(SmsManager::class.java).createForSubscriptionId(subId)
        } else {
            @Suppress("DEPRECATION") SmsManager.getSmsManagerForSubscriptionId(subId)
        }

    private fun download(url: String): ByteArray {
        val conn = URL(url).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 15_000
            conn.readTimeout = 30_000
            if (url.startsWith(AnamConfig.BASE_URL + "/") && AnamConfig.API_KEY.isNotEmpty()) {
                conn.setRequestProperty("Authorization", "Bearer ${AnamConfig.API_KEY}")
            }
            if (conn.responseCode !in 200..299) throw IOException("picture fetch got HTTP ${conn.responseCode}")
            val out = ByteArrayOutputStream()
            conn.inputStream.use { input ->
                val buf = ByteArray(16 * 1024)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    out.write(buf, 0, n)
                    if (out.size() > MAX_DOWNLOAD) throw IOException("picture is bigger than ${MAX_DOWNLOAD / 1000} KB")
                }
            }
            return out.toByteArray()
        } finally {
            conn.disconnect()
        }
    }

    private fun sweep(dir: File) {
        val cutoff = System.currentTimeMillis() - 24 * 3600_000L
        dir.listFiles()?.forEach { if (it.lastModified() < cutoff) it.delete() }
    }
}
