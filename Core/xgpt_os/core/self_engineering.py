"""Evidence-bound self-engineering intelligence for XGPT OS.

This module is read-only. It builds a refreshable technical model from the live
source tree, registered actions/capabilities, provider health and mission
events, then derives criticisms, innovation proposals and bounded plans.

It deliberately reuses the canonical MissionManager -> IntentEngine ->
Autopilot -> ExecutionGateway pipeline. It is not a second agent, dashboard or
execution engine. Model prose is never accepted as execution evidence: only
mission events recorded by Core count as tool evidence.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from xgpt_os.security import redact_secrets

MAX_SCAN_FILES = 500
MAX_CLAIMS = 160
MAX_FINDINGS = 40
MAX_MISSIONS = 200
MAX_EVENTS_PER_MISSION = 200
MAX_REPORT_ITEMS = 12
CACHE_TTL_SECONDS = 300
# Repeated failures are only "active" when they recur inside this window. Older
# failures stay visible as history but must not keep a resolved issue at "high".
RECENT_WINDOW_HOURS = 72

OPERATIONAL_INTENTS = frozenset(
    {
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
        "tool.run",
        "native_termux_access",
        "terminal_inspection",
    }
)

_SEVERITY_SCORE = {"critical": 4.0, "high": 3.0, "medium": 2.0, "low": 1.0}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    if row is None:
        return default
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return getattr(row, key, default)


def _json_load(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value:
        return default
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return default
    return loaded if isinstance(loaded, (dict, list)) else default


def _clip(value: Any, limit: int = 240) -> str:
    text = redact_secrets(str(value or "")).replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass(frozen=True, slots=True)
class Claim:
    """One auditable assertion with provenance and validation state."""

    id: str
    category: str
    subject: str
    statement: str
    source: str
    verification_status: str = "SOURCE_VERIFIED"
    confidence: str = "high"
    runtime_state: str | None = None
    last_validated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "subject": self.subject,
            "statement": self.statement,
            "source": self.source,
            "verification_status": self.verification_status,
            "confidence": self.confidence,
            "runtime_state": self.runtime_state,
            "last_validated_at": self.last_validated_at or _now(),
        }


class SelfKnowledgeGraph:
    """Source-truth model: what exists, what is registered, what runs."""

    def __init__(
        self,
        *,
        project_root: Path,
        database: Any,
        gateway: Any | None = None,
        capability_registry: Any | None = None,
        model_router: Any | None = None,
        device_providers: Any | None = None,
        knowledge_graph: Any | None = None,
        opencode_status: Any | None = None,
    ) -> None:
        self.project_root = Path(project_root)
        self.core_root = self.project_root / "Core" / "xgpt_os"
        self.tests_root = self.project_root / "Core" / "tests"
        self.database = database
        self.gateway = gateway
        self.capability_registry = capability_registry
        self.model_router = model_router
        self.device_providers = device_providers
        self.knowledge_graph = knowledge_graph
        self.opencode_status = opencode_status

    def _claim(self, category: str, suffix: str, subject: str, statement: str,
               source: str, **kwargs: Any) -> Claim:
        validation = kwargs.pop("last_validated_at", _now())
        return Claim(
            id=f"{category}:{suffix}",
            category=category,
            subject=subject,
            statement=_clip(statement, 360),
            source=source,
            last_validated_at=validation,
            **kwargs,
        )

    def _scan_modules(self) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        imports: Counter[str] = Counter()
        if not self.core_root.exists():
            return {"modules": [], "import_counts": {}, "counts": {"modules": 0}}
        for path in sorted(self.core_root.rglob("*.py")):
            if "__pycache__" in path.parts or len(records) >= MAX_SCAN_FILES:
                continue
            rel = path.relative_to(self.project_root).as_posix()
            try:
                if path.stat().st_size > 300_000:
                    continue
                text = path.read_text(encoding="utf-8")
                tree = ast.parse(text, filename=rel)
            except (OSError, UnicodeDecodeError, SyntaxError):
                continue
            classes: list[str] = []
            functions: list[str] = []
            file_imports: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and len(classes) < 20:
                    classes.append(node.name)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and len(functions) < 30:
                    functions.append(node.name)
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        file_imports.add(alias.name.split(".")[0])
                if isinstance(node, ast.ImportFrom) and node.module:
                    file_imports.add(node.module.split(".")[0])
            for name in file_imports:
                imports[name] += 1
            records.append(
                {
                    "path": rel,
                    "lines": text.count("\n") + 1,
                    "classes": classes[:12],
                    "functions": functions[:18],
                    "imports": sorted(file_imports)[:18],
                }
            )
        return {
            "modules": records,
            "import_counts": dict(imports.most_common(30)),
            "counts": {
                "modules": len(records),
                "classes": sum(len(item["classes"]) for item in records),
                "functions": sum(len(item["functions"]) for item in records),
            },
        }

    def _scan_tests(self, modules: list[dict[str, Any]]) -> dict[str, Any]:
        files: list[str] = []
        text_by_file: dict[str, str] = {}
        if self.tests_root.exists():
            for path in sorted(self.tests_root.glob("test_*.py")):
                rel = path.relative_to(self.project_root).as_posix()
                try:
                    text = path.read_text(encoding="utf-8")[:300_000]
                except (OSError, UnicodeDecodeError):
                    continue
                files.append(rel)
                text_by_file[rel] = text
        covered: set[str] = set()
        for module in modules:
            stem = Path(module["path"]).stem
            if any(stem in text for text in text_by_file.values()):
                covered.add(module["path"])
        return {
            "files": files[:MAX_SCAN_FILES],
            "count": len(files),
            "covered_modules": len(covered),
            "uncovered_modules": [
                item["path"] for item in modules if item["path"] not in covered
            ][:40],
        }

    def _runtime_claims(self) -> list[Claim]:
        claims: list[Claim] = []
        if self.capability_registry is not None:
            try:
                capabilities = self.capability_registry.list()
            except Exception:
                capabilities = []
            for item in capabilities[:40]:
                state = str(item.get("state") or "UNKNOWN")
                claims.append(
                    self._claim(
                        "capability",
                        str(item.get("id") or "unknown"),
                        str(item.get("name") or item.get("id") or "unknown"),
                        f"state={state}; probe={item.get('probe_kind') or 'unknown'}",
                        "CapabilityRegistry.list()",
                        verification_status="RUNTIME_PROBED" if state != "UNKNOWN" else "UNVERIFIED",
                        confidence="high" if item.get("last_checked_at") else "medium",
                        runtime_state=state,
                        last_validated_at=str(item.get("last_checked_at") or _now()),
                    )
                )
        if self.gateway is not None:
            try:
                actions = list(getattr(self.gateway, "actions", {}).values())
            except Exception:
                actions = []
            for spec in actions[:80]:
                risk = getattr(getattr(spec, "risk", None), "value", str(getattr(spec, "risk", "?")))
                claims.append(
                    self._claim(
                        "action",
                        str(getattr(spec, "id", "unknown")),
                        str(getattr(spec, "id", "unknown")),
                        f"registered typed action; risk={risk}; model_callable={bool(getattr(spec, 'model_callable', False))}",
                        "ExecutionGateway.actions",
                        verification_status="RUNTIME_REGISTERED",
                        runtime_state=risk,
                    )
                )
        if self.model_router is not None:
            try:
                state = self.model_router.aggregate_state()
            except Exception:
                state = "UNKNOWN"
            claims.append(
                self._claim(
                    "provider",
                    "model_router",
                    "ModelRouter",
                    f"aggregate_state={state}; canonical model gateway",
                    "ModelRouter.aggregate_state()",
                    verification_status="RUNTIME_PROBED",
                    runtime_state=state,
                )
            )
        if self.device_providers is not None:
            try:
                providers = self.device_providers.snapshot()
            except Exception:
                providers = []
            for item in providers:
                claims.append(
                    self._claim(
                        "device_provider",
                        str(item.get("id") or "unknown"),
                        str(item.get("name") or item.get("id") or "unknown"),
                        f"healthy={bool(item.get('healthy'))}; failures={item.get('consecutive_failures', 0)}",
                        "DeviceProviderRegistry.snapshot()",
                        verification_status="RUNTIME_PROBED",
                        runtime_state="HEALTHY" if item.get("healthy") else "UNHEALTHY",
                    )
                )
        if self.opencode_status is not None:
            try:
                snapshot = self.opencode_status.snapshot()
                claims.append(
                    self._claim(
                        "integration",
                        "opencode",
                        "OpenCode status adapter",
                        f"integration={snapshot.get('integration')}; auth_required={bool(snapshot.get('auth_required'))}; authenticated={bool(snapshot.get('authenticated'))}",
                        "OpenCodeStatus.snapshot()",
                        verification_status="RUNTIME_PROBED",
                        runtime_state=str(snapshot.get("state") or "UNKNOWN"),
                    )
                )
            except Exception:
                pass
        return claims

    def build(self) -> dict[str, Any]:
        modules = self._scan_modules()
        source_claims = [
            self._claim(
                "component",
                Path(item["path"]).stem,
                item["path"],
                f"classes={item['classes'][:8]}; functions={item['functions'][:8]}",
                f"{item['path']} (AST source scan)",
            )
            for item in modules["modules"][:80]
        ]
        tests = self._scan_tests(modules["modules"])
        source_claims.append(
            self._claim(
                "test_coverage",
                "suite",
                "Core/tests",
                f"test_files={tests['count']}; modules_with_test_reference={tests['covered_modules']}",
                "Core/tests/test_*.py (bounded source scan)",
            )
        )
        claims = source_claims + self._runtime_claims()
        if self.knowledge_graph is not None:
            try:
                summary = self.knowledge_graph.summary()
                claims.append(
                    self._claim(
                        "knowledge",
                        "graph",
                        "KnowledgeGraph",
                        f"nodes={summary.get('node_count')}; edges={summary.get('edge_count')}; built_at={summary.get('built_at')}",
                        "KnowledgeGraph.summary()",
                        verification_status="DERIVED_INDEX",
                        confidence="medium",
                    )
                )
            except Exception:
                summary = {}
        else:
            summary = {}
        claims = claims[:MAX_CLAIMS]
        return {
            "generated_at": _now(),
            "source": "live AST scan + canonical registries + database evidence",
            "counts": {
                "claims": len(claims),
                "source_modules": modules["counts"]["modules"],
                "classes": modules["counts"]["classes"],
                "functions": modules["counts"]["functions"],
                "test_files": tests["count"],
            },
            "claims": [item.to_dict() for item in claims],
            "components": modules["modules"][:80],
            "imports": modules["import_counts"],
            "tests": tests,
            "derived_knowledge": summary,
        }


class MissionLearningEngine:
    """Extracts execution facts from mission records and Core events only."""

    def __init__(self, database: Any) -> None:
        self.database = database

    def learn(self, limit: int = MAX_MISSIONS) -> dict[str, Any]:
        limit = max(1, min(MAX_MISSIONS, int(limit)))
        routes: Counter[str] = Counter()
        tools: Counter[str] = Counter()
        failures: Counter[str] = Counter()
        reasons: Counter[str] = Counter()
        failure_times: dict[str, list[datetime]] = {}
        reason_times: dict[str, list[datetime]] = {}
        success_times: dict[str, datetime] = {}
        durations: list[float] = []
        outcomes: list[dict[str, Any]] = []
        no_evidence = 0
        completed = 0
        failed = 0
        cancelled = 0
        now = datetime.now(UTC)
        recent_cutoff = now - timedelta(hours=RECENT_WINDOW_HOURS)
        last_failure_at: datetime | None = None
        last_completed_at: datetime | None = None
        try:
            missions = list(self.database.list_missions(limit))
        except Exception:
            missions = []
        for row in missions:
            mission_id = str(_row_get(row, "id", "") or "")
            if not mission_id:
                continue
            intent_raw = _json_load(_row_get(row, "intent_json"), {})
            intent_id = str(
                (intent_raw.get("id") if isinstance(intent_raw, dict) else None)
                or _row_get(row, "intent", "unknown")
                or "unknown"
            )
            routes[intent_id] += 1
            status = str(_row_get(row, "status", "unknown") or "unknown")
            provider = str(_row_get(row, "provider_id") or "none")
            failure_reason = _clip(_row_get(row, "failure_reason"), 200)
            started = _parse_time(_row_get(row, "created_at"))
            ended = _parse_time(_row_get(row, "updated_at"))
            duration = None
            if started and ended and ended >= started:
                duration = (ended - started).total_seconds()
                durations.append(duration)
            occurred_at = ended or started or now
            try:
                events = list(
                    self.database.list_events(mission_id, 0, MAX_EVENTS_PER_MISSION)
                )
            except Exception:
                events = []
            calls: Counter[str] = Counter()
            results: Counter[str] = Counter()
            autopilot_execution_verified = False
            for event in events:
                kind = str(_row_get(event, "event_type", "") or "")
                data = _json_load(_row_get(event, "data_json"), {})
                if not isinstance(data, dict):
                    continue
                name = str(data.get("name") or data.get("tool") or data.get("action_id") or "")
                if kind == "tool_call" and name:
                    calls[name] += 1
                    tools[name] += 1
                if kind == "tool_result" and name:
                    results[name] += 1
                if kind == "mission_completed":
                    # Older autopilot runs recorded a Core-written completion
                    # with verified=True but no tool events. For operational
                    # intents that flag is only reachable after a real gateway
                    # execution, so it counts as historical execution evidence
                    # rather than being flagged forever as a fabricated success.
                    if (
                        intent_id in OPERATIONAL_INTENTS
                        and str(data.get("source") or "") == "autopilot"
                        and data.get("verified") is True
                    ):
                        autopilot_execution_verified = True
            evidence = (
                bool(calls and (results or status == "completed"))
                or autopilot_execution_verified
            )
            if status == "completed":
                completed += 1
                prior_success = success_times.get(intent_id)
                if prior_success is None or occurred_at > prior_success:
                    success_times[intent_id] = occurred_at
                if last_completed_at is None or occurred_at > last_completed_at:
                    last_completed_at = occurred_at
                if intent_id in OPERATIONAL_INTENTS and not evidence:
                    no_evidence += 1
            if status == "cancelled":
                # A user-initiated stop is an operator action, not a system
                # failure. Counting it as a failure would raise false repeated
                # failure/reason alarms and skew last_failure_at.
                cancelled += 1
            if status in {"failed", "error", "blocked_provider"}:
                failed += 1
                failures[intent_id] += 1
                failure_times.setdefault(intent_id, []).append(occurred_at)
                if last_failure_at is None or occurred_at > last_failure_at:
                    last_failure_at = occurred_at
                if failure_reason:
                    reason_key = _clip(failure_reason, 120)
                    reasons[reason_key] += 1
                    reason_times.setdefault(reason_key, []).append(occurred_at)
            outcomes.append(
                {
                    "mission_id": mission_id,
                    "intent": intent_id,
                    "status": status,
                    "provider": provider,
                    "duration_seconds": round(duration, 3) if duration is not None else None,
                    "tool_calls": sum(calls.values()),
                    "tool_results": sum(results.values()),
                    "execution_evidence": evidence,
                    "failure_reason": failure_reason,
                }
            )
        def recency(
            times: list[datetime], success_at: datetime | None = None
        ) -> dict[str, Any]:
            """Label a repeated pattern as active or historical, never hidden."""

            if not times:
                return {
                    "last_seen_at": None,
                    "occurrences_recent": 0,
                    "active": False,
                    "succeeded_since": False,
                }
            last_seen = max(times)
            recent = sum(1 for item in times if item >= recent_cutoff)
            return {
                "last_seen_at": last_seen.isoformat(),
                "occurrences_recent": recent,
                "active": recent > 0,
                "succeeded_since": bool(success_at and success_at > last_seen),
            }

        patterns: list[dict[str, Any]] = []
        for intent_id, count in failures.most_common(8):
            if count >= 2:
                patterns.append(
                    {
                        "id": f"repeated-failure:{intent_id}",
                        "pattern": f"intent={intent_id} failed {count} times",
                        "count": count,
                        "measurement": "database.list_missions + mission_events",
                        **recency(
                            failure_times.get(intent_id, []),
                            success_times.get(intent_id),
                        ),
                    }
                )
        for reason, count in reasons.most_common(8):
            if count >= 2:
                patterns.append(
                    {
                        "id": f"repeated-reason:{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:8]}",
                        "pattern": f"recurring failure reason: {reason}",
                        "count": count,
                        "measurement": "missions.failure_reason",
                        **recency(reason_times.get(reason, [])),
                    }
                )
        return {
            "generated_at": _now(),
            "sample_size": len(outcomes),
            "counts": {
                "completed": completed,
                "failed": failed,
                "cancelled": cancelled,
                "operational_completed_without_tool_evidence": no_evidence,
            },
            "average_duration_seconds": round(sum(durations) / len(durations), 3)
            if durations
            else None,
            "routes": dict(routes.most_common(12)),
            "tools": dict(tools.most_common(20)),
            "patterns": patterns[:12],
            "outcomes": outcomes[:MAX_REPORT_ITEMS],
            "recency_window_hours": RECENT_WINDOW_HOURS,
            "last_failure_at": last_failure_at.isoformat() if last_failure_at else None,
            "last_completed_at": last_completed_at.isoformat() if last_completed_at else None,
            "success_after_last_failure": bool(
                last_completed_at
                and (last_failure_at is None or last_completed_at > last_failure_at)
            ),
            "evidence_rule": (
                "Execution evidence is a Core-recorded tool_call/tool_result pair, "
                "or a Core-recorded autopilot completion carrying a real gateway "
                "exit_code; model prose never counts."
            ),
        }


class SelfCriticEngine:
    """Turns observed evidence into concrete, measurable findings."""

    def __init__(self) -> None:
        pass

    @staticmethod
    def _finding(finding_id: str, severity: str, what: str, where: str, why: str,
                 impact: str, repair: str, dependencies: list[str],
                 measurement: str, evidence: list[str], confidence: str = "high") -> dict[str, Any]:
        return {
            "id": finding_id,
            "severity": severity,
            "what": what,
            "where": where,
            "why": why,
            "impact": impact,
            "repair": repair,
            "dependencies": dependencies,
            "measurement": measurement,
            "evidence": evidence[:8],
            "confidence": confidence,
        }

    def analyze(self, graph: dict[str, Any], learning: dict[str, Any]) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        claims = graph.get("claims", [])
        for claim in claims:
            if claim.get("category") == "provider" and claim.get("runtime_state") in {
                "DEGRADED", "NOT_CONFIGURED", "UNVERIFIED"
            }:
                findings.append(
                    self._finding(
                        "critic:provider-state",
                        "high" if claim["runtime_state"] != "UNVERIFIED" else "medium",
                        "Model provider state is not fully available.",
                        "ModelRouter aggregate state",
                        "Configured routes are not all authenticated or verified.",
                        "Tool loops can degrade to prose or an exhausted provider.",
                        "Replace invalid credentials or select a verified route; do not weaken routing policy.",
                        ["user-provided credentials", "ModelRouter"],
                        "aggregate_state becomes AVAILABLE and a tool mission records tool_result evidence.",
                        [claim["id"]],
                    )
                )
            if claim.get("category") == "integration" and "status" in str(claim.get("statement", "")).lower():
                findings.append(
                    self._finding(
                        "critic:opencode-status-only",
                        "medium",
                        "OpenCode integration is a status probe, not a prompt/tool bridge.",
                        "Core/xgpt_os/opencode.py",
                        "No canonical authenticated request path into an OpenCode session exists.",
                        "Requests for OpenCode-mediated development cannot be verified end-to-end.",
                        "If required, add one authenticated bridge through existing MissionManager tools; otherwise keep this as a documented boundary.",
                        ["explicit product decision", "approval for any new external bridge"],
                        "A mission records a real tool_call/tool_result against the authenticated bridge.",
                        [claim["id"]],
                    )
                )
        unavailable = [
            item["id"] for item in claims
            if item.get("category") == "capability"
            and item.get("runtime_state") in {"UNAVAILABLE", "NOT_INSTALLED", "BLOCKED_BY_SYSTEM"}
        ]
        if unavailable:
            findings.append(
                self._finding(
                    "critic:capability-gaps",
                    "medium",
                    f"{len(unavailable)} registered capabilities are unavailable on this runtime.",
                    "CapabilityRegistry.device provider probes",
                    "Registration and runtime availability are distinct states.",
                    "Dashboard can overstate practical device reach if registration is read as availability.",
                    "Keep runtime state separate in the UI; repair only through allowlisted probes or user approval.",
                    ["CapabilityRegistry", "PermissionCenter"],
                    "Unavailable count reflects fresh probes and no capability is shown as verified without evidence.",
                    unavailable[:8],
                    confidence="high",
                )
            )
        no_evidence = int(learning.get("counts", {}).get("operational_completed_without_tool_evidence", 0))
        if no_evidence:
            findings.append(
                self._finding(
                    "critic:evidence-gap",
                    "critical",
                    f"{no_evidence} completed operational missions lack Core-recorded tool evidence.",
                    "missions + mission_events",
                    "A completed status or model prose is not proof of execution.",
                    "The system may report success without a real filesystem/device change.",
                    "Require tool_call/tool_result evidence before operational completion; add regression coverage.",
                    ["MissionManager", "ExecutionGateway", "tests"],
                    "Regression test fails an operational completion with no tool_result event.",
                    ["mission_events:tool_call", "mission_events:tool_result"],
                )
            )
        window = learning.get("recency_window_hours", RECENT_WINDOW_HOURS)
        for pattern in learning.get("patterns", []):
            count = int(pattern.get("count", 0) or 0)
            active = bool(pattern.get("active"))
            succeeded_since = bool(pattern.get("succeeded_since"))
            if active and count >= 3 and not succeeded_since:
                severity = "high"
            elif active:
                severity = "medium"
            else:
                severity = "low"
            text = str(pattern.get("pattern"))
            if not active:
                text = (
                    f"{text} (تاریخی؛ در پنجرهٔ {window} ساعته تکرار نشده"
                    + ("، پس از آن موفقیت ثبت شده" if succeeded_since else "")
                    + ")"
                )
            elif succeeded_since:
                text = (
                    f"{text} (در پنجرهٔ اخیر تکرار شده اما پس از آخرین شکست "
                    "موفقیت ثبت شده)"
                )
            finding = self._finding(
                f"critic:{pattern['id']}",
                severity,
                text,
                "mission history",
                (
                    "The same failure recurred inside the recent window."
                    if active
                    else "This failure is historical and has not recurred in the recent window."
                ),
                (
                    "Repeated failure wastes provider calls and user trust."
                    if active
                    else "A resolved historical failure stays visible without keeping a current outage alarm."
                ),
                "Inspect root cause, add a targeted regression test, then repair the canonical path.",
                ["mission history", "regression tests"],
                "Recurrence count drops below 2 in the next bounded window.",
                [str(pattern.get("id"))],
                confidence="medium",
            )
            finding.update(
                {
                    "active": active,
                    "last_seen_at": pattern.get("last_seen_at"),
                    "occurrences_recent": int(pattern.get("occurrences_recent", 0) or 0),
                    "succeeded_since": bool(pattern.get("succeeded_since")),
                    "recency_window_hours": window,
                }
            )
            findings.append(finding)
        uncovered = graph.get("tests", {}).get("uncovered_modules", [])
        if uncovered:
            findings.append(
                self._finding(
                    "critic:test-reference-gaps",
                    "low",
                    f"{len(uncovered)} core modules have no direct test-file reference.",
                    "Core/xgpt_os vs Core/tests",
                    "A bounded lexical scan found no test file naming those modules.",
                    "Changes in those modules may land without targeted regression coverage.",
                    "Add focused tests for the highest-risk uncovered module; do not mass-generate shallow tests.",
                    ["tests", "risk ranking"],
                    "Target module appears in a regression test and the test is executed green.",
                    uncovered[:8] or ["tests:scan"],
                    confidence="medium",
                )
            )
        used_tools = set(learning.get("tools", {}))
        action_claims = [item for item in claims if item.get("category") == "action"]
        registered_actions = {str(item.get("subject")) for item in action_claims}
        model_callable_actions = {
            str(item.get("subject"))
            for item in action_claims
            if "model_callable=True" in str(item.get("statement", ""))
        }
        # Approval-only actions are intentionally unreachable from the model, so
        # their absence from mission history is not a routing defect.
        approval_only = registered_actions - model_callable_actions
        unused = sorted(
            model_callable_actions
            - used_tools
            - {"memory.save", "memory.update", "memory.delete"}
        )
        if unused:
            evidence = (
                [f"approval-only actions excluded: {len(approval_only)}"]
                if approval_only
                else []
            ) + unused[:7]
            findings.append(
                self._finding(
                    "critic:unused-actions",
                    "low",
                    f"{len(unused)} model-callable actions have no tool-call in the sampled mission history.",
                    "ExecutionGateway.actions (model_callable=True) vs mission_events",
                    "A model-callable action can be registered without a reachable or attractive model route.",
                    "Capability investment may be invisible to users; routing bugs can hide useful tools.",
                    "Inspect intent routing and tool_registry exposure before removing or advertising any action.",
                    ["IntentEngine", "tool_registry", "mission history"],
                    "A bounded acceptance mission reaches the action with a real tool_result event.",
                    evidence,
                    confidence="medium",
                )
            )
        return findings[:MAX_FINDINGS]


class CapabilityInnovationEngine:
    """Invents bounded capabilities by composing existing canonical components."""

    def propose(self, graph: dict[str, Any], critics: list[dict[str, Any]],
                learning: dict[str, Any]) -> list[dict[str, Any]]:
        counts = graph.get("counts", {})
        available_tools = len(
            [item for item in graph.get("claims", []) if item.get("category") == "action"]
        )
        proposals = [
            {
                "id": "innovation:evidence-reliability-score",
                "title": "شاخص اعتماد مبتنی بر شاهد اجرا",
                "composition": ["MissionLearningEngine", "ExecutionGateway events", "ModelRouter health"],
                "user_value": "high",
                "technical_feasibility": "high",
                "architectural_compatibility": "high",
                "required_components": ["mission_events", "ModelRouter", "SelfCriticEngine"],
                "required_permissions": ["read-only mission audit"],
                "implementation_cost": "medium",
                "reliability_risks": ["must not trust model prose", "bounded history window"],
                "security_implications": "read-only; no new execution path",
                "measurable_benefit": "Reduce unverified operational completions to zero in the next bounded window.",
                "status": "PROPOSED",
                "evidence": [item["id"] for item in critics[:4]],
            },
            {
                "id": "innovation:adaptive-tool-selection",
                "title": "انتخاب تطبیقی ابزار بر اساس تجربهٔ اجرا",
                "composition": ["IntentEngine", "tool_registry", "MissionLearningEngine", "ModelRouter"],
                "user_value": "high",
                "technical_feasibility": "medium",
                "architectural_compatibility": "high",
                "required_components": ["registered tools", "provider health", "mission outcomes"],
                "required_permissions": ["read-only provider and history access"],
                "implementation_cost": "medium",
                "reliability_risks": ["small sample size", "provider state drift"],
                "security_implications": "no policy or approval boundary changes",
                "measurable_benefit": f"Use observed reliability across {available_tools} registered tools instead of static preference.",
                "status": "PROPOSED",
                "evidence": [item["id"] for item in critics[:3]],
            },
            {
                "id": "innovation:regression-witness-miner",
                "title": "استخراج خودکار شاهد رگرسیون از شکست‌ها",
                "composition": ["MissionLearningEngine", "SelfCriticEngine", "workspace.test.run"],
                "user_value": "high",
                "technical_feasibility": "high",
                "architectural_compatibility": "high",
                "required_components": ["failed mission events", "test runner", "approved workspace action"],
                "required_permissions": ["workspace test action", "approval for code changes"],
                "implementation_cost": "medium",
                "reliability_risks": ["tests must assert real behaviour", "avoid flaky generated assertions"],
                "security_implications": "test generation is read-only until a user approves code changes",
                "measurable_benefit": f"Convert recurring failures from {len(learning.get('patterns', []))} detected patterns into targeted tests.",
                "status": "PROPOSED",
                "evidence": [item["id"] for item in critics[:4]],
            },
            {
                "id": "innovation:capability-utilization-router",
                "title": "مسیریاب بهرهبرداری از قابلیتهای خاموش",
                "composition": ["CapabilityRegistry", "PermissionCenter", "IntentEngine", "dashboard capability model"],
                "user_value": "medium",
                "technical_feasibility": "high",
                "architectural_compatibility": "high",
                "required_components": ["capability states", "intent examples", "permission grants"],
                "required_permissions": ["read-only capability/inspection state"],
                "implementation_cost": "low",
                "reliability_risks": ["do not mark probed-only capability as usable"],
                "security_implications": "must not bypass user grants or approvals",
                "measurable_benefit": f"Surface unused capabilities among {counts.get('source_modules', 0)} scanned modules with explicit evidence.",
                "status": "PROPOSED",
                "evidence": [item["id"] for item in critics[:3]],
            },
        ]
        return proposals


class SelfImprovementPlanner:
    """Converts evidence into ranked, reversible engineering plans."""

    def plan(self, critics: list[dict[str, Any]],
             innovations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        plans: list[dict[str, Any]] = []
        for finding in critics:
            severity = finding.get("severity", "low")
            score = round(
                _SEVERITY_SCORE.get(severity, 1.0) * 10
                + (3 if finding.get("confidence") == "high" else 0)
                - (2 if "approval" in " ".join(finding.get("dependencies", [])) else 0),
                2,
            )
            plans.append(
                {
                    "id": f"plan:{finding['id'].removeprefix('critic:')}",
                    "root_cause": finding["why"],
                    "evidence": finding["evidence"],
                    "expected_benefit": finding["impact"],
                    "affected_components": finding["where"],
                    "files_likely_change": self._files_for(finding["id"]),
                    "implementation_plan": finding["repair"],
                    "test_plan": finding["measurement"],
                    "rollback_plan": "Restore the timestamped file backup and rerun targeted tests; no database migration.",
                    "risk_classification": "CONTROLLED_CODE_REPAIR"
                    if severity in {"critical", "high", "medium"}
                    else "SAFE_AUTONOMOUS_REPAIR",
                    "approval_requirements": "User approval required before code, policy or directory changes.",
                    "priority": score,
                    "severity": severity,
                    "status": "PLANNED",
                }
            )
        for proposal in innovations:
            plans.append(
                {
                    "id": f"plan:{proposal['id'].removeprefix('innovation:')}",
                    "root_cause": "Existing components can be composed into a capability not exposed by current routes.",
                    "evidence": proposal["evidence"],
                    "expected_benefit": proposal["measurable_benefit"],
                    "affected_components": ", ".join(proposal["composition"]),
                    "files_likely_change": "Core/xgpt_os/core/self_engineering.py, core/intent.py, api/routes.py, Core/frontend/src/App.tsx",
                    "implementation_plan": "Prototype read-only scoring/routing, expose it through the canonical dashboard, then seek approval before any write path.",
                    "test_plan": "Backend unit tests plus one dashboard acceptance request; verify evidence fields and no shell execution for plain questions.",
                    "rollback_plan": "Remove the route/intent registration and restore the timestamped backups.",
                    "risk_classification": "CONTROLLED_CODE_REPAIR",
                    "approval_requirements": "No approval for read-only analysis; approval required for code changes and any new write/execution path.",
                    "priority": 12.0 if proposal["user_value"] == "high" else 8.0,
                    "severity": "medium",
                    "status": "PROPOSED",
                }
            )
        plans.sort(key=lambda item: (-float(item["priority"]), item["id"]))
        return plans[:MAX_FINDINGS]

    @staticmethod
    def _files_for(finding_id: str) -> str:
        mapping = {
            "critic:provider-state": "Core/xgpt_os/providers/router.py, Core/xgpt_os/config.py",
            "critic:opencode-status-only": "Core/xgpt_os/opencode.py, Core/xgpt_os/core/missions.py",
            "critic:capability-gaps": "Core/xgpt_os/device/registry.py, Core/frontend/src/BrainPanel.tsx",
            "critic:evidence-gap": "Core/xgpt_os/core/missions.py, Core/tests/test_shell_service.py",
            "critic:test-reference-gaps": "Core/tests/",
            "critic:unused-actions": "Core/xgpt_os/core/intent.py, Core/xgpt_os/core/tools.py",
        }
        return mapping.get(finding_id, "Core/xgpt_os/core/self_engineering.py")


class SelfDevelopmentEngine:
    """Prepares bounded work; it never edits files or bypasses approval."""

    @staticmethod
    def prepare(plan: dict[str, Any]) -> dict[str, Any]:
        return {
            "improvement_id": plan["id"],
            "status": "PREPARED_NOT_EXECUTED",
            "checkpoint": "timestamped backup required before any edit",
            "workspace": "isolated worktree or explicit user-approved branch",
            "steps": [
                "inspect affected source",
                "implement minimal change through canonical subsystems",
                "run syntax/static checks",
                "run targeted tests",
                "run broader regression suite",
                "review security and approval boundaries",
                "publish only after explicit approval",
            ],
            "release_gate": "all tests green, no new secret exposure, no policy weakening",
            "plan": plan,
        }


class SelfHealingEngine:
    """Classifies repairs and only names existing allowlisted safe repairs."""

    @staticmethod
    def classify(plan: dict[str, Any]) -> dict[str, Any]:
        risk = plan.get("risk_classification", "CONTROLLED_CODE_REPAIR")
        if risk == "SAFE_AUTONOMOUS_REPAIR":
            action = "Use existing allowlisted SelfAudit.heal() repairs only."
        elif risk == "CONTROLLED_CODE_REPAIR":
            action = "Prepare in isolation; implement only after explicit user approval."
        else:
            action = "User-approved changes only; never mutate device, policy or schema autonomously."
        return {
            "improvement_id": plan["id"],
            "category": risk,
            "autonomous": risk == "SAFE_AUTONOMOUS_REPAIR",
            "action": action,
            "approval_required": risk != "SAFE_AUTONOMOUS_REPAIR",
        }


class SelfAccessDiagnostic:
    """Truthful, read-only report about XGPT's own runtime and project access.

    This class never infers access from a running dashboard or from the mere
    existence of an adapter. It uses the current process, real filesystem
    checks, the canonical gateway registry and persisted capability probes.
    """

    PROBE_FILE = "Core/xgpt_os/app.py"

    def __init__(
        self,
        *,
        project_root: Path,
        gateway: Any | None,
        capability_registry: Any | None,
        shell_enabled: bool | None,
        termux_actions_enabled: bool | None,
        settings: Any | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.gateway = gateway
        self.capability_registry = capability_registry
        self.shell_enabled = shell_enabled
        self.termux_actions_enabled = termux_actions_enabled
        self.settings = settings

    @staticmethod
    def _field(state: str, evidence: str | list[str], **extra: Any) -> dict[str, Any]:
        values = [evidence] if isinstance(evidence, str) else list(evidence)
        return {
            "state": state,
            "evidence": [_clip(redact_secrets(value), 220) for value in values],
            **extra,
        }

    @staticmethod
    def _process_environment() -> tuple[dict[str, str], dict[str, Any]]:
        wanted = {"HOME", "PREFIX", "PWD", "TERMUX_VERSION"}
        env: dict[str, str] = {}
        try:
            raw = Path("/proc/self/environ").read_bytes().split(b"\0")
            for item in raw:
                if b"=" in item:
                    key, value = item.split(b"=", 1)
                    name = key.decode(errors="ignore")
                    if name in wanted:
                        env[name] = value.decode(errors="ignore")
        except OSError:
            pass
        try:
            cwd = str(Path("/proc/self/cwd").resolve())
        except OSError:
            cwd = str(Path.cwd())
        uname = os.uname()
        process = {
            "pid": os.getpid(),
            "cwd": cwd,
            "executable": str(Path(sys.executable).resolve()),
            "system": platform.system(),
            "release": uname.release,
        }
        return env, process

    def _workspace_root(self) -> Path | None:
        if self.gateway is None:
            return None
        spec = self.gateway.actions.get("workspace.file.read")
        owner = getattr(getattr(spec, "handler", None), "__self__", None)
        root = getattr(owner, "root", None)
        return Path(root).resolve() if root is not None else None

    def _repository_read(self) -> dict[str, Any]:
        if self.gateway is None or "workspace.file.read" not in self.gateway.actions:
            return self._field("NOT_FOUND", "workspace.file.read is not registered")
        try:
            result = self.gateway.execute(
                "workspace.file.read",
                {"path": self.PROBE_FILE, "max_bytes": 512},
                actor="core",
            )
        except Exception as exc:  # policy/refusal/path errors are evidence too
            return self._field("DENIED", f"workspace.file.read refused: {type(exc).__name__}: {exc}")
        digest = str(result.get("sha256") or "")
        return self._field(
            "VERIFIED",
            [
                f"gateway.execute('workspace.file.read', path={self.PROBE_FILE}, actor=core)",
                f"sha256={digest[:16]}",
                f"bytes_read={len(str(result.get('content') or ''))}",
            ],
            path=str(result.get("path") or self.PROBE_FILE),
        )

    def _repository_write(self) -> dict[str, Any]:
        if self.gateway is None or "workspace.file.write" not in self.gateway.actions:
            return self._field("NOT_FOUND", "workspace.file.write is not registered")
        spec = self.gateway.actions["workspace.file.write"]
        params = {"path": "Core/tests/__selfaccess_probe__.tmp", "content": "probe"}
        try:
            params = spec.validate(params)
            decision = str(
                getattr(
                    self.gateway.policy.decide(spec, "user", params),
                    "value",
                    self.gateway.policy.decide(spec, "user", params),
                )
            )
        except Exception as exc:
            return self._field("UNKNOWN", f"policy decision failed: {type(exc).__name__}: {exc}")
        if decision == "DENY":
            return self._field("DENIED", "PolicyEngine returned DENY for workspace.file.write")
        writable = os.access(self.project_root, os.W_OK)
        return self._field(
            "AVAILABLE_BUT_NOT_TESTED",
            [
                f"PolicyEngine.decide(workspace.file.write, user)={decision}",
                f"os.access(project_root, W_OK)={writable}",
                "no write was executed during introspection",
            ],
            approval_required=decision == "REQUIRE_APPROVAL",
        )

    def _capability_availability(self) -> dict[str, Any]:
        if self.capability_registry is None:
            return self._field("UNKNOWN", "CapabilityRegistry is unavailable")
        try:
            capabilities = list(self.capability_registry.list())
        except Exception as exc:
            return self._field("UNKNOWN", f"CapabilityRegistry.list failed: {type(exc).__name__}")
        if not capabilities:
            return self._field("UNKNOWN", "CapabilityRegistry returned no entries")
        counts: dict[str, int] = {}
        exceptions: list[str] = []
        for item in capabilities:
            state = str(item.get("state") or "UNKNOWN")
            counts[state] = counts.get(state, 0) + 1
            if state != "AVAILABLE":
                reason = _clip(item.get("failure_reason") or "", 120)
                exceptions.append(f"{item.get('id')}:{state}" + (f" ({reason})" if reason else ""))
        return self._field(
            "VERIFIED",
            [
                "CapabilityRegistry.list()",
                "counts=" + ",".join(f"{key}:{value}" for key, value in sorted(counts.items())),
            ],
            counts=counts,
            exceptions=exceptions[:8],
        )

    def _git_metadata(self) -> dict[str, Any]:
        try:
            completed = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.project_root),
                    "rev-parse",
                    "--show-toplevel",
                    "--abbrev-ref",
                    "HEAD",
                    "HEAD",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return {"state": "UNKNOWN"}
        lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        if completed.returncode != 0 or len(lines) < 3:
            return {"state": "NOT_FOUND"}
        return {
            "state": "VERIFIED",
            "root": lines[0],
            "branch": lines[1],
            "head": lines[2],
        }

    def _identity(
        self, env: dict[str, str], process: dict[str, Any], workspace_root: Path | None
    ) -> dict[str, Any]:
        core_root = self.project_root / "Core" / "xgpt_os"
        settings = self.settings
        shell_workspace = getattr(settings, "shell_workspace", None)
        return {
            "canonical_repository": {
                "state": "VERIFIED" if self.project_root.is_dir() else "NOT_FOUND",
                "value": str(self.project_root),
            },
            "core_root": {
                "state": "VERIFIED" if core_root.is_dir() else "NOT_FOUND",
                "value": str(core_root.resolve()),
            },
            "active_runtime_root": {
                "state": "VERIFIED" if core_root.is_dir() else "NOT_FOUND",
                "value": str(core_root.resolve()),
            },
            "process_cwd": {
                "state": "VERIFIED",
                "value": str(process.get("cwd") or ""),
            },
            "termux_home": {
                "state": "VERIFIED" if env.get("HOME") else "UNKNOWN",
                "value": env.get("HOME", ""),
            },
            "termux_prefix": {
                "state": "VERIFIED" if env.get("PREFIX") else "UNKNOWN",
                "value": env.get("PREFIX", ""),
            },
            "workspace_root": {
                "state": "VERIFIED" if workspace_root and workspace_root.is_dir() else "NOT_FOUND",
                "value": str(workspace_root) if workspace_root else "",
            },
            "shell_workspace": {
                "state": "VERIFIED" if shell_workspace and Path(shell_workspace).is_dir() else "NOT_FOUND",
                "value": str(shell_workspace) if shell_workspace else "",
            },
            "git": self._git_metadata(),
            "python": {
                "state": "VERIFIED",
                "executable": str(process.get("executable") or sys.executable),
                "version": sys.version.split()[0],
            },
            "dashboard_process": {
                "state": "VERIFIED",
                "pid": process.get("pid"),
                "host": str(getattr(settings, "host", "127.0.0.1")),
                "port": int(getattr(settings, "port", 41813)),
                "environment": str(getattr(settings, "environment", "unknown")),
            },
            "configuration": {
                "state": "VERIFIED" if settings is not None else "UNKNOWN",
                "data_dir": str(getattr(settings, "data_dir", "")),
                "shell_exec_enabled": bool(getattr(settings, "enable_shell_exec", False)),
                "termux_actions_enabled": bool(getattr(settings, "enable_termux_actions", False)),
            },
        }

    def report(self) -> dict[str, Any]:
        env, process = self._process_environment()
        prefix = env.get("PREFIX", "")
        termux_version = env.get("TERMUX_VERSION", "")
        release = str(process.get("release") or "").lower()
        native_evidence = [
            f"PREFIX={prefix or '<unset>'}",
            f"TERMUX_VERSION={termux_version or '<unset>'}",
            f"HOME={env.get('HOME', '<unset>')}",
            f"uname.release={process.get('release')}",
        ]
        native_verified = bool(prefix and termux_version and "android" in release)

        project_exists = self.project_root.exists() and self.project_root.is_dir()
        workspace_root = self._workspace_root()
        workspace_exists = bool(workspace_root and workspace_root.exists() and workspace_root.is_dir())

        registered = bool(
            self.gateway is not None and "termux.shell.exec" in self.gateway.actions
        )
        shell_enabled = bool(self.shell_enabled)

        if native_verified:
            native = self._field("VERIFIED", native_evidence)
        elif prefix or termux_version:
            native = self._field("UNKNOWN", native_evidence)
        else:
            native = self._field("NOT_FOUND", native_evidence)

        project = self._field(
            "VERIFIED" if project_exists else "NOT_FOUND",
            [
                str(self.project_root),
                f"exists={self.project_root.exists()}",
                f"is_dir={self.project_root.is_dir()}",
            ],
            value=str(self.project_root),
        )
        workspace = self._field(
            "VERIFIED" if workspace_exists else "NOT_FOUND",
            [
                str(workspace_root) if workspace_root else "workspace root not exposed by gateway",
                f"exists={bool(workspace_root and workspace_root.exists())}",
            ],
            value=str(workspace_root) if workspace_root else None,
        )
        shell_registration = self._field(
            "VERIFIED" if registered else "NOT_FOUND",
            "ExecutionGateway.actions.get('termux.shell.exec')",
        )
        if not registered:
            shell_enablement = self._field("NOT_FOUND", "termux.shell.exec is not registered")
            shell_execution = self._field("NOT_FOUND", "termux.shell.exec is not registered")
        elif not shell_enabled:
            shell_enablement = self._field(
                "REGISTERED_BUT_DISABLED", "Settings.enable_shell_exec is false"
            )
            shell_execution = self._field(
                "REGISTERED_BUT_DISABLED", "Shell action exists but is disabled by configuration"
            )
        else:
            shell_enablement = self._field(
                "VERIFIED",
                [
                    "Settings.enable_shell_exec is true",
                    "termux.shell.exec is registered in ExecutionGateway",
                ],
            )
            shell_execution = self._field(
                "AVAILABLE_BUT_NOT_TESTED",
                [
                    "A read-only gateway probe such as 'pwd' can be authorized on request",
                    "no shell command was executed during conversational introspection",
                ],
            )

        return {
            "generated_at": _now(),
            "read_only": True,
            "process": process,
            "identity": self._identity(env, process, workspace_root),
            "native_termux": native,
            "project_root": project,
            "workspace_root": workspace,
            "repository_read": self._repository_read(),
            "repository_write": self._repository_write(),
            "shell_action_registration": shell_registration,
            "shell_action_enablement": shell_enablement,
            "shell_execution_verification": shell_execution,
            "device_capabilities": self._capability_availability(),
            "termux_actions_enabled": (
                None
                if self.termux_actions_enabled is None
                else bool(self.termux_actions_enabled)
            ),
            "evidence_rule": (
                "States come from the current process, real filesystem checks, "
                "gateway registry/policy and persisted capability probes only."
            ),
        }


class SelfEngineeringEngine:
    """Canonical facade used by Autopilot, API and the existing dashboard."""

    def __init__(self, *, project_root: Path, database: Any, gateway: Any | None = None,
                 capability_registry: Any | None = None, model_router: Any | None = None,
                 device_providers: Any | None = None, knowledge_graph: Any | None = None,
                 opencode_status: Any | None = None, shell_enabled: bool | None = None,
                 termux_actions_enabled: bool | None = None, settings: Any | None = None,
                 self_audit: Any | None = None,
                 permission_center: Any | None = None) -> None:
        self.self_audit = self_audit
        self.permission_center = permission_center
        self.graph_builder = SelfKnowledgeGraph(
            project_root=project_root,
            database=database,
            gateway=gateway,
            capability_registry=capability_registry,
            model_router=model_router,
            device_providers=device_providers,
            knowledge_graph=knowledge_graph,
            opencode_status=opencode_status,
        )
        self.learning_engine = MissionLearningEngine(database)
        self.access_diagnostic = SelfAccessDiagnostic(
            project_root=project_root,
            gateway=gateway,
            capability_registry=capability_registry,
            shell_enabled=shell_enabled,
            termux_actions_enabled=termux_actions_enabled,
            settings=settings,
        )
        self._cache: tuple[float, dict[str, Any]] | None = None

    def snapshot(self, *, refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not refresh
            and self._cache is not None
            and now - self._cache[0] < CACHE_TTL_SECONDS
        ):
            return {**self._cache[1], "cache": "hit"}
        graph = self.graph_builder.build()
        learning = self.learning_engine.learn()
        access = self.access_diagnostic.report()
        environment = self.environment_diagnosis(access=access)
        critics = SelfCriticEngine().analyze(graph, learning)
        innovations = CapabilityInnovationEngine().propose(graph, critics, learning)
        plans = SelfImprovementPlanner().plan(critics, innovations)
        snapshot = {
            "generated_at": _now(),
            "cache": "miss",
            "read_only": True,
            "engine": "SelfEngineeringEngine",
            "knowledge_graph": graph,
            "self_critic": critics,
            "innovations": innovations,
            "improvements": plans,
            "mission_learning": learning,
            "self_access": access,
            "environment_diagnosis": environment,
            "development": SelfDevelopmentEngine.prepare(plans[0]) if plans else None,
            "healing": [SelfHealingEngine.classify(item) for item in plans[:6]],
            "safety": {
                "single_pipeline": "dashboard -> MissionManager -> IntentEngine/Autopilot -> ExecutionGateway",
                "model_prose_is_not_evidence": True,
                "no_new_execution_engine": True,
                "no_policy_or_permission_mutation": True,
            },
        }
        self._cache = (now, snapshot)
        return snapshot

    def self_access_report(self) -> dict[str, Any]:
        """Fresh read-only report used by the self.access conversational route."""

        return self.access_diagnostic.report()

    def environment_diagnosis(self, *, access: dict[str, Any] | None = None) -> dict[str, Any]:
        """Fuse existing live evidence into one read-only environment diagnosis.

        This method never executes a repair, shell command, device mutation or
        test suite. It only restates evidence that Core already collected:
        SelfAccessDiagnostic, cached SelfAudit, registered actions/grants and
        the current process/project identity.
        """

        access = access or self.access_diagnostic.report()
        audit = self.self_audit.report() if self.self_audit is not None else None
        audit = audit if isinstance(audit, dict) else {}
        evidence = audit.get("evidence") if isinstance(audit.get("evidence"), dict) else {}
        diagnostics = (
            evidence.get("diagnostics") if isinstance(evidence.get("diagnostics"), dict) else {}
        )
        checks: dict[str, dict[str, Any]] = {}
        for item in diagnostics.get("checks") or []:
            if isinstance(item, dict) and item.get("id"):
                checks[str(item["id"])] = item

        def check_evidence(check_id: str) -> list[str]:
            check = checks.get(check_id)
            if not check:
                return [f"{check_id}: no cached diagnostics check in this snapshot"]
            values = [str(check.get("detail") or check.get("title") or check_id)]
            raw = check.get("evidence")
            if isinstance(raw, dict):
                for key, value in list(raw.items())[:4]:
                    rendered = (
                        json.dumps(value, ensure_ascii=False)
                        if isinstance(value, (list, dict))
                        else str(value)
                    )
                    values.append(f"{key}={rendered}")
            return values

        def check_state(check_id: str) -> str:
            status = str((checks.get(check_id) or {}).get("status") or "")
            return {
                "ok": "VERIFIED",
                "warning": "DEGRADED",
                "error": "ERROR",
            }.get(status, "UNKNOWN")

        def access_field(name: str) -> dict[str, Any]:
            value = access.get(name)
            return value if isinstance(value, dict) else {}

        def dimension(
            dimension_id: str,
            title: str,
            state: str,
            source: str,
            evidence_items: list[str] | str,
            can_prove: str,
            cannot_prove: str,
            *,
            approval_required: bool = False,
        ) -> dict[str, Any]:
            values = [evidence_items] if isinstance(evidence_items, str) else evidence_items
            return {
                "id": dimension_id,
                "title": _clip(title, 120),
                "state": _clip(state, 40),
                "source": _clip(source, 180),
                "evidence": [_clip(value, 240) for value in values if str(value or "")],
                "can_prove": _clip(can_prove, 240),
                "cannot_prove": _clip(cannot_prove, 240),
                "approval_required": bool(approval_required),
            }

        process = access_field("process")
        identity = access_field("identity")
        dashboard = identity.get("dashboard_process")
        dashboard = dashboard if isinstance(dashboard, dict) else {}
        native = access_field("native_termux")
        repository_read = access_field("repository_read")
        repository_write = access_field("repository_write")
        shell_execution = access_field("shell_execution_verification")
        capabilities = access_field("device_capabilities")
        coverage = evidence.get("coverage")
        coverage = coverage if isinstance(coverage, dict) else {}
        db = evidence.get("database")
        db = db if isinstance(db, dict) else {}
        frontend = evidence.get("frontend")
        frontend = frontend if isinstance(frontend, dict) else {}
        missions = evidence.get("missions")
        missions = missions if isinstance(missions, dict) else {}
        permissions_evidence = evidence.get("permissions")
        permissions_evidence = (
            permissions_evidence if isinstance(permissions_evidence, dict) else {}
        )
        health_dimensions = audit.get("health_dimensions")
        health_dimensions = (
            health_dimensions if isinstance(health_dimensions, dict) else {}
        )
        tests_evidence = health_dimensions.get("tests")
        tests_evidence = tests_evidence if isinstance(tests_evidence, dict) else {}

        grant_state: dict[str, Any] = {}
        grant_coverage: dict[str, Any] = {}
        if self.permission_center is not None:
            try:
                grant_state = self.permission_center.status()
                if not isinstance(grant_state, dict):
                    grant_state = {}
            except Exception as exc:
                grant_state = {"error": f"{type(exc).__name__}: {exc}"}
            try:
                if self.gateway is not None:
                    grant_coverage = self.permission_center.coverage(list(self.gateway.actions))
            except Exception as exc:
                grant_coverage = {"error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(grant_coverage, dict):
            grant_coverage = {}

        dashboard_state = check_state("port")
        if dashboard_state == "UNKNOWN" and dashboard:
            dashboard_state = str(dashboard.get("state") or "VERIFIED")
        dimensions = [
            dimension(
                "process_dashboard",
                "پردازش و داشبورد",
                dashboard_state,
                "SelfAccessDiagnostic + SelfAudit/diagnostics.port",
                [
                    *list(process.get("evidence") or []),
                    f"dashboard_pid={dashboard.get('pid', 'unknown')}",
                    f"bind={dashboard.get('host', 'unknown')}:{dashboard.get('port', 'unknown')}",
                    f"environment={dashboard.get('environment', 'unknown')}",
                    *check_evidence("port"),
                ],
                "شناسه پردازش، مسیر اجرا، اتصال محلی و پورت تک داشبورد را از منبع زنده نشان میدهد.",
                "نمایش فیزیکی صفحه در گوشی یا سلامت مرورگر کاربر را اثبات نمیکند.",
            ),
            dimension(
                "repository_read",
                "خواندن واقعی مخزن",
                str(repository_read.get("state") or "UNKNOWN"),
                "ExecutionGateway.workspace.file.read via SelfAccessDiagnostic",
                list(repository_read.get("evidence") or ["no gateway read evidence in this snapshot"]),
                "خواندن یک فایل واقعی Core از طریق درگاه اجرا و هش محتوا را اثبات میکند.",
                "دسترسی به فایلهای خصوصی خارج از محدودهٔ درگاه را اثبات نمیکند.",
            ),
            dimension(
                "repository_write",
                "نوشتن مخزن",
                str(repository_write.get("state") or "UNKNOWN"),
                "PolicyEngine.decide + filesystem mode (no write executed)",
                list(repository_write.get("evidence") or ["no policy decision in this snapshot"]),
                "تصمیم PolicyEngine و قابلیت نوشتن سطح سیستم فایل را نشان میدهد.",
                "نوشتن واقعی در مخزن را ثابت نمیکند و مجوز لغو نشده است.",
                approval_required=bool(repository_write.get("approval_required")),
            ),
            dimension(
                "shell_execution",
                "اجرای شل بومی",
                str(shell_execution.get("state") or "UNKNOWN"),
                "ExecutionGateway action registry + Settings.enable_shell_exec",
                list(shell_execution.get("evidence") or ["no shell registration evidence"]),
                "ثبت و فعالبودن اقدام شل و محدودهٔ فضای کاری را نشان میدهد.",
                "اجرای یک دستور واقعی را اثبات نمیکند و در این اسکن دستوری اجرا نشد.",
            ),
            dimension(
                "native_termux",
                "محیط بومی Termux",
                str(native.get("state") or "UNKNOWN"),
                "/proc/self/environ + os.uname via SelfAccessDiagnostic",
                list(native.get("evidence") or ["no native environment evidence"]),
                "PREFIX، TERMUX_VERSION و kernel اندروید را از جریان زنده نشان میدهد.",
                "دسترسی به سختافزار دستگاه یا تغییر تنظیمات سیستم را اثبات نمیکند.",
            ),
            dimension(
                "device_capabilities",
                "قابلیتهای دستگاه",
                str(capabilities.get("state") or "UNKNOWN"),
                "CapabilityRegistry.list + SelfAudit coverage",
                [
                    *list(capabilities.get("evidence") or []),
                    f"available={coverage.get('available', 'unknown')}",
                    f"never_checked={len(coverage.get('never_checked') or [])}",
                    f"probe_only={len(coverage.get('probe_only') or [])}",
                ],
                "تعداد قابلیتهای ثبتشده، وضعیت کاوش و قابلیتهای فاقد اقدام را نشان میدهد.",
                "کارکرد عملی هر قابلیت را بدون اجرای اقدام مربوطه اثبات نمیکند.",
            ),
            dimension(
                "gateway_actions",
                "اقدامات درگاه اجرا",
                "VERIFIED" if coverage.get("actions") is not None else "UNKNOWN",
                "ExecutionGateway registry + SelfAudit coverage",
                [
                    f"registered_actions={coverage.get('actions', 'unknown')}",
                    f"tool_schemas={coverage.get('tools', 'unknown')}",
                    f"probe_only={len(coverage.get('probe_only') or [])}",
                ],
                "شمار اقدامات ثبتشده و شکاف پوشش ابزارها را نشان میدهد.",
                "استفادهٔ واقعی از یک اقدام را بدون رویداد tool_result اثبات نمیکند.",
            ),
            dimension(
                "permission_grants",
                "مرکز مجوزها",
                (
                    "VERIFIED"
                    if grant_state.get("onboarding_completed")
                    and grant_state.get("answered") == grant_state.get("total")
                    else "DEGRADED"
                )
                if grant_state
                else "UNKNOWN",
                "PermissionCenter.status + grant-scope coverage",
                [
                    f"onboarding_completed={grant_state.get('onboarding_completed', 'unknown')}",
                    f"answered={grant_state.get('answered', 'unknown')}/{grant_state.get('total', 'unknown')}",
                    f"covered_actions={grant_coverage.get('covered', 'unknown')}",
                    f"uncovered_actions={len(grant_coverage.get('uncovered') or [])}",
                    *check_evidence("gateway"),
                ],
                "وضعیت پذیرش کاربر و تطابق اقدامات ثبتشده با حوزههای مجوز را نشان میدهد.",
                "مجوز اجرای عملیات پرخطر را جایگزین تأیید تک–عملیاتی نمیکند.",
            ),
            dimension(
                "database",
                "یکپارچگی پایگاهداده",
                "VERIFIED" if str(db.get("quick_check") or "").lower() == "ok" else "DEGRADED",
                "SQLite PRAGMA quick_check via SelfAudit",
                [
                    f"quick_check={db.get('quick_check', 'unknown')}",
                    f"journal_mode={db.get('journal_mode', 'unknown')}",
                    f"size_mb={db.get('size_mb', 'unknown')}",
                    f"wal_mb={db.get('wal_mb', 0)}",
                ],
                "پاسخگویی SQLite، حالت ژورنال و اندازهٔ WAL را نشان میدهد.",
                "صحت معنایی دادهها یا عدم وجود مهاجرت ناقص را اثبات نمیکند.",
            ),
            dimension(
                "frontend_build",
                "بستهٔ داشبورد",
                (
                    "VERIFIED"
                    if frontend.get("index_exists") and not frontend.get("stale")
                    and not (frontend.get("missing_assets") or [])
                    else "DEGRADED"
                )
                if frontend
                else "UNKNOWN",
                "SelfAudit frontend/dist asset and source-mtime check",
                [
                    f"index_exists={frontend.get('index_exists', 'unknown')}",
                    f"stale={frontend.get('stale', 'unknown')}",
                    f"missing_assets={len(frontend.get('missing_assets') or [])}",
                ],
                "وجود index و داراییها و تازگی نسبی بستهٔ Production را نشان میدهد.",
                "بارگذاری واقعی بسته توسط مرورگر گوشی را اثبات نمیکند.",
            ),
            dimension(
                "providers",
                "دروازهٔ مدل",
                check_state("providers"),
                "ModelRouter aggregate state via diagnostics.providers",
                check_evidence("providers"),
                "تعداد مسیرهای دردسترس و مسیرهای نامعتبر را از وضعیت واقعی روتر نشان میدهد.",
                "اعتبارکلیدها یا موفقیت مکالمهٔ چندمرحلهای ابزار را اثبات نمیکند.",
            ),
            dimension(
                "terminal",
                "ترمینال و پروفایل",
                check_state("terminal"),
                "TerminalIntelligence evidence via diagnostics.terminal",
                check_evidence("terminal"),
                "نحوهٔ پوسته، نصب Starship و سلامت نحوی پروفایل را نشان میدهد.",
                "تغییر پروفایل یا اجرای دستور کاربر را اثبات نمیکند.",
            ),
            dimension(
                "permissions_files",
                "فایلهای تنظیمات حساس",
                (
                    "DEGRADED"
                    if any(
                        isinstance(item, dict) and item.get("exposed")
                        for item in permissions_evidence.values()
                    )
                    else "VERIFIED"
                )
                if permissions_evidence
                else "UNKNOWN",
                "SelfAudit file-mode check",
                [
                    f"{name}:mode={str(item.get('mode', 'unknown')) if isinstance(item, dict) else 'unknown'}"
                    for name, item in permissions_evidence.items()
                ]
                or ["no cached file-mode evidence in this snapshot"],
                "حالت دسترسی فایلهای حساس پروژه را نشان میدهد.",
                "محتوای فایلها یا مقادیر اعتبارنامه را افشا نمیکند.",
            ),
            dimension(
                "missions",
                "مأموریتهای اخیر",
                "VERIFIED" if missions.get("window") is not None else "UNKNOWN",
                "SQLite mission history via SelfAudit",
                [
                    f"window={missions.get('window', 'unknown')}",
                    f"completed={missions.get('recent_completed_count', 0)}",
                    f"failed={missions.get('recent_failure_count', 0)}",
                    f"newest_outcome={missions.get('newest_outcome', 'unknown')}",
                ],
                "نتایج ثبتشدهٔ مأموریتها و ترتیب آخرین موفقیت/شکست را نشان میدهد.",
                "درستی روایت یک مأموریت را بدون رویدادهای tool_result تأیید نمیکند.",
            ),
            dimension(
                "tests",
                "وضعیت آزمونها",
                "NOT_COLLECTED" if not tests_evidence.get("collected") else "VERIFIED",
                "SelfAudit health_dimensions.tests",
                [
                    f"collected={tests_evidence.get('collected', False)}",
                    _clip(tests_evidence.get("reason") or "no test evidence in this snapshot", 220),
                ],
                "مشخص میکند که آزمونها در این اسکن جمعآوری نشدهاند.",
                "سبز بودن pytest/vitest را اثبات نمیکند مگر آزمونها جداگانه اجرا و ثبت شوند.",
            ),
        ]

        findings: list[dict[str, Any]] = []
        for item in list(audit.get("diagnoses") or [])[:MAX_REPORT_ITEMS]:
            if not isinstance(item, dict):
                continue
            findings.append(
                {
                    "id": _clip(item.get("id") or "diagnosis", 100),
                    "severity": _clip(item.get("severity") or "info", 30),
                    "title": _clip(item.get("title") or "یافتهٔ جدید", 200),
                    "detail": _clip(item.get("detail") or "", 300),
                    "remediation": _clip(item.get("remediation") or "", 300),
                    "auto_fixable": bool(item.get("auto_fixable")),
                    "requires_approval": not bool(item.get("auto_fixable")),
                }
            )

        state = str(audit.get("state") or diagnostics.get("state") or "UNKNOWN")
        audit_checked = _parse_time(audit.get("checked_at"))
        diagnostics_checked = _parse_time(diagnostics.get("checked_at"))
        snapshot_now = datetime.now(UTC)
        audit_age = (
            int((snapshot_now - audit_checked).total_seconds()) if audit_checked else None
        )
        diagnostics_age = (
            int((snapshot_now - diagnostics_checked).total_seconds())
            if diagnostics_checked
            else None
        )
        return {
            "generated_at": _now(),
            "read_only": True,
            "state": _clip(state, 40),
            "engine": "SelfEngineeringEngine + SelfAudit + PermissionCenter",
            "audit_checked_at": audit.get("checked_at"),
            "audit_age_seconds": audit_age,
            "diagnostics_checked_at": diagnostics.get("checked_at"),
            "diagnostics_age_seconds": diagnostics_age,
            "dimensions": dimensions,
            "findings": findings,
            "limits": [
                "اجرای شل، نوشتن مخزن و تغییر دستگاه تنها از طریق درگاه اجرا و تأیید مجاز است و در این اسکن اجرا نمیشود.",
                "آزمونها توسط این اسکن اجرا نمیشوند؛ وضعیت collected=false تنها فقدان شاهد است، نه شکست آزمون.",
                "OpenCode تا وجود پل احرازشدهٔ اعلان/ابزار، صرفاً وضعیت probe است.",
                "commit، push، مهاجرت DB و عملیات GitHub خارج از محدودهٔ این تشخیص و نیازمند دستور صریح کاربراند.",
            ],
            "evidence_rule": (
                "States come from cached live evidence only; no model prose, no simulated success and no secret value is used."
            ),
        }

    def answer(self, text: str) -> dict[str, Any]:
        """Ground a engineering-conversation answer in the current snapshot."""

        snapshot = self.snapshot()
        normalized = str(text or "").lower().replace("\u200c", " ")
        critics = snapshot["self_critic"]
        plans = snapshot["improvements"]
        innovations = snapshot["innovations"]
        learning = snapshot["mission_learning"]
        capability_words = ("قابلیت", "capabilit", "توانایی")
        has_capability = any(word in normalized for word in capability_words)
        environment_words = (
            "تشخیص محیط",
            "دیباگ رانتایم",
            "مشکل داشبورد",
            "محیط من",
            "تمام محیط",
            "کل محیط",
            "همه محیط",
            "بررسی جامع",
            "تشخیص حرفه ای",
            "تمام قابلیت",
            "مشکلات واقعی",
            "environment diagnosis",
        )
        if any(word in normalized for word in environment_words):
            environment = snapshot.get("environment_diagnosis") or {}
            selected = list(environment.get("dimensions") or [])[:MAX_REPORT_ITEMS]
            focus = "environment_diagnosis"
        elif any(word in normalized for word in ("استفاده نمی", "unused", "بیکار")):
            selected = [
                item for item in critics if item["id"] == "critic:unused-actions"
            ] or critics[:3]
            focus = "unused_capabilities"
        elif has_capability and any(
            word in normalized for word in ("فعلی", "current", "ثبتشده", "registered")
        ):
            selected = [
                item
                for item in snapshot["knowledge_graph"]["claims"]
                if item.get("category") in {"capability", "action", "integration", "provider"}
            ][:MAX_REPORT_ITEMS]
            focus = "current_capabilities"
        elif has_capability and any(
            word in normalized for word in ("جدید", "اختصاصی", "novel", "new", "برای خودت")
        ):
            selected = innovations[:MAX_REPORT_ITEMS]
            focus = "innovations"
        elif any(word in normalized for word in ("ضعف", "مشکل", "weakness", "problem")):
            selected = critics[:MAX_REPORT_ITEMS]
            focus = "weaknesses"
        elif any(word in normalized for word in ("نقشه راه", "roadmap", "بهبود")):
            selected = plans[:MAX_REPORT_ITEMS]
            focus = "roadmap"
        elif any(word in normalized for word in ("شکست", "failure", "یاد گرفت")):
            selected = learning["patterns"][:MAX_REPORT_ITEMS]
            focus = "mission_learning"
        elif any(word in normalized for word in ("ارتقا", "upgrade", "بهتر شده")):
            selected = plans[:MAX_REPORT_ITEMS]
            focus = "upgrade_assessment"
        else:
            selected = critics[:MAX_REPORT_ITEMS]
            focus = "weaknesses"
        return {
            "focus": focus,
            "answer": {
                "summary": self._summary(focus, selected, snapshot),
                "items": selected,
                "evidence_ids": self._evidence_ids(selected)[:MAX_REPORT_ITEMS],
                "verification": "derived from live source/registries/mission events; no claim is LLM self-report",
                "read_only": True,
            },
            "snapshot": snapshot,
        }

    @staticmethod
    def _evidence_ids(items: list[dict[str, Any]]) -> list[str]:
        result: list[str] = []
        for item in items:
            for evidence in item.get("evidence", []) if isinstance(item, dict) else []:
                text = _clip(evidence, 160)
                if text and text not in result:
                    result.append(text)
        return result

    @staticmethod
    def _summary(focus: str, items: list[dict[str, Any]], snapshot: dict[str, Any]) -> str:
        counts = snapshot["knowledge_graph"].get("counts", {})
        if focus == "environment_diagnosis":
            dimensions = (snapshot.get("environment_diagnosis") or {}).get("dimensions") or []
            findings = (snapshot.get("environment_diagnosis") or {}).get("findings") or []
            return (
                f"{len(dimensions)} بُعد محیطی و {len(findings)} یافتهٔ واقعی از اسکن "
                "جریان زنده، قابلیتهای ثبتشده، مجوزها و تاریخچهٔ مأموریتها جمعآوری شد؛ "
                "این بررسی فقطخواندنی است و هیچ اقدامی اجرا نکرد."
            )
        if focus == "innovations":
            return (
                f"{len(items)} پیشنهاد مبتنی بر ترکیب مؤلفههای موجود استخراج شد؛ "
                f"هیچیک اجرا نشدهاند و همگی وضعیت PROPOSED دارند."
            )
        if focus == "current_capabilities":
            return (
                f"{len(items)} قابلیت/اقدام ثبتشده با منبع و وضعیت اجرا یافت شد؛ "
                "ثبتشدن با دردسترس بودن در Runtime متفاوت است."
            )
        if focus == "unused_capabilities":
            return (
                f"{len(items)} یافته مرتبط با قابلیتهای کماستفاده یا مسیریابینشده است؛ "
                f"شواهد از ثبت اقدامات و رویدادهای مأموریت میآید."
            )
        if focus == "mission_learning":
            count = snapshot["mission_learning"].get("sample_size", 0)
            return f"الگوها از {count} مأموریت اخیر و رویدادهای ثبتشده استخراج شدهاند."
        if focus == "roadmap":
            return f"{len(items)} اقدام اولویتبندی شده با برنامهٔ آزمون و بازگشتپذیری ثبت شد."
        if focus == "upgrade_assessment":
            return (
                "ارزیابی ارتقا بر اساس شواهد فعلی انجام شد؛ بهبودادعایی بدون آزمون "
                "و شاهد اجرا تأیید نمیشود."
            )
        return (
            f"{len(items)} ضعف واقعی از اسکن {counts.get('source_modules', 0)} ماژول، "
            f"{counts.get('test_files', 0)} فایل تست و رویدادهای مأموریت ثبت شد."
        )


__all__ = [
    "Claim",
    "SelfKnowledgeGraph",
    "MissionLearningEngine",
    "SelfCriticEngine",
    "CapabilityInnovationEngine",
    "SelfImprovementPlanner",
    "SelfDevelopmentEngine",
    "SelfHealingEngine",
    "SelfAccessDiagnostic",
    "SelfEngineeringEngine",
]
