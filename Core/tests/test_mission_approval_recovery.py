from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from xgpt_os.providers.router import GatewayResult

from test_approval_flow import WRITE_PARAMS, _pending_approval
from test_shell_service import FakeToolRouter, _pair, _tool_call_result, _wait_status


def _seed_mission(
    app: Any,
    mission_id: str,
    approval_id: str,
    *,
    action_id: str = "termux.shell.exec",
    params: dict[str, Any] | None = None,
    call_id: str = "call-1",
    source: str = "tool",
    status: str = "awaiting_review",
) -> None:
    """Insert a Core-owned mission with one pending approval for recovery tests."""

    database = app.state.database
    database.create_conversation(
        {
            "id": mission_id,
            "title": "test",
            "owner_token_hash": "test-owner",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
    )
    with database.connect() as db:
        db.execute(
            """INSERT INTO missions
               (id,conversation_id,title,intent,mode,use_memory,status,language,
                task_kind,pending_tool_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                mission_id,
                mission_id,
                "test",
                "test",
                "assistant",
                0,
                status,
                "fa",
                "chat",
                json.dumps(
                    {
                        "approval_id": approval_id,
                        "action_id": action_id,
                        "params": dict(params or WRITE_PARAMS),
                        "call_id": call_id,
                        "source": source,
                    }
                ),
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )


def _awaiting_mission(app: Any, client: TestClient, headers: dict[str, str]) -> str:
    fake = FakeToolRouter(
        [
            _tool_call_result("termux.shell.exec", dict(WRITE_PARAMS)),
            GatewayResult(
                text="دستور اجرا شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    app.state.mission_manager.router = fake
    created = client.post(
        "/api/v1/missions",
        headers=headers,
        json={"intent": "یک فایل بساز"},
    )
    assert created.status_code in {200, 202}
    mission_id = created.json()["mission"]["id"]
    mission = _wait_status(
        client, mission_id, {"awaiting_review", "completed", "failed"}
    )
    assert mission["status"] == "awaiting_review", mission
    return mission_id


def test_mission_exposes_only_the_live_core_approval(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    manager = app.state.mission_manager
    mission_id = "approval-visibility-mission"
    _seed_mission(
        app,
        mission_id,
        approval_id,
        params={"command": WRITE_PARAMS["command"]},
    )
    with app.state.database.connect() as db:
        db.execute(
            """INSERT INTO mission_events(mission_id,event_type,message,data_json,created_at)
               VALUES(?,?,?,?,?)""",
            (
                mission_id,
                "mission_awaiting_approval",
                "stale event",
                json.dumps({"approval_id": "old-approval", "action_id": "termux.shell.exec"}),
                "2026-01-01T00:00:00+00:00",
            ),
        )

    pending = manager.get(mission_id)["pending_tool"]
    assert pending is not None
    assert pending["approval_id"] == approval_id
    assert pending["approval_status"] == "PENDING"
    assert pending["source"] == "tool"
    assert pending["params"]["timeout_ms"] == 8_000


def test_approve_uses_canonical_approval_params_and_is_idempotent(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    manager = app.state.mission_manager
    mission_id = "canonical-params-mission"
    _seed_mission(
        app,
        mission_id,
        approval_id,
        # Deliberately raw/stale params, unlike the approval row.
        params={"command": WRITE_PARAMS["command"]},
        call_id="call-canonical",
    )

    first = manager.approve_pending_tool(mission_id, expected_approval_id=approval_id)
    assert first.status == "approved", first
    assert manager.get(mission_id)["pending_tool"] is None

    second = manager.approve_pending_tool(mission_id, expected_approval_id=approval_id)
    assert second.status == "already_applied", second

    with app.state.database.connect() as db:
        rows = db.execute(
            "SELECT event_type,data_json FROM mission_events WHERE mission_id=?",
            (mission_id,),
        ).fetchall()
    assert sum(1 for row in rows if row["event_type"] == "approval_applied") == 1
    assert sum(1 for row in rows if row["event_type"] == "tool_result") == 1


def test_expired_approval_fails_closed_with_typed_reason(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    with app.state.database.connect() as db:
        db.execute(
            "UPDATE approvals SET expires_at=? WHERE id=?",
            ("2020-01-01T00:00:00+00:00", approval_id),
        )
    manager = app.state.mission_manager
    mission_id = "expired-approval-mission"
    _seed_mission(app, mission_id, approval_id, call_id="call-expired")

    result = manager.approve_pending_tool(mission_id)
    assert result.status == "expired", result
    mission = manager.get(mission_id)
    assert mission["status"] == "failed"
    assert mission["pending_tool"] is None


def test_consumed_elsewhere_reports_stale_and_never_reexecutes(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    with app.state.database.connect() as db:
        db.execute(
            "UPDATE approvals SET status='CONSUMED',used_at=? WHERE id=?",
            ("2026-01-01T00:00:00+00:00", approval_id),
        )
    manager = app.state.mission_manager
    mission_id = "consumed-approval-mission"
    _seed_mission(app, mission_id, approval_id, call_id="call-consumed")

    result = manager.approve_pending_tool(mission_id)
    assert result.status == "consumed_elsewhere", result
    mission = manager.get(mission_id)
    assert mission["status"] == "failed"
    assert mission["pending_tool"] is None


def test_wrong_approval_id_is_rejected_without_execution(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    _pending_approval(app)
    manager = app.state.mission_manager
    mission_id = "wrong-approval-mission"
    _seed_mission(
        app,
        mission_id,
        "not-the-live-id",
        call_id="call-wrong",
    )

    result = manager.approve_pending_tool(mission_id, expected_approval_id="stale-id")
    assert result.status == "mismatch", result
    assert manager.get(mission_id)["status"] == "awaiting_review"


def test_denied_approval_cannot_be_approved_as_success(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    assert app.state.execution_gateway.approvals.deny(
        approval_id, "termux.shell.exec", actor="user"
    )
    manager = app.state.mission_manager
    mission_id = "denied-approval-mission"
    _seed_mission(app, mission_id, approval_id)

    result = manager.approve_pending_tool(mission_id)
    assert result.status == "approval_denied", result
    assert not result.ok


def test_deny_is_idempotent_when_called_with_its_approval_id(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    manager = app.state.mission_manager
    mission_id = "idempotent-deny-mission"
    _seed_mission(app, mission_id, approval_id)

    first = manager.deny_pending_tool(mission_id, expected_approval_id=approval_id)
    assert first.status == "denied", first
    second = manager.deny_pending_tool(mission_id, expected_approval_id=approval_id)
    assert second.status == "already_denied", second


def test_route_returns_typed_expiry_and_idempotent_success(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    with TestClient(app) as client:
        headers = _pair(client)
        mission_id = _awaiting_mission(app, client, headers)
        first_mission = client.get(
            f"/api/v1/missions/{mission_id}", headers=headers
        ).json()["mission"]
        approval_id = first_mission["pending_tool"]["approval_id"]

        approved = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool",
            headers=headers,
            json={"approval_id": approval_id},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["approved"] is True
        assert approved.json()["already_applied"] is False

        replay = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool",
            headers=headers,
            json={"approval_id": approval_id},
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["already_applied"] is True

        wrong = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool",
            headers=headers,
            json={"approval_id": "stale-id"},
        )
        assert wrong.status_code == 409
        assert wrong.json()["detail"]["code"] in {"no_pending", "mismatch"}
