"""Offline invariants for the Phase 0 device-execution security hardening.

These tests never touch a real device: every adapter and probe is replaced by a
fake, and every mutation call is recorded so a bypass fails the test instead of
silently succeeding.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from xgpt_os.core.intent import IntentEngine
from xgpt_os.core.policy import (
    ActionSpec,
    ApprovalManager,
    ApprovalRequired,
    ExecutionGateway,
    PolicyDenied,
    PolicyEngine,
)
from xgpt_os.database import Database
from xgpt_os.schemas import RiskLevel


def _database(tmp_path: Path) -> Database:
    return Database(tmp_path / "state" / "xgpt.sqlite3")


def _action(action_id: str, executed: list[str]) -> ActionSpec:
    return ActionSpec(
        id=action_id,
        description=action_id,
        risk=RiskLevel.MEDIUM,
        handler=lambda _params: executed.append(action_id) or {"ok": True},
        validate=lambda params: dict(params),
        model_callable=False,
    )


# ---------------------------------------------------------------------------
# Intent routing: a battery question is inspection, not optimization
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "question",
    [
        "باتری گوشیم چطوره؟",
        "وضعیت باتری چقدره؟",
        "شارژ باتری گوشیم چقدره؟",
        "چعیبی باتری من چقدره؟",
    ],
)
def test_battery_status_question_routes_to_read_only_inspect(question: str) -> None:
    result = IntentEngine().analyze(question)

    assert result.id == "device.inspect"
    assert result.actions == []
    assert all(step["kind"] != "action" for step in result.plan)


def test_explicit_optimization_still_names_the_typed_action() -> None:
    result = IntentEngine().analyze("بهینه باتری گوشیم")

    assert result.id == "device.optimize"
    assert result.actions == ["shizuku.doze.whitelist"]
    assert any(step["kind"] == "action" for step in result.plan)


# ---------------------------------------------------------------------------
# Autopilot: inspect/diagnose never mutate, optimize only proposes
# ---------------------------------------------------------------------------
def test_battery_inspection_never_calls_the_whitelist(app: Any, monkeypatch: Any) -> None:
    whitelisted: list[bool] = []
    monkeypatch.setattr(
        app.state.capability_registry,
        "check_inspection",
        lambda: [
            {
                "capability": {
                    "id": "termux_api.battery.read",
                    "name": "battery",
                    "state": "AVAILABLE",
                    "permission_state": "GRANTED",
                    "failure_reason": None,
                },
                "detail": {"percentage": 68, "status": "DISCHARGING"},
            }
        ],
    )
    monkeypatch.setattr(
        app.state.capability_registry.shizuku,
        "whitelist_packages",
        lambda: whitelisted.append(True) or {"ok": True},
    )

    intent = IntentEngine().analyze("باتری گوشیم چطوره؟").to_dict()
    outcome = asyncio.run(app.state.autopilot.run("battery-status", intent))

    assert outcome.status == "completed"
    assert outcome.data["mutation_executed"] is False
    assert whitelisted == []


def test_optimize_alone_only_creates_a_one_time_approval(
    app_factory: Any, monkeypatch: Any
) -> None:
    app = app_factory()
    registry = app.state.capability_registry
    gateway = app.state.execution_gateway
    whitelisted: list[bool] = []
    monkeypatch.setattr(
        registry,
        "check",
        lambda _capability_id: (
            {"id": "shizuku.doze.whitelist", "state": "PERMISSION_REQUIRED"},
            {"missing": ["com.termux"]},
        ),
    )
    monkeypatch.setattr(
        registry.shizuku,
        "whitelist_packages",
        lambda: whitelisted.append(True) or {"ok": True},
    )
    if "shizuku.doze.whitelist" not in gateway.actions:
        executed: list[str] = []
        gateway.register(_action("shizuku.doze.whitelist", executed))

    outcome = asyncio.run(
        app.state.autopilot.run(
            "optimize-proposal",
            IntentEngine().analyze("بهینه باتری گوشیم").to_dict(),
        )
    )

    assert outcome.status == "awaiting_approval"
    assert outcome.pending is not None
    assert outcome.pending["action_id"] == "shizuku.doze.whitelist"
    assert outcome.data["mutation_executed"] is False
    assert whitelisted == []


def test_shizuku_timeout_never_falls_back_to_a_whitelist(
    app_factory: Any, monkeypatch: Any
) -> None:
    app = app_factory()
    whitelisted: list[bool] = []
    monkeypatch.setattr(
        app.state.capability_registry,
        "check",
        lambda _capability_id: (_ for _ in ()).throw(TimeoutError("rish timed out")),
    )
    monkeypatch.setattr(
        app.state.capability_registry.shizuku,
        "whitelist_packages",
        lambda: whitelisted.append(True) or {"ok": True},
    )

    outcome = asyncio.run(
        app.state.autopilot.run(
            "optimize-timeout",
            IntentEngine().analyze("بهینه باتری گوشیم").to_dict(),
        )
    )

    assert outcome.status == "failed"
    assert outcome.data["mutation_executed"] is False
    assert outcome.pending is None
    assert whitelisted == []


def test_disconnected_shizuku_never_requests_a_mutation(
    app_factory: Any, monkeypatch: Any
) -> None:
    app = app_factory()
    whitelisted: list[bool] = []
    monkeypatch.setattr(
        app.state.capability_registry,
        "check",
        lambda _capability_id: (
            {"id": "shizuku.doze.whitelist", "state": "DISCONNECTED"},
            {},
        ),
    )
    monkeypatch.setattr(
        app.state.capability_registry.shizuku,
        "whitelist_packages",
        lambda: whitelisted.append(True) or {"ok": True},
    )
    monkeypatch.setattr(
        app.state.execution_gateway,
        "request_approval",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("no approval should be requested while Shizuku is down")
        ),
    )

    outcome = asyncio.run(
        app.state.autopilot.run(
            "optimize-disconnected",
            IntentEngine().analyze("بهینه باتری گوشیم").to_dict(),
        )
    )

    assert outcome.status == "completed"
    assert outcome.data["mutation_executed"] is False
    assert whitelisted == []


# ---------------------------------------------------------------------------
# Policy: no direct execution, no model execution, no approval reuse
# ---------------------------------------------------------------------------
def test_direct_mutation_without_gateway_approval_is_rejected(tmp_path: Path) -> None:
    database = _database(tmp_path)
    executed: list[str] = []
    gateway = ExecutionGateway(database, PolicyEngine(), ApprovalManager(database))
    gateway.register(_action("shizuku.doze.whitelist", executed))

    with pytest.raises(PolicyDenied):
        gateway.execute("shizuku.doze.whitelist", {}, actor="model")
    with pytest.raises(ApprovalRequired):
        gateway.execute("shizuku.doze.whitelist", {}, actor="core")

    assert executed == []


def test_approval_cannot_be_reused_for_another_action(tmp_path: Path) -> None:
    database = _database(tmp_path)
    executed: list[str] = []
    gateway = ExecutionGateway(database, PolicyEngine(), ApprovalManager(database))
    gateway.register(_action("shizuku.doze.whitelist", executed))
    gateway.register(_action("terminal.profile.apply", executed))

    approval_id = gateway.request_approval("shizuku.doze.whitelist", {}, actor="core")
    assert (
        gateway.approvals.approve(
            approval_id, "terminal.profile.apply", {}, actor="user"
        )
        is False
    )
    assert (
        gateway.approvals.approve(
            approval_id, "shizuku.doze.whitelist", {}, actor="user"
        )
        is True
    )

    with pytest.raises(PolicyDenied):
        gateway.execute(
            "terminal.profile.apply", {}, actor="user", approval_id=approval_id
        )

    result = gateway.execute(
        "shizuku.doze.whitelist", {}, actor="user", approval_id=approval_id
    )
    assert result == {"ok": True}
    assert executed == ["shizuku.doze.whitelist"]

    with pytest.raises(PolicyDenied):
        gateway.execute(
            "shizuku.doze.whitelist", {}, actor="user", approval_id=approval_id
        )
