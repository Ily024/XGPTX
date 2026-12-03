from __future__ import annotations

from typing import Any

from xgpt_os.core.policy import ActionSpec, ExecutionGateway
from xgpt_os.device.termux import TermuxAPIAdapter
from xgpt_os.schemas import RiskLevel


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
