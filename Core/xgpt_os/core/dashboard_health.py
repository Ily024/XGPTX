"""Section-level dashboard health agent.

Maps every dashboard navigation section to cheap, read-only evidence probes
and offers repairs only from the existing allowlist (``diagnostics.REPAIRS`` +
``SelfAudit.heal``). This module never executes shell commands, device
mutations, model calls or database migrations; it only reuses evidence that
Core subsystems already collect (SystemDiagnostics, SelfAudit,
SelfEngineering, ModelRouter, CapabilityRegistry, ExecutionGateway).
"""

from __future__ import annotations

import time
from typing import Any

from xgpt_os.core.diagnostics import REPAIRS

CHECK_TTL_SECONDS = 15

SECTION_LABELS: dict[str, str] = {
    "assistant": "دستیار",
    "missions": "وظایف",
    "capabilities": "دستگاه",
    "project": "پروژه",
    "gateway": "مدل و اتصال",
    "brain": "دانش پروژه",
    "engineering": "مهندسی خودسازمانده",
    "terminal": "ترمینال پیشرفته",
    "tools": "ابزارها",
    "system": "سلامت سیستم",
    "settings": "تنظیمات",
}

# One entry per dashboard navigation section (mirrors App.tsx NAV_ITEMS).
SECTION_SOURCES: dict[str, tuple[str, ...]] = {
    "assistant": ("assistant", "providers"),
    "missions": ("missions",),
    "capabilities": ("capabilities", "shizuku"),
    "project": ("project",),
    "gateway": ("gateway",),
    "brain": ("memory", "knowledge"),
    "engineering": ("engineering",),
    "terminal": ("terminal",),
    "tools": ("tools",),
    "system": ("database", "disk", "port", "imports"),
    "settings": ("settings",),
}

# Sources whose evidence comes from SystemDiagnostics.checks by id.
DIAGNOSTIC_SOURCES: frozenset[str] = frozenset(
    {
        "providers",
        "capabilities",
        "shizuku",
        "terminal",
        "gateway",
        "memory",
        "database",
        "disk",
        "port",
        "imports",
    }
)

# Which allowlisted repair may address a failing source (never invents keys).
SOURCE_REPAIRS: dict[str, str] = {
    "providers": "catalog.refresh",
    "capabilities": "capabilities.recheck",
    "shizuku": "capabilities.recheck",
    "database": "dirs.ensure",
    "disk": "dirs.ensure",
}

_DIAG_STATUS = {"ok": "PASS", "warning": "WARN", "error": "FAIL"}

_RANK = {"PASS": 0, "UNKNOWN": 1, "WARN": 2, "FAIL": 3}
_SCORE = {"PASS": 1.0, "WARN": 0.5, "UNKNOWN": 0.5, "FAIL": 0.0}


def _worst(statuses: list[str]) -> str:
    if not statuses:
        return "UNKNOWN"
    return max(statuses, key=lambda item: _RANK.get(item, 1))


