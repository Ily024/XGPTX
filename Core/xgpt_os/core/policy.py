from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from xgpt_os.database import Database
from xgpt_os.schemas import RiskLevel


class PolicyDecision(StrEnum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


class PolicyDenied(Exception):
    pass


class ApprovalRequired(Exception):
    def __init__(self, approval_id: str):
        super().__init__("Human approval is required")
        self.approval_id = approval_id


def canonical_hash(value: object) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ApprovalManager:
    def __init__(self, database: Database, ttl_seconds: int = 300):
        self.database = database
        self.ttl_seconds = ttl_seconds

    def create(self, action_id: str, params: dict[str, Any]) -> str:
        approval_id = secrets.token_urlsafe(24)
        now = datetime.now(UTC)
        with self.database.connect() as db:
            db.execute(
                """INSERT INTO approvals
                (id,action_id,params_hash,params_json,status,created_at,expires_at)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    approval_id,
                    action_id,
                    canonical_hash(params),
                    json.dumps(params, ensure_ascii=False, sort_keys=True, allow_nan=False),
                    "PENDING",
                    now.isoformat(),
                    (now + timedelta(seconds=self.ttl_seconds)).isoformat(),
                ),
            )
        self.database.add_audit("core", action_id, "REQUIRE_APPROVAL", {"approval_required": True})
        return approval_id

    def approve(self, approval_id: str, action_id: str, params: dict[str, Any], actor: str) -> bool:
        now = datetime.now(UTC).isoformat()
        mismatch = False
        approved = False
        with self.database.connect() as db:
            row = db.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
            if row is not None and row["status"] == "PENDING":
                if row["expires_at"] <= now:
                    db.execute(
                        "UPDATE approvals SET status='EXPIRED' WHERE id=? AND status='PENDING'",
                        (approval_id,),
                    )
                else:
                    mismatch = row["action_id"] != action_id or row[
                        "params_hash"
                    ] != canonical_hash(params)
                    if not mismatch:
                        cursor = db.execute(
                            "UPDATE approvals SET status='APPROVED' "
                            "WHERE id=? AND status='PENDING' AND expires_at>?",
                            (approval_id, now),
                        )
                        approved = cursor.rowcount == 1
        if mismatch:
            self.database.add_audit(actor, action_id, "DENY_APPROVAL_MISMATCH", {})
            return False
        if approved:
            self.database.add_audit(actor, action_id, "APPROVED", {"approval_required": True})
        return approved

    def consume(self, approval_id: str, action_id: str, params: dict[str, Any]) -> bool:
        now = datetime.now(UTC).isoformat()
        mismatch = False
        consumed = False
        with self.database.connect() as db:
            row = db.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
            if row is not None and row["status"] == "APPROVED":
                if row["expires_at"] <= now:
                    db.execute(
                        "UPDATE approvals SET status='EXPIRED' WHERE id=? AND status='APPROVED'",
                        (approval_id,),
                    )
                else:
                    mismatch = row["action_id"] != action_id or row[
                        "params_hash"
                    ] != canonical_hash(params)
                    if not mismatch:
                        cursor = db.execute(
                            "UPDATE approvals SET status='CONSUMED',used_at=? "
                            "WHERE id=? AND status='APPROVED' AND expires_at>?",
                            (now, approval_id, now),
                        )
                        consumed = cursor.rowcount == 1
        if mismatch:
            self.database.add_audit("core", action_id, "DENY_APPROVAL_MISMATCH", {})
        elif consumed:
            self.database.add_audit("core", action_id, "CONSUMED", {"approval_consumed": True})
        return consumed


@dataclass(frozen=True, slots=True)
class ActionSpec:
    id: str
    description: str
    risk: RiskLevel
    handler: Callable[[dict[str, Any]], Any]
    validate: Callable[[dict[str, Any]], dict[str, Any]]
    model_callable: bool = False


class PolicyEngine:
    def decide(self, action: ActionSpec | None, actor: str) -> PolicyDecision:
        if action is None or actor not in {"user", "model", "core"}:
            return PolicyDecision.DENY
        if actor == "model" and not action.model_callable:
            return PolicyDecision.DENY
        if action.risk == RiskLevel.RESTRICTED:
            return PolicyDecision.DENY
        if action.risk in {RiskLevel.MEDIUM, RiskLevel.HIGH}:
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.ALLOW


class ExecutionGateway:
    """Executes only registered, typed actions; arbitrary shell is intentionally absent."""

    def __init__(self, database: Database, policy: PolicyEngine, approvals: ApprovalManager):
        self.database = database
        self.policy = policy
        self.approvals = approvals
        self.actions: dict[str, ActionSpec] = {}

    def register(self, spec: ActionSpec) -> None:
        if spec.id in self.actions:
            raise ValueError(f"Action already registered: {spec.id}")
        self.actions[spec.id] = spec

    def request_approval(
        self, action_id: str, raw_params: dict[str, Any], actor: str = "user"
    ) -> str:
        spec = self.actions.get(action_id)
        if spec is None or self.policy.decide(spec, actor) == PolicyDecision.DENY:
            self.database.add_audit(
                actor, action_id, "DENY", {"reason": "unknown or forbidden action"}
            )
            raise PolicyDenied("Unknown or forbidden operation")
        params = spec.validate(raw_params)
        if self.policy.decide(spec, actor) != PolicyDecision.REQUIRE_APPROVAL:
            raise ValueError("This action does not require approval")
        return self.approvals.create(action_id, params)

    def execute(
        self,
        action_id: str,
        raw_params: dict[str, Any],
        *,
        actor: str = "model",
        approval_id: str | None = None,
    ) -> Any:
        spec = self.actions.get(action_id)
        decision = self.policy.decide(spec, actor)
        if spec is None or decision == PolicyDecision.DENY:
            self.database.add_audit(
                actor, action_id, "DENY", {"reason": "unknown or forbidden action"}
            )
            raise PolicyDenied("Unknown or forbidden operation")
        params = spec.validate(raw_params)
        if decision == PolicyDecision.REQUIRE_APPROVAL:
            if not approval_id:
                pending_id = self.approvals.create(action_id, params)
                raise ApprovalRequired(pending_id)
            if not self.approvals.consume(approval_id, action_id, params):
                self.database.add_audit(actor, action_id, "DENY", {"reason": "invalid approval"})
                raise PolicyDenied("Approval is invalid, expired, mismatched, or already used")
        result = spec.handler(params)
        self.database.add_audit(actor, action_id, "ALLOW", {"risk": spec.risk.value})
        return result
