package ai.xgpt.companion

data class CapabilitySnapshot(
    val id: String,
    val state: String,
    val permissionState: String,
    val userConsent: String,
    val checkedAtMillis: Long,
    val detail: String,
)
