from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from xgpt_os.database import Database
from xgpt_os.device.evidence import (
    decode_evidence,
    encode_evidence,
    probe_kind_for,
    sanitize_capability_evidence,
    transport_for,
)
from xgpt_os.device.permissions import (
    CAPABILITY_TO_GRANT,
    STATE_DENIED,
    STATE_GRANTED,
)
from xgpt_os.device.shizuku import ShizukuRishAdapter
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
        "id": "termux_api.location.read",
        "name": "Termux:API — مکان (فقط تأیید دسترسی)",
        "description": (
            "بررسی یکبارهٔ درگاه مکان شبکه بدون ذخیرهٔ مختصات یا تاریخچهٔ جغرافیایی."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Android coarse location permission in Termux:API"],
        "supported_operations": ["verify location access"],
        "risk": "MEDIUM",
    },
    {
        "id": "termux_api.camera.info",
        "name": "Termux:API — اطلاعات دوربین",
        "description": "شمردن دوربینهای موجود بدون باز کردن دوربین یا ضبط تصویر.",
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Termux:API camera info access"],
        "supported_operations": ["list camera count"],
        "risk": "MEDIUM",
    },
    {
        "id": "termux_api.sensors.read",
        "name": "Termux:API — فهرست حسگرها",
        "description": "فهرست حسگرهای موجود؛ فقط تعداد آنها ثبت میشود.",
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Termux:API sensor access"],
        "supported_operations": ["list sensors"],
        "risk": "LOW",
    },
    {
        "id": "termux_api.notifications.read",
        "name": "Termux:API — اعلانها",
        "description": "شمردن اعلانهای در انتظار بدون خواندن یا ذخیرهٔ متن آنها.",
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Android notification listener permission"],
        "supported_operations": ["count pending notifications"],
        "risk": "MEDIUM",
    },
    {
        "id": "termux_api.storage.read",
        "name": "Termux:API — درگاه ذخیرهسازی",
        "description": (
            "بررسی وجود درگاه خواندن فایل؛ خواندن واقعی نیازمند URI و تأیید صریح است."
        ),
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Android storage access + explicit user approval"],
        "supported_operations": ["verify storage endpoint"],
        "risk": "LOW",
    },
    {
        "id": "termux_api.torch.capability",
        "name": "Termux:API — چراغقوه",
        "description": "بررسی وجود درگاه چراغقوه؛ روشن/خاموش کردن نیازمند تأیید است.",
        "adapter": "termux-api",
        "required_platform": "Termux app + Termux:API add-on + termux-api package",
        "required_permissions": ["Termux:API torch permission + explicit approval"],
        "supported_operations": ["verify torch endpoint"],
        "risk": "MEDIUM",
    },
    {
        "id": "termux.shizuku",
        "name": "Shizuku (rish) — پل دستورهای adb shell",
        "description": (
            "پل محلی و محدود روی rish رسمی شیزوکو: بررسی دسترسی shell، باز کردن "
            "داشبورد با am start و افزودن Termux به فهرست معاف از Doze. هیچ اجرای "
            "دلخواهی از API یا مدل پذیرفته نمی‌شود."
        ),
        "adapter": "shizuku-rish",
        "required_platform": "Termux + Shizuku app + rish/rish_shizuku.dex",
        "required_permissions": ["User authorization inside the Shizuku app"],
        "supported_operations": [
            "report shell uid",
            "open dashboard via am start",
            "whitelist Termux from Doze",
        ],
        "risk": "HIGH",
    },
    {
        "id": "shizuku.device.info",
        "name": "Shizuku — شناسنامهٔ دستگاه",
        "description": (
            "خواندن فقط‌خواندنی سازنده، مدل، نسخهٔ اندروید و سطح API از پوستهٔ shell شیزوکو."
        ),
        "adapter": "shizuku-rish",
        "required_platform": "Termux + Shizuku app + rish/rish_shizuku.dex",
        "required_permissions": ["User authorization inside the Shizuku app"],
        "supported_operations": ["read manufacturer & model", "read Android version"],
        "risk": "LOW",
    },
    {
        "id": "shizuku.screen.state",
        "name": "Shizuku — وضعیت صفحه و تعامل",
        "description": (
            "خواندن فقط‌خواندنی روشن/خاموش بودن صفحه و حالت تعاملی دستگاه از dumpsys power."
        ),
        "adapter": "shizuku-rish",
        "required_platform": "Termux + Shizuku app + rish/rish_shizuku.dex",
        "required_permissions": ["User authorization inside the Shizuku app"],
        "supported_operations": ["read wakefulness", "read interactive state"],
        "risk": "LOW",
    },
    {
        "id": "shizuku.battery",
        "name": "Shizuku — وضعیت باتری (سطح shell)",
        "description": (
            "خواندن فقط‌خواندنی سطح باتری، وضعیت شارژ و دما از dumpsys battery "
            "از طریق پل rish شیزوکو."
        ),
        "adapter": "shizuku-rish",
        "required_platform": "Termux + Shizuku app + rish/rish_shizuku.dex",
        "required_permissions": ["User authorization inside the Shizuku app"],
        "supported_operations": ["read battery level", "read charge status", "read temperature"],
        "risk": "LOW",
    },
    {
        "id": "shizuku.storage",
        "name": "Shizuku — فضای ذخیره‌سازی (سطح shell)",
        "description": (
            "خواندن فقط‌خواندنی فضای آزاد/کل پارتیشن /data از طریق rish."
        ),
        "adapter": "shizuku-rish",
        "required_platform": "Termux + Shizuku app + rish/rish_shizuku.dex",
        "required_permissions": ["User authorization inside the Shizuku app"],
        "supported_operations": ["read free space", "read total space"],
        "risk": "LOW",
    },
    {
        "id": "shizuku.network",
        "name": "Shizuku — وضعیت شبکه (سطح shell)",
        "description": (
            "خواندن فقط‌خواندنی وضعیت اتصال شبکه (شبکهٔ پیش‌فرض و اعتبارسنجی) "
            "از dumpsys connectivity از طریق rish؛ بدون اطلاعات خصوصی."
        ),
        "adapter": "shizuku-rish",
        "required_platform": "Termux + Shizuku app + rish/rish_shizuku.dex",
        "required_permissions": ["User authorization inside the Shizuku app"],
        "supported_operations": ["read active network", "read validated state"],
        "risk": "LOW",
    },
    {
        "id": "shizuku.doze.whitelist",
        "name": "Shizuku — معافیت از بهینه‌سازی باتری",
        "description": (
            "بررسی فهرست Doze و افزودن Termux، Termux:API، Shizuku و اپ XGPT به‌صورت تک‌کلیکی؛ "
            "بدون این معافیت، اندروید اتصال پس‌زمینه را قطع می‌کند."
        ),
        "adapter": "shizuku-rish",
        "required_platform": "Termux + Shizuku app + rish/rish_shizuku.dex",
        "required_permissions": ["User authorization inside the Shizuku app"],
        "supported_operations": ["read Doze allowlist", "exempt Termux packages"],
        "risk": "MEDIUM",
    },
)

