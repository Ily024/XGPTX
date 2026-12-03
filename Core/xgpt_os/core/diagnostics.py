"""Backend self-diagnostics and bounded, reversible self-repair.

The checks below collect real evidence from the running process: database
health, filesystem writability, free space, the listening port, provider state,
capability freshness, the Shizuku bridge, terminal configuration validity and
the execution gateway. Repairs are an explicit allowlist; nothing destructive
is exposed and every attempt is written to the audit log.
"""

from __future__ import annotations

import importlib
import shutil
import socket
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from xgpt_os.config import Settings
from xgpt_os.core.tools import tool_registry
from xgpt_os.database import Database
from xgpt_os.device.evidence import decode_evidence
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.shell import ShellService
from xgpt_os.device.shizuku import ShizukuRishAdapter
from xgpt_os.device.termux import ProbeResult
from xgpt_os.device.terminal_intel import TerminalIntelligence
from xgpt_os.providers.router import ModelRouter
from xgpt_os.security import redact_secrets

REQUIRED_IMPORTS = (
    "fastapi",
    "uvicorn",
    "pydantic",
    "xgpt_os.api.routes",
    "xgpt_os.core.intent",
    "xgpt_os.core.missions",
    "xgpt_os.device.registry",
    "xgpt_os.providers.router",
)

REPAIRS: dict[str, str] = {
    "capabilities.recheck": "اجرای دوبارهٔ همهٔ کاوشگرهای دستگاه",
    "dirs.ensure": "ساخت و اصلاح مجوز پوشه‌های داده و فضای کار",
    "catalog.refresh": "تازه‌سازی کاتالوگ مدل‌های رایگان از Providerها",
}

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa_age(seconds: int | None) -> str:
    """Humanized Persian age for evidence timestamps (never a raw number)."""

    if seconds is None:
        return "زمان نامشخص"
    value = str(seconds).translate(_FA_DIGITS)
    if seconds < 60:
        return f"{value} ثانیه"
    if seconds < 3600:
        return f"{str(seconds // 60).translate(_FA_DIGITS)} دقیقه"
    if seconds < 86_400:
        return f"{str(seconds // 3600).translate(_FA_DIGITS)} ساعت"
    return f"{str(seconds // 86_400).translate(_FA_DIGITS)} روز"


