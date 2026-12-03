"""Deterministic, evidence-first intent understanding for XGPT.

The engine is deliberately local and dependency-free. It normalizes Persian
text (including common Arabic-letter substitutions and ZWNJ), tolerates small
typos with a bounded fuzzy match, extracts concrete entities, resolves
follow-up references from the recent conversation, and emits a reviewable
plan with the capabilities and typed actions each intent needs.

An LLM may later add nuance, but it is never required to classify a request and
it can never invent a capability: this module only names capabilities that the
device registry actually knows about.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

_CHAR_MAP = str.maketrans(
    {
        "ي": "ی",
        "ك": "ک",
        "ۀ": "ه",
        "ة": "ه",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ؤ": "و",
        "ئ": "ی",
        "\u200c": " ",
        "\u200d": " ",
        "\u200f": " ",
        "\u200e": " ",
    }
)
_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)
_DIACRITICS = re.compile(r"[\u064b-\u0652\u0670]")
_PERSIAN = re.compile(r"[\u0600-\u06ff]")
_TOKEN = re.compile(r"[a-z0-9_.:/~-]+|[\u0600-\u06ff]+")
_CAPABILITY = re.compile(r"\b(termux|shizuku)(_api)?\.[a-z0-9_.]+\b")
_PACKAGE = re.compile(r"\b[a-z][a-z0-9_]*(\.[a-z0-9_]+){1,}\b")
_PATH = re.compile(r"(?:~|/)[^\s\"'`;|&<>]{2,}")
_PROFILES = {
    "cyber": ("cyber", "سایبر", "سایبری"),
    "pro-glass": ("glass", "pro glass", "شیشه", "گلاس"),
    "minimal-pro": ("minimal", "مینیمال", "ساده", "مینیمال پرو"),
    "developer": ("developer", "دولوپر", "توسعه دهنده", "توسعه‌دهنده"),
}
_PROFILE_ALIASES = {
    "cyber": "cyber",
    "سایبر": "cyber",
    "سایبری": "cyber",
    "glass": "pro-glass",
    "شیشه": "pro-glass",
    "گلاس": "pro-glass",
    "minimal": "minimal-pro",
    "مینیمال": "minimal-pro",
    "ساده": "minimal-pro",
    "developer": "developer",
    "دولوپر": "developer",
    "توسعه": "developer",
}
_DEVICE_CONTEXT = (
    "گوشی",
    "دستگاه",
    "شیزوکو",
    "shizuku",
    "termux",
    "ترموکس",
    "اتصال",
    "مجوز",
    "permission",
    "اندروید",
    "android",
    "api",
    "پل",
)
_REPAIR_WORDS = (
    "درستش کن",
    "درست کن",
    "رفع کن",
    "حل کن",
    "اوکی کن",
    "اعمال کن",
    "انجام بده",
    "خودت انجام",
    "فعال کن",
    "روشن کن",
    "نصب کن",
)
_FOLLOWUPS = (
    "ادامه",
    "همین",
    "درستش کن",
    "انجامش بده",
    "انجام بده",
    "بررسی کن",
    "دوباره",
    "حالا",
    "بیشتر",
    "توضیح بده",
    "ok",
    "بله",
    "آره",
    "اره",
    "باشه",
    "تایید",
    "تأیید",
    "ادامه بده",
)
_SMALL_TALK = (
    "سلام",
    "درود",
    "چطوری",
    "چطور",
    "خوبی",
    "خوبید",
    "حالت",
    "چه خبر",
    "ممنون",
    "مرسی",
    "thanks",
    "thank you",
    "hi",
    "hello",
    "hey",
    "خداحافظ",
    "bye",
    "صبح بخیر",
    "شب بخیر",
)
_DOMAIN_WORDS = (
    "ترمینال",
    "terminal",
    "shell",
    "zsh",
    "bash",
    "ترموکس",
    "termux",
    "شیزوکو",
    "shizuku",
    "دستگاه",
    "گوشی",
    "پروژه",
    "project",
    "باگ",
    "تست",
    "قابلیت",
    "داشبورد",
    "dashboard",
    "مدل",
    "model",
    "حافظه",
    "memory",
    "سیستم",
    "system",
    "سلامت",
)


def normalize_text(text: str) -> str:
    """Normalize Persian/Arabic input without destroying technical tokens."""

    if not isinstance(text, str):
        return ""
    value = unicodedata_normalize(text)
    value = value.translate(_CHAR_MAP).translate(_DIGITS)
    value = _DIACRITICS.sub("", value)
    value = re.sub(r"\s+", " ", value).strip().lower()
    return value


def unicodedata_normalize(text: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKC", text)


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text)


def _fuzzy_score(keyword: str, tokens: list[str]) -> float:
    if len(keyword) < 4 or " " in keyword:
        return 0.0
    best = 0.0
    for token in tokens:
        if token == keyword:
            return 1.0
        if abs(len(token) - len(keyword)) > 2:
            continue
        ratio = difflib.SequenceMatcher(None, keyword, token).ratio()
        if ratio > best:
            best = ratio
    return best if best >= 0.84 else 0.0


_PERSIAN_CLITICS = (
    "ها", "های", "ی", "مو", "من", "م", "ت", "ش", "تان", "مان", "شان",
    "ام", "ات", "اش", "را", "رو",
)


def _match(text: str, tokens: list[str], keyword: str) -> float:
    """Match a keyword without letting it hide inside an unrelated word.

    ``پروفایل`` must not match ``فایل`` and ``Termux`` must not match ``rm``.
    A bounded set of Persian clitics is allowed so ``ترموکسمو`` still matches
    ``ترموکس`` and ``فایلها`` still matches ``فایل``.
    """

    normalized = normalize_text(keyword)
    if not normalized:
        return 0.0
    if " " in normalized:
        return 1.0 if normalized in text else 0.0
    for token in tokens:
        if token == normalized:
            return 1.0
        if token.startswith(normalized):
            suffix = token[len(normalized):]
            if suffix in _PERSIAN_CLITICS:
                return 1.0
    return _fuzzy_score(normalized, tokens) * 0.8


@dataclass(frozen=True, slots=True)
class PlannedStep:
    id: str
    title: str
    kind: str
    capabilities: tuple[str, ...] = ()
    action_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "capabilities": list(self.capabilities),
            "action_id": self.action_id,
        }


@dataclass(frozen=True, slots=True)
class IntentSpec:
    id: str
    label: str
    strong: tuple[str, ...]
    weak: tuple[str, ...] = ()
    requires_any: tuple[str, ...] = ()
    autonomous: bool = False
    steps: tuple[PlannedStep, ...] = ()
    actions: tuple[str, ...] = ()

    @property
    def priority(self) -> int:
        order = (
            "self.access",
            "native_termux_access",
            "terminal_inspection",
            "filesystem.create",
            "filesystem.read",
            "filesystem.write",
            "filesystem.edit",
            "filesystem.delete",
            "terminal.profile.optimize",
            "terminal.profile.audit",
            "terminal.profile.apply",
            "shell.execute",
            "python.execute",
            "git.inspect",
            "git.modify",
            "device.inspect",
            "device.diagnose",
            "device.optimize",
            "terminal.profile.audit",
            "self.engineering",
            "device.capabilities",
            "project.audit",
            "code.modify",
            "memory.save",
            "memory.update",
            "memory.delete",
            "memory.recall",
            "tool.run",
            "conversation_act",
            "general.chat",
        )
        return order.index(self.id) if self.id in order else 99


INTENTS: tuple[IntentSpec, ...] = (
    IntentSpec(
        id="device.diagnose",
        label="عیب‌یابی اتصال دستگاه",
        strong=(
            "وصل نیست",
            "وصل نمی",
            "وصل نمیشه",
            "قطع می",
            "قطع شده",
            "قطع میشه",
            "کار نمی",
            "کار نمیکنه",
            "درست کار",
            "مشکل دار",
            "خطا می",
            "خطا میده",
            "ارور",
            "شناسایی نمی",
            "پیدا نمیکنه",
            "پاسخ نمیده",
            "چرا",
            "disconnect",
            "not working",
            "diagnose",
        ),
        weak=(
            "گوشی",
            "دستگاه",
            "شیزوکو",
            "shizuku",
            "termux",
            "ترموکس",
            "اتصال",
            "مجوز",
            "permission",
            "android",
            "اندروید",
        ),
        requires_any=_DEVICE_CONTEXT,
        autonomous=True,
        steps=(
            PlannedStep("runtime", "بررسی محیط Termux و فضای ذخیره‌سازی", "probe", ("termux.runtime", "termux.storage")),
            PlannedStep(
                "termux-api",
                "آزمایش کانال‌های Termux:API",
                "probe",
                (
                    "termux_api.battery.read",
                    "termux_api.wifi.read",
                    "termux_api.audio.read",
                    "termux_api.clipboard",
                    "termux_api.feedback",
                    "termux_api.telephony.read",
                ),
            ),
            PlannedStep("shizuku", "آزمایش پل Shizuku و دسترسی shell", "probe", ("termux.shizuku", "shizuku.device.info", "shizuku.screen.state")),
            PlannedStep("doze", "بررسی معافیت Doze و محدودیت باتری", "probe", ("shizuku.doze.whitelist",)),
            PlannedStep("root-cause", "دسته‌بندی علت ریشه‌ای بر اساس شواهد", "report"),
            PlannedStep(
                "repair",
                "پیشنهاد اصلاح از طریق درگاه اجرا با تأیید یک‌بارمصرف",
                "action",
                action_id="shizuku.doze.whitelist",
            ),
            PlannedStep("verify", "آزمون دوباره و ثبت نتیجه", "verify"),
        ),
    ),
    IntentSpec(
        id="device.inspect",
        label="بررسی امن و زندهٔ گوشی",
        strong=(
            "گوشیم رو بررسی",
            "گوشی رو بررسی",
            "بررسی گوشی",
            "بررسی دستگاه",
            "وضعیت گوشیم",
            "وضعیت گوشی",
            "وضعیت دستگاه",
            "باتری من",
            "باتری گوشیم چطوره",
            "باتری گوشی چطوره",
            "باتری چطوره",
            "وضعیت باتری",
            "شارژ باتری",
            "شارژ گوشیم چقدر",
            "باتری چقدر",
            "شارژ گوشی",
            "چقدر شارژ",
            "درصد باتری",
            "وضعیت فضای ذخیره",
            "فضای ذخیره سازی",
            "فضای ذخیرهسازی",
            "device check",
            "inspect device",
        ),
        weak=("گوشی", "دستگاه", "بررسی", "بازبینی", "باتری", "باطری", "شارژ"),
        requires_any=_DEVICE_CONTEXT + ("باتری", "شارژ", "ذخیره", "storage"),
        autonomous=True,
        steps=(
            PlannedStep("runtime", "بررسی محیط اجرا و فضای ذخیرهسازی", "probe", ("termux.runtime", "termux.storage")),
            PlannedStep(
                "device-apis",
                "اجرای کاوشگرهای فقطخواندنی و کمخطر اندروید و ثبت شواهد",
                "probe",
                (
                    "termux_api.battery.read",
                    "termux_api.wifi.read",
                    "termux_api.audio.read",
                    "termux.shizuku",
                    "shizuku.device.info",
                    "shizuku.screen.state",
                ),
            ),
            PlannedStep("verify", "اعتبارسنجی شواهد و تهیهٔ گزارش فارسی", "report"),
        ),
    ),
    IntentSpec(
        id="device.optimize",
        label="بهینه‌سازی پایداری دستگاه",
        strong=(
            "بهینه",
            "doze",
            "معاف کن",
            "پس زمینه",
            "پس‌زمینه",
            "خواب",
            "kill",
            "محدودیت باتری",
            "بیدار نگه",
            "محدود میشه",
            "متوقف میشه",
            "بسته میشه",
        ),
        weak=("گوشی", "شیزوکو", "shizuku", "termux", "ترموکس", "اجرا", "سرور"),
        autonomous=True,
        steps=(
            PlannedStep("bridge", "بررسی پل Shizuku", "probe", ("termux.shizuku",)),
            PlannedStep("doze", "خواندن فهرست معافیت Doze", "probe", ("shizuku.doze.whitelist",)),
            PlannedStep(
                "propose",
                "پیشنهاد معاف کردن بسته‌های حیاتی از Doze (نیازمند تأیید یک‌بارمصرف)",
                "action",
                action_id="shizuku.doze.whitelist",
            ),
            PlannedStep("verify", "بررسی دوبارهٔ فهرست", "verify", ("shizuku.doze.whitelist",)),
        ),
        actions=("shizuku.doze.whitelist",),
    ),
    IntentSpec(
        id="terminal.profile.optimize",
        label="رفع تداخل پرامپت و بهینهسازی واقعی ترمینال",
        strong=(
            "تداخل پرامپت",
            "پرامپت starship",
            "starship رو درست",
            "استارشیپ رو درست",
            "پرامپت استارشیپ",
            "پرامپت رو درست",
            "دوتایی fastfetch",
            "تکرار fastfetch",
            "fastfetch رو حذف",
            "optimize terminal",
            "terminal optimization real",
            "بهینهسازی واقعی ترمینال",
            "بهینهسازی واقعی",
            "اجرای بهینهسازی",
            "بازتولید اجباری",
            "بازتولید اجباری پروفایل",
            "force optimize",
            "اجرا کن",
            "ترمینال رو واقعا بهینه",
        ),
        weak=("starship", "استارشیپ", "fastfetch", "پرامپت", "prompt"),
        autonomous=True,
        steps=(
            PlannedStep("audit", "خواندن پروفایل فعال و شواهد پرامپت", "read"),
            PlannedStep(
                "optimize",
                "بازتولید پروفایل با محافظ Starship",
                "action",
                action_id="terminal.profile.optimize",
            ),
            PlannedStep("verify", "آزمون نحوی و راهاندازی", "verify"),
        ),
        actions=("terminal.profile.optimize", "terminal.profile.rollback"),
    ),
    IntentSpec(
        id="terminal.profile.audit",
        label="بهبود حرفه‌ای محیط ترمینال",
        strong=(
            "ترمینال",
            "terminal",
            "shell",
            "zsh",
            "bash",
            "پرامپت",
            "prompt",
            "استارشیپ",
            "starship",
            "fastfetch",
            "پروفایل ترمینال",
            "ترمینالم را حرفه ای",
            "ترمینالم را بهینه",
            "محیط ترمینال من را بهینه",
            "محیط termux را بهتر",
            "محیط ترموکس را بهتر",
        ),
        weak=(
            "رنگ",
            "فونت",
            "ظاهر",
            "سرعت",
            "بهتر",
            "پوسته",
            "تنظیمات",
            "محیط",
            "قشنگ",
            "حرفه ای",
            "حرفه‌ای",
        ),
        autonomous=True,
        steps=(
            PlannedStep("env", "شناسایی shell، نسخه‌ها و ابزارهای نصب‌شده", "read"),
            PlannedStep("config", "بازرسی فایل‌های راه‌اندازی و اعتبار نحوی", "read"),
            PlannedStep("speed", "اندازه‌گیری زمان راه‌اندازی shell", "verify"),
            PlannedStep("design", "انتخاب پروفایل ظاهری سازگار با Termux", "report"),
            PlannedStep("apply", "اعمال پروفایل با پشتیبان‌گیری و بازگشت‌پذیری", "action", action_id="terminal.profile.apply"),
            PlannedStep("verify", "آزمون نحوی و راه‌اندازی پس از تغییر", "verify"),
        ),
        actions=("terminal.profile.apply", "terminal.profile.rollback"),
    ),
    IntentSpec(
        id="device.capabilities",
        label="گزارش توانایی‌های واقعی دستگاه",
        strong=(
            "چه قابلیت",
            "چه کارایی",
            "چیکار می",
            "چه کاری می",
            "امکانات",
            "قابلیت ها",
            "قابلیت‌ها",
            "لیست قابلیت",
            "capabilit",
            "توانایی ها",
            "توانایی‌ها",
            "وضعیت شیزوکو",
            "وضعیت دستگاه",
            "وضعیت اتصال",
            "شیزوکو فعال",
        ),
        weak=("گوشی", "دستگاه", "termux", "ترموکس", "شیزوکو", "shizuku", "انجام بدی", "میتونی"),
        autonomous=True,
        steps=(
            PlannedStep("probe", "اجرای همهٔ کاوشگرهای دستگاه", "probe", ("termux.runtime", "termux.storage", "termux.shizuku")),
            PlannedStep("summarize", "گزارش وضعیت هر قابلیت با شاهد واقعی", "report"),
        ),
    ),
    IntentSpec(
        id="self.access",
        label="تشخیص دسترسی واقعی XGPT به محیط و پروژه",
        strong=(
            "آیا به ترموکس دسترسی داری",
            "آیا به termux دسترسی داری",
            "دسترسی به ترموکس",
            "آیا به فایل های پروژه خودت دسترسی داری",
            "آیا به فایلهای پروژه خودت دسترسی داری",
            "فایل های پروژه خودت",
            "فایل واقعی",
            "از Core خودت",
            "از core خودت",
            "پوشه اصلی XGPT",
            "پوشه اصلی",
            "مسیر واقعی پروژه",
            "سورس خودت",
            "خودت را بررسی کن",
            "مشکلات دسترسی",
            "مشکلاتت را پیدا کن",
            "دسترسی داری",
        ),
        weak=(
            "دسترسی",
            "خودت",
            "پروژه",
            "پوشه",
            "سورس",
            "فایل",
            "core",
            "مسیر",
            "بررسی",
        ),
        autonomous=True,
        steps=(
            PlannedStep("runtime", "خواندن شواهد.process و محیط بومی", "read"),
            PlannedStep("project", "بررسی realpath پروژه وworkspace", "read"),
            PlannedStep("gateway", "بررسی خواندن/نوشتن از طریق ExecutionGateway", "read"),
            PlannedStep("capabilities", "خلاصهٔ قابلیتهای ثبتشده و کاوششده", "read"),
            PlannedStep("report", "گزارش وضعیت با برچسب اثبات", "report"),
        ),
    ),
    IntentSpec(
        id="self.engineering",
        label="مهندسی خودسازمانده مبتنی بر شواهد",
        strong=(
            "قابلیت های اختصاصی",
            "قابلیتهای اختصاصی",
            "قابلیت اختصاصی",
            "قابلیت های",
            "خودت و تمام قابلیت",
            "تمام قابلیت های واقعی",
            "مشکلات واقعی ات",
            "تشخیص حرفه ای",
            "تشخیص محیط",
            "دیباگ رانتایم",
            "مشکل داشبورد",
            "پزشک محیط",
            "دستیار هوشمند",
            "همه مشکلات",
            "جدیدی می توانی",
            "قابلیت جدید",
            "قابلیت های فعلی",
            "قابلیتهای فعلی",
            "ضعف واقعی",
            "ضعف های واقعی",
            "ضعفهای واقعی",
            "نقشه راه",
            "بزرگترین مشکل قابل اصلاح",
            "شکست های قبلی",
            "شکستهای قبلی",
            "ارتقای اخیر",
            "خودت را ارتقا",
            "ارتقا بده",
            "خودت را بهبود",
            "خودت بسازی",
            "خودت طراحی",
            "معماری خودت",
        ),
        weak=(
            "خودت",
            "خودسازی",
            "مهندسی",
            "self",
            "engineering",
            "مدرک",
            "شواهد",
            "بهبود",
            "ارتقا",
        ),
        autonomous=True,
        steps=(
            PlannedStep("source", "اسکن منبع زنده، قابلیت‌ها و درگاه اجرا", "read"),
            PlannedStep("critic", "استخراج ضعف واقعی با مدرک و زمان اعتبارسنجی", "read"),
            PlannedStep("propose", "ارائهٔ پیشنهاد یا نقشهٔ راه آزمونپذیر", "report"),
        ),
    ),
    IntentSpec(
        id="project.audit",
        label="ممیزی سلامت پروژه و کد",
        strong=(
            "پروژه",
            "project",
            "باگ",
            "دیباگ",
            "debug",
            "تست",
            "test",
            "معماری",
            "سلامت سیستم",
            "خرابی",
            "ریشه یابی",
        ),
        weak=("بررسی", "تحلیل", "اصلاح", "بهبود", "مشکل", "کد", "اجرا"),
        autonomous=True,
        steps=(
            PlannedStep("diagnostics", "اجرای تشخیص‌های بک‌اند", "read"),
            PlannedStep("tests", "اجرای مجموعهٔ تست‌ها", "verify", action_id="workspace.test.run"),
            PlannedStep("report", "گزارش یافته‌ها و اصلاحات پیشنهادی", "report"),
        ),
        actions=("workspace.test.run",),
    ),
    IntentSpec(
        id="memory.save",
        label="ذخیرهٔ حافظهٔ پایدار",
        strong=(
            "یادت باشه",
            "یادت بمان",
            "به خاطر بسپار",
            "به خاطر داشته باش",
            "ذخیره کن",
            "ثبت کن",
            "حفظ کن",
            "remember",
            "save memory",
        ),
        weak=("حافظه", "اطلاعات", "ترجیح", "عادت", "memory"),
        autonomous=True,
        steps=(
            PlannedStep("propose", "پیشنهاد ذخیرهٔ حافظه با تأیید صریح", "action", action_id="memory.save"),
            PlannedStep("verify", "تأیید و ثبت حافظه", "verify"),
        ),
        actions=("memory.save",),
    ),
    IntentSpec(
        id="memory.update",
        label="به‌روزرسانی حافظهٔ پایدار",
        strong=(
            "ترجیح زبانم",
            "ترجیح.*تغییر",
            "تغییر.*ترجیح",
            "به‌روزرسانی حافظه",
            "update preference",
            "عوض کن",
            "تغییر بده",
        ),
        weak=("حافظه", "ترجیح", "زبان", "preference"),
        requires_any=("ترجیح", "preference", "حافظه", "memory", "زبان"),
        autonomous=True,
        steps=(
            PlannedStep("recall", "یافتن حافظهٔ فعال مرتبط", "read"),
            PlannedStep("propose", "پیشنهاد به‌روزرسانی با تأیید صریح", "action", action_id="memory.update"),
            PlannedStep("verify", "تأیید و ثبت", "verify"),
        ),
        actions=("memory.update",),
    ),
    IntentSpec(
        id="memory.delete",
        label="حذف حافظهٔ پایدار",
        strong=(
            "فراموش کن",
            "فراموشش کن",
            "پاک کن حافظه",
            "حافظه ام رو پاک",
            "پاک کن",
            "پاکش کن",
            "حذف حافظه",
            "حذفش کن",
            "پاک کن همه",
            "forget",
            "delete memory",
        ),
        weak=("حافظه", "اطلاعات", "memory", "پاک"),
        requires_any=("حافظه", "اطلاعات", "فراموش", "memory", "forget"),
        autonomous=True,
        steps=(
            PlannedStep("recall", "یافتن حافظهٔ هدف", "read"),
            PlannedStep("propose", "پیشنهاد حذف با تأیید صریح", "action", action_id="memory.delete"),
            PlannedStep("verify", "تأیید و ثبت", "verify"),
        ),
        actions=("memory.delete",),
    ),
    IntentSpec(
        id="memory.recall",
        label="بازیابی حافظه و زمینهٔ پروژه",
        strong=("حافظه", "قبلا", "قبلاً", "memory", "چی گفتم", "تاریخچه"),
        weak=("پروژه", "تصمیم", "گفتم", "قبلی", "تاریخچه"),
        autonomous=True,
        steps=(
            PlannedStep("recall", "جستجوی حافظهٔ مرتبط و تصمیم‌های ثبت‌شده", "read"),
            PlannedStep("report", "خلاصهٔ زمینه با منبع و زمان", "report"),
        ),
    ),
    IntentSpec(
        id="tool.run",
        label="اجرای ابزار پروژه",
        strong=("فایل", "جستجو", "سرچ", "git", "گیت", "پیدا کن", "بخوان", "بنویس"),
        weak=("کد", "مسیر", "پروژه", "اجرا", "تست"),
        requires_any=(
            "فایل",
            "file",
            "کد",
            "code",
            "مسیر",
            "path",
            "git",
            "گیت",
            "مخزن",
            "repo",
            "جستجو",
            "سرچ",
            "پوشه",
            "directory",
        ),
        autonomous=False,
        steps=(
            PlannedStep("select", "انتخاب ابزار تایپ‌شدهٔ مناسب", "read"),
            PlannedStep("execute", "اجرای ابزار با مجوز سیاست Core", "action"),
            PlannedStep("report", "گزارش نتیجهٔ واقعی ابزار", "report"),
        ),
    ),
    IntentSpec(
        id="conversation_act",
        label="پاسخ محاوره‌ای آگاهانه",
        strong=(
            "منظورت",
            "منظور شما",
            "توضیح بدی",
            "توضیح بدید",
            "بیشتر بگو",
            "بیشتر بگید",
            "خلاصه کن",
            "خلاصه شو",
            "مقایسه کن",
            "چه فرقی",
            "نظرت چیه",
            "نظر شما",
            "یادت هست",
            "یادت میاد",
        ),
        autonomous=False,
        steps=(
            PlannedStep(
                "answer",
                "پاسخ طبیعی و مختصر بر اساس زمینهٔ گفتگو، بدون دسترسی یا ادعای اقدام",
                "report",
            ),
        ),
    ),
    IntentSpec(
        id="filesystem.create",
        label="ساخت فایل یا پوشه",
        strong=(
            "بساز", "ایجاد", "ساخت", "mkdir", "create", "make", "new file",
            "new folder", "پوشه", "فولدر", "فایل جدید", "پوشه جدید",
        ),
        weak=("فایل", "file", "پوشه", "folder", "مسیر", "path"),
        autonomous=True,
        steps=(
            PlannedStep("plan", "تشخیص مسیر و پارامترهای ساخت", "read"),
            PlannedStep("execute", "اجرای ساخت از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید ایجاد و ثبت شواهد", "verify"),
        ),
        actions=("termux.shell.exec",),
    ),
    IntentSpec(
        id="filesystem.read",
        label="خواندن فایل",
        strong=(
            "بخوان", "خواندن", "نمایش", "محتوا", "cat", "read file", "show file",
            "فایل مشخصی را بخوان", "فایل واقعی از core",
        ),
        weak=("فایل", "file", "مسیر", "path"),
        autonomous=True,
        steps=(
            PlannedStep("select", "انتخاب ابزار خواندن", "read"),
            PlannedStep("execute", "خواندن از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید محتوا", "verify"),
        ),
        actions=("workspace.file.read", "termux.shell.exec"),
    ),
    IntentSpec(
        id="filesystem.write",
        label="نوشتن فایل",
        strong=("بنویس", "نوشتن", "write", "save file", "ذخیره فایل"),
        weak=("فایل", "file", "محتوا", "content"),
        autonomous=True,
        steps=(
            PlannedStep("select", "انتخاب ابزار نوشتن", "read"),
            PlannedStep("execute", "نوشتن از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید نوشتن", "verify"),
        ),
        actions=("workspace.file.write", "termux.shell.exec"),
    ),
    IntentSpec(
        id="filesystem.edit",
        label="ویرایش فایل",
        strong=("ویرایش", "edit", "append", "اضافه", "تغییر فایل", "modify file"),
        weak=("فایل", "file", "محتوا"),
        autonomous=True,
        steps=(
            PlannedStep("select", "انتخاب ابزار ویرایش", "read"),
            PlannedStep("execute", "ویرایش از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید ویرایش", "verify"),
        ),
        actions=("termux.shell.exec",),
    ),
    IntentSpec(
        id="filesystem.delete",
        label="حذف فایل یا پوشه",
        strong=("حذف", "پاک", "delete", "remove", "rm", "پاک کردن"),
        weak=("فایل", "file", "پوشه", "folder"),
        autonomous=True,
        steps=(
            PlannedStep("select", "انتخاب ابزار حذف", "read"),
            PlannedStep("execute", "حذف از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید حذف", "verify"),
        ),
        actions=("termux.shell.exec",),
    ),
    IntentSpec(
        id="shell.execute",
        label="اجرای فرمان shell",
        strong=("shell", "فرمان", "دستور", "کامند", "command", "اجرا", "ترمینال", "termux"),
        weak=("اجرا", "run", "execute", "terminal"),
        autonomous=True,
        steps=(
            PlannedStep("classify", "طبقه‌بندی فرمان", "read"),
            PlannedStep("execute", "اجرای از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید نتیجه", "verify"),
        ),
        actions=("termux.shell.exec",),
    ),
    IntentSpec(
        id="python.execute",
        label="اجرای اسکریپت Python",
        strong=("python", "پایتون", "اسکریپت", "script", "python3", ".py"),
        weak=("اجرا", "run", "execute", "کد", "code"),
        autonomous=True,
        steps=(
            PlannedStep("select", "انتخاب اجرای Python", "read"),
            PlannedStep("execute", "اجرای اسکریپت از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید خروجی", "verify"),
        ),
        actions=("termux.shell.exec",),
    ),
    IntentSpec(
        id="git.inspect",
        label="بررسی وضعیت Git",
        strong=("git status", "گیت status", "وضعیت git", "وضعیت گیت", "git log", "git diff"),
        weak=("git", "گیت", "مخزن", "repo", "status"),
        autonomous=True,
        steps=(
            PlannedStep("select", "انتخاب ابزار Git", "read"),
            PlannedStep("execute", "اجرای Git از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید نتیجه", "verify"),
        ),
        actions=("workspace.git.status", "termux.shell.exec"),
    ),
    IntentSpec(
        id="git.modify",
        label="تغییر Git",
        strong=("git add", "git commit", "commit", "کامیت", "push", "pull"),
        weak=("git", "گیت", "مخزن", "repo"),
        autonomous=True,
        steps=(
            PlannedStep("select", "انتخاب ابزار Git", "read"),
            PlannedStep("execute", "اجرای Git از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید نتیجه", "verify"),
        ),
        actions=("termux.shell.exec",),
    ),
    IntentSpec(
        id="terminal.profile.audit",
        label="ممیزی پروفایل ترمینال",
        strong=(
            "ترمینال",
            "terminal",
            "shell",
            "zsh",
            "bash",
            "پرامپت",
            "prompt",
            "استارشیپ",
            "starship",
            "fastfetch",
            "پروفایل ترمینال",
            "ترمینالم را حرفه ای",
            "ترمینالم را بهینه",
            "محیط ترمینال من را بهینه",
            "محیط termux را بهتر",
            "محیط ترموکس را بهتر",
        ),
        weak=(
            "رنگ",
            "فونت",
            "ظاهر",
            "سرعت",
            "بهتر",
            "پوسته",
            "تنظیمات",
            "محیط",
            "قشنگ",
            "حرفه ای",
            "حرفه‌ای",
        ),
        autonomous=True,
        steps=(
            PlannedStep("env", "شناسایی shell، نسخه‌ها و ابزارهای نصب‌شده", "read"),
            PlannedStep("config", "بازرسی فایل‌های راه‌اندازی و اعتبار نحوی", "read"),
            PlannedStep("speed", "اندازه‌گیری زمان راه‌اندازی shell", "verify"),
            PlannedStep("design", "انتخاب پروفایل ظاهری سازگار با Termux", "report"),
            PlannedStep("apply", "اعمال پروفایل با پشتیبان‌گیری و بازگشت‌پذیری", "action", action_id="terminal.profile.apply"),
            PlannedStep("verify", "آزمون نحوی و راه‌اندازی پس از تغییر", "verify"),
        ),
        actions=("terminal.profile.apply", "terminal.profile.rollback"),
    ),
    IntentSpec(
        id="terminal.profile.apply",
        label="اعمال پروفایل ترمینال",
        strong=("اعمال پروفایل", "apply profile", "اعمال کن", "اعمال"),
        weak=("پروفایل", "profile", "ترمینال", "terminal"),
        requires_any=("پروفایل", "profile", "ترمینال", "terminal"),
        autonomous=True,
        steps=(
            PlannedStep("apply", "اعمال پروفایل ترمینال", "action", action_id="terminal.profile.apply"),
            PlannedStep("verify", "آزمون پس از اعمال", "verify"),
        ),
        actions=("terminal.profile.apply",),
    ),
    IntentSpec(
        id="device.inspect",
        label="بررسی امن و زندهٔ گوشی",
        strong=(
            "گوشیم رو بررسی",
            "گوشی رو بررسی",
            "بررسی گوشی",
            "بررسی دستگاه",
            "وضعیت گوشیم",
            "وضعیت گوشی",
            "وضعیت دستگاه",
            "باتری من",
            "باتری گوشیم چطوره",
            "باتری گوشی چطوره",
            "باتری چطوره",
            "وضعیت باتری",
            "شارژ باتری",
            "شارژ گوشیم چقدر",
            "باتری چقدر",
            "شارژ گوشی",
            "چقدر شارژ",
            "درصد باتری",
            "وضعیت فضای ذخیره",
            "فضای ذخیره سازی",
            "فضای ذخیرهسازی",
            "device check",
            "inspect device",
        ),
        weak=("گوشی", "دستگاه", "بررسی", "بازبینی", "باتری", "باطری", "شارژ"),
        requires_any=_DEVICE_CONTEXT + ("باتری", "شارژ", "ذخیره", "storage"),
        autonomous=True,
        steps=(
            PlannedStep("runtime", "بررسی محیط اجرا و فضای ذخیرهسازی", "probe", ("termux.runtime", "termux.storage")),
            PlannedStep(
                "device-apis",
                "اجرای کاوشگرهای فقطخواندنی و کمخطر اندروید و ثبت شواهد",
                "probe",
                (
                    "termux_api.battery.read",
                    "termux_api.wifi.read",
                    "termux_api.audio.read",
                    "termux.shizuku",
                    "shizuku.device.info",
                    "shizuku.screen.state",
                ),
            ),
            PlannedStep("verify", "اعتبارسنجی شواهد و تهیهٔ گزارش فارسی", "report"),
        ),
    ),
    IntentSpec(
        id="code.modify",
        label="اصلاح کد",
        strong=("باگ", "bug", "debug", "دیباگ", "اصلاح کد", "برنامه‌نویسی", "code", "کد"),
        weak=("کد", "code", "پروژه", "project", "تست", "test"),
        autonomous=False,
        steps=(
            PlannedStep("select", "انتخاب ابزار کد", "read"),
            PlannedStep("execute", "اجرای تغییر کد از طریق درگاه Core", "action"),
            PlannedStep("verify", "تأیید نتیجه", "verify"),
        ),
        actions=("workspace.file.write", "workspace.code.search"),
    ),

    IntentSpec(
        id="native_termux_access",
        label="دسترسی واقعی به Termux بومی",
        strong=(
            "برو تو ترموکس",
            "برو داخل ترموکس",
            "برو داخل termux",
            "داخل termux",
            "وارد ترموکس",
            "ترموکس بومی",
            "native termux",
            "وضعیت محیط ترموکس",
            "محیط ترموکس",
            "ترموکسمو بررسی",
            "تو ترموکسم",
            "ترموکسم",
            "ترموکس من",
            "وضعیت ترموکس",
            "محیط واقعی ترموکس",
            "بررسی ترموکس",
            "چه پوشه ای",
            "پوشه ای هست",
            "کدوم پوشه",
            "مسیر فعلی",
            "مسیرت",
            "مسیر اجرایی",
        ),
        weak=("ترموکس", "termux", "محیط", "واقعی", "بررسی", "environment"),
        autonomous=True,
        steps=(
            PlannedStep("detect", "تشخیص محیط بومی Termux", "probe"),
            PlannedStep("execute", "اجرای دستورات تشخیصی واقعی", "action"),
            PlannedStep("verify", "تأیید خروجی و ثبت شواهد", "verify"),
        ),
        actions=("termux.shell.exec",),
    ),
    IntentSpec(
        id="terminal_inspection",
        label="بررسی ترمینال",
        strong=("بررسی ترمینال", "وضعیت ترمینال", "terminal inspection"),
        weak=("ترمینال", "terminal", "shell"),
        autonomous=True,
        steps=(
            PlannedStep("inspect", "بررسی ترمینال", "read"),
            PlannedStep("report", "گزارش", "report"),
        ),
        actions=("termux.shell.exec",),
    ),

    IntentSpec(
        id="general.chat",
        label="گفتگوی عمومی",
        strong=(),
        autonomous=False,
    ),
)
_SPEC_BY_ID = {spec.id: spec for spec in INTENTS}
_AUTONOMOUS = frozenset(
    spec.id
    for spec in INTENTS
    if spec.autonomous and spec.id not in {"general.chat", "conversation_act"}
)


@dataclass(slots=True)
class IntentContext:
    last_intent: str | None = None
    active_intent: str | None = None
    pending_approval: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "IntentContext":
        if not isinstance(value, dict):
            return cls()
        return cls(
            last_intent=value.get("last_intent") if isinstance(value.get("last_intent"), str) else None,
            active_intent=value.get("active_intent") if isinstance(value.get("active_intent"), str) else None,
            pending_approval=value.get("pending_approval") if isinstance(value.get("pending_approval"), str) else None,
        )


@dataclass(slots=True)
class IntentResult:
    id: str
    label: str
    confidence: float
    language: str
    entities: dict[str, Any] = field(default_factory=dict)
    rationale: list[str] = field(default_factory=list)
    plan: list[dict[str, Any]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    autonomous: bool = False
    context_used: bool = False
    normalized: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "confidence": round(self.confidence, 3),
            "language": self.language,
            "entities": self.entities,
            "rationale": self.rationale,
            "plan": self.plan,
            "actions": self.actions,
            "autonomous": self.autonomous,
            "context_used": self.context_used,
            "normalized": self.normalized,
        }


def _extract_entities(text: str, normalized: str) -> dict[str, Any]:
    entities: dict[str, Any] = {}
    profiles: list[str] = []
    for alias, profile in _PROFILE_ALIASES.items():
        if alias in normalized and profile not in profiles:
            profiles.append(profile)
    if profiles:
        entities["profiles"] = profiles
    packages = sorted(set(_PACKAGE.findall(normalized)))
    if packages:
        entities["packages"] = packages[:8]
    capabilities = sorted({match.group(0) for match in _CAPABILITY.finditer(normalized)})
    if capabilities:
        entities["capabilities"] = capabilities[:12]
    paths = sorted(set(_PATH.findall(text)))[:6]
    if paths:
        entities["paths"] = paths
    if any(word in normalized for word in _REPAIR_WORDS):
        entities["repair_requested"] = True
    if any(
        word in normalized
        for word in ("حرفه ای", "حرفه‌ای", "بهتر", "بهینه", "optimiz", "professional")
    ):
        entities["terminal_optimization_requested"] = True
    if any(
        word in normalized
        for word in ("پروفایل", "profile", "starship", "استارشیپ", "fastfetch", "پرامپت", "prompt")
    ):
        entities["terminal_profile_requested"] = True
    if any(word in normalized for word in ("اجباری", "force", "بازتولید")):
        entities["force_optimize"] = True
    if any(word in normalized for word in ("همه", "کامل", "every", "all")):
        entities["scope"] = "full"
    if "خاموش" in normalized or "off" in normalized:
        entities["desired_state"] = "off"
    elif "روشن" in normalized or " on" in f" {normalized}":
        entities["desired_state"] = "on"
    percentages = re.findall(r"(\d{1,3})\s*(?:%|درصد)", normalized)
    if percentages:
        entities["percentages"] = [int(value) for value in percentages[:4]]
    return entities


class IntentEngine:
    """Rule-first intent classifier with bounded typo tolerance."""

    threshold = 3.0

    def analyze(
        self, text: str, context: IntentContext | dict[str, Any] | None = None
    ) -> IntentResult:
        normalized = normalize_text(text)
        tokens = _tokens(normalized)
        language = "fa" if _PERSIAN.search(text or "") else "en"
        resolved_context = (
            context
            if isinstance(context, IntentContext)
            else IntentContext.from_dict(context)
        )
        entities = _extract_entities(text or "", normalized)
        if _is_small_talk(normalized):
            return IntentResult(
                id="general.chat",
                label=_SPEC_BY_ID["general.chat"].label,
                confidence=0.5,
                language=language,
                entities=entities,
                rationale=[
                    "ورودی یک احوال‌پرسی/گفتگوی کوتاه است؛ نیت دستگاه یا پروژه از آن "
                    "استنباط نمی‌شود و پاسخ با مدل زبانی ادامه می‌یابد."
                ],
                plan=[
                    PlannedStep(
                        "answer",
                        "پاسخ محاوره‌ای با مدل زبانی و بدون ادعای دسترسی به دستگاه",
                        "report",
                    ).to_dict()
                ],
                normalized=normalized,
            )

        if any(word in normalized for word in ("شعر", "poem", "غزل", "شعری")):
            return IntentResult(
                id="general.chat",
                label=_SPEC_BY_ID["general.chat"].label,
                confidence=0.5,
                language=language,
                entities=entities,
                rationale=["درخواست خلاقانه/شعر است؛ پاسخ با مدل زبانی."],
                plan=[
                    PlannedStep(
                        "answer",
                        "پاسخ با مدل زبانی",
                        "report",
                    ).to_dict()
                ],
                normalized=normalized,
            )

        best_spec: IntentSpec | None = None
        best_score = 0.0
        scored: list[tuple[float, IntentSpec, list[str]]] = []
        for spec in INTENTS:
            if spec.id == "general.chat":
                continue
            if spec.requires_any and not any(
                _match(normalized, tokens, item) for item in spec.requires_any
            ):
                continue
            score = 0.0
            evidence: list[str] = []
            for keyword in spec.strong:
                quality = _match(normalized, tokens, keyword)
                if quality:
                    score += 3.0 * quality
                    evidence.append(keyword)
            for keyword in spec.weak:
                quality = _match(normalized, tokens, keyword)
                if quality:
                    score += 1.0 * quality
                    evidence.append(keyword)
            if score:
                scored.append((score, spec, evidence))
                if score > best_score or (
                    score == best_score
                    and best_spec is not None
                    and spec.priority < best_spec.priority
                ):
                    best_spec, best_score = spec, score
        scored.sort(key=lambda item: (-item[0], item[1].priority))

        context_used = False
        selected_spec = best_spec if best_score >= self.threshold else None
        if selected_spec is None:
            inherited = self._follow_up(resolved_context, normalized)
            if inherited is not None:
                selected_spec = inherited
                best_score = 2.4
                context_used = True

        if selected_spec is None or selected_spec.id == "general.chat":
            return IntentResult(
                id="general.chat",
                label=_SPEC_BY_ID["general.chat"].label,
                confidence=0.35 if not best_score else min(0.6, best_score / 10),
                language=language,
                entities=entities,
                rationale=["هیچ الگوی محلی با اطمینان کافی مطابقت نداشت؛ پاسخ با مدل زبانی ادامه می‌یابد."],
                plan=[
                    PlannedStep(
                        "answer",
                        "پاسخ با مدل زبانی و بدون ادعای دسترسی به دستگاه",
                        "report",
                    ).to_dict()
                ],
                normalized=normalized,
            )

        best_spec = selected_spec
        # A question about the current folder is an inspection, not a request
        # to create a folder. Without this guard the strong «پوشه» cue used by
        # filesystem.create wins and sends a read-only path question to a
        # provider (whose fallback may be the GitHub model route).
        _path_question = any(
            cue in normalized
            for cue in ("چه پوشه", "پوشه ای هست", "پوشه هست", "کدوم پوشه", "مسیر فعلی")
        )
        _create_verb = any(
            verb in normalized
            for verb in ("بساز", "ایجاد", "ساخت", "mkdir", "create", "make")
        )
        if _path_question and not _create_verb and best_spec.id == "filesystem.create":
            best_spec = _SPEC_BY_ID["native_termux_access"]
            best_score = max(best_score, 3.0)
        # Conversation save/export must not become persistent personal memory.
        if best_spec is not None and best_spec.id == "memory.save":
            if any(word in normalized for word in ("گفتگو", "چت", "مکالمه", "conversation")):
                conv_spec = _SPEC_BY_ID.get("conversation_act")
                if conv_spec is not None:
                    best_spec = conv_spec
                    best_score = max(best_score, 3.0)
        confidence = min(0.98, 0.42 + best_score / 12)
        rationale = self._rationale(best_spec, scored, context_used, resolved_context)
        actions = list(best_spec.actions)
        if best_spec.id == "terminal.profile.audit" and entities.get("repair_requested"):
            rationale.append("کاربر اصلاح را صریحاً خواسته است؛ اعمال پروفایل از درگاه تأیید عبور می‌کند.")
        if best_spec.id == "device.diagnose" and entities.get("repair_requested"):
            rationale.append(
                "کاربر رفع مشکل را خواسته است؛ این تحلیل فقط گزارش می‌دهد و هر تغییر "
                "بعدی از درگاه اجرا و تأیید یک‌بارمصرف عبور می‌کند."
            )
        return IntentResult(
            id=best_spec.id,
            label=best_spec.label,
            confidence=confidence,
            language=language,
            entities=entities,
            rationale=rationale,
            plan=[step.to_dict() for step in best_spec.steps],
            actions=actions,
            autonomous=best_spec.id in _AUTONOMOUS,
            context_used=context_used,
            normalized=normalized,
        )

    @staticmethod
    def _follow_up(context: IntentContext, normalized: str) -> IntentSpec | None:
        candidate = context.active_intent or context.last_intent
        if not candidate or candidate not in _SPEC_BY_ID:
            return None
        # Only an explicit follow-up or an apply/repair phrase may inherit the
        # previous intent.  A short unrelated sentence ("چطوری") must never
        # repeat the previous autonomous action and its canned report.
        explicit = any(
            re.search(rf"(^|\s){re.escape(word)}(\s|$)", normalized)
            for word in _FOLLOWUPS
        )
        repair = any(word in normalized for word in _REPAIR_WORDS)
        if repair and candidate == "device.inspect":
            # A fix request after a plain check is a diagnosis/repair request,
            # not another silent repetition of the read-only report.
            return _SPEC_BY_ID["device.diagnose"]
        if explicit or repair:
            return _SPEC_BY_ID[candidate]
        return None

    @staticmethod
    def _rationale(
        spec: IntentSpec,
        scored: list[tuple[float, IntentSpec, list[str]]],
        context_used: bool,
        context: IntentContext,
    ) -> list[str]:
        evidence = next((item[2] for item in scored if item[1].id == spec.id), [])
        parts = [
            f"نیت «{spec.label}» با شواهد واژگانی {', '.join(dict.fromkeys(evidence[:6])) or '—'} تشخیص داده شد."
        ]
        if context_used:
            parts.append(
                f"درخواست کوتاه بود و از زمینهٔ مکالمه (نیت قبلی: {context.active_intent or context.last_intent}) تکمیل شد."
            )
        if spec.id == "conversation_act":
            parts.append("پاسخ محاوره‌ای است و هیچ مجوز دستگاه یا اقدامی را القا نمی‌کند.")
        if context.pending_approval:
            parts.append("یک تأیید در انتظار وجود دارد؛ عملیات جدید بدون بستن آن اجرا نمی‌شود.")
        return parts


def _is_small_talk(normalized: str) -> bool:
    if not normalized:
        return False
    if any(word in normalized for word in _DOMAIN_WORDS):
        return False
    return any(
        re.search(rf"(^|\s){re.escape(word)}(\s|$)", normalized)
        for word in _SMALL_TALK
    )
