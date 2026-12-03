package ai.xgpt.companion

import android.accessibilityservice.AccessibilityService
import android.view.accessibility.AccessibilityEvent

/**
 * Optional, consent-based placeholder. Android may deliver window-state events while enabled;
 * this implementation deliberately does not inspect, retain, log, or forward any event data.
 * No screen content, gesture, app automation, or sensitive-flow operation is exposed.
 */
class XgptAccessibilityService : AccessibilityService() {
    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Intentionally no-op: the current product exposes no Accessibility operation.
    }

    override fun onInterrupt() = Unit
}
