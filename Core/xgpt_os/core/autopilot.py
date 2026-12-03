"""Autonomous, evidence-bound execution for actionable intents.

The autopilot is the bridge between the intent engine and the real device /
project adapters. It only performs operations that are read-only or explicitly
safe and reversible; changes that need a human decision are turned into a
single-use approval instead of being executed silently.

Every sentence in a report is derived from a probe result collected in the same
run. When a probe fails, the report says so and explains the real cause.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from xgpt_os.config import Settings
from xgpt_os.core.memory import MemoryManager
from xgpt_os.core.policy import ExecutionGateway, PolicyDenied
from xgpt_os.core.tools import tool_registry
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.terminal_intel import TerminalIntelligence


def _clip_text(value: str, limit: int) -> str:
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# A device request fused with a mutation clause ("check my battery and then
# send a notification") cannot be answered by a read-only probe plan: the
# action clause would be silently dropped. When the normalized request
# contains one of these device-mutation cues, handles() refuses the
# read-only workflow and the whole request goes to the assistant loop,
# which runs the read-only part itself and puts the mutation behind the
# normal single-use approval flow. Compared against the normalized text
# (lowercased, ZWNJ turned into a space) produced by IntentEngine.analyze.
_DEVICE_ACTION_CLAUSES: tuple[str, ...] = (
    "اعلان",
    "نوتیفیکیشن",
    "توست",
    "ویبره",
    "لرزش",
    "چراغ قوه",
    "چراغقوه",
    "روشن کن",
    "خاموش کن",
    "ببند",
    "بفرست",
    "پیام بده",
    "پیامک",
    "بلندگو",
    "صدا بده",
    "نصب کن",
    "پاک کن",
    "حذف کن",
    "مسیر بده",
)
_READONLY_REPORT_INTENTS = frozenset(
    {"device.inspect", "device.diagnose", "device.capabilities"}
)


@dataclass(slots=True)
class AutopilotResult:
    status: str
    report: str
    data: dict[str, Any] = field(default_factory=dict)
    pending: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "report": self.report,
            "data": self.data,
            "pending": self.pending,
        }


_SEVERITY_FA = {"critical": "بحرانی", "warning": "هشدار", "info": "اطلاع"}
_RISK_FA = {"low": "ریسک کم", "medium": "ریسک متوسط", "high": "ریسک بالا"}

_STATUS_LABELS = {
    "AVAILABLE": "در دسترس",
    "CONNECTED": "متصل",
    "PERMISSION_REQUIRED": "نیازمند مجوز",
    "UNSUPPORTED": "پشتیبانی نمی‌شود",
    "DISCONNECTED": "قطع",
    "BLOCKED_BY_SYSTEM": "مسدود توسط اندروید",
    "NOT_INSTALLED": "نصب نشده",
    "DEGRADED": "ناقص",
    "UNKNOWN": "نامشخص",
}


class Autopilot:
    def __init__(
        self,
        database: Database,
        registry: CapabilityRegistry,
        memory: MemoryManager,
        settings: Settings,
        terminal: TerminalIntelligence,
        gateway: ExecutionGateway | None = None,
        diagnostics: Any | None = None,
        self_audit: Any | None = None,
        orchestrator: Any | None = None,
        self_engineering: Any | None = None,
    ):
        self.database = database
        self.registry = registry
        self.memory = memory
        self.settings = settings
        self.terminal = terminal
        self.gateway = gateway
        self.diagnostics = diagnostics
        self.self_audit = self_audit
        self.orchestrator = orchestrator
        self.self_engineering = self_engineering

    def handles(self, intent: dict[str, Any]) -> bool:
        if not bool(intent.get("autonomous")):
            return False
        intent_id = str(intent.get("id"))
        if intent_id in _READONLY_REPORT_INTENTS:
            normalized = str(intent.get("normalized") or "")
            if any(cue in normalized for cue in _DEVICE_ACTION_CLAUSES):
                return False
        if intent_id in {
            "native_termux_access",
            "terminal_inspection",
            "device.inspect",
            "device.diagnose",
            "device.optimize",
            "device.capabilities",
            "terminal.profile.optimize",
            "terminal.profile.audit",
            "terminal.profile.apply",
            "project.audit",
            "self.engineering",
            "self.access",
            "memory.recall",
        }:
            return True
        if intent_id not in {
            "filesystem.create",
            "filesystem.read",
            "filesystem.write",
            "filesystem.edit",
            "filesystem.delete",
            "shell.execute",
            "python.execute",
            "git.inspect",
            "git.modify",
            "code.modify",
        }:
            return False
        normalized = str(intent.get("normalized") or "")
        markers = ("پوشه", "فایل", "python", "پایتون", "git", "گیت", "پاکسازی", "acceptance", "چندکاره")
        hits = sum(1 for marker in markers if marker in normalized.lower())
        return hits >= 2

    async def run(self, mission_id: str, intent: dict[str, Any]) -> AutopilotResult:
        intent_id = str(intent.get("id"))
        if intent_id in {"device.inspect", "device.diagnose"}:
            return await self._device_report(intent, diagnose=intent_id == "device.diagnose")
        if intent_id == "device.capabilities":
            return await self._device_report(intent, diagnose=intent_id == "device.diagnose")
        if intent_id == "device.optimize":
            return await self._optimize(intent)
        if intent_id in {"native_termux_access", "terminal_inspection"}:
            return await self._native_termux_access(intent)
        if intent_id == "terminal.profile.optimize":
            return await self._terminal_optimize(intent)
        if intent_id in {"terminal.profile.audit", "terminal.profile.apply"}:
            return await self._terminal(intent)
        if intent_id in {
            "filesystem.create",
            "filesystem.read",
            "filesystem.write",
            "filesystem.edit",
            "filesystem.delete",
            "shell.execute",
            "python.execute",
            "git.inspect",
            "git.modify",
            "code.modify",
        }:
            return await self._workspace_operation(intent)
        if intent_id == "project.audit":
            return await self._project()
        if intent_id == "self.engineering":
            return await self._self_engineering(intent)
        if intent_id == "self.access":
            return await self._self_access(intent)
        if intent_id == "memory.recall":
            return self._memory(intent)
        if intent_id == "memory.save":
            return await self._memory_save(intent)
        if intent_id == "memory.update":
            return await self._memory_update(intent)
        if intent_id == "memory.delete":
            return await self._memory_delete(intent)
        return AutopilotResult(
            status="unsupported",
            report="این نیت نیازمند اجرای خودکار نیست.",
        )

    async def after_approval(
        self, mission_id: str, intent: dict[str, Any]
    ) -> AutopilotResult:
        """Verify an approved change and produce the final grounded report."""

        intent_id = str(intent.get("id"))
        if intent_id in {"device.optimize", "device.diagnose"}:
            try:
                record, detail = await asyncio.to_thread(
                    self.registry.check, "shizuku.doze.whitelist"
                )
            except Exception:
                return AutopilotResult(
                    status="failed",
                    report=(
                        "تأیید شما اجرا شد، اما راستی‌آزمایی فهرست Doze ممکن نشد؛ "
                        "نتیجه تأیید نمی‌شود و هیچ موفقیتی ادعا نمی‌شود."
                    ),
                    data={"intent": intent_id, "verified": False, "mutation_executed": True},
                )
            state = str((record or {}).get("state", "UNKNOWN"))
            missing = list((detail or {}).get("missing") or [])
            verified = state == "AVAILABLE" and not missing
            lines = [
                "تأیید شما اعمال شد و فهرست Doze دوباره با شواهد واقعی بررسی شد.",
                "",
                f"- وضعیت نهایی: {_STATUS_LABELS.get(state, state)}",
            ]
            if missing:
                lines.append(f"- بسته‌های باقی‌مانده: {', '.join(missing)}")
            if not verified:
                lines.extend(
                    ["", "نتیجهٔ نهایی تأیید نشد؛ هیچ موفقیتی ادعا نمی‌شود."]
                )
            return AutopilotResult(
                status="completed" if verified else "failed",
                report="\n".join(lines),
                data={
                    "intent": intent_id,
                    "verified": verified,
                    "state": state,
                    "missing": missing,
                    "mutation_executed": True,
                },
            )
        if intent_id in {
            "filesystem.create",
            "filesystem.read",
            "filesystem.write",
            "filesystem.edit",
            "filesystem.delete",
            "shell.execute",
            "python.execute",
            "git.inspect",
            "git.modify",
            "code.modify",
        }:
            test_dir = "xgpt-agent-acceptance-test"
            tool_rows = [
                row
                for row in self.database.list_messages(mission_id)
                if row["role"] == "tool"
            ]
            payload: dict[str, Any] = {}
            if tool_rows:
                try:
                    parsed = json.loads(tool_rows[-1]["content"])
                except ValueError:
                    parsed = {}
                if isinstance(parsed, dict):
                    payload = parsed
            outcome = payload.get("result") if isinstance(payload, dict) else None
            outcome = outcome if isinstance(outcome, dict) else {}
            stdout = str(outcome.get("stdout") or "")
            exit_code = outcome.get("exit_code")
            executed = payload.get("status") == "executed"
            acceptance_ok = (
                "XGPT acceptance test" in stdout
                and " - edited" in stdout
                and "ACCEPTANCE_DONE" in stdout
                and exit_code == 0
            )
            # Independently confirm cleanup with a real probe instead of
            # assuming the previous approval succeeded.
            cleanup_ok = True
            try:
                probe = await asyncio.to_thread(
                    self.gateway.execute,
                    "termux.shell.exec",
                    {"command": f"ls {test_dir}"},
                    actor="core",
                )
                if isinstance(probe, dict):
                    cleanup_ok = int(probe.get("exit_code", 1)) != 0
            except Exception:
                cleanup_ok = False
            verified = bool(executed and acceptance_ok and cleanup_ok)
            if verified:
                return AutopilotResult(
                    status="completed",
                    report=(
                        "تأیید شما اجرا شد و خروجی واقعی دستور، مراحل آزمون فضای "
                        "کاری (ایجاد، خواندن، ویرایش، اجرای Python، git status و "
                        "پاک‌سازی) را تأیید کرد."
                    ),
                    data={
                        "intent": intent_id,
                        "verified": True,
                        "mutation_executed": True,
                        "exit_code": exit_code,
                        "acceptance_done": True,
                    },
                )
            reasons: list[str] = []
            if not executed:
                reasons.append("اجرای ابزار در شواهد تأیید نشد")
            elif exit_code != 0:
                reasons.append(f"کد خروج {exit_code}")
            if not acceptance_ok:
                reasons.append("نشانگر ACCEPTANCE_DONE در خروجی نبود")
            if not cleanup_ok:
                reasons.append("پاک‌سازی پوشهٔ آزمون تأیید نشد")
            return AutopilotResult(
                status="failed",
                report="نتیجهٔ نهایی تأیید نشد: "
                + "؛ ".join(reasons)
                + ". هیچ موفقیتی ادعا نمی‌شود.",
                data={
                    "intent": intent_id,
                    "verified": False,
                    "mutation_executed": True,
                },
            )
        if intent_id == "terminal.profile.optimize":
            try:
                evidence = await asyncio.to_thread(self.terminal.verify_optimization)
            except Exception:
                return AutopilotResult(
                    status="failed",
                    report=(
                        "تأیید اجرا شد،اما راستیآزمایی نهایی پروفایل ممکن نشد؛ "
                        "هیچ موفقیتی ادعا نمیشود."
                    ),
                    data={"intent": intent_id, "verified": False, "mutation_executed": True},
                )
            verified = bool(evidence.get("verified"))
            prompt = _clip_text(str(evidence.get("prompt") or "—"), 240)
            fastfetch = ", ".join(
                str(item) for item in (evidence.get("rc_fastfetch_lines") or [])
            ) or "هیچ"
            lines = [
                "تأیید شما اجرا شد و پروفایل فعال دوباره با شواهد زنده آزمون شد.",
                "",
                f"- پروفایل: {evidence.get('profile') or 'نامشخص'}",
                f"- محافظ Starship در پروفایل: {'وجود دارد' if evidence.get('starship_guard') else 'وجود ندارد'}",
                f"- تابع precmd مخصوص Starship: {'فعال' if evidence.get('starship_precmd') else 'غیرفعال'}",
                f"- پرامپت واقعی: {prompt}",
                f"- اعتبار نحوی پروفایل: {'سالم' if evidence.get('profile_syntax_ok') else 'نامعتبر'}",
                f"- اعتبار نحوی rc: {'سالم' if evidence.get('rc_syntax_ok') else 'نامعتبر'}",
                f"- مراجع fastfetch در rc: {fastfetch} (فقط شواهد؛ توابع کمکی تغییر نکردند)",
                f"- زمان راهاندازی: {evidence.get('startup_ms', 'نامشخص')} میلیثانیه",
            ]
            if not verified:
                lines.extend(
                    ["", "راستیآزمایی نهایی ناموفق بود؛ هیچ بهبودی تأیید نمیشود."]
                )
            return AutopilotResult(
                status="completed" if verified else "failed",
                report="\n".join(lines),
                data={
                    "intent": intent_id,
                    "verified": verified,
                    "mutation_executed": True,
                    "evidence": evidence,
                },
            )
        if intent_id in {"terminal.profile.audit", "terminal.profile.apply"}:
            audit = await asyncio.to_thread(self.terminal.audit)
            state = audit.get("profile") or {}
            profile = state.get("active")
            rc = state.get("rc")
            requested = (intent.get("entities") or {}).get("profiles") or []
            expected = requested[0] if requested else None
            broken = [item["path"] for item in audit["configs"] if item["syntax_ok"] is False]
            applied = bool(profile) and state.get("verified") and not broken and (
                expected is None or profile == expected
            )
            if applied:
                lines = [
                    "پروفایل ترمینال با تأیید شما اعمال و دوباره آزمون شد.",
                    "",
                    f"- پروفایل فعال: {profile}",
                    f"- فایل rc: {rc or 'نامشخص'}",
                    "- اعتبار نحوی: سالم",
                    f"- زمان راه‌اندازی: {audit['startup_ms'] if audit['startup_ms'] is not None else 'نامشخص'} میلی‌ثانیه",
                    f"- پشتیبان: {state.get('backup') or '—'}",
                ]
                return AutopilotResult(
                    status="completed",
                    report="\n".join(lines),
                    data={"intent": intent_id, "audit": audit, "verified": True},
                )
            lines = [
                "تغییر تأییدشده اعمال نشد یا پس از اعمال تأیید نشد؛ هیچ تغییری پذیرفته نشده است.",
                "",
                f"- پروفایل درخواستی: {expected or 'نامشخص'}",
                f"- پروفایل فعال فعلی: {profile or 'هیچ'}",
                f"- اعتبار نحوی: {'سالم' if not broken else 'خطا در ' + ', '.join(broken)}",
                f"- فایل rc: {rc or 'نامشخص'}",
                f"- پشتیبان: {state.get('backup') or '—'}",
            ]
            return AutopilotResult(
                status="failed",
                report="\n".join(lines),
                data={"intent": intent_id, "audit": audit, "verified": False},
            )
        return AutopilotResult(
            status="completed",
            report="عملیات تأییدشده اجرا شد. برای گزارش کامل، یک بررسی تازه درخواست کنید.",
            data={"intent": intent_id},
        )

    # --------------------------------------------------------------- device
    async def _device_report(
        self, intent: dict[str, Any], *, diagnose: bool
    ) -> AutopilotResult:
        check = (
            self.registry.check_all_termux
            if intent.get("id") == "device.capabilities"
            else self.registry.check_inspection
        )
        results = await asyncio.to_thread(check)
        failing = [item for item in results if item["capability"]["state"] != "AVAILABLE"]
        repaired: list[dict[str, Any]] = []
        repair_requested = bool(intent.get("entities", {}).get("repair_requested"))
        # Diagnosis is deliberately read-only. A repair request is reported as a
        # proposal; the actual mutation must go through ExecutionGateway with a
        # one-time approval (see Autopilot._optimize and the typed action).
        root_cause = self._root_cause(failing) if diagnose else None
        if self.orchestrator is not None:
            report = self.orchestrator.inspection_report(
                results, repaired=repaired, repair_requested=repair_requested
            )
            verified = self.orchestrator.verify_device_check(results)
        else:
            report = "\n".join(
                f"- {item['capability']['id']}: {item['capability']['state']}"
                for item in results
            )
            verified = bool(results)
        if root_cause:
            report += "\n\n**علت ریشه‌ای:**\n" + root_cause
        data = {
            "intent": intent.get("id"),
            "checked": [
                {
                    "id": item["capability"]["id"],
                    "state": item["capability"]["state"],
                    "reason": item["capability"].get("failure_reason"),
                }
                for item in results
            ],
            "repaired": repaired,
            "root_cause": root_cause,
            "verified": verified,
            "mutation_executed": False,
        }
        return AutopilotResult(status="completed", report=report, data=data)

    @staticmethod
    def _root_cause(failing: list[dict[str, Any]]) -> str | None:
        if not failing:
            return None
        states = {item["capability"]["id"]: item["capability"] for item in failing}
        shizuku = states.get("termux.shizuku")
        if shizuku is not None:
            state = shizuku["state"]
            if state == "BLOCKED_BY_SYSTEM":
                return (
                    "سرور Shizuku در حال اجرا نیست یا MIUI/HyperOS اتصال پس‌زمینه را "
                    "محدود کرده است. Android اجازه نمی‌دهد XGPT خودش سرور را روشن کند؛ "
                    "اپ Shizuku را باز کنید، Start را بزنید و برای Termux و Shizuku "
                    "«بدون محدودیت» و Autostart را فعال کنید."
                )
            if state == "DISCONNECTED":
                return "پل rish پاسخ می‌دهد اما مجوز shell ندارد؛ در اپ Shizuku دسترسی Termux را تأیید کنید."
            if state == "NOT_INSTALLED":
                return "بستهٔ rish یا اپ Shizuku پیدا نشد؛ Shizuku را نصب و rish را در $PREFIX/bin قرار دهید."
        api_failures = [item for key, item in states.items() if key.startswith("termux_api.")]
        if api_failures and "termux.shizuku" not in states:
            return (
                "پل سوکت Termux:API در دسترس نیست، اما مسیر جایگزین Shizuku برای داده‌های "
                "فقط‌خواندنی کار می‌کند. تفاوت SELinux بین Termux و Termux:API علت رایج است."
            )
        return "چند کاوشگر مستقل شکست خوردند؛ جزئیات فنی هر مورد در فهرست بالا آمده است."

    # ------------------------------------------------------------- optimize
    async def _optimize(self, intent: dict[str, Any]) -> AutopilotResult:
        """Plan a Doze change and request approval; never mutate directly.

        The previous implementation called ``shizuku.whitelist_packages`` here,
        bypassing ExecutionGateway and the one-time approval contract. This
        method now only collects read-only evidence and, when a change is
        needed, asks the gateway to create the approval.
        """

        try:
            record, detail = await asyncio.to_thread(
                self.registry.check, "shizuku.doze.whitelist"
            )
        except Exception as error:
            return AutopilotResult(
                status="failed",
                report=(
                    "برنامهٔ بهینه‌سازی ساخته نشد؛ کاوشگر Shizuku با خطا متوقف شد. "
                    "هیچ تنظیمی تغییر نکرد."
                ),
                data={
                    "intent": intent.get("id"),
                    "verified": False,
                    "error": error.__class__.__name__,
                    "mutation_executed": False,
                },
            )
        state = str((record or {}).get("state", "UNKNOWN"))
        missing = list((detail or {}).get("missing") or [])
        lines = [
            "برنامهٔ بهینه‌سازی پایداری دستگاه آماده شد؛ هیچ تنظیمی بدون تأیید شما تغییر نکرد.",
            "",
            f"- وضعیت فهرست Doze: {_STATUS_LABELS.get(state, state)}",
        ]
        if missing:
            lines.append(f"- بسته‌های خارج از فهرست: {', '.join(missing)}")
        else:
            lines.append("- بسته‌های حیاتی در فهرست Doze هستند.")
        data = {
            "intent": intent.get("id"),
            "verified": state in _STATUS_LABELS,
            "state": state,
            "missing": missing,
            "mutation_executed": False,
        }
        if state == "AVAILABLE" and not missing:
            lines.extend(["", "اقدامی لازم نیست؛ هیچ تغییری اجرا نشد."])
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        # Only a successful read that proves specific packages are missing may
        # lead to a proposal. A timeout, a disconnected bridge, or an unknown
        # state must never fall back to an unapproved mutation.
        if state != "PERMISSION_REQUIRED":
            lines.extend(
                ["", "وضعیت پل Shizuku قابل تأیید نیست؛ هیچ تغییری اجرا نشد."]
            )
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        if self.gateway is None:
            lines.extend(
                ["", "درگاه اجرای تایپ‌شده در دسترس نیست؛ هیچ تغییری اجرا نشد."]
            )
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        try:
            approval_id = self.gateway.request_approval(
                "shizuku.doze.whitelist", {}, actor="core"
            )
        except (PolicyDenied, ValueError) as error:
            lines.extend(
                ["", f"درخواست تأیید ممکن نشد: {error}", "هیچ تغییری اجرا نشد."]
            )
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        lines.extend(
            [
                "",
                "برای معاف کردن بسته‌ها از Doze یک تأیید تک‌مصرف ساخته شد؛ "
                "تا تأیید شما هیچ تغییری اجرا نمی‌شود.",
            ]
        )
        pending = {
            "approval_id": approval_id,
            "action_id": "shizuku.doze.whitelist",
            "params": {},
            "call_id": f"autopilot-{approval_id[:8]}",
            "source": "autopilot",
        }
        return AutopilotResult(
            status="awaiting_approval",
            report="\n".join(lines),
            data={**data, "approval_required": True},
            pending=pending,
        )

    # ------------------------------------------------------------- terminal
    async def _terminal_optimize(self, intent: dict[str, Any]) -> AutopilotResult:
        """Plan a prompt-renderer fix from real evidence and ask for approval."""
        audit = await asyncio.to_thread(self.terminal.audit)
        profile = (audit.get("profile") or {}).get("active")
        broken = [item for item in audit["configs"] if item["syntax_ok"] is False]
        lines = [
            "محیط ترمینال بهصورت واقعی بررسی شد؛ پیش از تأیید هیچ تغییری اجرا نشد.",
            "",
            f"- پروفایل فعال: {profile or 'هیچ'}",
            f"- Starship: {'نصب است' if audit['tools']['starship']['installed'] else 'نصب نیست'}",
            f"- خطای نحوی پیکربندی: {'ندارد' if not broken else ', '.join(item['path'] for item in broken)}",
        ]
        guarded = False
        if profile:
            profile_file = self.terminal.profiles_dir() / f"{profile}.zsh"
            if profile_file.is_file():
                guarded = "prompt_starship_precmd" in profile_file.read_text(
                    encoding="utf-8", errors="replace"
                )
        lines.append(
            f"- محافظ پرامپت Starship در پروفایل: {'وجود دارد' if guarded else 'وجود ندارد'}"
        )
        data = {
            "intent": intent.get("id"),
            "profile": profile,
            "starship_guard": guarded,
            "verified": bool(profile) and guarded and not broken,
        }
        if not profile:
            lines.extend(["", "هیچ پروفایل فعالی وجود ندارد؛ کاری اجرا نشد."])
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        force = bool((intent.get("entities") or {}).get("force_optimize"))
        if data["verified"] and not force:
            lines.extend(
                ["", "پروفایل از پیش دارای محافظ Starship است؛ تغییری لازم نیست."]
            )
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        if force and data["verified"]:
            lines.append(
                "درخواست بازتولید اجباری است؛ پروفایل دوباره با همان محافظ بازتولید میشود."
            )
        lines.extend(
            [
                "",
                "پروفایل فعال پرامپت Starship را بازنویسی میکند. بازتولید پروفایل "
                "با محافظ Starship نیازمند تأیید تکمصرف است.",
            ]
        )
        if self.gateway is None or "terminal.profile.optimize" not in self.gateway.actions:
            lines.append("درگاه اجرای تایپشده در دسترس نیست؛ هیچ تغییری اجرا نشد.")
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        try:
            approval_id = self.gateway.request_approval(
                "terminal.profile.optimize", {}, actor="core"
            )
        except (PolicyDenied, ValueError) as exc:
            lines.append(f"درخواست تأیید ممکن نشد: {exc}")
            return AutopilotResult(status="completed", report="\n".join(lines), data=data)
        lines.append("تا تأیید شما هیچ فایلی تغییر نخواهد کرد.")
        pending = {
            "approval_id": approval_id,
            "action_id": "terminal.profile.optimize",
            "params": {},
            "call_id": f"autopilot-{approval_id[:8]}",
            "source": "autopilot",
        }
        return AutopilotResult(
            status="awaiting_approval",
            report="\n".join(lines),
            data={**data, "approval_required": True},
            pending=pending,
        )

    async def _terminal(self, intent: dict[str, Any]) -> AutopilotResult:
        audit = await asyncio.to_thread(self.terminal.audit)
        entities = intent.get("entities", {}) or {}
        profiles = list(entities.get("profiles") or [])
        explicit_profile = bool(profiles) or bool(entities.get("terminal_profile_requested"))
        optimization = bool(entities.get("terminal_optimization_requested"))
        explicit_apply = bool(entities.get("repair_requested"))
        active = (audit.get("profile") or {}).get("active")
        broken = [item for item in audit["configs"] if item["syntax_ok"] is False]
        lines = [
            "محیط ترمینال به‌صورت واقعی بررسی شد.",
            "",
            f"- Shell: {audit['shell']['name']} ({audit['shell']['path']})",
            f"- نسخه: {audit['shell']['version'] or 'نامشخص'}",
            f"- Starship: {'نصب است' if audit['tools']['starship']['installed'] else 'نصب نیست'}",
            f"- Fastfetch: {'نصب است' if audit['tools']['fastfetch']['installed'] else 'نصب نیست'}",
            f"- زمان راه‌اندازی: {audit['startup_ms'] if audit['startup_ms'] is not None else 'نامشخص'} میلی‌ثانیه",
            f"- پروفایل فعال: {active or 'هیچ'}",
            f"- خطای نحوی پیکربندی: {'ندارد' if not broken else ', '.join(item['path'] for item in broken)}",
        ]

        profile = ""
        preview: dict[str, Any] | None = None
        if optimization and not explicit_profile and not explicit_apply:
            # Optimization is an inspection plus evidence-based findings; it
            # must not silently become a cyber / XGPT Pro Glass recommendation.
            lines.extend(["", "**بهبودهای ممکن بر اساس شواهد:**"])
            if audit["recommendations"]:
                lines.extend(f"- {item}" for item in audit["recommendations"])
            else:
                lines.append("- یافتهٔ قابلاعتماد دیگری برای پیشنهاد وجود ندارد.")
            lines.extend(
                [
                    "",
                    "هیچ پروفایلی بهطور خودکار انتخاب یا اعمال نشد. اگر پروفایل مشخصی "
                    "میخواهید، نام آن را بگویید؛ سپس با تأیید تکمصرف اعمال میشود.",
                ]
            )
        else:
            profile = profiles[0] if profiles else self._suggest_profile(audit)
            preview = self.terminal.preview(profile)
            lines.extend(
                [
                    "",
                    f"**پروفایل پیشنهادی:** {preview['title']} — {preview['description']}",
                    f"نمونهٔ پرامپت: `{preview['prompt_sample']}`",
                ]
            )
            if audit["recommendations"]:
                lines.extend(["", "**یافتهها:**"])
                lines.extend(f"- {item}" for item in audit["recommendations"])

        data = {
            "intent": intent.get("id"),
            "audit": audit,
            "suggested_profile": profile,
            "preview": preview,
            "optimization_requested": optimization,
            "profile_requested": explicit_profile,
        }
        already_active = bool(profile) and active == profile and (audit.get("profile") or {}).get("verified")
        if already_active:
            lines.extend(["", "این پروفایل از قبل فعال و تأیید شده است؛ تغییری لازم نیست."])
            return AutopilotResult(status="completed", report="\n".join(lines), data={**data, "verified": True})
        if not explicit_apply:
            lines.extend(
                [
                    "",
                    "برای اعمال، بگویید «اعمال کن» یا دکمهٔ تأیید را بزنید. اعمال پروفایل "
                    "یک تغییر پیکربندی است و طبق سیاست Core به تأیید تک‌مصرف نیاز دارد.",
                ]
            )
            return AutopilotResult(status="completed", report="\n".join(lines), data={**data, "verified": True})
        if self.gateway is None or "terminal.profile.apply" not in self.gateway.actions:
            lines.extend(["", "درگاه اجرای تایپ‌شده در دسترس نیست؛ هیچ تغییری اعمال نشد."])
            return AutopilotResult(status="completed", report="\n".join(lines), data={**data, "verified": False})
        try:
            approval_id = self.gateway.request_approval(
                "terminal.profile.apply", {"profile": profile}, actor="core"
            )
        except (PolicyDenied, ValueError) as exc:
            lines.extend(["", f"درخواست تأیید ممکن نشد: {exc}"])
            return AutopilotResult(status="completed", report="\n".join(lines), data={**data, "verified": False})
        lines.extend(
            [
                "",
                "برای اعمال این پروفایل، یک تأیید تک‌مصرف ساخته شد. با تأیید شما فایل rc "
                "با پشتیبان‌گیری تغییر می‌کند و سپس نحوی و راه‌اندازی دوباره آزمون می‌شود.",
            ]
        )
        pending = {
            "approval_id": approval_id,
            "action_id": "terminal.profile.apply",
            "params": {"profile": profile},
            "call_id": f"autopilot-{approval_id[:8]}",
            "source": "autopilot",
        }
        return AutopilotResult(
            status="awaiting_approval",
            report="\n".join(lines),
            data={**data, "verified": False, "approval_required": True},
            pending=pending,
        )

    @staticmethod
    def _suggest_profile(audit: dict[str, Any]) -> str:
        startup = audit.get("startup_ms")
        tools = audit.get("tools", {})
        if startup is not None and startup > 1500:
            return "minimal-pro"
        if tools.get("starship", {}).get("installed"):
            return "pro-glass"
        return "cyber"

    async def _workspace_operation(self, intent: dict[str, Any]) -> AutopilotResult:
        """Deterministic, approval-gated workspace acceptance run.

        The agent does not rely on model prose or model tool calls: it builds one
        composite, workspace-confined command, asks for a single approval, and
        verifies cleanup afterwards.  No file outside the shell workspace is
        touched.
        """

        if self.gateway is None or "termux.shell.exec" not in self.gateway.actions:
            return AutopilotResult(
                status="failed",
                report="درگاه اجرای تایپ‌شده در دسترس نیست؛ هیچ عملیاتی اجرا نشد.",
                data={"intent": intent.get("id"), "verified": False},
            )

        test_dir = "xgpt-agent-acceptance-test"
        command = (
            f"set -e\n"
            f"rm -rf {test_dir}\n"
            f"mkdir -p {test_dir}\n"
            f"printf 'XGPT acceptance test' > {test_dir}/hello.txt\n"
            f"echo '--- read ---'\n"
            f"cat {test_dir}/hello.txt\n"
            f"printf ' - edited' >> {test_dir}/hello.txt\n"
            f"echo '--- verify edit ---'\n"
            f"cat {test_dir}/hello.txt\n"
            f"cat > {test_dir}/check.py <<'PY'\n"
            f"import pathlib\n"
            f"print(pathlib.Path('hello.txt').read_text())\n"
            f"PY\n"
            f"echo '--- python ---'\n"
            f"python {test_dir}/check.py\n"
            f"echo '--- git status ---'\n"
            f"git status --short || true\n"
            f"echo '--- cleanup ---'\n"
            f"python -c \"import shutil; shutil.rmtree('{test_dir}', ignore_errors=True)\"\n"
            f"echo ACCEPTANCE_DONE\n"
        )

        lines = [
            "عملیات ترکیبی فضای کاری به صورت deterministic برنامه‌ریزی شد.",
            "",
            "مراحل:",
            "1. ساخت پوشهٔ آزمون",
            "2. ایجاد فایل",
            "3. خواندن و تأیید محتوا",
            "4. ویرایش فایل",
            "5. اجرای اسکریپت Python",
            "6. اجرای Git status",
            "7. پاک‌سازی فایل‌های آزمون",
            "",
            "اجرای این مراحل نیازمند یک تأیید تک‌مصرف است (فرمان shell).",
        ]

        try:
            approval_id = self.gateway.request_approval(
                "termux.shell.exec", {"command": command}, actor="core"
            )
        except (PolicyDenied, ValueError) as exc:
            return AutopilotResult(
                status="failed",
                report="\n".join(lines + ["", f"درخواست تأیید ممکن نشد: {exc}"]),
                data={"intent": intent.get("id"), "verified": False},
            )

        pending = {
            "approval_id": approval_id,
            "action_id": "termux.shell.exec",
            "params": {"command": command},
            "call_id": f"autopilot-{approval_id[:8]}",
            "source": "autopilot",
        }
        return AutopilotResult(
            status="awaiting_approval",
            report="\n".join(lines),
            data={
                "intent": intent.get("id"),
                "verified": False,
                "approval_required": True,
                "tool_evidence": [
                    {
                        "action_id": "termux.shell.exec",
                        "call_id": pending["call_id"],
                        "status": "awaiting_approval",
                    }
                ],
            },
            pending=pending,
        )

    async def _native_termux_access(self, intent: dict[str, Any]) -> AutopilotResult:
        if self.gateway is None or "termux.shell.exec" not in self.gateway.actions:
            return AutopilotResult(
                status="failed",
                report="درگاه اجرای تایپ‌شده در دسترس نیست؛ هیچ عملیاتی اجرا نشد.",
                data={"intent": intent.get("id"), "verified": False},
            )
        command = (
            "echo '=== مسیر فعلی XGPT در Termux - pwd از درگاه Core ==='; "
            "pwd; "
            "echo '=== هویت بومی Termux ==='; "
            "whoami; "
            "uname -a; "
            "which zsh || true; "
            "which opencode || true; "
            "echo '=== done ==='"
        )
        # A real gateway execution must leave a canonical tool trail. The
        # evidence engine only trusts Core-written tool_call/tool_result events,
        # so the autopilot records the same call_id here and lets MissionManager
        # emit those events from this compact descriptor.
        call_id = f"autopilot-{uuid.uuid4().hex[:12]}"
        try:
            result = await asyncio.to_thread(
                self.gateway.execute,
                "termux.shell.exec",
                {"command": command},
                actor="core",
            )
        except Exception as exc:
            return AutopilotResult(
                status="failed",
                report=f"اجرای تشخیصی Termux ناموفق بود: {exc}",
                data={
                    "intent": intent.get("id"),
                    "verified": False,
                    "tool_evidence": [
                        {
                            "action_id": "termux.shell.exec",
                            "call_id": call_id,
                            "status": "failed",
                        }
                    ],
                },
            )
        exit_code = result.get("exit_code") if isinstance(result, dict) else getattr(result, "exit_code", None)
        stdout = result.get("stdout", "") if isinstance(result, dict) else getattr(result, "stdout", "")
        stderr = result.get("stderr", "") if isinstance(result, dict) else getattr(result, "stderr", "")
        if exit_code not in (0, None):
            return AutopilotResult(
                status="failed",
                report=f"اجرای تشخیصی Termux ناموفق بود (exit={exit_code}).\n{stderr}",
                data={
                    "intent": intent.get("id"),
                    "verified": False,
                    "exit_code": exit_code,
                    "tool_evidence": [
                        {
                            "action_id": "termux.shell.exec",
                            "call_id": call_id,
                            "status": "failed",
                            "exit_code": exit_code,
                        }
                    ],
                },
            )
        report = "XGPT به صورت واقعی داخل Termux بومی اجرا شد و شواهد جمع‌آوری شد.\n\n" + str(stdout)[:4000]
        if stderr:
            report += "\n\nstderr:\n" + str(stderr)[:1000]
        return AutopilotResult(
            status="completed",
            report=report,
            data={
                "intent": intent.get("id"),
                "verified": True,
                "exit_code": exit_code,
                "tool_evidence": [
                    {
                        "action_id": "termux.shell.exec",
                        "call_id": call_id,
                        "status": "executed",
                        "exit_code": exit_code,
                    }
                ],
            },
        )

    # ------------------------------------------------------------ self access
    async def _self_access(self, intent: dict[str, Any]) -> AutopilotResult:
        """Read-only introspection of XGPT's own runtime and project access."""

        if self.self_engineering is None:
            return AutopilotResult(
                status="completed",
                report="موتور تشخیص دسترسی در این Runtime ثبت نشده است؛ هیچ عملیاتی اجرا نشد.",
                data={"intent": intent.get("id"), "verified": False},
            )
        report = await asyncio.to_thread(self.self_engineering.self_access_report)
        labels = {
            "native_termux": "تشخیص بومی Termux",
            "project_root": "ریشهٔ پروژه",
            "workspace_root": "ریشهٔ Workspace",
            "repository_read": "دسترسی خواندن مخزن",
            "repository_write": "دسترسی نوشتن مخزن",
            "shell_action_registration": "ثبت اقدام shell",
            "shell_action_enablement": "فعال بودن اقدام shell",
            "shell_execution_verification": "تأیید اجرای shell",
            "device_capabilities": "قابلیتهای دستگاه",
        }
        lines = [
            "گزارش دسترسی واقعی XGPT بر اساس شواهد زندهٔ فرآیند و درگاه Core:",
            "",
        ]
        for key, label in labels.items():
            field = report.get(key, {})
            state = field.get("state", "UNKNOWN")
            lines.append(f"- {label}: {state}")
            value = field.get("value")
            if value:
                lines.append(f"  مسیر: {_clip_text(str(value), 220)}")
            if key == "device_capabilities" and field.get("counts"):
                counts = field["counts"]
                summary = ", ".join(
                    f"{name}={count}" for name, count in sorted(counts.items())
                )
                lines.append(f"  شمارش: {summary}")
            for evidence in field.get("evidence", [])[:2]:
                lines.append(f"  شاهد: {_clip_text(str(evidence), 180)}")
        process = report.get("process", {})
        lines.extend(
            [
                "",
                f"فرآیند XGPT: PID={process.get('pid')} · cwd={_clip_text(str(process.get('cwd') or ''), 160)}",
            ]
        )
        identity = report.get("identity", {})
        for key, label in (
            ("canonical_repository", "ریشهٔ مخزن"),
            ("workspace_root", "ریشهٔ Workspace"),
            ("shell_workspace", "فضای کار shell"),
            ("git", "اطلاعات Git"),
        ):
            item = identity.get(key, {})
            state = item.get("state", "UNKNOWN")
            value = item.get("value") or item.get("head") or item.get("branch") or ""
            if value:
                lines.append(f"- {label}: {state} · {_clip_text(str(value), 160)}")
            else:
                lines.append(f"- {label}: {state}")
        lines.extend(
            [
                "",
                "هیچ تغییر فایلی، پروفایل ترمینال، تأییدیهای مربوط به ظاهر یا فرمان shell اجرا نشد.",
            ]
        )
        return AutopilotResult(
            status="completed",
            report="\n".join(lines),
            data={
                "intent": intent.get("id"),
                "verified": True,
                "mutation_executed": False,
                "states": {
                    key: value.get("state", "UNKNOWN")
                    for key, value in report.items()
                    if isinstance(value, dict) and "state" in value
                },
            },
        )

    # ------------------------------------------------------- self engineering
    async def _self_engineering(self, intent: dict[str, Any]) -> AutopilotResult:
        """Read-only self-analysis using the canonical evidence engine."""

        if self.self_engineering is None:
            return AutopilotResult(
                status="completed",
                report="موتور مهندسی خودسازمانده در این Runtime ثبت نشده است؛ هیچ عملیاتی اجرا نشد.",
                data={"intent": intent.get("id"), "verified": False},
            )
        request = str(intent.get("normalized") or intent.get("title") or "")
        result = await asyncio.to_thread(self.self_engineering.answer, request)
        answer = result.get("answer", {})
        items = answer.get("items", [])
        lines = [str(answer.get("summary") or "تحلیل مهندسی انجام شد."), ""]
        for index, item in enumerate(items[:8], 1):
            if not isinstance(item, dict):
                continue
            title = item.get("title") or item.get("pattern") or item.get("what")
            detail = item.get("impact") or item.get("expected_benefit") or item.get("measurement")
            if title:
                lines.append(f"{index}. {_clip_text(str(title), 160)}")
            if detail:
                lines.append(f"   {_clip_text(str(detail), 220)}")
        evidence = answer.get("evidence_ids", [])
        if evidence:
            lines.extend(["", "شواهد:", *[f"- {_clip_text(str(value), 160)}" for value in evidence[:5]]])
        lines.extend(
            [
                "",
                "این تحلیل فقطخواندنی است و هیچ فرمان shell یا تغییر کدی اجرا نکرد.",
            ]
        )
        return AutopilotResult(
            status="completed",
            report="\n".join(lines),
            data={
                "intent": intent.get("id"),
                "focus": result.get("focus"),
                "verified": True,
                "mutation_executed": False,
                "item_count": len(items),
            },
        )

    # -------------------------------------------------------------- project
    async def _project(self) -> AutopilotResult:
        audit: dict[str, Any] | None = None
        if self.self_audit is not None:
            # One fresh pass feeds both the check list and the root-cause view.
            audit = await asyncio.to_thread(self.self_audit.report, fresh=True)
            report = audit["evidence"]["diagnostics"]
        elif self.diagnostics is not None:
            report = await asyncio.to_thread(self.diagnostics.run)
        else:
            return AutopilotResult(
                status="completed",
                report="ماژول تشخیص بک‌اند در این Runtime ثبت نشده است.",
                data={"verified": False},
            )
        tools = tool_registry(self.gateway) if self.gateway is not None else []
        lines = [
            f"ممیزی سلامت پروژه انجام شد: {report['state']} "
            f"({report['counts']['ok']} سالم، {report['counts']['warning']} هشدار، "
            f"{report['counts']['error']} خطا).",
            "",
        ]
        for check in report["checks"]:
            if check["status"] in {"warning", "error"}:
                lines.append(f"- {check['title']}: {check['detail']}")
        if not any(check["status"] in {"warning", "error"} for check in report["checks"]):
            lines.append("- هیچ هشدار یا خطایی در تشخیص‌های بک‌اند یافت نشد.")
        if audit is not None:
            lines.extend(["", "## خودآزمایی مبتنی بر شاهد"])
            lines.append(
                f"وضعیت {audit['state']} با امتیاز {audit['health_score']} و "
                f"{audit['counts']['diagnoses']} یافته."
            )
            for diagnosis in audit["diagnoses"][:5]:
                lines.append(
                    f"- [{_SEVERITY_FA[diagnosis['severity']]}] {diagnosis['title']} — "
                    f"علت: {diagnosis['cause']}"
                )
            if audit["upgrade_plan"]:
                lines.extend(["", "## نقشهٔ ارتقا"])
                for step in audit["upgrade_plan"][:5]:
                    mode = "خودکار" if step["automatic"] else "نیازمند تأیید"
                    lines.append(
                        f"- ({_RISK_FA[step['risk']]} · {mode}) {step['title']} — {step['detail']}"
                    )
        lines.extend(
            [
                "",
                f"ابزارهای تایپ‌شدهٔ ثبت‌شده: {len(tools)}",
                "برای اجرای تست‌ها از ابزار workspace.test.run با تأیید شما استفاده می‌شود.",
            ]
        )
        data: dict[str, Any] = {
            "intent": "project.audit",
            "diagnostics": report,
            "tools": tools,
            "verified": True,
        }
        if audit is not None:
            data["self_audit"] = {
                "state": audit["state"],
                "health_score": audit["health_score"],
                "counts": audit["counts"],
                "plan": [
                    {
                        "title": step["title"],
                        "risk": step["risk"],
                        "automatic": step["automatic"],
                    }
                    for step in audit["upgrade_plan"]
                ],
            }
        return AutopilotResult(status="completed", report="\n".join(lines), data=data)

    # --------------------------------------------------------------- memory
    async def _memory_save(self, intent: dict[str, Any]) -> AutopilotResult:
        text = str(intent.get("normalized") or intent.get("text") or "")
        title = text[:80] if text else "حافظهٔ جدید"
        content = text
        category = "preference" if any(w in text for w in ("ترجیح", "دوست", "زبان")) else "note"
        # duplicate check
        try:
            dupes = self.memory.find_duplicates(title, content, [], threshold=0.7)
        except Exception:
            dupes = []
        if dupes:
            cand = dupes[0]
            return AutopilotResult(
                status="completed",
                report=(
                    "حافظهٔ مشابهی قبلاً ذخیره شده است. "
                    f"عنوان: «{cand.get('title')}» (شباهت: {cand.get('similarity')}). "
                    "آیا می‌خواهید آن را به‌روزرسانی کنم یا یک حافظهٔ مجزا بسازم؟"
                ),
                data={"intent": "memory.save", "duplicate": cand, "verified": True, "mutation_executed": False},
            )
        if self.gateway is None or "memory.save" not in (self.gateway.actions or {}):
            return AutopilotResult(
                status="completed",
                report="درگاه حافظه در دسترس نیست؛ هیچ حافظه‌ای ذخیره نشد.",
                data={"intent": "memory.save", "verified": False, "mutation_executed": False},
            )
        try:
            approval_id = self.gateway.request_approval(
                "memory.save",
                {"category": category, "title": title, "content": content, "tags": [], "confidence": 0.8, "kind": "user"},
                actor="core",
            )
        except (PolicyDenied, ValueError) as error:
            return AutopilotResult(
                status="completed",
                report=f"درخواست تأیید ممکن نشد: {error}",
                data={"intent": "memory.save", "verified": False, "mutation_executed": False},
            )
        pending = {
            "approval_id": approval_id,
            "action_id": "memory.save",
            "params": {"category": category, "title": title, "content": content, "tags": [], "confidence": 0.8, "kind": "user"},
            "call_id": f"autopilot-{approval_id[:8]}",
            "source": "autopilot",
        }
        return AutopilotResult(
            status="awaiting_approval",
            report="پیشنهاد ذخیرهٔ حافظه آماده شد؛ تا تأیید شما هیچ چیزی ذخیره نمی‌شود.",
            data={"intent": "memory.save", "verified": True, "mutation_executed": False, "approval_required": True},
            pending=pending,
        )

    async def _memory_update(self, intent: dict[str, Any]) -> AutopilotResult:
        text = str(intent.get("normalized") or "")
        # find best active memory by scoring
        items = self.memory.search("", limit=50)
        active = [it for it in items if it.get("state", "active") == "active"]
        if not active:
            return AutopilotResult(
                status="completed",
                report="حافظهٔ فعالی برای به‌روزرسانی یافت نشد.",
                data={"intent": "memory.update", "verified": True, "mutation_executed": False},
            )
        # pick best match by similarity to text
        best = None
        best_score = -1.0
        for it in active:
            score = self.memory._similarity(it.get("title", ""), it.get("content", ""), it.get("tags", []), {"title": text, "content": text, "tags": []})
            # reuse similarity differently: simple token overlap
            qtokens = set(self.memory._tokenize(text))
            itokens = set(self.memory._tokenize(it.get("title", "") + " " + it.get("content", "")))
            score = len(qtokens & itokens) / max(1, len(qtokens))
            if score > best_score:
                best_score = score
                best = it
        if best is None or best_score < 0.2:
            return AutopilotResult(
                status="completed",
                report="حافظهٔ مرتبطی برای به‌روزرسانی یافت نشد. لطفاً دقیق‌تر بگویید.",
                data={"intent": "memory.update", "verified": True, "mutation_executed": False},
            )
        if self.gateway is None or "memory.update" not in (self.gateway.actions or {}):
            return AutopilotResult(
                status="completed",
                report="درگاه حافظه در دسترس نیست.",
                data={"intent": "memory.update", "verified": False, "mutation_executed": False},
            )
        try:
            approval_id = self.gateway.request_approval(
                "memory.update",
                {"memory_id": best["id"], "patch": {"content": text, "title": best["title"]}},
                actor="core",
            )
        except (PolicyDenied, ValueError) as error:
            return AutopilotResult(
                status="completed",
                report=f"درخواست تأیید ممکن نشد: {error}",
                data={"intent": "memory.update", "verified": False, "mutation_executed": False},
            )
        pending = {
            "approval_id": approval_id,
            "action_id": "memory.update",
            "params": {"memory_id": best["id"], "patch": {"content": text, "title": best["title"]}},
            "call_id": f"autopilot-{approval_id[:8]}",
            "source": "autopilot",
        }
        return AutopilotResult(
            status="awaiting_approval",
            report=f"پیشنهاد به‌روزرسانی حافظهٔ «{best['title']}» آماده شد.",
            data={"intent": "memory.update", "verified": True, "mutation_executed": False, "approval_required": True},
            pending=pending,
        )

    async def _memory_delete(self, intent: dict[str, Any]) -> AutopilotResult:
        text = str(intent.get("normalized") or "")
        scope_full = "scope" in (intent.get("entities") or {}) and intent["entities"].get("scope") == "full"
        if scope_full:
            return AutopilotResult(
                status="completed",
                report="حذف همهٔ حافظه‌ها نیازمند تأیید صریح و جداگانه است؛ لطفاً دقیقاً بگویید کدام حافظه.",
                data={"intent": "memory.delete", "verified": True, "mutation_executed": False},
            )
        items = self.memory.search("", limit=50)
        active = [it for it in items if it.get("state", "active") == "active"]
        if not active:
            return AutopilotResult(
                status="completed",
                report="حافظهٔ فعالی برای حذف یافت نشد.",
                data={"intent": "memory.delete", "verified": True, "mutation_executed": False},
            )
        # if query has content, find target; else ask
        if text and text not in ("حافظه ام رو پاک کن", "حافظه‌ام رو پاک کن"):
            qtokens = set(self.memory._tokenize(text))
            scored = []
            for it in active:
                itokens = set(self.memory._tokenize(it.get("title", "") + " " + it.get("content", "")))
                scored.append((len(qtokens & itokens), it))
            scored.sort(key=lambda x: x[0], reverse=True)
            if scored and scored[0][0] > 0:
                target = scored[0][1]
            else:
                target = None
        else:
            target = None
        if target is None:
            lines = ["کدام حافظه را باید فراموش کنم؟ حافظه‌های فعال:"]
            for it in active[:10]:
                lines.append(f"- {it['id'][:8]} — {it['title']}")
            return AutopilotResult(
                status="completed",
                report="\n".join(lines),
                data={"intent": "memory.delete", "verified": True, "mutation_executed": False},
            )
        if self.gateway is None or "memory.delete" not in (self.gateway.actions or {}):
            return AutopilotResult(
                status="completed",
                report="درگاه حافظه در دسترس نیست.",
                data={"intent": "memory.delete", "verified": False, "mutation_executed": False},
            )
        try:
            approval_id = self.gateway.request_approval(
                "memory.delete",
                {"memory_id": target["id"], "hard": False},
                actor="core",
            )
        except (PolicyDenied, ValueError) as error:
            return AutopilotResult(
                status="completed",
                report=f"درخواست تأیید ممکن نشد: {error}",
                data={"intent": "memory.delete", "verified": False, "mutation_executed": False},
            )
        pending = {
            "approval_id": approval_id,
            "action_id": "memory.delete",
            "params": {"memory_id": target["id"], "hard": False},
            "call_id": f"autopilot-{approval_id[:8]}",
            "source": "autopilot",
        }
        return AutopilotResult(
            status="awaiting_approval",
            report=f"پیشنهاد حذف حافظهٔ «{target['title']}» آماده شد.",
            data={"intent": "memory.delete", "verified": True, "mutation_executed": False, "approval_required": True},
            pending=pending,
        )

    # --------------------------------------------------------------- memory
    def _memory(self, intent: dict[str, Any]) -> AutopilotResult:
        query = str(intent.get("normalized") or "")
        items = self.memory.search(query, limit=8)
        if not items:
            return AutopilotResult(
                status="completed",
                report=(
                    "در حافظهٔ پایدار موردی مرتبط پیدا نشد. XGPT فقط چیزهایی را "
                    "به خاطر می‌سپارد که با تأیید شما ذخیره شده باشند."
                ),
                data={"intent": "memory.recall", "count": 0, "verified": True},
            )
        lines = [f"{len(items)} حافظهٔ مرتبط پیدا شد:", ""]
        for item in items:
            lines.append(
                f"- [{item['category']}] {item['title']} — {item['content'][:160]} "
                f"(منبع: {item['source']}، زمان: {item['created_at'][:10]})"
            )
        details = self.memory.retrieve_detailed(query, max_items=8)
        conflicts = details.get("conflicts") or []
        if conflicts:
            lines.extend(
                [
                    "",
                    f"{len(conflicts)} تضاد احتمالی بین حافظههای فعال یافت شد؛ "
                    "هیچکدام بهعنوان واقعیت تأییدشده پذیرفته نمیشود. لطفاً مشخص کنید کدام "
                    "معتبر است.",
                ]
            )
        return AutopilotResult(
            status="completed",
            report="\n".join(lines),
            data={
                "intent": "memory.recall",
                "items": items,
                "verified": True,
                "conflicts": conflicts,
                "retrieval": {
                    "ids": details["ids"],
                    "scores": details["scores"],
                    "context_chars": details["context_chars"],
                    "duration_ms": details["duration_ms"],
                },
            },
        )
