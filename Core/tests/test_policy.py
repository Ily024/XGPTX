from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from xgpt_os.core.policy import (
    ActionSpec,
    ApprovalManager,
    ExecutionGateway,
    PolicyDecision,
    PolicyDenied,
    PolicyEngine,
)
from xgpt_os.database import Database
from xgpt_os.schemas import RiskLevel


def _database(tmp_path: Path) -> Database:
    return Database(tmp_path / "state" / "xgpt.sqlite3")


def _validator(params: dict[str, Any]) -> dict[str, Any]:
    if set(params) != {"target", "value"}:
        raise ValueError("unexpected parameters")
    if not isinstance(params["target"], str) or not params["target"]:
        raise ValueError("target is required")
    if not isinstance(params["value"], str):
        raise ValueError("value must be text")
    return {"target": params["target"], "value": params["value"]}


def test_unknown_and_model_forbidden_actions_default_deny(tmp_path: Path) -> None:
    db = _database(tmp_path)
    engine = PolicyEngine()
    gateway = ExecutionGateway(db, engine, ApprovalManager(db))
    with pytest.raises(PolicyDenied):
        gateway.execute("unknown.action", {}, actor="model")

    action = ActionSpec(
        id="settings.overwrite",
        description="Overwrite a setting",
        risk=RiskLevel.HIGH,
        handler=lambda params: params["value"],
        validate=_validator,
        model_callable=False,
    )
    gateway.register(action)
    assert engine.decide(action, "model") == PolicyDecision.DENY
    with pytest.raises(PolicyDenied):
        gateway.execute(
            action.id,
            {"target": "theme", "value": "dark"},
            actor="model",
        )


def test_approval_binds_exact_action_and_parameters_and_is_single_use(tmp_path: Path) -> None:
    db = _database(tmp_path)
    approvals = ApprovalManager(db, ttl_seconds=60)
    engine = PolicyEngine()
    gateway = ExecutionGateway(db, engine, approvals)
    executed: list[dict[str, Any]] = []
    action = ActionSpec(
        id="settings.overwrite",
        description="Overwrite a setting",
        risk=RiskLevel.HIGH,
        handler=lambda params: executed.append(params.copy()) or {"ok": True},
        validate=_validator,
    )
    gateway.register(action)
    params = {"target": "theme", "value": "dark"}
    approval_id = gateway.request_approval(action.id, params)
    assert approvals.approve(approval_id, action.id, {**params, "value": "light"}, "user") is False
    assert approvals.approve(approval_id, "settings.delete", params, "user") is False
    assert approvals.approve(approval_id, action.id, params, "user") is True

    result = gateway.execute(
        action.id,
        params,
        actor="user",
        approval_id=approval_id,
    )
    assert result == {"ok": True}
    assert executed == [params]
    with pytest.raises(PolicyDenied):
        gateway.execute(action.id, params, actor="user", approval_id=approval_id)

    with db.connect() as connection:
        state = connection.execute(
            "SELECT status FROM approvals WHERE id=?", (approval_id,)
        ).fetchone()["status"]
    assert state == "CONSUMED"


def test_expired_approval_cannot_be_approved_or_consumed(tmp_path: Path) -> None:
    db = _database(tmp_path)
    approvals = ApprovalManager(db, ttl_seconds=60)
    engine = PolicyEngine()
    action = ActionSpec(
        id="data.delete",
        description="Delete a record",
        risk=RiskLevel.HIGH,
        handler=lambda params: None,
        validate=_validator,
    )
    gateway = ExecutionGateway(db, engine, approvals)
    gateway.register(action)
    approval_id = gateway.request_approval(action.id, {"target": "record-1", "value": "confirm"})
    with db.connect() as connection:
        connection.execute(
            "UPDATE approvals SET expires_at=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", approval_id),
        )
    assert (
        approvals.approve(
            approval_id,
            action.id,
            {"target": "record-1", "value": "confirm"},
            "user",
        )
        is False
    )
    with db.connect() as connection:
        state = connection.execute(
            "SELECT status FROM approvals WHERE id=?", (approval_id,)
        ).fetchone()["status"]
    assert state == "EXPIRED"


def test_medium_and_high_risk_policy_are_conservative(tmp_path: Path) -> None:
    engine = PolicyEngine()
    low = ActionSpec("read", "Read data", RiskLevel.LOW, lambda _: None, _validator)
    medium = ActionSpec(
        "message",
        "Send message",
        RiskLevel.MEDIUM,
        lambda _: None,
        _validator,
        model_callable=True,
    )
    high = ActionSpec("deploy", "Deploy", RiskLevel.HIGH, lambda _: None, _validator)
    assert engine.decide(low, "user") == PolicyDecision.ALLOW
    assert engine.decide(low, "model") == PolicyDecision.DENY
    assert engine.decide(medium, "user") == PolicyDecision.REQUIRE_APPROVAL
    assert engine.decide(medium, "model") == PolicyDecision.REQUIRE_APPROVAL
    assert engine.decide(high, "user") == PolicyDecision.REQUIRE_APPROVAL
    restricted = ActionSpec(
        "sensitive", "Restricted flow", RiskLevel.RESTRICTED, lambda _: None, _validator
    )
    assert engine.decide(restricted, "user") == PolicyDecision.DENY
    assert engine.decide(None, "user") == PolicyDecision.DENY
