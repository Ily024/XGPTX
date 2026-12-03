from __future__ import annotations

import hashlib
import inspect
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

    def inspect(self, approval_id: str) -> dict[str, Any] | None:
        """Return a bounded, non-secret view of one approval for Core decisions."""

        with self.database.connect() as db:
            row = db.execute(
                """SELECT id,action_id,params_json,status,created_at,expires_at,used_at
                   FROM approvals WHERE id=?""",
                (approval_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            params = json.loads(row["params_json"]) if row["params_json"] else {}
        except (TypeError, ValueError):
            return None
        if not isinstance(params, dict):
            return None
        return {
            "approval_id": str(row["id"]),
            "action_id": str(row["action_id"]),
            "params": params,
            "status": str(row["status"]),
            "created_at": str(row["created_at"]),
            "expires_at": str(row["expires_at"]),
            "used_at": str(row["used_at"]) if row["used_at"] else None,
        }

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

    def deny(self, approval_id: str, action_id: str, actor: str = "user") -> bool:
        """Irreversibly deny a pending approval; never consumes or approves it."""
        with self.database.connect() as db:
            row = db.execute(
                "SELECT action_id,status FROM approvals WHERE id=?", (approval_id,)
            ).fetchone()
            if row is None or row["action_id"] != action_id or row["status"] != "PENDING":
                return False
            cursor = db.execute(
                "UPDATE approvals SET status='DENIED',used_at=? "
                "WHERE id=? AND status='PENDING'",
                (datetime.now(UTC).isoformat(), approval_id),
            )
            denied = cursor.rowcount == 1
        if denied:
            self.database.add_audit(
                actor, action_id, "DENIED", {"approval_id": approval_id}
            )
        return denied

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
    # Optional per-execution risk override (e.g. command classification).
    risk_fn: Callable[[dict[str, Any]], RiskLevel] | None = None
    # Optional post-execution observer (e.g. history logging).
    observer: Callable[[dict[str, Any], str, Any], None] | None = None


class PolicyEngine:
    def decide(
        self, action: ActionSpec | None, actor: str, params: dict[str, Any] | None = None
    ) -> PolicyDecision:
        if action is None or actor not in {"user", "model", "core"}:
            return PolicyDecision.DENY
        if actor == "model" and not action.model_callable:
            return PolicyDecision.DENY
        risk = action.risk
        if action.risk_fn is not None:
            try:
                risk = action.risk_fn(params or {})
            except Exception:
                risk = action.risk
        if risk == RiskLevel.RESTRICTED:
            return PolicyDecision.DENY
        if risk in {RiskLevel.MEDIUM, RiskLevel.HIGH}:
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.ALLOW


class ExecutionGateway:
    """Executes only registered, typed actions; arbitrary shell is intentionally absent."""

    def __init__(
        self,
        database: Database,
        policy: PolicyEngine,
        approvals: ApprovalManager,
        permission_gate: Callable[[str, dict[str, Any] | None], str | None] | None = None,
    ):
        self.database = database
        self.policy = policy
        self.approvals = approvals
        # Optional XGPT-side capability consent (Permission Center). It only
        # refuses what the *user* explicitly revoked; it never weakens an
        # Operation Approval, and a missing gate keeps the legacy behaviour.
        self.permission_gate = permission_gate
        self.actions: dict[str, ActionSpec] = {}

    def register(self, spec: ActionSpec) -> None:
        if spec.id in self.actions:
            raise ValueError(f"Action already registered: {spec.id}")
        self.actions[spec.id] = spec

    def _permission_refusal(self, action_id: str) -> str | None:
        if self.permission_gate is None:
            return None
        try:
            return self.permission_gate(action_id, None)
        except Exception:
            # Consent is a safety property: if the consent layer cannot answer,
            # we refuse this one operation (fail closed) instead of silently
            # unlocking a capability the user may have revoked.
            return (
                f"لایهٔ مجوزها پاسخ معتبری برای «{action_id}» نداد؛ اجرای متوقف شد."
            )

    def request_approval(
        self, action_id: str, raw_params: dict[str, Any], actor: str = "user"
    ) -> str:
        spec = self.actions.get(action_id)
        refusal = self._permission_refusal(action_id) if spec is not None else None
        if refusal:
            self.database.add_audit(
                actor,
                action_id,
                "DENY",
                {"reason": "permission_revoked", "source": "permission_center"},
            )
            raise PolicyDenied(refusal)
        params = spec.validate(raw_params) if spec is not None else {}
        if spec is None or self.policy.decide(spec, actor, params) == PolicyDecision.DENY:
            self.database.add_audit(
                actor, action_id, "DENY", {"reason": "unknown or forbidden action"}
            )
            raise PolicyDenied("Unknown or forbidden operation")
        if self.policy.decide(spec, actor, params) != PolicyDecision.REQUIRE_APPROVAL:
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
        refusal = self._permission_refusal(action_id) if spec is not None else None
        if refusal:
            self.database.add_audit(
                actor,
                action_id,
                "DENY",
                {"reason": "permission_revoked", "source": "permission_center"},
            )
            raise PolicyDenied(refusal)
        params = spec.validate(raw_params) if spec is not None else {}
        decision = self.policy.decide(spec, actor, params)
        if spec is None or decision == PolicyDecision.DENY:
            self.database.add_audit(
                actor, action_id, "DENY", {"reason": "unknown or forbidden action"}
            )
            raise PolicyDenied("Unknown or forbidden operation")
        if decision == PolicyDecision.REQUIRE_APPROVAL:
            if not approval_id:
                pending_id = self.approvals.create(action_id, params)
                raise ApprovalRequired(pending_id)
            if not self.approvals.consume(approval_id, action_id, params):
                self.database.add_audit(actor, action_id, "DENY", {"reason": "invalid approval"})
                raise PolicyDenied("Approval is invalid, expired, mismatched, or already used")
        result = spec.handler(params)
        if spec.observer is not None:
            spec.observer(params, actor, result)
        self.database.add_audit(actor, action_id, "ALLOW", {"risk": spec.risk.value})
        return result

    def _prepare_user_action(
        self, action_id: str, raw_params: dict[str, Any]
    ) -> tuple[ActionSpec, dict[str, Any]]:
        """Validate, gate and decide a user-initiated action (I1 preconditions)."""

        spec = self.actions.get(action_id)
        refusal = self._permission_refusal(action_id) if spec is not None else None
        if refusal:
            self.database.add_audit(
                "user",
                action_id,
                "DENY",
                {"reason": "permission_revoked", "source": "permission_center"},
            )
            raise PolicyDenied(refusal)
        if spec is None:
            self.database.add_audit(
                "user", action_id, "DENY", {"reason": "unknown or forbidden action"}
            )
            raise PolicyDenied("Unknown or forbidden operation")
        params = spec.validate(raw_params)
        if self.policy.decide(spec, "user", params) == PolicyDecision.DENY:
            self.database.add_audit(
                "user", action_id, "DENY", {"reason": "unknown or forbidden action"}
            )
            raise PolicyDenied("Unknown or forbidden operation")
        return spec, params

    def _finish_user_action(self, spec: ActionSpec, params: dict[str, Any], result: Any) -> Any:
        if spec.observer is not None:
            spec.observer(params, "user", result)
        self.database.add_audit(
            "user",
            spec.id,
            "ALLOW",
            {"risk": spec.risk.value, "source": "user_direct"},
        )
        return result

    def execute_user(self, action_id: str, raw_params: dict[str, Any]) -> Any:
        """Execute a typed action on behalf of the authenticated owner.

        A direct, CSRF-protected request from the session owner is the human
        consent for a MEDIUM action, so no Operation Approval record is
        fabricated. The action is still validated, permission-gated, audited and
        observed on the same canonical path as every other execution. This is
        the documented I1 path for user-initiated state changes; model actors
        still require a single-use approval.
        """

        spec, params = self._prepare_user_action(action_id, raw_params)
        result = spec.handler(params)
        return self._finish_user_action(spec, params, result)

    async def execute_user_async(self, action_id: str, raw_params: dict[str, Any]) -> Any:
        """Awaiting variant of :meth:`execute_user` for coroutine handlers.

        Mission cancellation/deletion are async by design; they still get the
        same validation, permission gate and ``user_direct`` audit record.
        """

        spec, params = self._prepare_user_action(action_id, raw_params)
        result = spec.handler(params)
        if inspect.isawaitable(result):
            result = await result
        return self._finish_user_action(spec, params, result)
