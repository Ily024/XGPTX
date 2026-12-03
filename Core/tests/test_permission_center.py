"""XGPT Permission Center — consent persistence, scope, gating and API flow.

These tests never touch a real device: they assert that consent is recorded
once, survives a restart, is revocable, is scope-limited, and that a grant can
never downgrade a per-operation approval.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from fastapi.testclient import TestClient

from xgpt_os.core.policy import ApprovalRequired, PolicyDenied
from xgpt_os.device.permissions import (
    GRANT_SPECS,
    STATE_DENIED,
    STATE_GRANTED,
    STATE_NOT_REQUESTED,
    PermissionCenter,
    availability_map,
)


def test_center_starts_unanswered_and_needs_nothing_from_the_os(tmp_path: Path) -> None:
    center = PermissionCenter(tmp_path)
    status = center.status()
    assert status["onboarding_completed"] is False
    assert status["total"] == len(GRANT_SPECS) == 4
    assert status["answered"] == 0
    assert {grant["id"] for group in status["groups"] for grant in group["grants"]} == {
        "termux.base",
        "shizuku.bridge",
        "device.readout",
        "advanced.ops",
    }
    assert center.action_gate("termux.torch") is None


def test_state_survives_a_restart_and_file_is_private(tmp_path: Path) -> None:
    center = PermissionCenter(tmp_path)
    center.grant("shizuku.bridge", acknowledge=True)
    center.complete_onboarding()

    reopened = PermissionCenter(tmp_path)
    assert reopened.state_for("shizuku.bridge") == STATE_GRANTED
    assert reopened.onboarding_completed is True
    assert reopened.state_for("device.readout") == STATE_NOT_REQUESTED
    mode = os.stat(center.path).st_mode & 0o777
    assert mode == 0o600, oct(mode)


def test_grant_refuses_a_purpose_that_was_not_acknowledged(tmp_path: Path) -> None:
    center = PermissionCenter(tmp_path)
    try:
        center.grant("device.readout", acknowledge=False)
    except ValueError as exc:
        assert "تأیید" in str(exc)
    else:
        raise AssertionError("grant without acknowledgement must be refused")
    assert center.state_for("device.readout") == STATE_NOT_REQUESTED


def test_onboarding_is_recorded_once_and_never_reasks(tmp_path: Path) -> None:
    center = PermissionCenter(tmp_path)
    center.grant("termux.base", acknowledge=True)
    first = center.complete_onboarding()
    second = center.complete_onboarding()
    assert first["onboarding_completed"] is True
    assert second["onboarding_completed_at"] == first["onboarding_completed_at"]

    # A later grant/revoke does not reopen the wizard.
    center.deny("advanced.ops")
    assert PermissionCenter(tmp_path).onboarding_completed is True


def test_denial_blocks_only_actions_of_its_own_group(app_factory: Callable[..., Any]) -> None:
    app = app_factory(
        settings={"enable_termux_actions": True, "enable_shell_exec": True}
    )
    center: PermissionCenter = app.state.permission_center
    gateway = app.state.execution_gateway

    center.deny("device.readout")

    with _raises(PolicyDenied) as refusal:
        gateway.execute(
            "termux.notification",
            {"title": "XGPT", "content": "probe"},
            actor="user",
        )
    assert "مرکز مجوزها" in str(refusal.value)
    assert "termux.notification" in str(refusal.value)

    # Another group is untouched: a read-only shell classification still runs.
    result = gateway.execute("termux.shell.classify", {"command": "id"}, actor="user")
    assert result["risk"] == "LOW"
    # And the same group can be restored by the user.
    center.grant("device.readout", acknowledge=True)
    assert center.action_gate("termux.notification") is None


def test_grant_never_downgrades_a_required_operation_approval(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory(settings={"enable_termux_actions": True})
    center: PermissionCenter = app.state.permission_center
    gateway = app.state.execution_gateway

    center.grant("advanced.ops", acknowledge=True)
    center.grant("device.readout", acknowledge=True)

    with _raises(ApprovalRequired):
        gateway.execute("termux.torch", {"enabled": True}, actor="user")
    with _raises(ApprovalRequired):
        gateway.execute(
            "termux.clipboard.set", {"text": "xgpt"}, actor="user"
        )


def test_revocation_is_detected_from_probe_evidence_not_from_the_grant(
    tmp_path: Path,
) -> None:
    center = PermissionCenter(tmp_path)
    center.grant("shizuku.bridge", acknowledge=True)

    healthy = center.status(
        availability_map(
            [
                {"capability_id": "termux.shizuku", "availability": "AVAILABLE"},
                {"capability_id": "shizuku.device.info", "availability": "AVAILABLE"},
                {"capability_id": "shizuku.screen.state", "availability": "AVAILABLE"},
                {"capability_id": "shizuku.battery", "availability": "AVAILABLE"},
                {"capability_id": "shizuku.storage", "availability": "AVAILABLE"},
                {"capability_id": "shizuku.network", "availability": "AVAILABLE"},
            ]
        )
    )
    grant = _grant(healthy, "shizuku.bridge")
    assert grant["effective"] == "GRANTED"
    assert grant["os_status"] == "AVAILABLE"

    revoked = center.status(
        availability_map(
            [
                {"capability_id": "termux.shizuku", "availability": "BLOCKED"},
                {"capability_id": "shizuku.device.info", "availability": "UNKNOWN"},
                {"capability_id": "shizuku.screen.state", "availability": "UNKNOWN"},
            ]
        )
    )
    grant = _grant(revoked, "shizuku.bridge")
    # The OS answer and the user's answer stay separate: XGPT still remembers
    # the grant, but reports that Android took the permission away.
    assert grant["state"] == STATE_GRANTED
    assert grant["effective"] == "OS_REVOKED"
    assert "termux.shizuku" in grant["degraded_capabilities"]


def test_every_registered_action_is_explained_by_a_grant_scope(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory(
        settings={"enable_termux_actions": True, "enable_shell_exec": True}
    )
    coverage = app.state.permission_center.coverage(
        app.state.execution_gateway.actions.keys()
    )
    assert coverage["registered"] == 50, coverage
    # Owner-record actions are typed and audited but are not device
    # capabilities, so they are explained as self-managed instead of being
    # members of a revocable grant group.
    assert coverage["self_managed"] == 17, coverage
    assert coverage["uncovered"] == []
    assert coverage["stale"] == []


def test_permission_api_requires_session_and_acknowledgement(
    client: TestClient, authenticated: Any
) -> None:
    assert client.get("/api/v1/permissions").status_code == 401

    headers = authenticated()
    status = client.get("/api/v1/permissions", headers=headers)
    assert status.status_code == 200
    payload = status.json()
    assert payload["onboarding_completed"] is False
    assert payload["total"] == 4

    missing_ack = client.post(
        "/api/v1/permissions/termux.base/grant", headers=headers, json={}
    )
    assert missing_ack.status_code == 422

    granted = client.post(
        "/api/v1/permissions/termux.base/grant",
        headers=headers,
        json={"purpose_acknowledged": True},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["grant"]["state"] == STATE_GRANTED

    unknown = client.post(
        "/api/v1/permissions/nope/grant",
        headers=headers,
        json={"purpose_acknowledged": True},
    )
    assert unknown.status_code == 404

    revoked = client.post("/api/v1/permissions/termux.base/revoke", headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["grant"]["state"] == STATE_DENIED

    again = client.post("/api/v1/permissions/termux.base/revoke", headers=headers)
    assert again.status_code == 409

    completed = client.post(
        "/api/v1/permissions/onboarding/complete", headers=headers
    )
    assert completed.status_code == 200
    assert completed.json()["onboarding_completed"] is True

    audits = {
        (row["action"], row["decision"])
        for row in client.app.state.database.list_audit(limit=50)
    }
    assert ("permission.grant", "ALLOW") in audits
    # The gateway records that the owner action executed (ALLOW); the revoke
    # itself is visible as STATE_DENIED on the grant record.
    assert ("permission.revoke", "ALLOW") in audits
    assert ("permission.onboarding.complete", "ALLOW") in audits


def test_capability_gates_are_scoped_to_one_capability(tmp_path: Path) -> None:
    center = PermissionCenter(tmp_path)
    assert center.capability_gate("termux_api.battery.read") is None
    center.deny("device.readout")
    assert "termux_api.battery.read" in str(
        center.capability_gate("termux_api.battery.read")
    )
    # Capabilities outside every group are never gated.
    assert center.capability_gate("termux.runtime") is None


class _raises:
    def __init__(self, expected: type[BaseException]) -> None:
        self.expected = expected
        self.value: BaseException | None = None

    def __enter__(self) -> "_raises":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        assert exc_type is not None, f"expected {self.expected.__name__}"
        assert issubclass(exc_type, self.expected), f"got {exc_type}"
        self.value = exc
        return True


def _grant(status: dict[str, Any], grant_id: str) -> dict[str, Any]:
    for group in status["groups"]:
        for grant in group["grants"]:
            if grant["id"] == grant_id:
                return grant
    raise AssertionError(f"missing grant {grant_id}")
