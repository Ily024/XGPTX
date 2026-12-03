package ai.xgpt.companion

import android.content.ComponentName
import android.content.Context
import android.provider.Settings

/** Observes only whether the optional service was explicitly enabled in Android Settings. */
class AccessibilityCapabilityAdapter {
    fun inspect(context: Context): CapabilitySnapshot {
        val now = System.currentTimeMillis()
        val target = ComponentName(context, XgptAccessibilityService::class.java)
        val enabledServices = Settings.Secure.getString(
            context.contentResolver,
            Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES,
        ).orEmpty()
        val enabled = enabledServices
            .split(':')
            .mapNotNull(ComponentName::unflattenFromString)
            .contains(target)

        return if (enabled) {
            CapabilitySnapshot(
                id = "android.accessibility",
                state = "UNVERIFIED",
                permissionState = "ENABLED_IN_SETTINGS",
                userConsent = "EXPLICITLY_ENABLED",
                checkedAtMillis = now,
                detail = "The service is enabled by the user but exposes no screen-reading or action operation.",
            )
        } else {
            CapabilitySnapshot(
                id = "android.accessibility",
                state = "PERMISSION_REQUIRED",
                permissionState = "DISABLED",
                userConsent = "NOT_REQUESTED",
                checkedAtMillis = now,
                detail = "Accessibility is optional and disabled. The companion does not enable it automatically.",
            )
        }
    }
}