class DashboardHealthAgent:
    """Read-only per-section health probes with allowlisted self-repair."""

    def __init__(self, *, state: Any) -> None:
        # Lazy attribute access: every probe resolves its dependency at call
        # time, so partial construction order in create_app() is irrelevant.
        self.state = state
        self._diag_cache: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._cache: tuple[float, dict[str, Any]] | None = None

    # ------------------------------------------------------------------ util
    def _attr(self, name: str) -> Any:
        return getattr(self.state, name, None)

    def invalidate(self) -> None:
        self._cache = None
        self._diag_cache = None

    def _diagnostics(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        if self._diag_cache is not None and now - self._diag_cache[0] < CHECK_TTL_SECONDS:
            return self._diag_cache[1]
        checks: dict[str, dict[str, Any]] = {}
        diagnostics = self._attr("diagnostics")
        if diagnostics is None:
            checks = {}
        else:
            run = diagnostics.run()
            for item in run.get("checks") or []:
                if isinstance(item, dict) and item.get("id"):
                    checks[str(item["id"])] = item
        self._diag_cache = (now, checks)
        return checks

    # ---------------------------------------------------------------- probes
    def _source(self, source: str) -> tuple[str, str]:
        if source in DIAGNOSTIC_SOURCES:
            check = self._diagnostics().get(source)
            if check is None:
                return "UNKNOWN", "بدون شواهد تشخیصی"
            status = _DIAG_STATUS.get(str(check.get("status")), "UNKNOWN")
            return status, str(check.get("detail") or check.get("title") or "")
        probe = getattr(self, f"_probe_{source}", None)
        if probe is None:
            return "UNKNOWN", "سوند پیاده‌سازی نشده است"
        try:
            status, detail = probe()
        except Exception as exc:  # noqa: BLE001 - a crashed probe is a defect
            return "FAIL", f"سوند خطا داد: {type(exc).__name__}"
        return status, detail

    def _repair_for(self, source_id: str, status: str) -> str | None:
        """Prefer the failing subsystem's own verdict about what can help."""

        if status not in {"FAIL", "WARN"}:
            return None
        if source_id in DIAGNOSTIC_SOURCES:
            check = self._diagnostics().get(source_id)
            if check is not None and "repair" in check:
                candidate = check.get("repair")
                return candidate if candidate in REPAIRS else None
        candidate = SOURCE_REPAIRS.get(source_id)
        return candidate if candidate in REPAIRS else None

    def _probe_assistant(self) -> tuple[str, str]:
        intent = self._attr("intent_engine")
        memory = self._attr("memory_manager")
        router = self._attr("model_router")
        missing = [
            name
            for name, value in (
                ("intent_engine", intent),
                ("memory_manager", memory),
                ("model_router", router),
            )
            if value is None
        ]
        if missing:
            return "FAIL", f"سیم‌کشی ناقص: {', '.join(missing)}"
        model_state = router.aggregate_state() if hasattr(router, "aggregate_state") else "UNKNOWN"
        if model_state == "AVAILABLE":
            return "PASS", f"مدل={model_state}، قصد و حافظه متصل"
        return "WARN", f"مدل={model_state}؛ قصد و حافظه متصل"

    def _probe_missions(self) -> tuple[str, str]:
        missions = self._attr("mission_manager")
        if missions is None:
            return "FAIL", "MissionManager متصل نیست"
        latest = missions.list(limit=1)
        count = len(latest)
        return "PASS", f"MissionManager فعال؛ {count} مأموریت اخیر"

    def _probe_project(self) -> tuple[str, str]:
        database = self._attr("database")
        if database is None:
            return "FAIL", "پایگاه‌داده متصل نیست"
        healthy = bool(database.health())
        from xgpt_os.core.project import PROJECT_DNA  # local: cheap static

        if not healthy:
            return "FAIL", "پایگاه‌داده در دسترس نیست"
        return "PASS", f"DNA پروژه ({PROJECT_DNA.get('product', 'XGPT')}) و پایگاه‌داده در دسترس"

    def _probe_knowledge(self) -> tuple[str, str]:
        knowledge = self._attr("knowledge_graph")
        if knowledge is None:
            return "FAIL", "دانش‌نامه متصل نیست"
        summary = knowledge.summary()
        nodes = int(summary.get("nodes") or summary.get("node_count") or 0)
        edges = int(summary.get("edges") or summary.get("edge_count") or 0)
        if nodes <= 0:
            return "WARN", "دانش‌نامه هنوز خالی است"
        return "PASS", f"{nodes} گره و {edges} رابطه در دانش‌نامه"

    def _probe_engineering(self) -> tuple[str, str]:
        engine = self._attr("self_engineering")
        if engine is None:
            return "FAIL", "موتور مهندسی متصل نیست"
        snapshot = engine.snapshot()
        cache = str(snapshot.get("cache", "miss"))
        return "PASS", f"دانش خود-مهندسی آماده (کش {cache})"

    def _probe_tools(self) -> tuple[str, str]:
        gateway = self._attr("execution_gateway")
        if gateway is None:
            return "FAIL", "ExecutionGateway متصل نیست"
        from xgpt_os.core.tools import tool_registry  # local: avoid import cycle

        tools = tool_registry(gateway)
        if not tools:
            return "WARN", "هیچ ابزاری ثبت نشده است"
        return "PASS", f"{len(tools)} ابزار ثبت‌شده در دروازه"

    def _probe_settings(self) -> tuple[str, str]:
        # The route dependency (require_session) already proved the session.
        missing = [
            name
            for name in ("settings", "pairing")
            if self._attr(name) is None
        ]
        if missing:
            return "FAIL", f"سیم‌کشی ناقص: {', '.join(missing)}"
        return "PASS", "نشست معتبر؛ تنظیمات و جفت‌سازی در دسترس"

    # ---------------------------------------------------------------- public
    def check(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._cache is not None and now - self._cache[0] < CHECK_TTL_SECONDS:
            return {**self._cache[1], "cache": "hit"}

        sections: list[dict[str, Any]] = []
        for section_id, source_ids in SECTION_SOURCES.items():
            sources: list[dict[str, Any]] = []
            for source_id in source_ids:
                status, detail = self._source(source_id)
                repair = self._repair_for(source_id, status)
                sources.append(
                    {"id": source_id, "status": status, "detail": detail, "repair": repair}
                )
            status = _worst([item["status"] for item in sources])
            repair = next(
                (item["repair"] for item in sources if item.get("repair")), None
            )
            sections.append(
                {
                    "id": section_id,
                    "label": SECTION_LABELS[section_id],
                    "status": status,
                    "repair": repair,
                    "sources": sources,
                }
            )

        overall = _worst([section["status"] for section in sections])
        score = round(
            100
            * sum(_SCORE.get(section["status"], 0.5) for section in sections)
            / max(len(sections), 1)
        )
        payload: dict[str, Any] = {
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "status": overall,
            "score": score,
            "cache": "fresh",
            "sections": sections,
            "repairs": [
                {"id": key, "label": value} for key, value in REPAIRS.items()
            ],
        }
        self._cache = (now, payload)
        return payload

    async def heal(self) -> dict[str, Any]:
        """Detect failing sections and repair them through allowlisted paths."""

        before = self.check()
        attempted: list[dict[str, Any]] = []
        seen: set[str] = set()
        diagnostics = self._attr("diagnostics")
        for section in before["sections"]:
            if section["status"] not in {"FAIL", "WARN"}:
                continue
            for item in section["sources"]:
                repair_id = item.get("repair")
                if not repair_id or repair_id in seen:
                    continue
                seen.add(repair_id)
                entry: dict[str, Any] = {"id": repair_id, "section": section["id"]}
                try:
                    if diagnostics is None:
                        raise RuntimeError("diagnostics unavailable")
                    result = await diagnostics.repair(repair_id)
                    entry["ok"] = True
                    entry["result"] = {
                        key: result.get(key)
                        for key in ("changed", "state", "evidence")
                        if key in result
                    }
                except (ValueError, RuntimeError) as exc:
                    entry["ok"] = False
                    entry["error"] = type(exc).__name__
                attempted.append(entry)

        audit: Any = None
        self_audit = self._attr("self_audit")
        if self_audit is not None:
            try:
                audit = await self_audit.heal()
            except Exception as exc:  # noqa: BLE001 - report, never crash
                audit = {"error": type(exc).__name__}

        self.invalidate()
        return {
            "attempted": attempted,
            "audit": audit,
            "health": self.check(),
        }
