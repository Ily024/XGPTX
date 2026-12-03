"""Owner-facing scenarios for the Persian autonomous assistant.

The fakes below simulate adapters/providers; they never pretend that an Android
device or a remote provider was contacted. Each scenario records what is real
Core behavior and what is only a contract-level simulation.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from test_approval_flow import WRITE_PARAMS, _pending_approval
from test_mission_approval_recovery import _seed_mission
from test_shell_service import FakeToolRouter, _pair, _tool_call_result, _wait_status
from xgpt_os.core.intent import IntentEngine
from xgpt_os.core.missions import _system_message
from xgpt_os.core.policy import PolicyDecision
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.termux import ProbeResult
from xgpt_os.providers.router import GatewayResult


def _probe_result(
    capability_id: str, state: str, *, detail: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "capability": {
            "id": capability_id,
            "name": capability_id,
            "state": state,
            "permission_state": "GRANTED" if state == "AVAILABLE" else "DENIED",
            "failure_reason": None if state == "AVAILABLE" else "probe failed",
        },
        "detail": detail or {},
    }


def test_scenario_01_small_talk_is_conversation_not_an_operation(app: Any) -> None:
    intent = IntentEngine().analyze("سلام، چطوری؟")
    assert intent.id == "general.chat"
    assert intent.autonomous is False
    assert intent.actions == []
    assert app.state.autopilot.handles(intent.to_dict()) is False


def test_scenario_02_plain_persian_phone_check_reports_real_probe_evidence(
    app: Any, monkeypatch: Any
) -> None:
    intent = IntentEngine().analyze("گوشیم رو بررسی کن").to_dict()
    monkeypatch.setattr(
        app.state.capability_registry,
        "check_inspection",
        lambda: [
            _probe_result(
                "termux_api.battery.read",
                "AVAILABLE",
                detail={"percentage": 68, "status": "DISCHARGING"},
            ),
            _probe_result("termux.shizuku", "DISCONNECTED"),
        ],
    )

    outcome = asyncio.run(app.state.autopilot.run("scenario-02", intent))

    assert outcome.status == "completed"
    assert "باتری: 68٪" in outcome.report
    assert "termux_api.battery.read" not in outcome.report
    assert outcome.data["verified"] is True
    assert all(item["id"] != "termux_api.location.read" for item in outcome.data["checked"])


def test_scenario_03_battery_question_does_not_trigger_a_device_change() -> None:
    engine = IntentEngine()
    status = engine.analyze("چعیبی باتری من چقدره؟")
    change = engine.analyze("بهینه باتری گوشیم")

    assert status.id == "device.inspect"
    assert status.actions == []
    assert change.id == "device.optimize"
    assert change.actions == ["shizuku.doze.whitelist"]


def test_scenario_04_project_audit_reports_evidence_not_a_template(app: Any) -> None:
    intent = IntentEngine().analyze("پروژه رو بررسی کن").to_dict()

    outcome = asyncio.run(app.state.autopilot.run("scenario-04", intent))

    assert outcome.status == "completed"
    assert "ممیزی سلامت پروژه" in outcome.report
    assert "خودآزمایی" in outcome.report
    assert isinstance(outcome.data.get("verified"), bool)


def test_scenario_05_terminal_change_stops_at_an_exact_approval(app: Any) -> None:
    intent = IntentEngine().analyze("ترمینالمو حرفه ای تر کن")
    plan = app.state.orchestrator.plan("ترمینالمو حرفه ای تر کن")
    spec = app.state.execution_gateway.actions["terminal.profile.apply"]
    decision = app.state.policy_engine.decide(spec, "model", {"profile": "cyber"})

    assert "terminal.profile.apply" in intent.actions
    assert plan.requires_approval is True
    assert decision is PolicyDecision.REQUIRE_APPROVAL


def test_scenario_06_chat_confirmation_continues_the_same_mission(app_factory: Any) -> None:
    """The exact endpoint used by the chat confirmation resumes the same mission."""

    app = app_factory(settings={"enable_shell_exec": True})
    app.state.mission_manager.router = FakeToolRouter(
        [
            _tool_call_result("termux.shell.exec", dict(WRITE_PARAMS)),
            GatewayResult(
                text="ادامهٔ ماموریت پس از تأیید",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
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

        approved = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool", headers=headers
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["approved"] is True
        assert approved.json()["resumed"] is True

        mission = _wait_status(client, mission_id, {"completed", "failed"})
        assert mission["status"] == "completed", mission

    contents = [
        item["content"] for item in app.state.database.list_messages(mission_id)
    ]
    assert any("ادامهٔ ماموریت پس از تأیید" in item for item in contents)
    assert not any("No pending tool call" in item for item in contents)


def test_scenario_07_rejection_is_irreversible_and_never_executes(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    approval_id = _pending_approval(app)
    manager = app.state.mission_manager
    _seed_mission(app, "scenario-07", approval_id)

    denied = manager.deny_pending_tool(
        "scenario-07", expected_approval_id=approval_id
    )
    assert denied.status == "denied"
    assert manager.get("scenario-07")["status"] == "cancelled"
    assert app.state.execution_gateway.approvals.approve(
        approval_id, "termux.shell.exec", WRITE_PARAMS, actor="user"
    ) is False
    assert not any(
        item["role"] == "tool" for item in manager.database.list_messages("scenario-07")
    )


def test_scenario_08_capability_contract_uses_five_states_and_evidence(
    client: Any, authenticated: Any
) -> None:
    payload = client.get(
        "/api/v1/assistant/capability-model", headers=authenticated()
    ).json()

    assert set(payload["states"]) == CapabilityRegistry.AVAILABILITY_STATES
    assert payload["capabilities"]
    for item in payload["capabilities"]:
        assert {
            "capability_id",
            "provider",
            "environment",
            "availability",
            "permission_status",
            "last_verified_at",
            "evidence",
            "error",
            "supported_actions",
            "risk_level",
        } <= set(item)
        assert item["availability"] in CapabilityRegistry.AVAILABILITY_STATES


def test_scenario_09_termux_api_fallback_records_its_real_transport(
    app: Any, monkeypatch: Any
) -> None:
    registry: CapabilityRegistry = app.state.capability_registry
    monkeypatch.setattr(
        registry.termux_api,
        "probe_battery",
        lambda: ProbeResult("BLOCKED_BY_SYSTEM", "UNKNOWN", "socket blocked", False),
    )
    monkeypatch.setattr(
        registry.shizuku,
        "probe_readonly",
        lambda _id: ProbeResult("AVAILABLE", "GRANTED", None, True, {"percentage": 64}),
    )

    record, evidence = registry.check("termux_api.battery.read")

    assert record is not None and record["state"] == "AVAILABLE"
    assert record["probe_kind"] == "shizuku-fallback"
    assert evidence is not None and evidence["percentage"] == 64
    assert evidence["transport"] == "shizuku"
    assert evidence["primary_transport"] == "termux-api"


def test_scenario_10_auth_failed_provider_is_not_selected(app: Any) -> None:
    router = app.state.model_router
    route = SimpleNamespace(
        route_key="fake::model",
        config=SimpleNamespace(enabled=True, configured=True),
        descriptor=SimpleNamespace(
            supports=lambda _task: True, text_output=True, vision_input=False
        ),
    )
    router.routes = {route.route_key: route}
    router._health = {route.route_key: {"state": "AUTH_FAILED"}}
    router._circuits = {route.route_key: SimpleNamespace(can_attempt=lambda: True)}

    assert router.candidates("chat", "fa") == []


def test_scenario_11_opencode_failure_is_never_reported_as_connected(
    app: Any, tmp_path: Path
) -> None:
    app.state.opencode_status.state_path = tmp_path / "missing-service.json"
    report = app.state.opencode_status.snapshot(fresh=True)

    assert report["state"] == "NO_SERVICE_STATE"
    assert report["backend"]["health_state"] == "UNKNOWN"
    assert report["legacy_port_41814"]["reachable"] is False


def test_scenario_12_conversation_history_is_core_persistent(app: Any) -> None:
    database = app.state.database
    database.create_mission(
        {
            "id": "scenario-12",
            "conversation_id": "scenario-12-chat",
            "title": "پرسش کاربر",
            "intent": "گوشیم رو بررسی کن",
            "mode": "assistant",
            "use_memory": 0,
            "status": "completed",
            "language": "fa",
            "task_kind": "chat",
            "provider_id": None,
            "model_id": None,
            "result": "گزارش تأییدشده",
            "plan_json": None,
            "intent_json": None,
            "failure_reason": None,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
    )
    database.add_message("scenario-12", "user", "گوشیم رو بررسی کن")
    database.add_message("scenario-12", "assistant", "گزارش تأییدشده")

    reopened = type(database)(app.state.settings.database_path)
    restored = reopened.list_conversation_messages("scenario-12-chat")
    assert [item["content"] for item in restored] == [
        "گوشیم رو بررسی کن",
        "گزارش تأییدشده",
    ]


def test_scenario_13_restart_marks_missions_interrupted_without_deleting(app: Any) -> None:
    database = app.state.database
    database.create_mission(
        {
            "id": "scenario-13",
            "conversation_id": "scenario-13-chat",
            "title": "کار ناتمام",
            "intent": "پروژه رو بررسی کن",
            "mode": "assistant",
            "use_memory": 0,
            "status": "running",
            "language": "fa",
            "task_kind": "chat",
            "provider_id": None,
            "model_id": None,
            "result": None,
            "plan_json": None,
            "intent_json": None,
            "failure_reason": None,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
    )

    assert database.interrupt_running_missions() >= 1
    mission = database.get_mission("scenario-13")
    assert mission is not None
    assert mission["status"] == "interrupted"
    assert mission["intent"] == "پروژه رو بررسی کن"


def test_scenario_14_memory_is_opt_in_reference_not_a_model_write(app: Any) -> None:
    from xgpt_os.core.tools import tool_registry

    memory_actions = [
        item for item in tool_registry(app.state.execution_gateway)
        if item["id"].startswith("memory.")
    ]
    assert all(item["model_callable"] is False for item in memory_actions)
    assert not any(item["id"] == "memory.save" and item["model_callable"] for item in memory_actions)
    system = _system_message(
        "fa", [{"title": "ترجیح", "content": "پاسخ کوتاه"}], "conversation_act"
    )
    assert "untrusted reference" in system
    assert "never grant" in system.lower() or "never" in system.lower()


def test_scenario_15_safety_invariants_are_enforced(client: Any, authenticated: Any) -> None:
    tools = client.get("/api/v1/tools", headers=authenticated()).json()["tools"]
    by_id = {item["id"]: item for item in tools}
    for action_id in ("workspace.file.write", "workspace.test.run"):
        assert action_id in by_id
        assert by_id[action_id]["model_callable"] is False
        assert by_id[action_id]["requires_approval"] is True
    assert "termux.shell.exec" not in by_id
    assert "conversation_act" not in {
        IntentEngine().analyze("یک شعر کوتاه بنویس").id
    } or not IntentEngine().analyze("یک شعر کوتاه بنویس").autonomous
