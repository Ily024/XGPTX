from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from xgpt_os.core.policy import ActionSpec, ExecutionGateway
from xgpt_os.device.shell import ShellService, classify_command
from xgpt_os.device.shizuku import ShizukuRishAdapter
from xgpt_os.device.termux import TermuxAPIAdapter
from xgpt_os.schemas import RiskLevel
from xgpt_os.security import issue_handoff_token

if TYPE_CHECKING:
    from xgpt_os.device.terminal_intel import TerminalIntelligence


def _validate_toast(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"message", "short"}):
        raise ValueError("Unexpected parameters for toast")
    message = params.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > 200:
        raise ValueError("message must be a non-empty string up to 200 characters")
    short = params.get("short", True)
    if not isinstance(short, bool):
        raise ValueError("short must be a boolean")
    return {"message": message.strip(), "short": short}


def _validate_vibrate(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"duration_ms", "force"}):
        raise ValueError("Unexpected parameters for vibrate")
    duration = params.get("duration_ms", 250)
    if isinstance(duration, bool) or not isinstance(duration, int) or not 50 <= duration <= 2500:
        raise ValueError("duration_ms must be an integer between 50 and 2500")
    force = params.get("force", False)
    if not isinstance(force, bool):
        raise ValueError("force must be a boolean")
    return {"duration_ms": duration, "force": force}


def _validate_notification(params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"title", "content", "notification_id", "priority"}
    if not isinstance(params, dict) or not set(params).issubset(allowed):
        raise ValueError("Unexpected parameters for notification")
    title = params.get("title")
    content = params.get("content")
    if not isinstance(title, str) or not title.strip() or len(title) > 120:
        raise ValueError("title must be 1–120 characters")
    if not isinstance(content, str) or not content.strip() or len(content) > 500:
        raise ValueError("content must be 1–500 characters")
    notification_id = params.get("notification_id", "xgpt-os")
    if not isinstance(notification_id, str) or not notification_id.strip():
        raise ValueError("notification_id must be a non-empty string")
    priority = params.get("priority", "default")
    if priority not in {"high", "default", "low", "min", "max"}:
        raise ValueError("priority must be high, default, low, min, or max")
    return {
        "title": title.strip(),
        "content": content.strip(),
        "notification_id": notification_id.strip()[:40],
        "priority": priority,
    }


def _validate_tts(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"text", "language", "rate"}):
        raise ValueError("Unexpected parameters for tts")
    text = params.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 600:
        raise ValueError("text must be 1–600 characters")
    language = params.get("language", "fa")
    if language not in {"fa", "en"}:
        raise ValueError("language must be 'fa' or 'en'")
    rate = params.get("rate", 1.0)
    if (
        isinstance(rate, bool)
        or not isinstance(rate, (int, float))
        or not 0.5 <= float(rate) <= 2.0
    ):
        raise ValueError("rate must be between 0.5 and 2.0")
    return {"text": text.strip(), "language": language, "rate": round(float(rate), 2)}