# A plain «گوشیم رو بررسی کن» must never touch private endpoints such as
# location coordinates, camera, notification bodies or the clipboard. These
# probes are still available through the explicit capability check endpoints,
# but autonomous everyday inspection stays on this conservative allowlist.
SAFE_INSPECTION_CAPABILITIES: tuple[str, ...] = (
    "termux.runtime",
    "termux.storage",
    "termux_api.battery.read",
    "termux_api.wifi.read",
    "termux_api.audio.read",
    "termux.shizuku",
    "shizuku.device.info",
    "shizuku.screen.state",
    "shizuku.battery",
    "shizuku.storage",
)


class CapabilityRegistry:
    def __init__(self, database: Database, permission_center: Any | None = None):
        self.database = database
        self.termux = TermuxRuntimeAdapter()
        self.termux_api = TermuxAPIAdapter()
        self.shizuku = ShizukuRishAdapter()
        # Optional Permission Center (wired by app.py).  When present it owns
        # consent state and can veto probes for a group the user revoked.
        self.permission_center = permission_center

    # ------------------------------------------------------- permission gate
    def _consent_state(self, capability_id: str) -> str:
        """Project the Permission Center grant onto ``user_consent``.

        The literal ``NOT_REQUESTED`` is only written when no Permission
        Center is wired or the capability belongs to no grant group; it must
        never contradict a real GRANTED/DENIED answer.
        """

        if self.permission_center is None:
            return "NOT_REQUESTED"
        spec = CAPABILITY_TO_GRANT.get(capability_id)
        if spec is None:
            return "NOT_REQUESTED"
        state = str(self.permission_center.state_for(spec.id))
        if state == STATE_GRANTED:
            return "GRANTED"
        if state == STATE_DENIED:
            return "DENIED"
        return "NOT_REQUESTED"

    def _probe_refusal(self, capability_id: str) -> str | None:
        """Persian refusal when the user revoked this capability's group."""

        if self.permission_center is None:
            return None
        return self.permission_center.capability_gate(capability_id)

    def _refused_record(
        self, capability_id: str, refusal: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Honest answer for a vetoed probe: last known state, no new evidence."""

        record = next(
            (item for item in self.list() if item["id"] == capability_id), None
        )
        if record is None:
            return None, None
        record["probe_refused"] = refusal
        record["user_consent"] = self._consent_state(capability_id)
        return record, {"probe_refused": refusal}

    def list(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for definition in DEFINITIONS:
            saved = self.database.get_capability_check(definition["id"])
            detail = decode_evidence(saved["evidence_json"]) if saved else None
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
                "probe_kind": (saved["probe_kind"] or "none") if saved else "none",
                "transport": (saved["transport"] or "none") if saved else "none",
                "test_detail": detail,
            }
            records.append(record)
        return records

    AVAILABILITY_STATES = frozenset(
        {"AVAILABLE", "DEGRADED", "BLOCKED", "UNAVAILABLE", "UNKNOWN"}
    )

    _AVAILABILITY_MAP = {
        "AVAILABLE": "AVAILABLE",
        "CONNECTED": "AVAILABLE",
        "DEGRADED": "DEGRADED",
        "DISCONNECTED": "DEGRADED",
        "BLOCKED_BY_SYSTEM": "BLOCKED",
        "PERMISSION_REQUIRED": "BLOCKED",
        "NOT_INSTALLED": "UNAVAILABLE",
        "NOT_CONFIGURED": "UNKNOWN",
        "UNSUPPORTED": "UNAVAILABLE",
        "UNKNOWN": "UNKNOWN",
    }

    @classmethod
    def availability_for(cls, state: str) -> str:
        """Project the adapter state onto the five allowed availability values."""

        return cls._AVAILABILITY_MAP.get(str(state), "UNKNOWN")

    def _environment_for(self, definition: dict[str, Any], record: dict[str, Any]) -> str:
        adapter = str(definition["adapter"])
        if adapter == "shizuku-rish":
            return "Android System / Shizuku"
        if adapter == "termux-api":
            return "Android System / Termux:API"
        detail = record.get("test_detail") or {}
        observed = str(detail.get("environment", "")).lower()
        if "proot" in observed or self.termux_api.proot_environment_detected():
            return "Ubuntu / PRoot"
        return "Termux Native"

    @staticmethod
    def _runtime_environment_for(record: dict[str, Any]) -> str:
        """Classify the environment from recorded evidence, never from repo path.

        The canonical values match `TermuxAPIAdapter.environment_classification()`.
        A probe performed in one environment is not silently relabelled when the
        dashboard happens to run in another one.
        """

        detail = record.get("test_detail") or {}
        observed = str(detail.get("environment", "")).strip().upper()
        if observed in {"NATIVE_TERMUX", "UBUNTU_PROOT", "OTHER", "UNKNOWN"}:
            return observed
        lowered = observed.lower()
        if "proot" in lowered or "ubuntu" in lowered:
            return "UBUNTU_PROOT"
        if "termux" in lowered:
            return "NATIVE_TERMUX"
        return "UNKNOWN"

    def describe_all(self) -> list[dict[str, Any]]:
        """Unified, evidence-backed capability model for the assistant layer."""

        by_id = {str(item["id"]): item for item in self.list()}
        bridge_environment = self._runtime_environment_for(
            by_id.get("termux.shizuku", {})
        )
        described: list[dict[str, Any]] = []
        for definition in DEFINITIONS:
            record = by_id[str(definition["id"])]
            runtime_environment = self._runtime_environment_for(record)
            if (
                runtime_environment == "UNKNOWN"
                and str(definition["adapter"]) == "shizuku-rish"
                and bridge_environment != "UNKNOWN"
            ):
                # A Shizuku telemetry probe carries the bridge's transport but
                # not its environment. Inherit the bridge's own measured value
                # instead of mislabelling the whole adapter as unknown.
                runtime_environment = bridge_environment
            described.append(
                {
                    "capability_id": definition["id"],
                    "name": definition["name"],
                    "provider": definition["adapter"],
                    "environment": self._environment_for(definition, record),
                    "runtime_environment": runtime_environment,
                    "availability": self.availability_for(str(record["state"])),
                    "permission_status": str(record["permission_state"]),
                    "last_verified_at": record["last_checked_at"],
                    "evidence": record.get("test_detail"),
                    "error": record.get("failure_reason"),
                    "supported_actions": list(definition["supported_operations"]),
                    "risk_level": str(definition["risk"]),
                }
            )
        return described

    def describe(self, capability_id: str) -> dict[str, Any] | None:
        return next(
            (
                item
                for item in self.describe_all()
                if item["capability_id"] == capability_id
            ),
            None,
        )

    _FALLBACK_STATES = frozenset(
        {"BLOCKED_BY_SYSTEM", "DEGRADED", "DISCONNECTED", "NOT_INSTALLED"}
    )

    def _fallback_via_shizuku(
        self, capability_id: str, result: ProbeResult
    ) -> ProbeResult:
        """Use the Shizuku shell when the Termux:API result socket is blocked.

        This is what keeps read-only capabilities accurate on Android 11+ when
        the Termux app and Termux:API app run under different SELinux app
        domains (cross-domain `connectto` is denied even with the same UID).
        The returned detail records the transport, so the UI never pretends the
        native socket worked.
        """

        if result.successful or result.state not in self._FALLBACK_STATES:
            return result
        alt = self.shizuku.probe_readonly(capability_id)
        if alt is None or not alt.successful:
            return result
        detail = dict(alt.detail or {})
        detail["transport"] = "shizuku"
        detail["primary_transport"] = "termux-api"
        if result.failure_reason:
            detail["primary_failure"] = result.failure_reason[:160]
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def _probe(self, capability_id: str) -> ProbeResult:
        if capability_id == "termux.runtime":
            return self.termux.detect()
        if capability_id == "termux.storage":
            return self.termux_api.probe_storage_info()
        if capability_id == "termux_api.battery.read":
            return self._fallback_via_shizuku(
                capability_id, self.termux_api.probe_battery()
            )
        if capability_id == "termux_api.wifi.read":
            return self._fallback_via_shizuku(
                capability_id, self.termux_api.probe_wifi()
            )
        if capability_id == "termux_api.audio.read":
            vol = self.termux_api.probe_volume()
            if not vol.successful:
                return self._fallback_via_shizuku(capability_id, vol)
            tts = self.termux_api.probe_tts()
            merged = {**(vol.detail or {}), "tts": tts.detail if tts.successful else None}
            return ProbeResult("AVAILABLE", "GRANTED", None, True, merged)
        if capability_id == "termux_api.location.read":
            return self._fallback_via_shizuku(capability_id, self.termux_api.probe_location())
        if capability_id == "termux_api.camera.info":
            return self.termux_api.probe_camera()
        if capability_id == "termux_api.sensors.read":
            return self.termux_api.probe_sensors()
        if capability_id == "termux_api.notifications.read":
            return self.termux_api.probe_notifications()
        if capability_id == "termux_api.storage.read":
            return self.termux_api.probe_storage_api()
        if capability_id == "termux_api.torch.capability":
            return self.termux_api.probe_torch_capability()
        if capability_id == "termux_api.clipboard":
            return self.termux_api.probe_clipboard_capability()
        if capability_id == "termux_api.feedback":
            return self.termux_api.probe_notification_capability()
        if capability_id == "termux_api.telephony.read":
            return self._fallback_via_shizuku(
                capability_id, self.termux_api.probe_telephony()
            )
        if capability_id == "termux.shizuku":
            return self.shizuku.probe()
        if capability_id == "shizuku.device.info":
            return self._friendly_shizuku_failure(self.shizuku.probe_device_info())
        if capability_id == "shizuku.screen.state":
            return self._friendly_shizuku_failure(self.shizuku.probe_screen_state())
        if capability_id == "shizuku.battery":
            return self._friendly_shizuku_failure(self.shizuku.probe_battery())
        if capability_id == "shizuku.storage":
            return self._friendly_shizuku_failure(self.shizuku.probe_storage())
        if capability_id == "shizuku.network":
            return self._friendly_shizuku_failure(self.shizuku.probe_network())
        if capability_id == "shizuku.doze.whitelist":
            return self._friendly_shizuku_failure(self.shizuku.probe_doze_whitelist())
        return ProbeResult("UNKNOWN", "UNKNOWN", "No probe is registered", False)

    @staticmethod
    def _friendly_shizuku_failure(result: ProbeResult) -> ProbeResult:
        """Keep the dashboard's Shizuku failures Persian and actionable.

        Raw `rish` text is useful for diagnosis but not for the owner-facing
        card; it is shortened and appended as technical context only.
        """

        if result.successful or result.state in {"PERMISSION_REQUIRED", "DEGRADED"}:
            return result
        reason = result.failure_reason or ""
        if any("\u0600" <= character <= "\u06ff" for character in reason):
            return result
        friendly = (
            "پل شیزوکو پاسخ نداد. اپ Shizuku را باز کنید، Start را بزنید و "
            "محدودیت باتری Termux و Shizuku را بردارید."
        )
        if reason:
            friendly += f" (جزئیات فنی: {reason[:120]})"
        return ProbeResult(
            result.state,
            result.permission_state,
            friendly,
            False,
            result.detail,
        )

    def _persist(
        self, capability_id: str, result: ProbeResult
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Persist sanitized evidence and honest transport labels for one probe."""
        definition = next((item for item in DEFINITIONS if item["id"] == capability_id), None)
        adapter = str(definition["adapter"]) if definition else ""
        evidence = sanitize_capability_evidence(result.detail)
        probe_kind = probe_kind_for(result.detail, adapter)
        transport = transport_for(result.detail, adapter)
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
                "user_consent": self._consent_state(capability_id),
                "last_checked_at": checked_at,
                "last_successful_test_at": success_at,
                "failure_reason": result.failure_reason,
                "probe_kind": probe_kind,
                "transport": transport,
                "evidence_json": encode_evidence(evidence),
            }
        )
        record = next((item for item in self.list() if item["id"] == capability_id), None)
        return record, evidence

    def check(
        self, capability_id: str, *, fresh: bool = True
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        definition = next((item for item in DEFINITIONS if item["id"] == capability_id), None)
        if definition is None:
            return None, None
        refusal = self._probe_refusal(capability_id)
        if refusal:
            # The user revoked this group in the Permission Center: probing
            # would execute device commands they switched off.  Report the
            # last known state honestly and write no fake evidence.
            return self._refused_record(capability_id, refusal)
        if fresh:
            self.termux_api.clear_probe_cache()
        result = self._probe(capability_id)
        return self._persist(capability_id, result)

    def check_all_termux(self) -> list[dict[str, Any]]:
        """Run every registered Termux and Shizuku probe, with real evidence."""

        results: list[dict[str, Any]] = []
        for definition in DEFINITIONS:
            cap_id = definition["id"]
            if cap_id.startswith(("termux", "shizuku")):
                record, detail = self.check(cap_id, fresh=False)
                if record is not None:
                    results.append({"capability": record, "detail": detail})
        return results

    def check_inspection(self) -> list[dict[str, Any]]:
        """Run only the conservative allowlist used by conversational checks."""

        results: list[dict[str, Any]] = []
        for cap_id in SAFE_INSPECTION_CAPABILITIES:
            record, detail = self.check(cap_id, fresh=False)
            if record is not None:
                results.append({"capability": record, "detail": detail})
        return results

    def _save_result(
        self, capability_id: str, result: ProbeResult
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        return self._persist(capability_id, result)

    def remediate(self, capability_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Re-probe a capability and report the safe next step; never mutate.

        This method used to call the Shizuku Doze whitelist directly, which
        bypassed Core policy and the one-time approval contract. It is now a
        read-only re-check. Any device mutation must be a registered ActionSpec
        executed through ExecutionGateway with a valid approval.
        """

        definition = next((item for item in DEFINITIONS if item["id"] == capability_id), None)
        if definition is None:
            return None, None
        refusal = self._probe_refusal(capability_id)
        if refusal:
            return self._refused_record(capability_id, refusal)
        if capability_id.startswith("termux_api."):
            self.termux_api.clear_probe_cache()
        result = self._probe(capability_id)
        record, evidence = self._save_result(capability_id, result)
        if record is not None and record["state"] != "AVAILABLE":
            evidence = dict(evidence or {})
            evidence["requires_approval"] = "shizuku.doze.whitelist"
            evidence["note"] = (
                "تغییر فهرست Doze فقط از طریق ExecutionGateway و با تأیید "
                "یک‌بارمصرف انجام می‌شود."
            )
        return record, evidence
