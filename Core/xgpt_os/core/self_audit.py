"""Evidence-based self-audit with root-cause analysis and bounded self-healing.

The audit does not guess: every diagnosis points at collected evidence from the
running service (diagnostics checks, runtime log signatures, SQLite integrity,
SPA build freshness, capability probes, recent mission outcomes, process
metrics, and file permissions). Repairs are limited to the existing allowlisted
diagnostics repairs; anything that changes code or configuration needs an
explicit user action and is reported as such.

The report is persisted to the private state directory so the dashboard can
show the latest run after a restart, and the scheduler in ``app.py`` refreshes
it periodically without user interaction.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from xgpt_os.config import Settings
from xgpt_os.core.diagnostics import REPAIRS, SystemDiagnostics
from xgpt_os.core.tools import tool_registry
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.security import redact_secrets

LOG_SIGNATURES: dict[str, re.Pattern[str]] = {
    "traceback": re.compile(r"Traceback \(most recent call last\)"),
    "database_locked": re.compile(r"database is locked", re.IGNORECASE),
    "address_in_use": re.compile(r"address already in use", re.IGNORECASE),
    "module_missing": re.compile(r"(ModuleNotFoundError|ImportError:)", re.IGNORECASE),
    "permission": re.compile(r"(PermissionError|Permission denied)", re.IGNORECASE),
    "connection": re.compile(
        r"(connection refused|connect timeout|timed out|temporary failure in name resolution)",
        re.IGNORECASE,
    ),
    "memory": re.compile(r"(MemoryError|Out of memory|Killed process)", re.IGNORECASE),
}

LOG_RULES: dict[str, tuple[str, str, str]] = {
    "traceback": (
        "critical",
        "استثنای مدیریت‌نشده در رانتایم",
        "آخرین Traceback و مسیر فایل را از شواهد بخوانید، علت را در همان تابع بازتولید و "
        "با یک تست پوشش دهید؛ سپس سرویس را دوباره راه‌اندازی کنید.",
    ),
    "database_locked": (
        "warning",
        "رقابت نوشتن روی SQLite",
        "هم‌زمانی نوشتن یا تراکنش طولانی باعث قفل شده است. سرویس را یک‌بار بازنشانی کنید و "
        "از اجرای تست‌ها روی همان پایگاه‌دادهٔ زنده خودداری کنید.",
    ),
    "address_in_use": (
        "critical",
        "تداخل پورت شنونده",
        "پورت ۴۱۸۱۳ توسط فرایند دیگری گرفته شده است. فرایند مزاحم را ببندید یا پورت را در "
        "پیکربندی تغییر دهید و سرویس را دوباره راه‌اندازی کنید.",
    ),
    "module_missing": (
        "critical",
        "ناهم‌خوانی وابستگی‌های پایتون",
        "محیط مجازی با کد هم‌گام نیست. دستور `pip install -e \".[dev]\"` را در Core اجرا و "
        "سرویس را بازنشانی کنید.",
    ),
    "permission": (
        "warning",
        "دسترسی فایل رد شده است",
        "مالکیت و مجوز فایل/پوشهٔ ذکرشده در شواهد را اصلاح کنید؛ برای پوشهٔ داده، "
        "ترمیم «dirs.ensure» مجوز ۷۰۰ را بازمی‌گرداند.",
    ),
    "connection": (
        "warning",
        "خطای شبکه یا مسیر مدل",
        "اتصال شبکه و آدرس ارائه‌دهنده را بررسی کنید. اگر فقط یک مسیر خطا می‌دهد، "
        "همان مسیر را غیرفعال یا جایگزین کنید؛ Circuit Breaker پس از بهبود خودبازیابی می‌شود.",
    ),
    "memory": (
        "critical",
        "فشار حافظه یا خاتمهٔ فرایند",
        "مصرف حافظه را با `VmRSS` در شواهد ببینید؛ نشست‌های سنگین را ببندید و سرویس را "
        "دوباره راه‌اندازی کنید.",
    ),
}

CHECK_CAUSES: dict[str, tuple[str, str]] = {
    "database": (
        "پایگاه‌دادهٔ SQLite پاسخ نمی‌دهد یا آسیب دیده است.",
        "از پشتیبان معتبر بازگردانید، مجوز پوشهٔ داده را بررسی کنید و سرویس را دوباره "
        "راه‌اندازی کنید.",
    ),
    "data_dir": (
        "پوشهٔ داده قابل نوشتن نیست؛ رانتایم نمی‌تواند وضعیت را ذخیره کند.",
        "ترمیم «dirs.ensure» را اجرا کنید تا پوشه‌ها با مجوز ۷۰۰ ساخته شوند.",
    ),
    "disk": (
        "فضای آزاد برای پایگاه‌داده، لاگ و بیلد فرانت کافی نیست.",
        "فایل‌های موقت و بیلدهای قدیمی را پاک کنید؛ حداقل ۲۵۶ مگابایت آزاد نگه دارید.",
    ),
    "port": (
        "شنوندهٔ محلی پاسخ نمی‌دهد؛ سرویس متوقف شده یا پورت اشغال است.",
        "وضعیت سرویس را با `sv status xgpt` ببینید و در صورت تداخل، فرایند مزاحم را ببندید.",
    ),
    "imports": (
        "یک یا چند ماژول حیاتی import نمی‌شوند؛ محیط نصب ناقص است.",
        "در Core دستور `pip install -e \".[dev]\"` را اجرا و سرویس را بازنشانی کنید.",
    ),
    "providers": (
        "هیچ مسیر مدل تأییدشده‌ای در دسترس نیست.",
        "کلید و آدرس ارائه‌دهنده را بررسی کنید، کاتالوگ را تازه کنید و یک مسیر رایگان را "
        "آزمایش کنید.",
    ),
    "terminal": (
        "پیکربندی shell خطای نحوی دارد یا راه‌اندازی آن ناموفق است.",
        "پروفایل فعال را بازگردانید (rollback) و فایل rc را با `zsh -n` بررسی کنید.",
    ),
    "gateway": (
        "درگاه اجرای تایپ‌شده عملیاتی ثبت نکرده است؛ ابزارها قابل اجرا نیستند.",
        "ثبت ابزارها را در startup بررسی کنید و سرویس را دوباره راه‌اندازی کنید.",
    ),
    "shizuku": (
        "پل Shizuku در دسترس نیست؛ سرویس Shizuku متوقف یا مجوز آن لغو شده است.",
        "اپ Shizuku را باز کنید و Start را بزنید؛ سپس توانایی‌ها را دوباره بررسی کنید.",
    ),
}

CAPABILITY_CAUSES: dict[str, tuple[str, str, bool]] = {
    "DISCONNECTED": (
        "سرویس یا پل لازم قطع است (برای Shizuku معمولاً سرویس متوقف شده).",
        "اپ Shizuku را باز و Start کنید؛ سپس «بررسی دوباره» را اجرا کنید.",
        True,
    ),
    "PERMISSION_REQUIRED": (
        "مجوز اندروید یا افزونهٔ Termux:API داده نشده است.",
        "مجوز مربوطه را در تنظیمات اندروید/Termux:API بدهید و بررسی را تکرار کنید.",
        False,
    ),
    "NOT_INSTALLED": (
        "بستهٔ ابزار لازم روی دستگاه نصب نیست.",
        "بستهٔ ذکرشده در شواهد را با pkg نصب کنید؛ بررسی خودکار بعدی آن را فعال می‌کند.",
        False,
    ),
    "BLOCKED_BY_SYSTEM": (
        "سیستم‌عامل (MIUI/Doze) اجرای پس‌زمینه را محدود کرده است.",
        "Termux و Shizuku را از بهینه‌سازی باتری معاف کنید و سرویس را دستی Start کنید؛ "
        "این محدودیت بدون روت/ADB خودکار برداشته نمی‌شود.",
        False,
    ),
    "DEGRADED": (
        "پاسخ دستگاه دریافت شد اما ساختار آن با انتظار XGPT هم‌خوان نبود.",
        "نسخهٔ اندروید/افزونه را بررسی کنید؛ این وضعیت هرگز موفقیت تلقی نمی‌شود.",
        True,
    ),
    "UNKNOWN": (
        "کاوشگر این توانایی هنوز اجرا نشده یا نتیجه‌اش تازه نیست.",
        "بررسی همهٔ توانایی‌ها را اجرا کنید تا شواهد واقعی ثبت شود.",
        True,
    ),
    "ERROR": (
        "کاوشگر با خطای اجرایی متوقف شد.",
        "پیام خطا را از شواهد بخوانید و وابستگی یا مجوز مربوطه را اصلاح کنید.",
        False,
    ),
}

AUTO_REPAIR_COOLDOWN_SECONDS = 3600


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class SelfAudit:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        registry: CapabilityRegistry,
        diagnostics: SystemDiagnostics,
        gateway: Any,
        *,
        project_root: Path | None = None,
        frontend_dist: Path | None = None,
        log_path: Path | None = None,
    ):
        self.settings = settings
        self.database = database
        self.registry = registry
        self.diagnostics = diagnostics
        self.gateway = gateway
        self.project_root = project_root or Path(__file__).resolve().parents[2]
        self.frontend_dist = frontend_dist or self.project_root / "frontend" / "dist"
        self.log_path = log_path or self.project_root / ".xgpt-runtime.log"
        self._lock = threading.RLock()
        self._latest: dict[str, Any] | None = None
        self._last_repair: dict[str, float] = {}

    # ------------------------------------------------------------------ public
    def report(self, *, fresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if fresh or self._latest is None:
                self._latest = self._run_locked()
            return self._latest

    def run(self) -> dict[str, Any]:
        with self._lock:
            self._latest = self._run_locked()
            return self._latest

    async def heal(self) -> dict[str, Any]:
        """Apply only allowlisted, low-risk repairs for auto-fixable findings."""

        report = await asyncio.to_thread(self.run)
        performed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        now = time.monotonic()
        for diagnosis in report["diagnoses"]:
            repair = diagnosis.get("repair")
            if not repair or not diagnosis.get("auto_fixable"):
                continue
            if repair not in REPAIRS:
                continue
            last = self._last_repair.get(repair, 0.0)
            if now - last < AUTO_REPAIR_COOLDOWN_SECONDS:
                skipped.append(
                    {
                        "repair": repair,
                        "reason": "cooldown",
                        "retry_in_seconds": int(AUTO_REPAIR_COOLDOWN_SECONDS - (now - last)),
                    }
                )
                continue
            try:
                result = await self.diagnostics.repair(repair)
            except Exception as exc:  # pragma: no cover - defensive
                performed.append({"repair": repair, "ok": False, "error": str(exc)})
                continue
            self._last_repair[repair] = time.monotonic()
            performed.append(
                {
                    "repair": repair,
                    "ok": True,
                    "before": result["before"],
                    "after": result["after"],
                }
            )
        healed = await asyncio.to_thread(self.run) if performed else report
        if performed:
            self.database.add_audit(
                "core",
                "selfcheck.heal",
                "ALLOW",
                {"performed": performed, "skipped": skipped, "state": healed["state"]},
            )
        return {"performed": performed, "skipped": skipped, "report": healed}

    # ----------------------------------------------------------------- internal
    def _run_locked(self) -> dict[str, Any]:
        started = time.monotonic()
        evidence = self._collect()
        diagnoses = self._analyze(evidence)
        critical = sum(1 for item in diagnoses if item["severity"] == "critical")
        warning = sum(1 for item in diagnoses if item["severity"] == "warning")
        info = sum(1 for item in diagnoses if item["severity"] == "info")
        state = "ERROR" if critical else ("DEGRADED" if warning else "HEALTHY")
        report = {
            "state": state,
            "checked_at": _utc_now(),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "health_score": max(0, 100 - 25 * critical - 10 * warning),
            "counts": {
                "critical": critical,
                "warning": warning,
                "info": info,
                "diagnoses": len(diagnoses),
            },
            "diagnoses": diagnoses,
            "upgrade_plan": self._upgrade_plan(diagnoses, evidence),
            "coverage": evidence["coverage"],
            "evidence": evidence,
            "auto_repairs": sorted(
                {
                    item["repair"]
                    for item in diagnoses
                    if item.get("auto_fixable") and item.get("repair")
                }
            ),
        }
        report["health_dimensions"] = self._health_dimensions(evidence)
        self._persist(report)
        return report

    def _health_dimensions(self, evidence: dict[str, Any]) -> dict[str, Any]:
        """Expose time-scoped evidence without changing the severity score.

        Runtime diagnostics, provider state, historical mission outcomes, and
        test suites are different dimensions. This helper only labels them.
        """
        diagnostics = evidence.get("diagnostics") or {}
        checks = diagnostics.get("checks") or []
        provider = next((item for item in checks if item.get("id") == "providers"), {})
        provider_evidence = provider.get("evidence") or {}
        missions = evidence.get("missions") or {}
        supervisor = evidence.get("supervisor") or {}
        return {
            "current_runtime": {
                "diagnostics_state": diagnostics.get("state"),
                "supervisor_state": supervisor.get("state"),
                "database_state": (evidence.get("database") or {}).get("quick_check"),
            },
            "provider": {
                "check_status": provider.get("status"),
                "aggregate_state": provider_evidence.get("aggregate_state"),
                "available_routes": provider_evidence.get("available_routes") or [],
                "auth_failed_routes": provider_evidence.get("auth_failed_routes") or [],
            },
            "recent_missions": {
                "window": missions.get("window"),
                "recent_failure_count": missions.get("recent_failure_count", 0),
                "recent_completed_count": missions.get("recent_completed_count", 0),
                "last_completed_at": missions.get("last_completed_at"),
                "newest_outcome": missions.get("newest_outcome"),
                "failures_after_last_success": missions.get("failures_after_last_success", False),
                "success_after_last_failure": missions.get("success_after_last_failure", False),
            },
            "tests": {
                "collected": False,
                "reason": (
                    "selfcheck recomputes runtime/provider/mission evidence only; "
                    "pytest/vitest suites are run separately by Core/scripts/verify.sh"
                ),
            },
        }

    def _collect(self) -> dict[str, Any]:
        capabilities = self.registry.list()
        actions = sorted(self.gateway.actions)
        tools = tool_registry(self.gateway)
        evidence = {
            "runtime": {
                "pid": os.getpid(),
                "environment": self.settings.environment,
                "host": self.settings.host,
                "port": self.settings.port,
                "termux_actions": self.settings.enable_termux_actions,
                "shell_exec": self.settings.enable_shell_exec,
            },
            "diagnostics": self.diagnostics.run(),
            "log": self._log_evidence(),
            "database": self._database_evidence(),
            "frontend": self._frontend_evidence(),
            "capabilities": [
                {
                    "id": item["id"],
                    "state": item["state"],
                    "reason": item.get("failure_reason"),
                    "checked_at": item.get("last_checked_at"),
                }
                for item in capabilities
            ],
            "missions": self._mission_evidence(),
            "process": self._process_evidence(),
            "permissions": self._permission_evidence(),
            "gateway": {"actions": actions, "tools": len(tools)},
            "supervisor": self._supervisor_evidence(),
        }
        evidence["coverage"] = self._coverage(evidence)
        return evidence

    def _log_evidence(self) -> dict[str, Any]:
        path = self.log_path
        if not path.is_file():
            return {"path": str(path), "exists": False, "counts": {}, "samples": {}}
        try:
            size = path.stat().st_size
            with path.open("rb") as handle:
                handle.seek(max(0, size - 131_072))
                text = handle.read().decode("utf-8", errors="replace")
        except OSError as exc:
            return {
                "path": str(path),
                "exists": True,
                "error": str(exc),
                "counts": {},
                "samples": {},
            }
        counts: dict[str, int] = {}
        samples: dict[str, str] = {}
        for name, pattern in LOG_SIGNATURES.items():
            matches = pattern.findall(text)
            if matches:
                counts[name] = len(matches)
                line = next(
                    (row for row in reversed(text.splitlines()) if pattern.search(row)),
                    "",
                )
                samples[name] = redact_secrets(line.strip())[:240]
        error_lines = len(re.findall(r"\b(ERROR|CRITICAL)\b", text))
        return {
            "path": str(path),
            "exists": True,
            "bytes": size,
            "scanned_bytes": min(size, 131_072),
            "error_lines": error_lines,
            "counts": counts,
            "samples": samples,
        }

    def _database_evidence(self) -> dict[str, Any]:
        path = Path(self.settings.database_path)
        evidence: dict[str, Any] = {"path": str(path), "exists": path.exists()}
        try:
            with self.database.connect() as db:
                quick = db.execute("PRAGMA quick_check").fetchone()[0]
                mode = db.execute("PRAGMA journal_mode").fetchone()[0]
                pages = db.execute("PRAGMA page_count").fetchone()[0]
                page_size = db.execute("PRAGMA page_size").fetchone()[0]
            evidence.update(
                {
                    "quick_check": str(quick),
                    "journal_mode": str(mode),
                    "size_mb": round(pages * page_size / (1024 * 1024), 2),
                }
            )
        except Exception as exc:
            evidence.update({"quick_check": "error", "error": str(exc)})
        wal = Path(str(path) + "-wal")
        if wal.exists():
            evidence["wal_mb"] = round(wal.stat().st_size / (1024 * 1024), 2)
        return evidence

    def _frontend_evidence(self) -> dict[str, Any]:
        index = self.frontend_dist / "index.html"
        source = self.frontend_dist.parent / "src"
        evidence: dict[str, Any] = {
            "dist": str(self.frontend_dist),
            "index_exists": index.is_file(),
            "stale": False,
        }
        if not index.is_file():
            return evidence
        html = index.read_text(encoding="utf-8", errors="replace")
        assets = re.findall(r"/assets/[A-Za-z0-9._-]+", html)
        missing = [
            asset
            for asset in assets
            if not (self.frontend_dist / asset.lstrip("/")).is_file()
        ]
        newest_source = 0.0
        if source.is_dir():
            for candidate in source.rglob("*"):
                if not candidate.is_file() or candidate.suffix not in {".ts", ".tsx", ".css", ".html"}:
                    continue
                # Test files do not ship in the PWA bundle; changing one must not
                # make a current build look stale.
                if candidate.name.endswith((".test.ts", ".test.tsx")) or "__tests__" in candidate.parts:
                    continue
                newest_source = max(newest_source, candidate.stat().st_mtime)
        evidence.update(
            {
                "assets": assets,
                "missing_assets": missing,
                "index_mtime": index.stat().st_mtime,
                "newest_source_mtime": newest_source or None,
                "stale": bool(newest_source and index.stat().st_mtime + 2 < newest_source),
            }
        )
        return evidence

    def _mission_evidence(self) -> dict[str, Any]:
        rows = self.database.list_missions(200)
        generated_at = datetime.now(UTC)
        cutoff = generated_at - timedelta(hours=24)
        statuses: dict[str, int] = {}
        recent_failures: list[dict[str, Any]] = []
        completed_times: list[datetime] = []
        failure_times: list[datetime] = []
        newest: tuple[datetime, dict[str, Any]] | None = None
        for row in rows:
            statuses[row["status"]] = statuses.get(row["status"], 0) + 1
            updated = _parse_time(row["updated_at"])
            if updated and (newest is None or updated > newest[0]):
                newest = (updated, row)
            if updated and row["status"] == "completed" and updated >= cutoff:
                completed_times.append(updated)
            if row["status"] not in {"failed", "blocked_provider"}:
                continue
            if updated and updated >= cutoff:
                failure_times.append(updated)
                recent_failures.append(
                    {
                        "id": row["id"],
                        "status": row["status"],
                        "reason": row["failure_reason"],
                        "updated_at": row["updated_at"],
                    }
                )
        last_completed = max(completed_times) if completed_times else None
        return {
            "total": len(rows),
            "statuses": statuses,
            "window": {
                "hours": 24,
                "basis": "updated_at",
                "starts_at": cutoff.isoformat(),
                "generated_at": generated_at.isoformat(),
            },
            "recent_failure_count": len(recent_failures),
            "recent_blocked_count": sum(
                1 for item in recent_failures if item["status"] == "blocked_provider"
            ),
            "recent_failures": recent_failures[:10],
            "recent_completed_count": len(completed_times),
            "last_completed_at": last_completed.isoformat() if last_completed else None,
            "newest_outcome": (
                {"status": newest[1]["status"], "updated_at": newest[1]["updated_at"]}
                if newest
                else None
            ),
            "failures_after_last_success": bool(
                last_completed and any(item > last_completed for item in failure_times)
            ),
            "success_after_last_failure": bool(
                last_completed and any(item < last_completed for item in failure_times)
            ),
        }

    def _process_evidence(self) -> dict[str, Any]:
        evidence: dict[str, Any] = {"pid": os.getpid()}
        try:
            status = Path("/proc/self/status").read_text(encoding="utf-8", errors="replace")
            rss = re.search(r"VmRSS:\s+(\d+) kB", status)
            threads = re.search(r"Threads:\s+(\d+)", status)
            if rss:
                evidence["rss_mb"] = round(int(rss.group(1)) / 1024, 1)
            if threads:
                evidence["threads"] = int(threads.group(1))
        except OSError:
            pass
        return evidence

    def _permission_evidence(self) -> dict[str, Any]:
        evidence: dict[str, Any] = {}
        for label, path in (
            ("data_dir", Path(self.settings.data_dir)),
            ("env_file", self.project_root / ".env"),
        ):
            if not path.exists():
                evidence[label] = {"path": str(path), "exists": False}
                continue
            try:
                mode = path.stat().st_mode & 0o777
            except OSError:
                continue
            evidence[label] = {
                "path": str(path),
                "exists": True,
                "mode": oct(mode),
                "exposed": bool(mode & 0o077),
            }
        return evidence

    def _supervisor_evidence(self) -> dict[str, Any]:
        if self.settings.environment == "test" or shutil.which("sv") is None:
            return {"available": False}
        try:
            completed = subprocess.run(
                ["sv", "status", "xgpt"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"available": True, "error": str(exc)}
        output = (completed.stdout or completed.stderr).strip()
        return {
            "available": True,
            "state": "running" if output.startswith("run:") else "not-running",
            "output": output[:240],
        }

    def _coverage(self, evidence: dict[str, Any]) -> dict[str, Any]:
        capabilities = evidence["capabilities"]
        actions = evidence["gateway"]["actions"]
        available = [item["id"] for item in capabilities if item["state"] == "AVAILABLE"]
        never_checked = [item["id"] for item in capabilities if not item["checked_at"]]
        with_actions: list[str] = []
        without_actions: list[str] = []
        for item in capabilities:
            prefix = self._action_prefix(item["id"])
            if prefix is None:
                continue
            if any(action.startswith(prefix) for action in actions):
                with_actions.append(item["id"])
            else:
                without_actions.append(item["id"])
        return {
            "capabilities": len(capabilities),
            "available": len(available),
            "never_checked": never_checked,
            "actions": len(actions),
            "tools": evidence["gateway"]["tools"],
            "with_actions": with_actions,
            "probe_only": without_actions,
        }

    @staticmethod
    def _action_prefix(capability_id: str) -> str | None:
        if capability_id.startswith("termux_api."):
            return "termux."
        if capability_id == "termux.shizuku" or capability_id.startswith("shizuku."):
            return "shizuku."
        if capability_id.startswith("terminal."):
            return "terminal."
        return None

    # --------------------------------------------------------------------- plan
    def _upgrade_plan(
        self, diagnoses: list[dict[str, Any]], evidence: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Turn findings into an ordered upgrade plan with explicit risk levels.

        Only allowlisted diagnostics repairs are marked automatic. Everything
        else is a manual step with the exact command or action taken from the
        remediation text, so the dashboard never promises a change it cannot
        make safely on its own.
        """

        severity_rank = {"critical": 0, "warning": 1, "info": 2}
        risk_for = {"critical": "high", "warning": "medium", "info": "low"}
        steps: list[dict[str, Any]] = []
        for diagnosis in diagnoses:
            command_match = re.search(r"`([^`]+)`", diagnosis["remediation"])
            automatic = bool(diagnosis.get("auto_fixable") and diagnosis.get("repair"))
            steps.append(
                {
                    "id": f"plan:{diagnosis['id']}",
                    "title": diagnosis["title"],
                    "detail": diagnosis["remediation"],
                    "command": command_match.group(1) if command_match else None,
                    "severity": diagnosis["severity"],
                    "risk": "low" if automatic else risk_for[diagnosis["severity"]],
                    "automatic": automatic,
                    "requires_approval": not automatic,
                }
            )
        coverage = evidence["coverage"]
        if coverage["probe_only"]:
            steps.append(
                {
                    "id": "plan:coverage-actions",
                    "title": f"{len(coverage['probe_only'])} توانایی فقط کاوش دارد",
                    "detail": (
                        "برای این توانایی‌ها عملیات تایپ‌شده روی درگاه اجرا ثبت نشده است؛ "
                        "تنها وضعیت آن‌ها خوانده می‌شود. اگر اقدام واقعی لازم است، یک "
                        "ActionSpec با سطح ریسک مناسب اضافه کنید."
                    ),
                    "command": None,
                    "severity": "info",
                    "risk": "medium",
                    "automatic": False,
                    "requires_approval": True,
                }
            )
        steps.sort(key=lambda item: (severity_rank[item["severity"]], not item["automatic"]))
        return steps

    # ----------------------------------------------------------------- analysis
    def _analyze(self, evidence: dict[str, Any]) -> list[dict[str, Any]]:
        diagnoses: list[dict[str, Any]] = []
        diagnoses.extend(self._diagnose_checks(evidence))
        diagnoses.extend(self._diagnose_log(evidence["log"]))
        diagnoses.extend(self._diagnose_database(evidence["database"]))
        diagnoses.extend(self._diagnose_frontend(evidence["frontend"]))
        diagnoses.extend(self._diagnose_capabilities(evidence["capabilities"]))
        diagnoses.extend(self._diagnose_missions(evidence["missions"]))
        diagnoses.extend(self._diagnose_process(evidence["process"]))
        diagnoses.extend(self._diagnose_permissions(evidence["permissions"]))
        severity_rank = {"critical": 0, "warning": 1, "info": 2}
        return sorted(
            diagnoses,
            key=lambda item: (severity_rank[item["severity"]], item["id"]),
        )

    def _diagnosis(
        self,
        diagnosis_id: str,
        severity: str,
        title: str,
        cause: str,
        remediation: str,
        *,
        evidence: dict[str, Any] | None = None,
        repair: str | None = None,
        auto_fixable: bool = False,
        confidence: str = "high",
    ) -> dict[str, Any]:
        return {
            "id": diagnosis_id,
            "severity": severity,
            "title": title,
            "cause": cause,
            "evidence": evidence or {},
            "remediation": remediation,
            "repair": repair if repair in REPAIRS else None,
            "auto_fixable": bool(auto_fixable and repair in REPAIRS),
            "confidence": confidence,
        }

    def _diagnose_checks(self, evidence: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for check in evidence["diagnostics"]["checks"]:
            if check["status"] not in {"warning", "error"}:
                continue
            if check["id"] in {"logs", "capabilities"}:
                continue
            cause, remediation = CHECK_CAUSES.get(
                check["id"],
                (
                    "یک بررسی رانتایم ناموفق شد.",
                    "جزئیات شواهد را بخوانید و سرویس را دوباره بررسی کنید.",
                ),
            )
            out.append(
                self._diagnosis(
                    f"check:{check['id']}",
                    "critical" if check["status"] == "error" else "warning",
                    check["title"],
                    cause,
                    remediation,
                    evidence={"detail": check["detail"], **check.get("evidence", {})},
                    repair=check.get("repair"),
                    auto_fixable=check.get("repair") == "dirs.ensure",
                )
            )
        return out

    def _diagnose_log(self, log: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name, count in (log.get("counts") or {}).items():
            rule = LOG_RULES.get(name)
            if rule is None:
                continue
            severity, title, remediation = rule
            out.append(
                self._diagnosis(
                    f"log:{name}",
                    severity,
                    title,
                    f"الگوی «{name}» در {count} خط از لاگ اجرا دیده شد.",
                    remediation,
                    evidence={"count": count, "sample": log.get("samples", {}).get(name, "")},
                )
            )
        return out

    def _diagnose_database(self, database: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if database.get("quick_check") not in {None, "ok"}:
            out.append(
                self._diagnosis(
                    "database:integrity",
                    "critical",
                    "یکپارچگی پایگاه‌داده تأیید نشد",
                    "نتیجهٔ PRAGMA quick_check غیر از ok است؛ ساختار فایل ممکن است آسیب دیده باشد.",
                    "سرویس را متوقف کنید، از فایل پایگاه‌داده نسخهٔ پشتیبان بگیرید و با ابزار "
                    "sqlite3 یکپارچگی را ترمیم یا از پشتیبان بازگردانی کنید.",
                    evidence=database,
                )
            )
        if (database.get("wal_mb") or 0) > 256:
            out.append(
                self._diagnosis(
                    "database:wal",
                    "warning",
                    "فایل WAL بزرگ شده است",
                    f"فایل WAL حدود {database['wal_mb']} مگابایت است؛ نوشتن‌های طولانی یا "
                    "checkpoint نشده باعث رشد آن می‌شود.",
                    "یک‌بار سرویس را بازنشانی کنید تا checkpoint انجام شود و نوشتن‌های سنگین را "
                    "دسته‌بندی کنید.",
                    evidence={
                        "wal_mb": database["wal_mb"],
                        "journal_mode": database.get("journal_mode"),
                    },
                )
            )
        return out

    def _diagnose_frontend(self, frontend: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if frontend.get("missing_assets"):
            out.append(
                self._diagnosis(
                    "frontend:missing-assets",
                    "critical",
                    "دارایی‌های SPA روی دیسک نیست",
                    "index.html به فایل‌هایی اشاره می‌کند که در dist وجود ندارند؛ صفحه سفید یا "
                    "نسخهٔ ناقص سرو می‌شود.",
                    "در Core/frontend دستور `npm run build` را اجرا کنید تا dist کامل بازسازی شود.",
                    evidence={"missing": frontend["missing_assets"], "dist": frontend["dist"]},
                )
            )
        elif frontend.get("stale"):
            out.append(
                self._diagnosis(
                    "frontend:stale",
                    "warning",
                    "بیلد فرانت با کد هم‌گام نیست",
                    "زمان تغییر index.html قدیمی‌تر از جدیدترین فایل src است؛ نسخهٔ سروشده "
                    "تغییرات جدید رابط را ندارد.",
                    "در Core/frontend دستور `npm run build` را اجرا و صفحه را دوباره "
                    "بارگذاری کنید.",
                    evidence={
                        "index_mtime": frontend.get("index_mtime"),
                        "newest_source_mtime": frontend.get("newest_source_mtime"),
                    },
                )
            )
        return out

    def _diagnose_capabilities(self, capabilities: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in capabilities:
            if item["state"] == "AVAILABLE":
                continue
            grouped.setdefault(item["state"], []).append(item)
        for state, items in sorted(grouped.items()):
            cause, remediation, auto = CAPABILITY_CAUSES.get(
                state,
                (
                    "کاوشگر این توانایی در آخرین اجرا موفق نبود.",
                    "پیام خطای شواهد را بررسی و بررسی دوباره را اجرا کنید.",
                    False,
                ),
            )
            reasons = sorted({str(item["reason"]) for item in items if item.get("reason")})
            out.append(
                self._diagnosis(
                    f"capabilities:{state.lower()}",
                    "warning" if state in {"DISCONNECTED", "DEGRADED", "UNKNOWN"} else "critical",
                    f"{len(items)} توانایی در وضعیت {state}",
                    cause,
                    remediation,
                    evidence={
                        "state": state,
                        "ids": [item["id"] for item in items[:20]],
                        "reasons": reasons[:5],
                    },
                    repair="capabilities.recheck",
                    auto_fixable=auto,
                )
            )
        reported = {item["id"] for items in grouped.values() for item in items}
        never = [
            item["id"]
            for item in capabilities
            if not item["checked_at"] and item["id"] not in reported
        ]
        if never:
            out.append(
                self._diagnosis(
                    "capabilities:never-checked",
                    "info",
                    f"{len(never)} توانایی هرگز آزمون نشده است",
                    "برای این توانایی‌ها شاهد واقعی ثبت نشده؛ وضعیت آن‌ها را نمی‌توان «در دسترس» "
                    "گرفت.",
                    "بررسی همهٔ توانایی‌ها را اجرا کنید؛ نتیجه به‌صورت شاهد ماندگار ذخیره می‌شود.",
                    evidence={"ids": never[:20]},
                    repair="capabilities.recheck",
                    auto_fixable=True,
                )
            )
        return out

    def _diagnose_missions(self, missions: dict[str, Any]) -> list[dict[str, Any]]:
        failures = missions.get("recent_failures") or []
        total = int(missions.get("recent_failure_count") or len(failures))
        if not total:
            return []
        blocked = int(
            missions.get("recent_blocked_count")
            or sum(1 for item in failures if item["status"] == "blocked_provider")
        )
        reasons = sorted({str(item["reason"]) for item in failures if item.get("reason")})
        failed = max(0, total - blocked)
        # Name the cause instead of leaving the owner to guess: a mission that
        # never reached a model is a provider problem, not an execution bug.
        if blocked and not failed:
            title = (
                f"{blocked} مأموریت در ۲۴ ساعت اخیر متوقف شد چون مسیر مدل مسدود بود "
                "(سابقهٔ مأموریت‌ها)"
            )
        elif blocked and failed:
            title = (
                f"{total} مأموریت در ۲۴ ساعت اخیر ناموفق یا مسدود شد: "
                f"{failed} خطای اجرا و {blocked} مسیر مسدود"
            )
        else:
            title = f"{failed} مأموریت در پنجرهٔ ۲۴ ساعت اخیر ناموفق شد (سابقهٔ مأموریت‌ها)"
        return [
            self._diagnosis(
                "missions:recent-failures",
                "warning",
                title,
                "این شواهد historical از دیتابیس مأموریتها با مبنای updated_at است؛ "
                "سلامت لحظهای رانتایم و وضعیت فعلی ارائهدهنده بهترتیب در "
                "health_dimensions.current_runtime و health_dimensions.provider گزارش میشوند"
                + ("؛ بخشی از این شکستها مربوط به مسیر مسدود بودهاند." if blocked else "."),
                "ابتدا وضعیت فعلی ارائهدهنده را در health_dimensions بررسی کنید؛ سپس "
                "رویدادهای مأموریتهای ناموفق را باز کنید. حذف یا پنهان کردن شکستهای قدیمی "
                "مجاز نیست؛ فقط با aging طبیعی ۲۴ ساعته خارج میشوند.",
                evidence={
                    "total": total,
                    "failed_execution": failed,
                    "blocked_provider": blocked,
                    "window": missions.get("window"),
                    "recent_completed_count": missions.get("recent_completed_count", 0),
                    "last_completed_at": missions.get("last_completed_at"),
                    "newest_outcome": missions.get("newest_outcome"),
                    "failures_after_last_success": missions.get("failures_after_last_success", False),
                    "success_after_last_failure": missions.get("success_after_last_failure", False),
                    "reasons": reasons[:5],
                    "ids": [item["id"] for item in failures[:10]],
                },
                confidence="medium",
            )
        ]

    def _diagnose_process(self, process: dict[str, Any]) -> list[dict[str, Any]]:
        rss = process.get("rss_mb")
        if not isinstance(rss, (int, float)) or rss < 512:
            return []
        return [
            self._diagnosis(
                "process:memory",
                "warning",
                "مصرف حافظهٔ رانتایم بالا است",
                f"مقدار VmRSS حدود {rss} مگابایت است؛ نشست‌های طولانی یا استریم‌های باز "
                "می‌توانند حافظه را بالا ببرند.",
                "نشست‌های قدیمی را ببندید و در صورت ادامه، سرویس را در یک بازهٔ کم‌ترافیک "
                "بازنشانی کنید.",
                evidence=process,
            )
        ]

    def _diagnose_permissions(self, permissions: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        data_dir = permissions.get("data_dir") or {}
        if data_dir.get("exposed"):
            out.append(
                self._diagnosis(
                    "permissions:data-dir",
                    "warning",
                    "پوشهٔ داده برای سایر اپ‌ها قابل خواندن است",
                    f"مجوز پوشه {data_dir.get('mode')} است و گروه/دیگران دسترسی دارند؛ وضعیت "
                    "نشست‌ها و حافظه ممکن است افشا شود.",
                    "ترمیم «dirs.ensure» را اجرا کنید تا مجوز ۷۰۰ بازگردد.",
                    evidence=data_dir,
                    repair="dirs.ensure",
                    auto_fixable=True,
                )
            )
        env_file = permissions.get("env_file") or {}
        if env_file.get("exposed"):
            out.append(
                self._diagnosis(
                    "permissions:env-file",
                    "warning",
                    "فایل .env برای دیگران قابل خواندن است",
                    f"مجوز فایل {env_file.get('mode')} است؛ کلیدهای ارائه‌دهنده ممکن است برای "
                    "برنامه‌های دیگر قابل خواندن باشند.",
                    "دستور `chmod 600 Core/.env` را اجرا کنید؛ XGPT این فایل را خودکار تغییر "
                    "نمی‌دهد.",
                    evidence=env_file,
                )
            )
        return out

    # ----------------------------------------------------------------- persist
    def _persist(self, report: dict[str, Any]) -> None:
        try:
            directory = Path(self.settings.data_dir) / "self-audit"
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            latest = directory / "latest.json"
            temporary = latest.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            temporary.replace(latest)
            history_path = directory / "history.json"
            history: list[dict[str, Any]] = []
            if history_path.is_file():
                try:
                    loaded = json.loads(history_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, list):
                        history = loaded
                except (OSError, ValueError):
                    history = []
            history.append(
                {
                    "checked_at": report["checked_at"],
                    "state": report["state"],
                    "health_score": report["health_score"],
                    "counts": report["counts"],
                }
            )
            history_path.write_text(
                json.dumps(history[-20:], ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            # Persistence is an enhancement; a failed write must not hide the report.
            pass
