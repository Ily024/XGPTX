"""Invariant I1: every owner-initiated write is a typed, audited action.

The former exception list (conversations, provider credentials, permission
toggles, mission lifecycle) is closed. These tests fail if a route starts
mutating a manager or the database directly again.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os.config import ProviderConfig
from xgpt_os.core.policy import (
    ActionSpec,
    ExecutionGateway,
    PolicyDenied,
    RiskLevel,
)

ENV_NAME = "XGPT_TEST_PROVIDER_KEY"
SECRET = "xgpt-user-action-key-do-not-log-4412"


def _config() -> ProviderConfig:
    return ProviderConfig(
        id="test-provider",
        name="Test Provider",
        base_url="https://example.invalid/v1",
        model="test-model",
        api_key_env=ENV_NAME,
        key_optional=False,
    )


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": "http://testserver"},
        json={"pairing_code": "test-pairing-code-92"},
    )
    assert response.status_code == 200, response.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": "http://testserver", "X-CSRF-Token": csrf}


def _rows(app: Any, action: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for row in app.state.database.list_audit(400):
        if str(row["action"]) != action:
            continue
        details = row["details_json"] if "details_json" in row.keys() else "{}"
        found.append(
            {
                "actor": row["actor"],
                "decision": row["decision"],
                "details": json.loads(details or "{}"),
            }
        )
    return found


def _assert_user_direct(app: Any, action: str) -> None:
    allows = [
        row
        for row in _rows(app, action)
        if row["decision"] == "ALLOW"
        and row["details"].get("source") == "user_direct"
    ]
    assert allows, f"missing gateway audit for {action}"


def test_conversation_routes_are_typed_gateway_actions(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)

        created = client.post("/api/v1/conversations", headers=headers)
        assert created.status_code == 201, created.text
        conversation_id = created.json()["conversation"]["id"]

        renamed = client.patch(
            f"/api/v1/conversations/{conversation_id}",
            headers=headers,
            json={"title": "کار جدید"},
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["conversation"]["title"] == "کار جدید"

        assert (
            client.post(
                f"/api/v1/conversations/{conversation_id}/activate", headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/conversations/{conversation_id}/archive", headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/conversations/{conversation_id}/restore", headers=headers
            ).status_code
            == 200
        )
        assert (
            client.delete(
                f"/api/v1/conversations/{conversation_id}?confirm=1", headers=headers
            ).status_code
            == 200
        )

    for action in (
        "conversation.create",
        "conversation.rename",
        "conversation.activate",
        "conversation.archive",
        "conversation.restore",
        "conversation.delete",
    ):
        _assert_user_direct(app, action)


def test_credential_routes_are_typed_and_never_audit_the_key(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory(settings={"provider_configs": (_config(),)})
    with TestClient(app) as client:
        headers = _pair(client)
        saved = client.post(
            "/api/v1/models/credentials",
            headers=headers,
            json={"provider_id": "test-provider", "api_key": SECRET},
        )
        assert saved.status_code == 200, saved.text
        assert SECRET not in saved.text

        removed = client.delete(
            "/api/v1/models/credentials/test-provider", headers=headers
        )
        assert removed.status_code == 200, removed.text

    _assert_user_direct(app, "provider.credential.save")
    _assert_user_direct(app, "provider.credential.delete")

    dumped = json.dumps(
        [
            {
                "action": row["action"],
                "details": row["details_json"] if "details_json" in row.keys() else "",
            }
            for row in app.state.database.list_audit(400)
        ],
        ensure_ascii=False,
    )
    assert SECRET not in dumped


def test_permission_toggles_are_typed_actions(app_factory: Callable[..., Any]) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        granted = client.post(
            "/api/v1/permissions/device.readout/grant",
            headers=headers,
            json={"purpose_acknowledged": True},
        )
        assert granted.status_code == 200, granted.text
        revoked = client.post(
            "/api/v1/permissions/device.readout/revoke", headers=headers
        )
        assert revoked.status_code == 200, revoked.text
        denied = client.post(
            "/api/v1/permissions/device.readout/deny", headers=headers
        )
        assert denied.status_code == 200, denied.text

    _assert_user_direct(app, "permission.grant")
    _assert_user_direct(app, "permission.revoke")
    _assert_user_direct(app, "permission.deny")


def test_consent_actions_survive_a_revoked_group(
    app_factory: Callable[..., Any],
) -> None:
    """Revoking a group must never lock the owner out of re-granting it."""

    app = app_factory()
    app.state.permission_center.deny("advanced.ops")
    with TestClient(app) as client:
        headers = _pair(client)
        response = client.post(
            "/api/v1/permissions/advanced.ops/grant",
            headers=headers,
            json={"purpose_acknowledged": True},
        )
        assert response.status_code == 200, response.text
        assert response.json()["grant"]["state"] == "GRANTED"


def test_revoking_advanced_ops_does_not_block_owner_records(
    app_factory: Callable[..., Any],
) -> None:
    """A revoked shell/device group must not lock the owner out of their own data."""

    app = app_factory()
    app.state.permission_center.deny("advanced.ops")
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post("/api/v1/conversations", headers=headers)
        assert created.status_code == 201, created.text
        conversation_id = created.json()["conversation"]["id"]
        renamed = client.patch(
            f"/api/v1/conversations/{conversation_id}",
            headers=headers,
            json={"title": "بدون شل"},
        )
        assert renamed.status_code == 200, renamed.text
        assert (
            client.delete(
                f"/api/v1/conversations/{conversation_id}?confirm=1", headers=headers
            ).status_code
            == 200
        )


def test_execute_user_async_awaits_and_audits(app_factory: Callable[..., Any]) -> None:
    app = app_factory()
    gateway: ExecutionGateway = app.state.execution_gateway
    seen: list[dict[str, Any]] = []

    async def handler(params: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0)
        seen.append(params)
        return {"ok": True}

    gateway.register(
        ActionSpec(
            id="test.async.user",
            description="test only",
            risk=RiskLevel.LOW,
            validate=lambda params: {"value": str(params.get("value", ""))},
            handler=handler,
        )
    )
    result = asyncio.run(gateway.execute_user_async("test.async.user", {"value": "x"}))
    assert result == {"ok": True}
    assert seen == [{"value": "x"}]
    _assert_user_direct(app, "test.async.user")


def test_execute_user_async_denies_restricted_actions(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    gateway: ExecutionGateway = app.state.execution_gateway

    def handler(params: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover
        raise AssertionError("restricted action must never run")

    gateway.register(
        ActionSpec(
            id="test.restricted.async",
            description="test only",
            risk=RiskLevel.RESTRICTED,
            validate=lambda params: dict(params),
            handler=handler,
        )
    )
    with pytest.raises(PolicyDenied):
        asyncio.run(gateway.execute_user_async("test.restricted.async", {}))


def test_routes_never_mutate_user_state_directly() -> None:
    """Source guard: the I1 exception list cannot silently come back."""

    from xgpt_os.api import routes

    source = inspect.getsource(routes)
    forbidden = (
        "credentials.save(",
        "credentials.remove(",
        "permission_center.grant(",
        "permission_center.deny(",
        "permission_center.revoke(",
        "permission_center.complete_onboarding(",
        "mission_manager.cancel(",
        "mission_manager.delete(",
        "database.create_conversation(",
        "database.rename_conversation(",
        "database.set_conversation_archived(",
        "database.delete_conversation(",
        "database.set_session_conversation(",
    )
    offenders = [name for name in forbidden if name in source]
    assert offenders == [], offenders