class SystemDiagnostics:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        registry: CapabilityRegistry,
        router: ModelRouter,
        terminal: TerminalIntelligence,
        shell: ShellService,
        gateway: Any,
    ):
        self.settings = settings
        self.database = database
        self.registry = registry
        self.router = router
        self.terminal = terminal
        self.shell = shell
        self.gateway = gateway
        self._terminal_cache: tuple[float, dict[str, Any]] | None = None

    # ------------------------------------------------------------------- probe
    def _check(
        self,
        check_id: str,
        title: str,
        status: str,
        detail: str,
        evidence: dict[str, Any] | None = None,
        repair: str | None = None,
    ) -> dict[str, Any]:
        return {
            "id": check_id,
            "title": title,
            "status": status,
            "detail": detail,
            "evidence": evidence or {},
            "repair": repair if repair in REPAIRS else None,
        }

    def run(self) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []
        started = time.monotonic()
        checks.append(self._database())
        checks.append(self._data_dir())
        checks.append(self._disk())
        checks.append(self._port())
        checks.append(self._imports())
        checks.append(self._providers())
        checks.append(self._capabilities())
        checks.append(self._shizuku())
        checks.append(self._terminal())
        checks.append(self._gateway())
        checks.append(self._memory())
        checks.append(self._log())
        errors = sum(1 for item in checks if item["status"] == "error")
        warnings = sum(1 for item in checks if item["status"] == "warning")
        return {
            "state": "ERROR" if errors else ("DEGRADED" if warnings else "HEALTHY"),
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "counts": {
                "total": len(checks),
                "ok": sum(1 for item in checks if item["status"] == "ok"),
                "warning": warnings,
                "error": errors,
            },
            "checks": checks,
            "repairs": [{"id": key, "label": value} for key, value in REPAIRS.items()],
        }

    def _database(self) -> dict[str, Any]:
        healthy = self.database.health()
        return self._check(
            "database",
            "پایگاه‌دادهٔ Core",
            "ok" if healthy else "error",
            "SQLite پاسخ می‌دهد" if healthy else "پایگاه‌داده پاسخ نمی‌دهد",
            {"path": str(self.settings.database_path)},
        )

    def _data_dir(self) -> dict[str, Any]:
        path = Path(self.settings.data_dir)
        try:
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            probe = path / ".xgpt-write-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return self._check(
                "data_dir", "پوشهٔ داده", "ok", "پوشهٔ داده قابل نوشتن است", {"path": str(path)}
            )
        except OSError as exc:
            return self._check(
                "data_dir",
                "پوشهٔ داده",
                "error",
                f"پوشهٔ داده قابل نوشتن نیست: {exc}",
                {"path": str(path)},
                "dirs.ensure",
            )

    def _disk(self) -> dict[str, Any]:
        try:
            usage = shutil.disk_usage(self.settings.data_dir)
        except OSError as exc:
            return self._check("disk", "فضای دیسک", "error", f"خواندن فضای دیسک ناموفق بود: {exc}")
        free_mb = usage.free // (1024 * 1024)
        status = "ok" if free_mb >= 256 else ("warning" if free_mb >= 64 else "error")
        return self._check(
            "disk",
            "فضای دیسک",
            status,
            f"{free_mb} مگابایت آزاد است",
            {"free_mb": free_mb, "total_mb": usage.total // (1024 * 1024)},
        )

    def _port(self) -> dict[str, Any]:
        host = self.settings.host if self.settings.host not in {"0.0.0.0", "::"} else "127.0.0.1"
        try:
            with socket.create_connection((host, self.settings.port), timeout=1.5):
                reachable = True
        except OSError as exc:
            reachable = False
            detail = f"پورت {self.settings.port} پاسخ نمی‌دهد: {exc}"
        else:
            detail = f"پورت {self.settings.port} روی {host} باز است"
        return self._check(
            "port",
            "شنوندهٔ شبکه",
            "ok" if reachable else "error",
            detail,
            {"host": host, "port": self.settings.port, "remote_binding": self.settings.host not in {"127.0.0.1", "localhost", "::1"}},
        )

    def _imports(self) -> dict[str, Any]:
        missing: list[str] = []
        for module in REQUIRED_IMPORTS:
            try:
                importlib.import_module(module)
            except Exception:
                missing.append(module)
        return self._check(
            "imports",
            "وابستگی‌های پایتون",
            "ok" if not missing else "error",
            "همهٔ ماژول‌های حیاتی import می‌شوند" if not missing else f"ماژول‌های ناموفق: {', '.join(missing)}",
            {"checked": list(REQUIRED_IMPORTS), "missing": missing},
        )

    @staticmethod
    def _provider_block(models: list[dict[str, Any]]) -> str | None:
        """Why no route answers, grouped so the offered repair is honest.

        A catalog refresh cannot fix a rejected key, a country block or an
        exhausted quota; offering it there keeps the owner pressing a button
        that can never help.
        """

        texts = [
            str(item.get("failure_reason") or "").lower()
            for item in models
            if str(item.get("state") or "") != "AVAILABLE"
        ]
        if any(("catalog" in text or "not present" in text) for text in texts):
            return "catalog"
        if any(
            marker in text
            for text in texts
            for marker in ("403", "401", "auth", "forbidden", "invalid api key", "api key")
        ):
            return "auth"
        if any(
            marker in text
            for text in texts
            for marker in ("429", "quota", "rate limit", "too many")
        ):
            return "quota"
        return None

    def _providers(self) -> dict[str, Any]:
        state = self.router.aggregate_state()
        models = self.router.list_models()
        available = [item for item in models if item.get("state") == "AVAILABLE"]
        status = "ok" if available else ("warning" if state in {"DEGRADED", "UNKNOWN"} else "error")
        detail = f"{len(available)} مسیر مدل در دسترس است (وضعیت کلی: {state})"
        block = None if available else self._provider_block(models)
        repair = "catalog.refresh" if block == "catalog" else None
        if block == "auth":
            detail += "؛ کلید یا دسترسی ارائه‌دهنده رد شده است و تازه‌سازی کاتالوگ کمکی نمی‌کند"
        elif block == "quota":
            detail += "؛ سهمیهٔ ارائه‌دهنده پر است؛ باید صبر کرد یا کلید دیگری افزود"
        return self._check(
            "providers",
            "دروازهٔ مدل",
            status,
            detail,
            {
                "aggregate_state": state,
                "blocked_reason": block,
                "available_routes": [item.get("id") for item in available],
                "auth_failed_routes": [
                    item.get("id")
                    for item in models
                    if str(item.get("failure_reason") or "").lower().find("403") >= 0
                    or "auth" in str(item.get("failure_reason") or "").lower()
                ],
                "free_routes": [item.get("id") for item in available if item.get("cost_class") == "free"],
            },
            repair,
        )

    def _capabilities(self) -> dict[str, Any]:
        records = self.registry.list()
        available = [item["id"] for item in records if item["state"] == "AVAILABLE"]
        failing = [
            {"id": item["id"], "state": item["state"], "reason": item.get("failure_reason")}
            for item in records
            if item["state"] != "AVAILABLE"
        ]
        unchecked = [item["id"] for item in records if not item.get("last_checked_at")]
        status = "ok" if not failing and not unchecked else "warning"
        detail = f"{len(available)} از {len(records)} قابلیت در آخرین آزمون در دسترس بودند"
        if unchecked:
            detail += f"؛ {len(unchecked)} قابلیت هرگز آزمون نشده است"
        return self._check(
            "capabilities",
            "توانایی‌های دستگاه",
            status,
            detail,
            {
                "available": available,
                "failing": failing,
                "unchecked": unchecked,
            },
            "capabilities.recheck" if failing or unchecked else None,
        )

    def _shizuku(self) -> dict[str, Any]:
        bridge = self.registry.database.get_capability_check("termux.shizuku")
        adapter = ShizukuRishAdapter()
        rish = adapter.rish_path()
        state = bridge["state"] if bridge else "UNKNOWN"
        status = "ok" if state == "AVAILABLE" else ("warning" if rish else "info")
        reason = bridge["failure_reason"] if bridge else "هنوز بررسی نشده است"
        # Reuse the stored, real probe instead of running another privileged
        # command. The resulting flags keep installed / connected / environment
        # boundaries explicit for the dashboard and the assistant layer.
        observed = ProbeResult(
            str(state),
            str(bridge["permission_state"]) if bridge else "UNKNOWN",
            reason if bridge else None,
            state == "AVAILABLE",
            decode_evidence(bridge["evidence_json"]) if bridge and "evidence_json" in bridge and bridge["evidence_json"] else {},
        )
        diagnosis = adapter.diagnose_bridge(probe_result=observed).as_dict()
        # The row is a snapshot, not a live probe: expose its age so no
        # consumer can mistake stale evidence for a current answer.
        last_checked = str(bridge["last_checked_at"]) if bridge and bridge["last_checked_at"] else None
        age_seconds: int | None = None
        if last_checked:
            try:
                checked_at = datetime.fromisoformat(last_checked)
                if checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=UTC)
                age_seconds = max(
                    0, int((datetime.now(UTC) - checked_at).total_seconds())
                )
            except ValueError:
                age_seconds = None
        stale = age_seconds is None or age_seconds > 900
        detail = {
            "state": state,
            "rish": rish,
            "reason": reason,
            "bridge": diagnosis,
            "from_last_check_at": last_checked,
            "evidence_age_seconds": age_seconds,
            "evidence_stale": stale,
        }
        message = (
            f"وضعیت: {state} — محیط: {diagnosis['environment']}"
            + (f" — {reason}" if reason and state != "AVAILABLE" else "")
            + (
                f" — شواهد از {last_checked} است ({_fa_age(age_seconds)} پیش)؛ "
                "بررسی تازه لازم است."
                if stale and last_checked
                else ""
            )
        )
        return self._check(
            "shizuku",
            "پل Shizuku",
            status,
            message,
            detail,
            "capabilities.recheck" if state != "AVAILABLE" or stale else None,
        )

    def _terminal(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._terminal_cache is not None and now - self._terminal_cache[0] < 60:
            audit = self._terminal_cache[1]
        else:
            audit = self.terminal.audit()
            self._terminal_cache = (now, audit)
        broken = [item for item in audit["configs"] if item["syntax_ok"] is False]
        status = "error" if broken else ("warning" if audit["state"] != "AVAILABLE" else "ok")
        detail = (
            f"shell: {audit['shell']['name']} — راه‌اندازی: "
            f"{audit['startup_ms'] if audit['startup_ms'] is not None else 'نامشخص'} ms"
        )
        if broken:
            detail += f"؛ {len(broken)} فایل پیکربندی خطای نحوی دارد"
        return self._check(
            "terminal",
            "محیط ترمینال",
            status,
            detail,
            {
                "shell": audit["shell"],
                "startup_ms": audit["startup_ms"],
                "broken_configs": [item["path"] for item in broken],
                "active_profile": (audit.get("profile") or {}).get("active"),
            },
        )

    def _gateway(self) -> dict[str, Any]:
        tools = tool_registry(self.gateway)
        actions = sorted(self.gateway.actions)
        return self._check(
            "gateway",
            "درگاه اجرای تایپ‌شده",
            "ok" if actions else "warning",
            f"{len(actions)} عملیات تایپ‌شده ثبت شده است",
            {"actions": actions, "tools": len(tools)},
        )

    def _memory(self) -> dict[str, Any]:
        count = self.database.memory_count()
        return self._check(
            "memory",
            "حافظهٔ پایدار",
            "ok",
            f"{count} حافظهٔ تأییدشده ذخیره شده است",
            {"count": count},
        )

    def _log(self) -> dict[str, Any]:
        path = Path(__file__).resolve().parents[2] / ".xgpt-runtime.log"
        if not path.is_file():
            return self._check("logs", "لاگ اجرا", "info", "فایل لاگ هنوز ساخته نشده است", {"path": str(path)})
        size = path.stat().st_size
        try:
            with path.open("rb") as handle:
                handle.seek(max(0, size - 4_096))
                tail = handle.read().decode("utf-8", errors="replace")
        except OSError as exc:
            return self._check("logs", "لاگ اجرا", "warning", f"خواندن لاگ ناموفق بود: {exc}")
        return self._check(
            "logs",
            "لاگ اجرا",
            "ok",
            f"{size // 1024} کیلوبایت لاگ محلی موجود است",
            {"path": str(path), "tail": redact_secrets(tail[-1_200:])},
        )

    # ------------------------------------------------------------------ repair
    async def repair(self, repair_id: str) -> dict[str, Any]:
        if repair_id not in REPAIRS:
            raise ValueError("Unknown or forbidden repair")
        before = self.run()
        started = time.monotonic()
        if repair_id == "capabilities.recheck":
            result = self.registry.check_all_termux()
            evidence: dict[str, Any] = {
                "checked": len(result),
                "available": [item["capability"]["id"] for item in result if item["capability"]["state"] == "AVAILABLE"],
            }
        elif repair_id == "dirs.ensure":
            created: list[str] = []
            for path in (
                Path(self.settings.data_dir),
                self.shell.workspace_path(),
                self.terminal.base_dir(),
                self.terminal.profiles_dir(),
                self.terminal.backups_dir(),
            ):
                path.mkdir(parents=True, exist_ok=True, mode=0o700)
                try:
                    path.chmod(0o700)
                except OSError:
                    pass
                created.append(str(path))
            evidence = {"ensured": created}
        elif repair_id == "catalog.refresh":
            evidence = await self.router.refresh_catalog()
        else:  # pragma: no cover - guarded above
            raise ValueError("Unknown repair")
        after = self.run()
        self.database.add_audit(
            "core",
            f"diagnostics.repair.{repair_id}",
            "ALLOW",
            {"duration_ms": int((time.monotonic() - started) * 1000), "before": before["state"], "after": after["state"]},
        )
        return {
            "repair_id": repair_id,
            "label": REPAIRS[repair_id],
            "evidence": evidence,
            "before": before["state"],
            "after": after["state"],
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
