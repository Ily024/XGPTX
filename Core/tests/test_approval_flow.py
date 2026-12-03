from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os.core.policy import ApprovalRequired, PolicyDenied
from xgpt_os.providers.router import GatewayResult

from test_shell_service import FakeToolRouter, _pair, _tool_call_result, _wait_status

WRITE_PARAMS = {"command": "ls > out.txt"}


def _pending_approval(app: Any) -> str:
    gateway = app.state.execution_gateway
    with pytest.raises(ApprovalRequired) as pending:
        gateway.execute("termux.shell.exec", dict(WRITE_PARAMS), actor="user")
    return pending.value.approval_id


def test_approval_deny_is_irreversible_and_never_executes(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    approval_id = _pending_approval(app)

    assert gateway.approvals.deny(approval_id, "termux.shell.exec", actor="user")
    assert not gateway.approvals.deny(approval_id, "termux.shell.exec", actor="user")
    assert not gateway.approvals.approve(
        approval_id, "termux.shell.exec", WRITE_PARAMS, actor="user"
    )
    with pytest.raises(PolicyDenied):
        gateway.execute(
            "termux.shell.exec", dict(WRITE_PARAMS), actor="user", approval_id=approval_id
        )
    with app.state.database.connect() as db:
        row = db.execute("SELECT status FROM approvals WHERE id=?", (approval_id,)).fetchone()
    assert row["status"] == "DENIED"
    audits = app.state.database.list_audit(limit=100)
    assert any(
        item["action"] == "termux.shell.exec" and item["decision"] == "DENIED"
        for item in audits
    )


def test_deny_tool_endpoint_cancels_mission_and_persists_denial_event(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    fake = FakeToolRouter(
        [
            _tool_call_result("termux.shell.exec", dict(WRITE_PARAMS)),
            GatewayResult(
                text="should-never-run",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    app.state.mission_manager.router = fake
    with TestClient(app) as client:
        headers = _pair(client)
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

        history = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        )
        assert history.status_code == 200
        assert any(
            item["event_type"] == "mission_awaiting_approval"
            for item in history.json()["events"]
        )

        denied = client.post(
            f"/api/v1/missions/{mission_id}/deny-tool", headers=headers
        )
        assert denied.status_code == 200, denied.text
        body = denied.json()
        assert body["denied"] is True
        assert body["mission"]["status"] == "cancelled"
        with app.state.database.connect() as db:
            stored = db.execute(
                "SELECT pending_tool_json FROM missions WHERE id=?", (mission_id,)
            ).fetchone()
        assert stored["pending_tool_json"] is None

        # No second provider call means nothing executed after the denial.
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and len(fake.results) == 1:
            time.sleep(0.05)
        assert len(fake.results) == 1
        messages = client.get(
            f"/api/v1/missions/{mission_id}/messages", headers=headers
        ).json()["messages"]
        assert not any(message["role"] == "tool" for message in messages)

        replay = client.post(
            f"/api/v1/missions/{mission_id}/deny-tool", headers=headers
        )
        assert replay.status_code == 409

        restored = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        ).json()["events"]
        denial_events = [item for item in restored if item["event_type"] == "mission_denied"]
        assert denial_events
        assert "رد شد" in denial_events[-1]["message"]


def test_approve_tool_response_reports_resumed(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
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
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "یک فایل بساز"},
        )
        mission_id = created.json()["mission"]["id"]
        mission = _wait_status(
            client, mission_id, {"awaiting_review", "completed", "failed"}
        )
        assert mission["status"] == "awaiting_review"
        approved = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool", headers=headers
        )
        assert approved.status_code == 200
        assert approved.json()["approved"] is True
        assert approved.json()["resumed"] is True


def test_approvals_deny_endpoint_blocks_later_approval(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    with TestClient(app) as client:
        headers = _pair(client)
        denied = client.post(
            f"/api/v1/approvals/{approval_id}/deny",
            headers=headers,
            json={"action_id": "termux.shell.exec"},
        )
        assert denied.status_code == 200, denied.text
        assert denied.json() == {"denied": True, "approval_id": approval_id}
        later = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=headers,
            json={"action_id": "termux.shell.exec", "params": WRITE_PARAMS},
        )
        assert later.status_code == 409
        replay = client.post(
            f"/api/v1/approvals/{approval_id}/deny",
            headers=headers,
            json={"action_id": "termux.shell.exec"},
        )
        assert replay.status_code == 409


def test_event_history_requires_existing_mission(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        missing = client.get(
            "/api/v1/missions/does-not-exist/event-history", headers=headers
        )
        assert missing.status_code == 404
