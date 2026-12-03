package ai.xgpt.companion

import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import android.app.Activity
import java.util.concurrent.Executors

class MainActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private val shizukuAdapter = ShizukuCapabilityAdapter()
    private val accessibilityAdapter = AccessibilityCapabilityAdapter()

    private lateinit var portInput: EditText
    private lateinit var coreStatus: TextView
    private lateinit var coreCheckedAt: TextView
    private lateinit var shizukuStatus: TextView
    private lateinit var shizukuPermission: TextView
    private lateinit var shizukuDetail: TextView
    private lateinit var requestShizukuButton: Button
    private lateinit var accessibilityStatus: TextView
    private lateinit var accessibilityDetail: TextView
    private lateinit var refreshButton: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.rgb(10, 16, 21)
        window.navigationBarColor = Color.rgb(10, 16, 21)
        window.decorView.layoutDirection = View.LAYOUT_DIRECTION_RTL
        setContentView(createScreen())

        shizukuAdapter.start { snapshot ->
            runOnUiThread { showShizuku(snapshot) }
        }
        refreshStatus()
    }

    override fun onResume() {
        super.onResume()
        if (::refreshButton.isInitialized) refreshStatus()
        shizukuAdapter.refresh()
    }

    override fun onDestroy() {
        shizukuAdapter.stop()
        worker.shutdownNow()
        super.onDestroy()
    }

    private fun createScreen(): View {
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(Color.rgb(10, 16, 21))
        }
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutDirection = View.LAYOUT_DIRECTION_RTL
            setPadding(dp(20), dp(22), dp(20), dp(32))
        }
        scroll.addView(content, ScrollView.LayoutParams(-1, -2))

        val brand = TextView(this).apply {
            text = "◉   XGPT OS"
            textSize = 20f
            setTextColor(Color.rgb(231, 246, 247))
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
        }
        content.addView(brand, marginParams(bottom = 9))
        content.addView(
            text(
                "همراه اندروید · وضعیت و مجوزهای اختیاری",
                11f,
                Color.rgb(133, 153, 160),
            ),
            marginParams(bottom = 18),
        )

        val coreCard = card("Core محلی · بررسی فقط‌خواندنی")
        coreStatus = text("در حال بررسی اتصال…", 12f, Color.rgb(199, 217, 219))
        coreStatus.setPadding(0, dp(8), 0, dp(5))
        coreCard.addView(coreStatus)
        coreCheckedAt = text("وضعیت هنوز بررسی نشده است.", 10f, Color.rgb(112, 132, 139))
        coreCard.addView(coreCheckedAt, marginParams(bottom = 9))
        coreCard.addView(text("پورت API محلی", 10f, Color.rgb(153, 171, 176)), marginParams(bottom = 5))
        portInput = EditText(this).apply {
            setSingleLine(true)
            inputType = InputType.TYPE_CLASS_NUMBER
            setText("41813")
            textSize = 13f
            setTextColor(Color.rgb(228, 240, 241))
            setHintTextColor(Color.rgb(99, 117, 124))
            hint = "41813"
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
            setPadding(dp(11), 0, dp(11), 0)
            background = rounded(Color.rgb(9, 16, 20), Color.rgb(50, 68, 73), 10)
        }
        coreCard.addView(portInput, LinearLayout.LayoutParams(-1, dp(44)))
        refreshButton = button("بررسی دوبارهٔ Runtime") { refreshStatus() }
        coreCard.addView(refreshButton, marginParams(top = 9))
        content.addView(coreCard, marginParams(bottom = 12))

        val shizukuCard = card("Shizuku · دسترسی اختیاری")
        shizukuStatus = text("وضعیت نامشخص", 11f, Color.rgb(226, 235, 236))
        shizukuPermission = text("مجوز: نامشخص", 10f, Color.rgb(145, 165, 170))
        shizukuDetail = text("هیچ عملیات Shizuku در این نسخه پیاده‌سازی نشده است.", 10f, Color.rgb(126, 145, 151))
        shizukuDetail.setPadding(0, dp(5), 0, dp(9))
        shizukuCard.addView(shizukuStatus)
        shizukuCard.addView(shizukuPermission, marginParams(top = 5))
        shizukuCard.addView(shizukuDetail)
        requestShizukuButton = button("درخواست مجوز Shizuku") { confirmShizukuPermission() }
        shizukuCard.addView(requestShizukuButton)
        content.addView(shizukuCard, marginParams(bottom = 12))

        val accessibilityCard = card("Accessibility · کاملاً اختیاری")
        accessibilityStatus = text("وضعیت نامشخص", 11f, Color.rgb(226, 235, 236))
        accessibilityDetail = text("سرویس خاموش است و خودکار فعال نخواهد شد.", 10f, Color.rgb(126, 145, 151))
        accessibilityDetail.setPadding(0, dp(5), 0, dp(9))
        accessibilityCard.addView(accessibilityStatus)
        accessibilityCard.addView(accessibilityDetail)
        accessibilityCard.addView(button("مرور توضیح و بازکردن تنظیمات اندروید") { explainAccessibility() })
        content.addView(accessibilityCard, marginParams(bottom = 12))

        val boundaryCard = card("مرزهای امنیتی")
        boundaryCard.addView(
            text(
                "این همراه فقط یک health-check محلی و وضعیت مجوز را می‌خواند. هیچ نشست یا داده‌ای به Core همگام نمی‌شود؛ هیچ فرمان، لمس، فایل‌خوانی یا اجرای Shizuku ارائه نشده است.",
                10f,
                Color.rgb(145, 165, 168),
            ),
        )
        boundaryCard.addView(
            text(
                "PRoot دسترسی root نمی‌دهد. قطع سرور Shizuku یا لغو مجوز فوراً به وضعیت غیرقابل‌تأیید تبدیل می‌شود.",
                9f,
                Color.rgb(183, 150, 104),
            ),
            marginParams(top = 9),
        )
        content.addView(boundaryCard)
        content.addView(
            text("نسخهٔ منبع ۰.۱.۰ · ساخت APK و آزمون دستگاه هنوز تأیید نشده است.", 9f, Color.rgb(85, 104, 110)),
            marginParams(top = 15),
        )
        return scroll
    }

    private fun refreshStatus() {
        if (!::portInput.isInitialized || !::refreshButton.isInitialized) return
        val port = portInput.text?.toString()?.toIntOrNull()
        refreshButton.isEnabled = false
        coreStatus.text = "در حال بررسی API حلقه‌بسته…"
        shizukuAdapter.refresh()
        worker.execute {
            val health = if (port == null) "پورت محلی معتبر نیست." else CoreHealthClient.probe(port)
            val accessibility = accessibilityAdapter.inspect(this)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                coreStatus.text = health
                coreStatus.setTextColor(
                    if (health.startsWith("API محلی سالم")) Color.rgb(142, 215, 177)
                    else Color.rgb(224, 183, 127),
                )
                coreCheckedAt.text = "بررسی: ${java.text.DateFormat.getTimeInstance().format(java.util.Date())} · ارتباط فقط GET است"
                showAccessibility(accessibility)
                refreshButton.isEnabled = true
            }
        }
    }

    private fun showShizuku(snapshot: CapabilitySnapshot) {
        if (!::shizukuStatus.isInitialized) return
        shizukuStatus.text = "${localizedState(snapshot.state)} · ${snapshot.state}"
        shizukuPermission.text = "وضعیت مجوز: ${snapshot.permissionState} · رضایت: ${snapshot.userConsent}"
        shizukuDetail.text = snapshot.detail
        shizukuStatus.setTextColor(
            when (snapshot.state) {
                "UNVERIFIED" -> Color.rgb(225, 196, 135)
                "PERMISSION_DENIED" -> Color.rgb(244, 145, 148)
                "PERMISSION_REQUIRED" -> Color.rgb(225, 196, 135)
                else -> Color.rgb(168, 186, 191)
            },
        )
        requestShizukuButton.isEnabled = snapshot.state == "PERMISSION_REQUIRED" || snapshot.state == "PERMISSION_DENIED"
        requestShizukuButton.text = if (snapshot.state == "PERMISSION_DENIED") {
            "درخواست دوبارهٔ مجوز Shizuku"
        } else {
            "درخواست مجوز Shizuku"
        }
    }

    private fun showAccessibility(snapshot: CapabilitySnapshot) {
        if (!::accessibilityStatus.isInitialized) return
        accessibilityStatus.text = "${localizedState(snapshot.state)} · ${snapshot.state}"
        accessibilityDetail.text = snapshot.detail
        accessibilityStatus.setTextColor(
            if (snapshot.state == "UNVERIFIED") Color.rgb(225, 196, 135)
            else Color.rgb(168, 186, 191),
        )
    }

    private fun confirmShizukuPermission() {
        AlertDialog.Builder(this)
            .setTitle("مجوز Shizuku")
            .setMessage(
                "این درخواست فقط از اقدام صریح شما آغاز می‌شود. در این نسخه هیچ فرمان یا عملیات ممتاز اجرا نمی‌شود؛ مجوز را فقط در صورت نیاز واقعی بدهید.",
            )
            .setNegativeButton("انصراف", null)
            .setPositiveButton("ادامه به Shizuku") { _, _ ->
                if (!shizukuAdapter.requestPermission()) {
                    Toast.makeText(this, "سرور Shizuku در دسترس نیست.", Toast.LENGTH_SHORT).show()
                }
            }
            .show()
    }

    private fun explainAccessibility() {
        AlertDialog.Builder(this)
            .setTitle("سرویس Accessibility اختیاری")
            .setMessage(
                "اگر آن را روشن کنید، Android رویداد تغییر پنجره را به سرویس می‌دهد؛ برنامه رویداد را نمی‌خواند، ذخیره یا ارسال نمی‌کند. بازیابی صفحه، لمس خودکار و جریان‌های بانکداری، پرداخت، رمز یا احراز هویت وجود ندارد. می‌توانید سرویس را هر زمان در تنظیمات Android خاموش کنید.",
            )
            .setNegativeButton("فعلاً نه", null)
            .setPositiveButton("بازکردن تنظیمات") { _, _ ->
                startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
            }
            .show()
    }

    private fun localizedState(state: String): String = when (state) {
        "DISCONNECTED" -> "قطع از سرویس"
        "PERMISSION_REQUIRED" -> "نیازمند اجازه"
        "PERMISSION_DENIED" -> "اجازه رد شده"
        "UNVERIFIED" -> "اتصال دیده شد؛ آزمون عملیاتی نشده"
        "AVAILABLE" -> "در دسترس"
        "DISABLED" -> "خاموش"
        "UNSUPPORTED" -> "پشتیبانی نمی‌شود"
        "DEGRADED" -> "مختل"
        else -> "نامشخص"
    }

    private fun card(title: String): LinearLayout {
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutDirection = View.LAYOUT_DIRECTION_RTL
            setPadding(dp(14), dp(13), dp(14), dp(13))
            background = rounded(Color.rgb(17, 27, 34), Color.rgb(37, 53, 60), 16)
            addView(text(title, 12f, Color.rgb(145, 218, 220), bold = true), marginParams(bottom = 9))
        }
    }

    private fun text(value: String, size: Float, color: Int, bold: Boolean = false): TextView {
        return TextView(this).apply {
            text = value
            textSize = size
            setTextColor(color)
            gravity = Gravity.START
            textDirection = View.TEXT_DIRECTION_FIRST_STRONG
            if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setLineSpacing(dp(2).toFloat(), 1.15f)
        }
    }

    private fun button(label: String, action: () -> Unit): Button {
        return Button(this).apply {
            text = label
            textSize = 11f
            isAllCaps = false
            setTextColor(Color.rgb(197, 233, 233))
            background = rounded(Color.rgb(27, 47, 53), Color.rgb(57, 96, 101), 11)
            setPadding(dp(10), 0, dp(10), 0)
            minimumHeight = dp(44)
            setOnClickListener { action() }
        }
    }

    private fun rounded(fill: Int, stroke: Int, radius: Int): GradientDrawable {
        return GradientDrawable().apply {
            setColor(fill)
            setCornerRadius(dp(radius).toFloat())
            setStroke(dp(1), stroke)
        }
    }

    private fun marginParams(top: Int = 0, bottom: Int = 0): LinearLayout.LayoutParams {
        return LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            if (top != 0 || bottom != 0) setMargins(0, dp(top), 0, dp(bottom))
        }
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()
}