def _validate_torch(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or set(params) != {"enabled"}:
        raise ValueError("enabled boolean parameter is required")
    enabled = params["enabled"]
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    return {"enabled": enabled}


def _validate_wake_lock(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or set(params) != {"enabled"}:
        raise ValueError("enabled boolean parameter is required")
    enabled = params["enabled"]
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    return {"enabled": enabled}


def _validate_clipboard_set(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or set(params) != {"text"}:
        raise ValueError("text parameter is required")
    text = params["text"]
    if not isinstance(text, str) or not text or len(text) > 8_192:
        raise ValueError("text must be 1–8192 characters")
    return {"text": text}


def _validate_empty(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or params:
        raise ValueError("No parameters are accepted for this action")
    return {}


def register_termux_actions(
    gateway: ExecutionGateway, adapter: TermuxAPIAdapter | None = None
) -> None:
    """Register opt-in, typed Termux:API actions on an ExecutionGateway.

    Note: By default in `create_app`, no device actions are auto-registered
    unless explicitly enabled via `XGPT_ENABLE_TERMUX_ACTIONS=1`, preserving
    the conservative default-zero-action security boundary while giving the
    owner full engineering control on Termux when enabled.
    """
    termux = adapter or TermuxAPIAdapter()

    gateway.register(
        ActionSpec(
            id="termux.toast",
            description="نمایش پیام کوتاه Toast روی صفحهٔ اندروید از طریق Termux:API",
            risk=RiskLevel.LOW,
            validate=_validate_toast,
            handler=lambda p: termux.show_toast(message=p["message"], short=p["short"]),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.vibrate",
            description="لرزش کوتاه دستگاه اندروید از طریق Termux:API",
            risk=RiskLevel.LOW,
            validate=_validate_vibrate,
            handler=lambda p: termux.vibrate(duration_ms=p["duration_ms"], force=p["force"]),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.tts.speak",
            description="خواندن متن با موتور گفتار بومی اندروید (Termux:API TTS)",
            risk=RiskLevel.LOW,
            validate=_validate_tts,
            handler=lambda p: termux.speak_tts(
                text=p["text"], language=p["language"], rate=p["rate"]
            ),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.notification",
            description="ارسال اعلان بومی اندروید با تأیید صریح کاربر",
            risk=RiskLevel.MEDIUM,
            validate=_validate_notification,
            handler=lambda p: termux.send_notification(
                title=p["title"],
                content=p["content"],
                notification_id=p["notification_id"],
                priority=p["priority"],
            ),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.torch",
            description="روشن یا خاموش کردن چراغ‌قوهٔ دستگاه با تأیید کاربر",
            risk=RiskLevel.MEDIUM,
            validate=_validate_torch,
            handler=lambda p: termux.set_torch(enabled=p["enabled"]),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.wake_lock",
            description="تنظیم Wake-Lock ترموکس برای جلوگیری از خوابیدن پردازنده در پس‌زمینه",
            risk=RiskLevel.MEDIUM,
            validate=_validate_wake_lock,
            handler=lambda p: termux.set_wake_lock(enabled=p["enabled"]),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.clipboard.set",
            description="کپی کردن متن در کلیپ‌بورد اندروید با تأیید تک‌مصرف کاربر",
            risk=RiskLevel.MEDIUM,
            validate=_validate_clipboard_set,
            handler=lambda p: termux.set_clipboard(text=p["text"]),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.clipboard.get",
            description="خواندن محتوای کلیپ‌بورد اندروید فقط با تأیید صریح و یک‌بارمصرف کاربر",
            risk=RiskLevel.HIGH,
            validate=_validate_empty,
            handler=lambda _p: termux.get_clipboard(),
            model_callable=False,
        )
    )


def _validate_shell_exec(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"command", "cwd", "timeout_ms"}):
        raise ValueError("Unexpected parameters for shell.exec")
    command = params.get("command")
    if (
        not isinstance(command, str)
        or not command.strip()
        or len(command) > 8_192
    ):
        raise ValueError("command must be a non-empty string of up to 8192 characters")
    cwd = params.get("cwd")
    if cwd is not None and (
        not isinstance(cwd, str) or not 1 <= len(cwd) <= 256 or cwd != cwd.strip()
    ):
        raise ValueError("cwd must be a non-empty string of at most 256 characters")
    timeout_ms = params.get("timeout_ms", 8_000)
    if (
        isinstance(timeout_ms, bool)
        or not isinstance(timeout_ms, int)
        or not 500 <= timeout_ms <= 30_000
    ):
        raise ValueError("timeout_ms must be an integer between 500 and 30000")
    return {
        "command": command.strip(),
        "cwd": cwd,
        "timeout_ms": timeout_ms,
    }


def _validate_shell_classify(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"command"}):
        raise ValueError("Unexpected parameters for shell.classify")
    command = params.get("command")
    if not isinstance(command, str) or not 1 <= len(command) <= 8_192:
        raise ValueError("command must be a non-empty string of up to 8192 characters")
    return {"command": command.strip()}


def register_shell_actions(
    gateway: ExecutionGateway, shell: ShellService
) -> None:
    """Register the policy-gated shell execution actions.

    Unlike the Termux:API actions, these run a real shell inside the XGPT
    workspace on the Runtime. Classification (read-only vs. writes vs.
    dangerous) is per-command so the policy engine can auto-run safe commands
    and require a human approval for the rest.
    """

    service = shell

    def _run_exec(params: dict[str, Any]) -> dict[str, Any]:
        result = service.execute(
            params["command"],
            cwd=params.get("cwd"),
            timeout_ms=params.get("timeout_ms"),
        )
        return result.to_json()

    gateway.register(
        ActionSpec(
            id="termux.shell.exec",
            description=(
                "اجرای دستور shell در فضای کار مدیریت‌شدهٔ XGPT: دستورات "
                "فقط-خواندن بدون نیاز به تأیید اجرا می‌شوند؛ نوشتن‌ها و دستورات "
                "خطرناک نیاز به تأیید کاربر دارند. روی همین دستگاه می‌توان از "
                "دستورات نصب‌شدهٔ Termux مانند termux-battery-status، "
                "termux-wifi-connectioninfo و termux-sensor برای پرسش‌های "
                "خواندنی از دستگاه استفاده کرد (بدون تأیید)؛ دستورات تغییردهنده "
                "مانند termux-toast، termux-notification و termux-vibrate "
                "نیازمند تأیید کاربر هستند"
            ),
            risk=RiskLevel.MEDIUM,
            validate=_validate_shell_exec,
            handler=_run_exec,
            model_callable=True,
            risk_fn=lambda params: classify_command(
                params.get("command", ""), service.workspace_path()
            ),
            observer=lambda params, actor, result: service.record(actor, params, result),
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.shell.classify",
            description=(
                "نمایش سیاستی که قرار است برای یک دستور shell اعمال شود "
                "(LOW = خودکار، MEDIUM/HIGH = نیازمند تأیید، RESTRICTED = حذف شده)"
            ),
            risk=RiskLevel.LOW,
            validate=_validate_shell_classify,
            handler=lambda p: {
                "command": p["command"],
                "risk": classify_command(p["command"], service.workspace_path()).value,
            },
            model_callable=True,
        )
    )
    gateway.register(
        ActionSpec(
            id="termux.shell.history",
            description=(
                "نمایش آخرین دستورات shell اجرا شده با نتیجهٔ آن‌ها از تاریخچهٔ XGPT"
            ),
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=lambda _p: {"items": service.list_history(limit=50)},
            model_callable=True,
        )
    )


def _validate_terminal_profile(params: dict[str, Any]) -> dict[str, Any]:
    from xgpt_os.device.terminal_intel import PROFILES

    if not isinstance(params, dict) or set(params) != {"profile"}:
        raise ValueError("profile parameter is required")
    profile = params["profile"]
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ValueError(
            f"profile must be one of: {', '.join(sorted(PROFILES))}"
        )
    return {"profile": profile}


def register_terminal_actions(
    gateway: ExecutionGateway, terminal: "TerminalIntelligence"
) -> None:
    """Register reversible terminal-profile actions on the Core gateway."""

    gateway.register(
        ActionSpec(
            id="terminal.profile.preview",
            description="پیش‌نمایش پروفایل ظاهری ترمینال بدون تغییر هیچ فایلی",
            risk=RiskLevel.LOW,
            validate=_validate_terminal_profile,
            handler=lambda p: terminal.preview(p["profile"]),
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="terminal.profile.apply",
            description=(
                "اعمال پروفایل ترمینال با پشتیبان‌گیری از فایل rc و بازگشت خودکار "
                "در صورت شکست اعتبارسنجی؛ نیازمند تأیید تک‌مصرف"
            ),
            risk=RiskLevel.MEDIUM,
            validate=_validate_terminal_profile,
            handler=lambda p: terminal.apply_profile(p["profile"]),
            model_callable=True,
        )
    )
    gateway.register(
        ActionSpec(
            id="terminal.profile.optimize",
            description=(
                "بازتولید پروفایل فعال بهگونهای که پرامپت Starship را override نکند، "
                "با پشتیبانگیری و آزمون نحوی و راهاندازی؛ نیازمند تأیید تکمصرف"
            ),
            risk=RiskLevel.MEDIUM,
            validate=_validate_empty,
            handler=lambda _p: terminal.optimize_active_profile(),
        )
    )
    gateway.register(
        ActionSpec(
            id="terminal.profile.rollback",
            description="بازگرداندن آخرین نسخهٔ پشتیبان فایل rc و حذف بلوک XGPT",
            risk=RiskLevel.MEDIUM,
            validate=_validate_empty,
            handler=lambda _p: terminal.rollback(),
            model_callable=True,
        )
    )


def register_device_read_actions(
    gateway: ExecutionGateway,
    *,
    shizuku: ShizukuRishAdapter | None = None,
) -> None:
    """Register read-only device query actions usable by the agent.

    These are LOW-risk, approval-free, model-callable tools so the autonomous
    agent can answer "what's my battery / screen / device info" without a
    human click. They never mutate state.
    """

    adapter = shizuku or ShizukuRishAdapter()
    if adapter.rish_path() is None:
        return

    def _probe_or_raise(probe) -> dict[str, Any]:
        result = probe()
        if not result.successful:
            raise RuntimeError(result.failure_reason or "probe failed")
        return {"state": result.state, "detail": result.detail or {}}

    gateway.register(
        ActionSpec(
            id="device.info",
            description="خواندن فقط‌خواندنی شناسنامهٔ دستگاه (سازنده، مدل، اندروید، SDK) از طریق شیزوکو",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=lambda _p: _probe_or_raise(adapter.probe_device_info),
            model_callable=True,
        )
    )
    gateway.register(
        ActionSpec(
            id="device.screen.state",
            description="خواندن فقط‌خواندنی وضعیت صفحه (روشن/خاموش، تعاملی) از طریق شیزوکو",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=lambda _p: _probe_or_raise(adapter.probe_screen_state),
            model_callable=True,
        )
    )
    gateway.register(
        ActionSpec(
            id="device.battery",
            description="خواندن فقط‌خواندنی سطح باتری، وضعیت شارژ و دما از طریق شیزوکو",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=lambda _p: _probe_or_raise(adapter.probe_battery),
            model_callable=True,
        )
    )
    gateway.register(
        ActionSpec(
            id="device.shizuku.probe",
            description="بررسی اتصال پل شیزوکو و UID واقعی shell",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=lambda _p: _probe_or_raise(adapter.probe),
            model_callable=True,
        )
    )
def register_shizuku_actions(
    gateway: ExecutionGateway,
    *,
    dashboard_url: str,
    data_dir: Path,
    adapter: ShizukuRishAdapter | None = None,
    ) -> None:
    """Register typed actions that genuinely run through the Shizuku rish bridge.

    Nothing is registered when `rish` is absent, so the dashboard never shows
    an action that cannot work. Every handler re-checks the bridge first and
    raises a short Persian reason when Shizuku is stopped or unauthorized.
    """

    shizuku = adapter or ShizukuRishAdapter()
    if shizuku.rish_path() is None:
        return

    def _require_bridge() -> None:
        probe = shizuku.probe()
        if not probe.successful:
            raise RuntimeError(
                probe.failure_reason
                or "پل شیزوکو در دسترس نیست؛ اپ Shizuku را باز کنید و Start را بزنید."
            )

    def _open_dashboard(_params: dict[str, Any]) -> dict[str, Any]:
        _require_bridge()
        token = issue_handoff_token(data_dir)
        if not shizuku.open_url(f"{dashboard_url}#handoff={token}"):
            raise RuntimeError("باز کردن داشبورد از طریق شیزوکو ناموفق بود")
        return {"opened": True, "url": dashboard_url, "transport": "shizuku"}

    def _termux_foreground(_params: dict[str, Any]) -> dict[str, Any]:
        _require_bridge()
        if not shizuku.bring_termux_to_front():
            raise RuntimeError("آوردن Termux به پیش‌زمینه از طریق شیزوکو ناموفق بود")
        return {"foreground": True, "package": "com.termux", "transport": "shizuku"}

    def _doze_whitelist(_params: dict[str, Any]) -> dict[str, Any]:
        _require_bridge()
        outcome = shizuku.whitelist_packages()
        if not outcome.get("ok"):
            raise RuntimeError("افزودن همهٔ بسته‌ها به فهرست Doze کامل نشد")
        return outcome

    gateway.register(
        ActionSpec(
            id="shizuku.dashboard.open",
            description="باز کردن داشبورد XGPT روی همین دستگاه با ورود خودکار از طریق شیزوکو",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=_open_dashboard,
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="shizuku.termux.foreground",
            description="آوردن اپ Termux به پیش‌زمینه از طریق شیزوکو",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=_termux_foreground,
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="shizuku.doze.whitelist",
            description=(
                "معاف کردن Termux، Termux:API، Shizuku و اپ XGPT از بهینه‌سازی باتری "
                "(Doze)"
            ),
            risk=RiskLevel.MEDIUM,
            validate=_validate_empty,
            handler=_doze_whitelist,
            model_callable=False,
        )
    )
