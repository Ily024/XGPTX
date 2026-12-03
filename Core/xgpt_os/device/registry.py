from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from xgpt_os.database import Database
from xgpt_os.device.termux import ProbeResult, TermuxAPIAdapter, TermuxRuntimeAdapter

DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "termux.runtime",
        "name": "Termux / Ubuntu PRoot",
        "description": (
            "Host and runtime visibility only; PRoot is not root. Detected on Termux, "
            "Proot/Andronix, and standard Linux runtimes."
        ),
        "adapter": "termux-host",
        "required_platform": "Termux on Android, or Proot/Andronix on Android",
        "required_permissions": [],
        "supported_operations": ["detect runtime", "wake-lock check"],
        "risk": "LOW",
    },
    {
        "id": "termux.storage",
        "name": "فضای ذخیره‌سازی و دیسک محلی",
        "description": (
            "بررسی فقط‌خواندنی فضای آزاد دیسک، معماری پردازنده و وضعیت لینک حافظهٔ اشتراکی Termux."
        ),
        "adapter": "termux-host",
        "required_platform": "Termux / Linux host",
        "required_permissions": [],
        "supported_operations": ["read disk usage", "check shared storage symlink"],
        "risk": "LOW",
    },
    {
        "id": "termux.ai_suite",
        "name": "OpenCode V2 & FreeToken Pool",
        "description": (
            "وضعیت نصب و اجرای تأییدشدهٔ ایجنت کدنویسی OpenCode V2 و استخر توکن رایگان FreeToken "
            "در Termux و لینوکس."
        ),
        "adapter": "termux-host",
        "required_platform": "Termux / Linux host (`Xgpt opencode`)",
        "required_permissions": [],
        "supported_operations": ["verify opencode --version", "probe freetoken router"],
        "risk": "LOW",
    },
    {
        "id": "termux_api.battery.read",
        "name": "Termux:API — وضعیت باتری و دما",
        "description": (
            "One explicit, read-only battery status & temperature query through the fixed "
            "Termux:API command."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Termux:API battery access"],
        "supported_operations": ["read battery status", "read battery temperature"],
        "risk": "LOW",
    },
    {
        "id": "termux_api.wifi.read",
        "name": "Termux:API — شبکه و Wi-Fi",
        "description": (
            "پرس‌وجوی فقط‌خواندنی وضعیت اتصال Wi-Fi، آدرس IP محلی و قدرت سیگنال از طریق "
            "فرمان ثابت Termux:API."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Android Location / Wi-Fi state permission in Termux:API"],
        "supported_operations": ["read wifi connection info"],
        "risk": "LOW",
    },
    {
        "id": "termux_api.audio.read",
        "name": "Termux:API — صدا و موتور گفتار (TTS)",
        "description": (
            "بررسی کانال‌های صدای دستگاه و موتورهای تبدیل متن به گفتار (TTS) نصب‌شده در اندروید."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Termux:API audio/TTS access"],
        "supported_operations": ["read audio streams", "list TTS engines", "speak text"],
        "risk": "LOW",
    },
    {
        "id": "termux_api.clipboard",
        "name": "Termux:API — کلیپ‌بورد امن",
        "description": (
            "بررسی دسترس‌پذیری ابزار کلیپ‌بورد Termux بدون خواندن خودکار محتوای خصوصی کاربر."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Termux:API clipboard access + explicit user approval"],
        "supported_operations": ["check clipboard binary", "copy/read with approval"],
        "risk": "MEDIUM",
    },
    {
        "id": "termux_api.feedback",
        "name": "Termux:API — اعلان، ویبره و چراغ‌قوه",
        "description": (
            "امکان ارسال نوتیفیکیشن بومی اندروید، پیام Toast، لرزش (Vibrate) و کنترل چراغ‌قوه "
            "فقط از درگاه اجرای تایپ‌شدهٔ Core."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Termux:API notification / vibrate / torch permission"],
        "supported_operations": ["send notification", "show toast", "vibrate", "toggle torch"],
        "risk": "MEDIUM",
    },
    {
        "id": "termux_api.telephony.read",
        "name": "Termux:API — وضعیت شبکهٔ موبایل و سیم‌کارت",
        "description": (
            "گزارش فقط‌خواندنی اپراتور و نوع شبکه بدون افشای شناسهٔ یکتای دستگاه (IMEI)."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Android Phone State permission in Termux:API"],
        "supported_operations": ["read sanitized network operator & SIM state"],
        "risk": "MEDIUM",
    },
    {
        "id": "android.companion",
        "name": "XGPT Android Companion",
        "description": "Typed native bridge; not connected in this runtime.",
        "adapter": "android-companion",
        "required_platform": "Android companion application",
        "required_permissions": [],
        "supported_operations": [],
        "risk": "MEDIUM",
    },
    {
        "id": "android.shizuku",
        "name": "Shizuku",
        "description": (
            "Optional privileged Android bridge; each operation will require "
            "its own permission check."
        ),
        "adapter": "shizuku",
        "required_platform": "Shizuku app/server and XGPT companion",
        "required_permissions": ["Per-operation Shizuku authorization"],
        "supported_operations": [],
        "risk": "HIGH",
    },
    {
        "id": "android.accessibility",
        "name": "Accessibility Service",
        "description": (
            "Optional user-enabled service; no screen observation is available from the PWA."
        ),
        "adapter": "accessibility",
        "required_platform": "XGPT Android Companion",
        "required_permissions": ["User must explicitly enable the service in Android Settings"],
        "supported_operations": [],
        "risk": "RESTRICTED",
    },
    {
        "id": "android.notifications",
        "name": "Android notifications",
        "description": (
            "Native notification capability; requires the companion and explicit permission."
        ),
        "adapter": "android-companion",
        "required_platform": "Android companion application",
        "required_permissions": ["Android notification permission"],
        "supported_operations": [],
        "risk": "MEDIUM",
    },
)


class CapabilityRegistry:
    def __init__(self, database: Database):
        self.database = database
        self.termux = TermuxRuntimeAdapter()
        self.termux_api = TermuxAPIAdapter()

    def list(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for definition in DEFINITIONS:
            saved = self.database.get_capability_check(definition["id"])
            record = {
                **definition,
                "state": saved["state"] if saved else "UNKNOWN",
                "permission_state": saved["permission_state"] if saved else "UNKNOWN",
                "user_consent": saved["user_consent"] if saved else "NOT_REQUESTED",
                "last_checked_at": saved["last_checked_at"] if saved else None,
                "last_successful_test_at": saved["last_successful_test_at"] if saved else None,
                "failure_reason": saved["failure_reason"]
                if saved
                else "Not checked in this runtime",
            }
            records.append(record)
        return records

    def _probe(self, capability_id: str) -> ProbeResult:
        if capability_id == "termux.runtime":
            return self.termux.detect()
        if capability_id == "termux.storage":
            return self.termux_api.probe_storage_info()
        if capability_id == "termux.ai_suite":
            return self.termux_api.probe_ai_suite()
        if capability_id == "termux_api.battery.read":
            return self.termux_api.probe_battery()
        if capability_id == "termux_api.wifi.read":
            return self.termux_api.probe_wifi()
        if capability_id == "termux_api.audio.read":
            vol = self.termux_api.probe_volume()
            if not vol.successful:
                return vol
            tts = self.termux_api.probe_tts()
            merged = {**(vol.detail or {}), "tts": tts.detail if tts.successful else None}
            return ProbeResult("AVAILABLE", "GRANTED", None, True, merged)
        if capability_id == "termux_api.clipboard":
            return self.termux_api.probe_clipboard_capability()
        if capability_id == "termux_api.feedback":
            return self.termux_api.probe_notification_capability()
        if capability_id == "termux_api.telephony.read":
            return self.termux_api.probe_telephony()
        if capability_id == "android.companion":
            return ProbeResult(
                "DISCONNECTED",
                "UNKNOWN",
                "No authenticated companion bridge is registered",
                False,
            )
        if capability_id == "android.shizuku":
            if self.termux_api.termux_environment_detected():
                return self.termux_api.probe_shizuku_termux()
            return ProbeResult(
                "DISCONNECTED",
                "UNKNOWN",
                "Shizuku can only be probed by the native companion",
                False,
            )
        if capability_id == "android.accessibility":
            return ProbeResult(
                "UNKNOWN",
                "UNKNOWN",
                "Accessibility state is only observable in the native companion",
                False,
            )
        return ProbeResult("DISCONNECTED", "UNKNOWN", "Native companion is not connected", False)

    def check(self, capability_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        definition = next((item for item in DEFINITIONS if item["id"] == capability_id), None)
        if definition is None:
            return None, None
        result = self._probe(capability_id)
        checked_at = datetime.now(UTC).isoformat()
        previous = self.database.get_capability_check(capability_id)
        success_at = (
            checked_at
            if result.successful
            else (previous["last_successful_test_at"] if previous else None)
        )
        self.database.save_capability_check(
            {
                "capability_id": capability_id,
                "state": result.state,
                "permission_state": result.permission_state,
                "user_consent": "NOT_REQUESTED",
                "last_checked_at": checked_at,
                "last_successful_test_at": success_at,
                "failure_reason": result.failure_reason,
            }
        )
        record = next(item for item in self.list() if item["id"] == capability_id)
        return record, result.detail

    def check_all_termux(self) -> list[dict[str, Any]]:
        """Run all safe Termux probes and return their summaries."""
        results: list[dict[str, Any]] = []
        for definition in DEFINITIONS:
            cap_id = definition["id"]
            if cap_id.startswith("termux"):
                record, detail = self.check(cap_id)
                if record is not None:
                    results.append({"capability": record, "detail": detail})
        return results
