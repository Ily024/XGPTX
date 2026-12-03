"""User-initiated memory mutations must pass the canonical ExecutionGateway.

These tests lock the I1 debt closure for the memory routes: no route mutates
persistent state directly, every mutation is typed, validated, permission
checked and audited on the same path as every other execution, and a revoked
permission group still blocks it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os.core.policy import (
    ActionSpec,
    ExecutionGateway,
    PolicyDenied,
    RiskLevel,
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


def _audit_rows(app: Any, action: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in app.state.database.list_audit(200):
        if str(row["action"]) != action:
            continue
        details = row["details_json"] if "details_json" in row.keys() else "{}"
        rows.append(
            {
                "actor": row["actor"],
                "decision": row["decision"],
                "details": json.loads(details or "{}"),
            }
        )
    return rows


def _memory_body(**overrides: Any) -> dict[str, Any]:
    body = {
        "category": "preference",
        "title": "پاسخ کوتاه",
        "content": "کاربر پاسخ‌های کوتاه را ترجیح می‌دهد.",
        "tags": ["preference"],
        "confidence": 0.9,
        "kind": "user",
    }
    body.update(overrides)
    return body


def test_create_memory_route_runs_through_the_gateway(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        response = client.post("/api/v1/memory", headers=headers, json=_memory_body())
        assert response.status_code == 201, response.text
        item = response.json()["item"]
        assert item["title"] == "پاسخ کوتاه"
        assert item["source"] == "explicit_user_save"

    rows = _audit_rows(app, "memory.save")
    allows = [row for row in rows if row["decision"] == "ALLOW"]
    assert allows, rows
    assert allows[0]["actor"] == "user"
    assert allows[0]["details"]["source"] == "user_direct"
    assert allows[0]["details"]["risk"] == RiskLevel.MEDIUM.value


def test_update_delete_and_restore_routes_are_audited_typed_actions(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post("/api/v1/memory", headers=headers, json=_memory_body())
        assert created.status_code == 201, created.text
        memory_id = created.json()["item"]["id"]

        updated = client.put(
            f"/api/v1/memory/{memory_id}",
            headers=headers,
            json={"content": "کاربر پاسخ‌های خیلی کوتاه را ترجیح می‌دهد."},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["item"]["version"] == 2

        deleted = client.delete(f"/api/v1/memory/{memory_id}", headers=headers)
        assert deleted.status_code == 200, deleted.text

        restored = client.post(f"/api/v1/memory/{memory_id}/restore", headers=headers)
        assert restored.status_code == 200, restored.text

        listing = client.get("/api/v1/memory", headers=headers)
        assert listing.status_code == 200
        assert [item["id"] for item in listing.json()["items"]] == [memory_id]

    for action in ("memory.update", "memory.delete", "memory.restore"):
        allows = [
            row
            for row in _audit_rows(app, action)
            if row["decision"] == "ALLOW" and row["details"].get("source") == "user_direct"
        ]
        assert allows, f"missing gateway audit for {action}"


def test_memory_routes_return_404_for_unknown_ids(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        assert (
            client.delete("/api/v1/memory/does-not-exist", headers=headers).status_code
            == 404
        )
        assert (
            client.put(
                "/api/v1/memory/does-not-exist", headers=headers, json={"title": "x"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/memory/does-not-exist/restore", headers=headers
            ).status_code
            == 404
        )


def test_revoked_permission_group_blocks_user_memory_mutations(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    app.state.permission_center.deny("advanced.ops")
    with TestClient(app) as client:
        headers = _pair(client)
        response = client.post("/api/v1/memory", headers=headers, json=_memory_body())
        assert response.status_code == 403, response.text
        assert "advanced.ops" in response.json()["detail"] or "مرکز مجوزها" in response.json()[
            "detail"
        ]
        assert client.get("/api/v1/memory", headers=headers).json()["items"] == []

    denials = [
        row
        for row in _audit_rows(app, "memory.save")
        if row["decision"] == "DENY"
        and row["details"].get("reason") == "permission_revoked"
    ]
    assert denials, _audit_rows(app, "memory.save")


def test_secret_content_is_still_rejected_through_the_gateway(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        response = client.post(
            "/api/v1/memory",
            headers=headers,
            json=_memory_body(content="token sk-ant-abcdefghijklmnopqrstuvwxyz012345"),
        )
        assert response.status_code == 422, response.text
        assert client.get("/api/v1/memory", headers=headers).json()["items"] == []


def test_execute_user_still_denies_restricted_actions(
    app_factory: Callable[..., Any],
) -> None:
    app = app_factory()
    gateway: ExecutionGateway = app.state.execution_gateway

    def handler(params: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover - denied
        raise AssertionError("restricted action must never run")

    gateway.register(
        ActionSpec(
            id="test.restricted.user",
            description="test only",
            risk=RiskLevel.RESTRICTED,
            validate=lambda params: dict(params),
            handler=handler,
        )
    )
    with pytest.raises(PolicyDenied):
        gateway.execute_user("test.restricted.user", {})
    with pytest.raises(PolicyDenied):
        gateway.execute_user("test.unknown.action", {})


def test_memory_routes_never_mutate_the_manager_directly() -> None:
    """Source guard for invariant I1: no route may call a memory mutation."""

    from xgpt_os.api import routes

    source = __import__("inspect").getsource(routes)
    forbidden = (
        "memory_manager.save(",
        "memory_manager.update(",
        "memory_manager.delete(",
        "memory_manager.soft_delete(",
        "memory_manager.restore(",
    )
    offenders = [name for name in forbidden if name in source]
    assert offenders == [], offenders
