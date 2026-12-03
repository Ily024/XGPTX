"""The single, typed decision path for XGPT's assistant behaviour.

This is deliberately a *facade* over the existing IntentEngine, CapabilityRegistry,
ExecutionGateway and Autopilot. It does not create a second router, runtime,
database, or model client: it normalizes discovery, risk evaluation, evidence
verification and the owner-facing report so every conversational path uses the
same rules.

Model prose is never treated as evidence. Only probe results recorded by Core
can set ``verified=True``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from xgpt_os.core.intent import IntentContext, IntentEngine, IntentResult
from xgpt_os.device.registry import CapabilityRegistry

_AVAILABILITY_FA = {
    "AVAILABLE": "در دسترس",
    "DEGRADED": "محدود",
    "BLOCKED": "مسدود",
    "UNAVAILABLE": "در دسترس نیست",
    "UNKNOWN": "نامشخص",
}
_STATE_FA = {
    "AVAILABLE": "در دسترس",
    "CONNECTED": "متصل",
    "PERMISSION_REQUIRED": "نیازمند مجوز",
    "NOT_CONFIGURED": "پیکربندی نشده",
    "UNSUPPORTED": "پشتیبانی نشده",
    "DISCONNECTED": "قطع",
    "BLOCKED_BY_SYSTEM": "مسدود توسط اندروید",
    "NOT_INSTALLED": "نصب نشده",
    "DEGRADED": "ناقص",
    "UNKNOWN": "نامشخص",
}
_RISK_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "RESTRICTED": 3}
_ADAPTER_STATES = frozenset(
    {
        "AVAILABLE",
        "CONNECTED",
        "PERMISSION_REQUIRED",
        "NOT_CONFIGURED",
        "UNSUPPORTED",
        "DISCONNECTED",
        "BLOCKED_BY_SYSTEM",
        "NOT_INSTALLED",
        "DEGRADED",
        "UNKNOWN",
    }
)


@dataclass(frozen=True, slots=True)
class CapabilityDescriptor:
    capability_id: str
    provider: str
    environment: str
    runtime_environment: str
    availability: str
    permission_status: str
    last_verified_at: str | None
    evidence: dict[str, Any] | None
    error: str | None
    supported_actions: tuple[str, ...]
    risk_level: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "provider": self.provider,
            "environment": self.environment,
            "runtime_environment": self.runtime_environment,
            "availability": self.availability,
            "permission_status": self.permission_status,
            "last_verified_at": self.last_verified_at,
            "evidence": self.evidence,
            "error": self.error,
            "supported_actions": list(self.supported_actions),
            "risk_level": self.risk_level,
        }


@dataclass(slots=True)
class OrchestrationPlan:
    intent_id: str
    label: str
    confidence: float
    language: str
    steps: list[dict[str, Any]]
    capabilities: list[CapabilityDescriptor]
    risk_level: str
    requires_approval: bool
    rationale: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "label": self.label,
            "confidence": self.confidence,
            "language": self.language,
            "steps": self.steps,
            "capabilities": [item.to_dict() for item in self.capabilities],
            "risk_level": self.risk_level,
            "requires_approval": self.requires_approval,
            "rationale": list(self.rationale),
        }


class UnifiedOrchestrator:
    """Normalize intent → context → capability discovery → risk → evidence."""

    def __init__(
        self,
        registry: CapabilityRegistry,
        intent_engine: IntentEngine | None = None,
        gateway: Any | None = None,
    ) -> None:
        self.registry = registry
        self.intent_engine = intent_engine or IntentEngine()
        self.gateway = gateway

    # --------------------------------------------------------------- discovery
    def describe_capabilities(self) -> list[dict[str, Any]]:
        return self.registry.describe_all()

    def _descriptor(self, capability_id: str) -> CapabilityDescriptor | None:
        record = self.registry.describe(capability_id)
        if record is None:
            return None
        return CapabilityDescriptor(
            capability_id=str(record["capability_id"]),
            provider=str(record["provider"]),
            environment=str(record["environment"]),
            runtime_environment=str(record.get("runtime_environment") or "UNKNOWN"),
            availability=str(record["availability"]),
            permission_status=str(record["permission_status"]),
            last_verified_at=record.get("last_verified_at"),
            evidence=record.get("evidence"),
            error=record.get("error"),
            supported_actions=tuple(record.get("supported_actions") or ()),
            risk_level=str(record["risk_level"]),
        )

    # ------------------------------------------------------------------- plan
    def plan(
        self, text: str, context: IntentContext | dict[str, Any] | None = None
    ) -> OrchestrationPlan:
        understanding: IntentResult = self.intent_engine.analyze(text, context)
        steps = list(understanding.plan)
        referenced: list[str] = []
        for step in steps:
            for capability_id in step.get("capabilities", []):
                if capability_id not in referenced:
                    referenced.append(str(capability_id))
        descriptors = [
            descriptor
            for capability_id in referenced
            if (descriptor := self._descriptor(capability_id)) is not None
        ]
        risk = "LOW"
        for descriptor in descriptors:
            if _RISK_ORDER.get(descriptor.risk_level, 0) > _RISK_ORDER.get(risk, 0):
                risk = descriptor.risk_level
        requires_approval = False
        for step in steps:
            if step.get("kind") != "action":
                continue
            action_id = str(step.get("action_id") or "")
            spec = (
                self.gateway.actions.get(action_id)
                if self.gateway is not None and action_id
                else None
            )
            if spec is not None and str(getattr(spec.risk, "value", spec.risk)) in {
                "MEDIUM",
                "HIGH",
                "RESTRICTED",
            }:
                requires_approval = True
        return OrchestrationPlan(
            intent_id=understanding.id,
            label=understanding.label,
            confidence=understanding.confidence,
            language=understanding.language,
            steps=steps,
            capabilities=descriptors,
            risk_level=risk,
            requires_approval=requires_approval,
            rationale=list(understanding.rationale),
        )

    # --------------------------------------------------------------- evidence
    def verify_device_check(self, results: list[dict[str, Any]]) -> bool:
        """A device report is verified only when Core has real probe evidence."""

        if not results:
            return False
        for item in results:
            capability = item.get("capability") or {}
            state = str(capability.get("state", "UNKNOWN"))
            if state not in _ADAPTER_STATES:
                return False
            if state == "AVAILABLE" and not item.get("detail"):
                return False
            if state != "AVAILABLE" and not capability.get("failure_reason"):
                return False
        return True

    # ----------------------------------------------------------------- report
    def inspection_report(
        self,
        results: list[dict[str, Any]],
        *,
        repaired: list[dict[str, Any]] | None = None,
        repair_requested: bool = False,
    ) -> str:
        """Build a plain-Persian report strictly from collected probe evidence."""

        if not results:
            return "هیچ کاوشگری اجرا نشد؛ بنابراین هیچ نتیجهای تأیید نمیشود."
        names = {str(item["id"]): str(item["name"]) for item in self.registry.list()}
        available = [
            item for item in results if item["capability"]["state"] == "AVAILABLE"
        ]
        failing = [item for item in results if item not in available]
        lines = [
            f"گوشی را بهصورت زنده بررسی کردم: {len(results)} قابلیت آزمایش شد، "
            f"{len(available)} مورد پاسخ داد و {len(failing)} مورد نیاز به توجه دارد.",
            "",
            "**آنچه پیدا کردم:**",
        ]
        for item in results:
            capability = item["capability"]
            detail = item.get("detail") or {}
            line = self._friendly_line(
                str(capability["id"]),
                names.get(str(capability["id"]), str(capability["id"])),
                capability,
                detail,
                results,
            )
            if line:
                lines.append(line)
        if repaired:
            lines.extend(["", "**اصلاحهای امنی که اجرا شد:**"])
            for item in repaired:
                lines.append(
                    f"- {names.get(str(item.get('id')), item.get('id'))}: "
                    f"{_STATE_FA.get(str(item.get('state')), str(item.get('state')))}"
                )
        elif repair_requested:
            lines.extend(
                [
                    "",
                    "این تحلیل هیچ تنظیمی را تغییر نداد. برای اجرای اصلاح، درخواست "
                    "«بهینه کن» بدهید تا یک تأیید یک‌بارمصرف ساخته شود.",
                ]
            )
        else:
            lines.extend(
                [
                    "",
                    "این گزارش هیچ تنظیمی را تغییر نداد. برای اجرای یک تغییر، "
                    "بگویید «بهینه کن» تا یک تأیید یک‌بارمصرف ساخته شود.",
                ]
            )
        return "\n".join(lines)

    @staticmethod
    def _friendly_line(
        capability_id: str,
        name: str,
        capability: dict[str, Any],
        detail: dict[str, Any],
        results: list[dict[str, Any]] | None = None,
    ) -> str | None:
        state = str(capability.get("state", "UNKNOWN"))
        label = _STATE_FA.get(state, state)
        if state != "AVAILABLE":
            reason = str(capability.get("failure_reason") or "")[:160]
            line = f"- {name}: {label}" + (f" — {reason}" if reason else "")
            if capability_id == "termux_api.battery.read" and detail.get("percentage") is not None:
                line += f" (دادهٔ تأییدشده از مسیر جایگزین: {detail['percentage']}٪)"
            return line
        if capability_id == "termux.runtime":
            observed = str(detail.get("environment") or "").strip().upper()
            environment = {
                "NATIVE_TERMUX": "Termux بومی",
                "UBUNTU_PROOT": "Ubuntu / PRoot",
                "OTHER": "محیط دیگر",
                "TERMUX": "Termux بومی",
                "PROOT": "Ubuntu / PRoot",
            }.get(observed, "محیط محلی")
            return f"- محیط اجرا: {environment}"
        if capability_id == "termux.storage":
            free = detail.get("free_gb")
            return f"- فضای آزاد: {free} گیگابایت" if free is not None else None
        if capability_id == "termux_api.battery.read":
            percentage = detail.get("percentage")
            status = {
                "CHARGING": "در حال شارژ",
                "DISCHARGING": "در حال استفاده",
                "FULL": "شارژ کامل",
            }.get(str(detail.get("status", "")), "")
            return (
                f"- باتری: {percentage}٪" + (f"، {status}" if status else "")
                if percentage is not None
                else None
            )
        if capability_id == "termux_api.wifi.read":
            connection = str(detail.get("supplicant_state") or "نامشخص")
            address = detail.get("ip")
            return f"- شبکه: {connection}" + (f"، آدرس محلی {address}" if address else "")
        if capability_id == "termux_api.audio.read":
            streams = detail.get("streams") or []
            tts = (detail.get("tts") or {}).get("engine_count")
            parts = [f"{len(streams)} کانال صدا"]
            if tts is not None:
                parts.append(f"{tts} موتور گفتار")
            return "- صدا: " + " و ".join(parts)
        if capability_id == "termux_api.location.read":
            return "- مکان: درگاه پاسخ داد؛ مختصات ذخیره نشد."
        if capability_id == "termux_api.camera.info":
            return f"- دوربین: {detail.get('camera_count', 0)} مورد شناسایی شد."
        if capability_id == "termux_api.sensors.read":
            return f"- حسگرها: {detail.get('sensor_count', 0)} مورد شناسایی شد."
        if capability_id == "termux_api.notifications.read":
            return f"- اعلانها: {detail.get('notification_count', 0)} مورد در انتظار (متنها خوانده نشد)."
        if capability_id == "termux_api.storage.read":
            return "- درگاه ذخیرهسازی: موجود است؛ خواندن فایل نیاز به تأیید دارد."
        if capability_id == "termux_api.torch.capability":
            return "- چراغقوه: درگاه آن موجود است؛ روشن کردن نیاز به تأیید دارد."
        if capability_id == "termux_api.clipboard":
            return "- کلیپبورد: درگاه آن موجود است؛ محتوا خوانده نشد."
        if capability_id == "termux_api.feedback":
            return "- اعلان و لرزش: درگاههای آنها موجود است."
        if capability_id == "termux_api.telephony.read":
            operator = detail.get("network_operator_name")
            return f"- شبکهٔ موبایل: {operator or 'شناسایی شد'}"
        if capability_id.startswith("shizuku."):
            # Avoid repeating the same bridge status for every read-only probe;
            # the summary is consolidated under termux.shizuku below.
            return None
        if capability_id == "termux.shizuku":
            parts = [label]
            environment = str(detail.get("environment") or "")
            if environment in {"NATIVE_TERMUX", "UBUNTU_PROOT", "OTHER", "UNKNOWN"}:
                parts.append(f"محیط: {environment}")
            uid = detail.get("uid")
            if isinstance(uid, str) and uid.startswith("uid="):
                parts.append(uid)
            extra = detail.get("manufacturer") or detail.get("model")
            if extra:
                parts.append(str(extra)[:64])
            shizuku_available = sum(
                1
                for item in (results or [])
                if str((item.get("capability") or {}).get("id", "")).startswith("shizuku.")
                and (item.get("capability") or {}).get("state") == "AVAILABLE"
            )
            shizuku_total = sum(
                1
                for item in (results or [])
                if str((item.get("capability") or {}).get("id", "")).startswith("shizuku.")
            )
            if shizuku_total:
                parts.append(f"کاوشگرهای خواندنی: {shizuku_available}/{shizuku_total}")
            return "- شیزوکو: " + "، ".join(parts)
        return f"- {name}: {label}"
