"""The ``/model`` chat command: a live, honest ranking of usable models.

The command never calls a provider itself.  It formats the result of
``ModelRouter.live_models()`` — a report whose every number was observed in the
same run — and hides paid or non-responsive models so the user only sees what
can actually answer right now.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_COMMAND_RE = re.compile(r"^/(model|مدل)(?:\s+(.*))?$", re.IGNORECASE)
_DEEP_FLAGS = frozenset({"deep", "--deep", "-d", "کامل", "عمیق", "جستجو"})
_SPEED_FA = {"fast": "سریع", "medium": "متوسط", "slow": "کند"}
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


@dataclass(frozen=True, slots=True)
class ModelCommand:
    deep: bool = False
    raw: str = "/model"


def parse_model_command(text: str) -> ModelCommand | None:
    """Return a command only for an exact ``/model`` style input."""

    if not isinstance(text, str):
        return None
    value = text.strip()
    match = _COMMAND_RE.match(value)
    if match is None:
        return None
    args = (match.group(2) or "").strip().lower()
    return ModelCommand(deep=args in _DEEP_FLAGS, raw=value)


def _fa(value: object) -> str:
    return str(value).translate(_FA_DIGITS)


def _latency_fa(ms: object) -> str:
    try:
        seconds = max(0, int(ms)) / 1000.0
    except (TypeError, ValueError):
        return "نامشخص"
    return f"{_fa(f'{seconds:.2f}')} ثانیه"


def _capabilities(item: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    if item.get("supports_tools"):
        labels.append("ابزار")
    if item.get("supports_json"):
        labels.append("JSON")
    if item.get("supports_reasoning"):
        labels.append("استدلال")
    if "image" in (item.get("input_modalities") or []):
        labels.append("تصویر")
    if int(item.get("context_length") or 0) >= 100_000:
        labels.append("متن طولانی")
    verified = item.get("verified") if isinstance(item.get("verified"), dict) else {}
    for key, label in (
        ("inference", "استنتاج"),
        ("persian", "فارسی"),
        ("code", "کد"),
        ("json", "JSON"),
        ("tools", "ابزار"),
    ):
        if verified.get(key) is True and label not in labels:
            labels.append(f"{label} ✓")
    return labels


def format_model_report(report: dict[str, Any], *, deep: bool = False) -> str:
    """Build the professional Persian report shown in the chat."""

    if not isinstance(report, dict):
        return "تشخیص زندهٔ مدلها با شکست مواجه شد؛ هیچ نتیجهای تأیید نمیشود."
    models = [item for item in (report.get("models") or []) if isinstance(item, dict)]
    excluded = report.get("excluded") if isinstance(report.get("excluded"), dict) else {}
    paid = int(excluded.get("paid_or_unknown_price") or 0)
    silent = int(excluded.get("non_responsive") or 0)
    checked = int(report.get("checked") or 0)
    responsive = int(report.get("responsive_count") or len(models))
    providers = [
        item for item in (report.get("providers") or []) if isinstance(item, dict)
    ]
    auth_blocked = [
        item for item in (report.get("auth_blocked") or []) if isinstance(item, dict)
    ]
    professional = [
        item for item in (report.get("professional") or []) if isinstance(item, dict)
    ]
    cooling_down = [
        item for item in (report.get("cooling_down") or []) if isinstance(item, dict)
    ]
    deferred = [item for item in (report.get("deferred") or []) if isinstance(item, dict)]

    head = [
        "**/model — تشخیص زندهٔ مدلها**",
        f"زمان بررسی: {report.get('checked_at') or 'نامشخص'}",
        f"بررسی شد: {_fa(checked)} مدل آزاد · پاسخگو: {_fa(responsive)} · "
        f"حذف شده: {_fa(paid)} پولی/قیمت نامشخص و {_fa(silent)} بدون پاسخ معتبر",
        "فقط مدلهایی که پینگ ۲۰۰ دادند و پاسخ معتبر برگرداندند نمایش داده میشوند.",
    ]
    if deferred:
        head.append(
            f"بررسی‌نشده به‌دلیل سهمیهٔ پینگ: {_fa(len(deferred))} مدل "
            "(برای دیدن همه، «/model deep» را اجرا کنید)"
        )
    if providers:
        head.append("")
        head.append("**پینگ ارائهدهندهها (کاتالوگ، بدون فراخوانی پولی):**")
        for row in providers:
            status = row.get("http_status")
            latency = _latency_fa(row.get("latency_ms"))
            mark = "✓" if row.get("ok") else "✗"
            if row.get("ok"):
                note = "سالم"
            elif row.get("auth_error"):
                note = "رد احراز هویت"
            elif status == 429 or row.get("retry_after_seconds"):
                note = "محدودیت نرخ (HTTP 429)"
            else:
                note = "خطا"
            retry = row.get("retry_after_seconds")
            retry_text = (
                f" · تلاش مجدد پس از {_fa(round(float(retry)))} ثانیه"
                if isinstance(retry, (int, float)) and retry > 0
                else ""
            )
            head.append(
                f"• `{row.get('provider_id')}` — HTTP "
                f"{_fa(status) if status is not None else '—'} {mark} · "
                f"تأخیر: {latency} · {note}{retry_text}"
            )

    def _deferred_section() -> list[str]:
        if not deferred:
            return []
        cap = 12 if deep else 6
        lines = [
            "",
            "**بررسی‌نشده در این اجرا (محدودیت سهمیهٔ پینگ):**",
            "این مدل‌ها آزاد و در کاتالوگ هستند، اما برای جلوگیری از HTTP 429 "
            f"در هر اجرا فقط {_fa(cap)} مدل برتر هر ارائه‌دهنده آزمایش می‌شود.",
        ]
        for item in deferred[:12]:
            lines.append(
                f"• **{item.get('name') or item.get('model_id')}** — "
                f"`{item.get('route_key')}`"
            )
        if len(deferred) > 12:
            lines.append(f"… و {_fa(len(deferred) - 12)} مدل دیگر")
        return lines

    def _cooldown_section() -> list[str]:
        if not cooling_down:
            return []
        lines = [
            "",
            "**مسیرهای در حال خنک‌سازی محدودیت نرخ (بدون درخواست تازه):**",
        ]
        for item in cooling_down:
            retry = item.get("retry_after_seconds")
            wait = (
                f" · تلاش مجدد پس از {_fa(round(float(retry)))} ثانیه"
                if isinstance(retry, (int, float)) and retry > 0
                else ""
            )
            lines.append(
                f"• **{item.get('name') or item.get('model_id')}** — "
                f"`{item.get('route_key')}` · دلیل: محدودیت نرخ{wait}"
            )
        return lines

    def _blocked_section() -> list[str]:
        if not auth_blocked:
            return []
        lines = [
            "",
            "**مسیرهای ردشده با احراز هویت (بدون تلاش مجدد):**",
        ]
        for item in auth_blocked:
            lines.append(
                f"• **{item.get('name') or item.get('model_id')}** — "
                f"`{item.get('route_key')}`"
            )
        return lines

    def _professional_section() -> list[str]:
        if not professional:
            return []
        lines = [
            "",
            "**مدل‌های حرفه‌ای (پینگ کاتالوگ، بدون فراخوانی پولی):**",
        ]
        for item in professional:
            status = item.get("ping_http_status")
            lines.append(
                f"• **{item.get('name') or item.get('model_id')}** — "
                f"`{item.get('route_key')}` · پینگ: HTTP "
                f"{_fa(status) if status is not None else '—'} · "
                f"تأخیر: {_latency_fa(item.get('ping_latency_ms'))}"
            )
        return lines

    if not models:
        if cooling_down:
            head.append(
                "همهٔ مسیرهای آزاد در دورهٔ خنک‌سازی محدودیت نرخ (HTTP 429) هستند؛ "
                "این خطا نیست و پس از پایان شمارش معکوس دوباره پاسخ می‌دهند."
            )
        else:
            head.append(
                "هیچ مدل آزاد و پاسخگویی در این لحظه یافت نشد؛ "
                "برای اتصال ارائه‌دهنده معتبر به بخش تنظیمات مراجعه کنید."
            )
        head.extend(_cooldown_section())
        head.extend(_deferred_section())
        head.extend(_blocked_section())
        head.extend(_professional_section())
        return "\n".join(head)

    head.append("")
    head.append("**رتبهبندی بهترین مدلها (اول به آخر):**")
    for item in models:
        name = str(item.get("name") or item.get("model_id") or "نامشخص")
        route = str(item.get("route_key") or "")
        rank = _fa(item.get("rank") or "?")
        ping = item.get("ping_http_status")
        status = item.get("http_status")
        speed = _SPEED_FA.get(str(item.get("speed")), "نامشخص")
        latency = _latency_fa(item.get("latency_ms"))
        score = item.get("score")
        score_text = _fa(f"{float(score):.1f}") if isinstance(score, (int, float)) else "—"
        caps = _capabilities(item) or ["متن"]
        head.append(
            f"{rank}. **{name}** — `{route}`\n"
            f"   • پینگ: HTTP {_fa(ping) if ping is not None else '—'} ✓ · "
            f"پاسخ: HTTP {_fa(status) if status is not None else '—'} ✓\n"
            f"   • سرعت: {latency} ({speed}) · امتیاز: {score_text}\n"
            f"   • قابلیتها: {', '.join(caps)}\n"
            f"   • زمینه: {_fa(item.get('context_length') or 0)} توکن · "
            f"خروجی: {_fa(item.get('max_output_tokens') or 0)} توکن · "
            f"هزینه: آزاد"
        )
    if deep:
        head.append("")
        head.append("قابلیتها با کاوشگر واقعی (فارسی / JSON / کد / ابزار) هم بررسی شدند.")
    head.extend(_cooldown_section())
    head.extend(_deferred_section())
    head.extend(_blocked_section())
    head.extend(_professional_section())
    head.append("")
    head.append(
        "امتیاز بر اساس سرعت اندازهگیری شده، قابلیتهای تأییدشده و اولویت ارائهدهنده "
        "مرتب شده است؛ مدلهای پولی یا بیپاسخ بارگذاری نشدند."
    )
    return "\n".join(head)
