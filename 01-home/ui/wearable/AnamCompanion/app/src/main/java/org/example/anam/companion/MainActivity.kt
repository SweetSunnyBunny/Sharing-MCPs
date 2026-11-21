package org.example.anam.companion

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import java.net.HttpURLConnection
import java.net.URL

class MainActivity : AppCompatActivity() {

    private lateinit var statusView: TextView
    private lateinit var connectionView: TextView
    private lateinit var packView: TextView

    private val packPermissions = arrayOf(
        Manifest.permission.SEND_SMS,
        Manifest.permission.RECEIVE_SMS,
        Manifest.permission.READ_PHONE_STATE,
        Manifest.permission.READ_PHONE_NUMBERS,
    )

    private val requestSmsPermissions =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result ->
            if (result.values.all { it }) {
                choosePackLine()
            } else {
                packView.text = "The text-message line needs permission to send and receive texts " +
                    "(and to see which SIM is which). Tap the button again to allow it."
            }
        }

    private fun dp(value: Int): Int = TypedValue.applyDimension(
        TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics
    ).toInt()

    private fun color(id: Int): Int = ContextCompat.getColor(this, id)

    private val requestNotifPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            statusView.text = if (granted) {
                "Notifications are allowed."
            } else {
                "Notifications are off, so messages can't show.\n" +
                    "Turn them on: Settings › Apps › Anam › Notifications."
            }
        }

    private val resultReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val text = intent.getStringExtra(AnamConfig.EXTRA_RESULT_TEXT) ?: return
            statusView.text = text
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(24), dp(48), dp(24), dp(40))
            background = GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                intArrayOf(
                    color(R.color.anam_page_top),
                    color(R.color.anam_page_mid),
                    color(R.color.anam_page_bottom)
                )
            )
        }

        val title = TextView(this).apply {
            text = "Anam"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 44f)
            setTypeface(Typeface.SERIF, Typeface.BOLD)
            setTextColor(color(R.color.anam_text_primary))
            letterSpacing = 0.04f
            gravity = Gravity.CENTER
        }

        val subtitle = TextView(this).apply {
            text = "notifications and replies for your watch"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            setTypeface(Typeface.SERIF, Typeface.ITALIC)
            setTextColor(color(R.color.anam_text_muted))
            gravity = Gravity.CENTER
            setPadding(0, dp(4), 0, dp(28))
        }

        connectionView = TextView(this).apply {
            text = "●  checking the server…"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setTextColor(color(R.color.anam_wait))
            gravity = Gravity.CENTER
            setPadding(dp(18), dp(9), dp(18), dp(9))
            background = pill(color(R.color.anam_card), color(R.color.anam_card_border))
        }

        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(22), dp(22), dp(22))
            background = GradientDrawable().apply {
                setColor(color(R.color.anam_card))
                cornerRadius = dp(22).toFloat()
                setStroke(dp(1), color(R.color.anam_card_border))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(22) }
        }

        val cardLabel = TextView(this).apply {
            text = "LATEST STATUS"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            setTextColor(color(R.color.anam_text_muted))
            letterSpacing = 0.16f
            setPadding(0, 0, 0, dp(10))
        }

        statusView = TextView(this).apply {
            text = "No replies sent yet.\n\n" +
                "Reply to an Anam notification from your watch and the reply goes to your Anam server."
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTextColor(color(R.color.anam_text_secondary))
            setLineSpacing(dp(4).toFloat(), 1f)
        }

        val button = Button(this).apply {
            text = "Send a test notification"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTypeface(Typeface.DEFAULT_BOLD)
            setTextColor(color(R.color.anam_text_primary))
            isAllCaps = false
            stateListAnimator = null
            background = GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                intArrayOf(color(R.color.anam_button_top), color(R.color.anam_button_bottom))
            ).apply {
                cornerRadius = dp(18).toFloat()
                setStroke(dp(1), color(R.color.anam_accent))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(56)
            ).apply { topMargin = dp(26) }
            setOnClickListener {
                AnamNotifier.postMessage(
                    this@MainActivity,
                    "This is a test notification from Anam. Reply from your watch to check the connection."
                )
                statusView.text = "Test sent. Find the notification on your phone or watch " +
                    "and reply to it. The result of the reply shows here."
                checkConnection()
            }
        }

        val footer = TextView(this).apply {
            text = "server: " + hostOf(AnamConfig.BASE_URL)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTextColor(color(R.color.anam_text_muted))
            alpha = 0.75f
            gravity = Gravity.CENTER
            setPadding(0, dp(26), 0, 0)
        }

        card.addView(cardLabel)
        card.addView(statusView)

        val packCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(22), dp(22), dp(22))
            background = GradientDrawable().apply {
                setColor(color(R.color.anam_card))
                cornerRadius = dp(22).toFloat()
                setStroke(dp(1), color(R.color.anam_card_border))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(22) }
        }
        val packLabel = TextView(this).apply {
            text = "TEXT-MESSAGE LINE"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            setTextColor(color(R.color.anam_text_muted))
            letterSpacing = 0.16f
            setPadding(0, 0, 0, dp(10))
        }
        packView = TextView(this).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            setTextColor(color(R.color.anam_text_secondary))
            setLineSpacing(dp(3).toFloat(), 1f)
        }
        val packButton = Button(this).apply {
            text = "Choose the SIM for texts"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            setTextColor(color(R.color.anam_text_primary))
            isAllCaps = false
            stateListAnimator = null
            background = GradientDrawable().apply {
                setColor(color(R.color.anam_card))
                cornerRadius = dp(16).toFloat()
                setStroke(dp(1), color(R.color.anam_accent))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(48)
            ).apply { topMargin = dp(14) }
            setOnClickListener { askSmsPermissionsThenChoose() }
        }
        packCard.addView(packLabel)
        packCard.addView(packView)
        packCard.addView(packButton)
        refreshPackLine()

        page.addView(title)
        page.addView(subtitle)
        page.addView(connectionView)
        page.addView(card)
        page.addView(button)
        page.addView(packCard)
        page.addView(footer)

        val scroller = ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(color(R.color.anam_page_mid))
            addView(page)
        }
        setContentView(scroller)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            window.statusBarColor = color(R.color.anam_page_top)
            window.navigationBarColor = color(R.color.anam_page_bottom)
        }

        AnamNotifier.ensureChannel(this)
        maybeRequestNotificationPermission()

        OutboxPollService.start(this)
    }

    private fun askSmsPermissionsThenChoose() {
        val missing = packPermissions.filter { !PackLine.has(this, it) }
        if (missing.isEmpty()) choosePackLine() else requestSmsPermissions.launch(missing.toTypedArray())
    }

    private fun choosePackLine() {
        val sims = PackLine.activeSims(this)
        if (sims.isEmpty()) {
            packView.text = "No active SIM found. Check that the second SIM or eSIM is switched on."
            return
        }
        val names = sims.map { PackLine.describe(this, it) }.toTypedArray()
        androidx.appcompat.app.AlertDialog.Builder(this)
            .setTitle("Which SIM should the companions text from?")
            .setItems(names) { _, which ->
                val chosen = sims[which]
                // Refuse the owner's own number, if ownerOwnLine is set.
                val isOwnerLine = OWNER_OWN_LINE.isNotEmpty() &&
                    PackLine.digits10(PackLine.numberOf(this, chosen)) == OWNER_OWN_LINE
                if (isOwnerLine) {
                    packView.text = "That is your own number. " +
                        "Pick the second SIM you set aside for the companions' texts."
                    return@setItems
                }
                PackLine.setSubId(this, chosen.subscriptionId)
                refreshPackLine()
                Thread { PackLine.hello(this) }.start()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun refreshPackLine() {
        val id = PackLine.subId(this)
        if (id < 0) {
            packView.text = "Not set up yet. Tap below and pick the second SIM. " +
                "The companions can then text only the contacts the server allows."
            return
        }
        val info = PackLine.activeSims(this).firstOrNull { it.subscriptionId == id }
        packView.text = if (info == null) {
            "The chosen SIM is not active right now. Check that it is switched on."
        } else {
            "Text line: ${PackLine.describe(this, info)}\n" +
                "The companions can text only the allowed contacts from this SIM. Texts on your own line are never read."
        }
    }

    private fun pill(fill: Int, stroke: Int): GradientDrawable = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(999).toFloat()
        setStroke(dp(1), stroke)
    }

    private fun hostOf(url: String): String = try {
        URL(url).host
    } catch (_: Exception) {
        url
    }

    private fun checkConnection() {
        connectionView.text = "●  checking the server…"
        connectionView.setTextColor(color(R.color.anam_wait))
        Thread {
            var reachable = false
            try {
                val conn = URL("${AnamConfig.BASE_URL}/api/wearable/status")
                    .openConnection() as HttpURLConnection
                conn.requestMethod = "GET"
                conn.connectTimeout = 4000
                conn.readTimeout = 4000
                if (AnamConfig.API_KEY.isNotBlank()) {
                    conn.setRequestProperty("Authorization", "Bearer ${AnamConfig.API_KEY}")
                }
                reachable = conn.responseCode in 200..299
                conn.disconnect()
            } catch (_: Exception) {
                reachable = false
            }
            runOnUiThread {
                if (reachable) {
                    connectionView.text = "●  connected to the server"
                    connectionView.setTextColor(color(R.color.anam_ok))
                } else {
                    connectionView.text = "●  can't reach the server: check the address and connection"
                    connectionView.setTextColor(color(R.color.anam_bad))
                }
            }
        }.start()
    }

    override fun onStart() {
        super.onStart()
        val filter = IntentFilter(AnamConfig.ACTION_POST_RESULT)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(resultReceiver, filter, RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("UnspecifiedRegisterReceiverFlag")
            registerReceiver(resultReceiver, filter)
        }
    }

    override fun onResume() {
        super.onResume()
        checkConnection()
        refreshPackLine()
    }

    companion object {
        private val OWNER_OWN_LINE: String = BuildConfig.OWNER_OWN_LINE.filter { it.isDigit() }.takeLast(10)
    }

    override fun onStop() {
        super.onStop()
        unregisterReceiver(resultReceiver)
    }

    private fun maybeRequestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this, Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                requestNotifPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }
}
