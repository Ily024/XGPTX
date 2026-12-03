package ai.xgpt.companion

import android.content.pm.PackageManager
import android.os.SystemClock
import rikka.shizuku.Shizuku

/**
 * Read-only Shizuku state adapter. It requests permission only after an explicit UI action
 * and deliberately exposes no Shizuku command or binder operation to the assistant.
 */
class ShizukuCapabilityAdapter {
    companion object {
        private const val REQUEST_CODE = 7314
    }

    private var listener: ((CapabilitySnapshot) -> Unit)? = null
    private var explicitlyDenied = false
    private var started = false

    private val binderReceivedListener = Shizuku.OnBinderReceivedListener { refresh() }
    private val binderDeadListener = Shizuku.OnBinderDeadListener { refresh() }
    private val permissionResultListener = Shizuku.OnRequestPermissionResultListener { requestCode, grantResult ->
        if (requestCode == REQUEST_CODE) {
            explicitlyDenied = grantResult != PackageManager.PERMISSION_GRANTED
            refresh()
        }
    }

    fun start(onChanged: (CapabilitySnapshot) -> Unit) {
        listener = onChanged
        if (!started) {
            Shizuku.addBinderReceivedListenerSticky(binderReceivedListener)
            Shizuku.addBinderDeadListener(binderDeadListener)
            Shizuku.addRequestPermissionResultListener(permissionResultListener)
            started = true
        }
        refresh()
    }

    fun stop() {
        if (started) {
            Shizuku.removeBinderReceivedListener(binderReceivedListener)
            Shizuku.removeBinderDeadListener(binderDeadListener)
            Shizuku.removeRequestPermissionResultListener(permissionResultListener)
            started = false
        }
        listener = null
    }

    fun requestPermission(): Boolean {
        return try {
            if (!Shizuku.pingBinder()) return false
            if (Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
                explicitlyDenied = false
                refresh()
                return true
            }
            Shizuku.requestPermission(REQUEST_CODE)
            true
        } catch (_: RuntimeException) {
            refresh()
            false
        }
    }

    fun refresh(): CapabilitySnapshot {
        val snapshot = inspect()
        listener?.invoke(snapshot)
        return snapshot
    }

    private fun inspect(): CapabilitySnapshot {
        val now = SystemClock.elapsedRealtime()
        val binderAlive = try {
            Shizuku.pingBinder()
        } catch (_: RuntimeException) {
            false
        }
        if (!binderAlive) {
            return CapabilitySnapshot(
                id = "android.shizuku",
                state = "DISCONNECTED",
                permissionState = "UNKNOWN",
                userConsent = "NOT_REQUESTED",
                checkedAtMillis = now,
                detail = "Shizuku server is not reachable from this companion; no operation was attempted.",
            )
        }

        val permissionGranted = try {
            Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
        } catch (_: RuntimeException) {
            false
        }
        return when {
            permissionGranted -> CapabilitySnapshot(
                id = "android.shizuku",
                state = "UNVERIFIED",
                permissionState = "GRANTED",
                userConsent = "EXPLICITLY_GRANTED",
                checkedAtMillis = now,
                detail = "Binder and permission responded; no Shizuku operation is implemented or tested.",
            )
            explicitlyDenied -> CapabilitySnapshot(
                id = "android.shizuku",
                state = "PERMISSION_DENIED",
                permissionState = "DENIED",
                userConsent = "DENIED",
                checkedAtMillis = now,
                detail = "Permission was denied in the Shizuku prompt. No operation was attempted.",
            )
            else -> CapabilitySnapshot(
                id = "android.shizuku",
                state = "PERMISSION_REQUIRED",
                permissionState = "NOT_GRANTED",
                userConsent = "NOT_REQUESTED",
                checkedAtMillis = now,
                detail = "Permission is not granted. It is requested only after the user taps the button.",
            )
        }
    }
}
