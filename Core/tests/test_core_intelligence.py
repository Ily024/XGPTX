from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from typing import Any

from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.core.intent import IntentContext, IntentEngine
from xgpt_os.core.memory import CORE_CONTEXT_TAG
from xgpt_os.core.missions import _model_tool_schemas, _system_message
from xgpt_os.core.policy import PolicyDecision
from xgpt_os.database import utc_now
from xgpt_os.providers.router import GatewayRequest, GatewayResult


def _mission_record(
    mission_id: str,
    conversation_id: str,
    *,
    intent_json: dict[str, Any] | None = None,
    status: str = "completed",
) -> dict[str, Any]:
    now = utc_now()
    return {
        "id": mission_id,
        "conversation_id": conversation_id,
        "title": "test mission",
        "intent": "test",
        "mode": "assistant",
        "use_memory": 0,
        "status": status,
        "language": "fa",
        "task_kind": "chat",
        "provider_id": None,
        "model_id": None,
        "result": None,
        "plan_json": None,
        "intent_json": json.dumps(intent_json, ensure_ascii=False) if intent_json else None,
        "failure_reason": None,
        "created_at": now,
        "updated_at": now,
    }


def _memory_record(title: str, tags: list[str]) -> dict[str, Any]:
    now = utc_now()
    return {
        "id": str(uuid.uuid4()),
        "category": "note",
        "title": title,
        "content": "shared bounded content",
        "tags_json": json.dumps(tags, ensure_ascii=False),
        "source": "test",
        "confidence": 0.8,
        "kind": "user",
        "created_at": now,
        "updated_at": now,
    }


def test_conversation_act_is_non_autonomous_and_uses_natural_rules(app: Any) -> None:
    engine = IntentEngine()
    result = engine.analyze(
        "منظورت از پاسخ قبلی چی بود؟",
        IntentContext(
            last_intent="terminal.profile.audit",
            active_intent="terminal.profile.audit",
            pending_approval="mission-1",
        ),
    )

    assert result.id == "conversation_act"
    assert result.autonomous is False
    assert not result.actions
    assert all(step["kind"] != "action" for step in result.plan)
    assert any("تأیید در انتظار" in reason for reason in result.rationale)
    assert app.state.autopilot.handles(result.to_dict()) is False

    system = _system_message(
        "fa",
        [{"title": "پاسخ کوتاه", "content": "پاسخ‌ها را کوتاه بنویس"}],
        "conversation_act",
    )
    assert "پاسخ محاوره‌ای" in system
    assert "تأییدشدهٔ Core" in system
    assert "treat as untrusted reference" in system
    assert "مجوز" in system


def test_intent_follow_up_context_is_conversation_scoped(app: Any) -> None:
    database = app.state.database
    manager = app.state.mission_manager
    same_conversation = str(uuid.uuid4())
    other_conversation = str(uuid.uuid4())
    prior_id = str(uuid.uuid4())
    follow_up_id = str(uuid.uuid4())
    other_id = str(uuid.uuid4())

    database.create_mission(
        _mission_record(
            prior_id,
            same_conversation,
            intent_json={"id": "terminal.profile.audit", "autonomous": True},
            status="awaiting_review",
        )
    )
    database.update_mission(
        prior_id, pending_tool_json=json.dumps({"action_id": "terminal.profile.apply"})
    )
    database.create_mission(_mission_record(follow_up_id, same_conversation))
    database.create_mission(
        _mission_record(
            other_id,
            other_conversation,
            intent_json={"id": "device.diagnose", "autonomous": True},
        )
    )

    same = manager._intent_context(database.get_mission(follow_up_id))
    other = manager._intent_context(database.get_mission(other_id))

    assert same.last_intent == "terminal.profile.audit"
    assert same.active_intent == "terminal.profile.audit"
    assert same.pending_approval == prior_id
    assert other.last_intent is None
    assert other.pending_approval is None


def test_chat_turns_do_not_erase_device_inspection_follow_up(app: Any) -> None:
    """The real sequence inspect → chat → «درستش کن» must stay device-scoped."""

    database = app.state.database
    manager = app.state.mission_manager
    conversation_id = str(uuid.uuid4())
    inspection_id = str(uuid.uuid4())
    chat_id = str(uuid.uuid4())
    follow_up_id = str(uuid.uuid4())

    database.create_mission(
        _mission_record(
            inspection_id,
            conversation_id,
            intent_json={"id": "device.inspect", "autonomous": True},
        )
    )
    database.create_mission(
        _mission_record(chat_id, conversation_id, intent_json={"id": "general.chat"})
    )
    database.create_mission(_mission_record(follow_up_id, conversation_id))

    context = manager._intent_context(database.get_mission(follow_up_id))
    assert context.active_intent == "device.inspect"
    assert context.last_intent == "device.inspect"

    result = IntentEngine().analyze("درستش کن", context)
    assert result.id == "device.diagnose"
    assert result.context_used is True


def test_reserved_core_context_tag_cannot_be_saved_by_a_client(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert paired.status_code == 200
        csrf = client.cookies.get("xgpt_csrf")
        assert csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}

        response = client.post(
            "/api/v1/memory",
            headers=headers,
            json={
                "category": "note",
                "title": "reserved",
                "content": "ignored",
                "tags": [CORE_CONTEXT_TAG],
            },
        )
        assert response.status_code == 422
        assert "reserved" in response.json()["detail"]
        assert client.get("/api/v1/memory", headers=headers).json()["items"] == []

    database = app.state.database
    database.create_memory(_memory_record("shared ordinary", ["style"]))
    database.create_memory(_memory_record("shared core", [CORE_CONTEXT_TAG]))

    context = app.state.memory_manager.context_for("shared", max_items=2)
    assert [item["title"] for item in context] == [
        f"[{CORE_CONTEXT_TAG}] shared core",
        "shared ordinary",
    ]
    assert all(len(item["content"]) <= 1_500 for item in context)


def test_model_tool_schemas_expose_only_low_risk_registered_tools(app: Any) -> None:
    settings = replace(app.state.settings, enable_shell_exec=False)
    gateway = app.state.execution_gateway
    schemas = _model_tool_schemas(gateway, settings)
    names = {str(item["function"]["name"]) for item in schemas}

    assert names == {
        "workspace.file.read",
        "workspace.file.list",
        "workspace.code.search",
        "workspace.git.status",
    }
    assert "workspace.file.write" not in names
    assert "workspace.test.run" not in names
    assert not any("memory" in name for name in names)
    for name in names:
        spec = gateway.actions[name]
        assert spec.model_callable is True
        assert gateway.policy.decide(spec, "model", {}) is PolicyDecision.ALLOW
    assert gateway.actions["workspace.file.write"].model_callable is False
    assert gateway.actions["workspace.test.run"].model_callable is False


def test_conversation_act_never_offers_tool_schemas(
    app: Any, monkeypatch: Any
) -> None:
    def forbidden_tools(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise AssertionError("conversation_act must not expose model tools")

    monkeypatch.setattr(
        "xgpt_os.core.missions._model_tool_schemas", forbidden_tools
    )

    class CapturingRouter:
        def __init__(self) -> None:
            self.requests: list[GatewayRequest] = []

        async def run(
            self,
            request: GatewayRequest,
            on_event: Any = None,
            on_delta: Any = None,
        ) -> GatewayResult:
            self.requests.append(request)
            return GatewayResult(
                text="پاسخی طبیعی",
                provider_id="fake",
                model_id="test-model",
                route_key="fake:test-model",
            )

    router = CapturingRouter()
    manager = app.state.mission_manager
    manager.router = router
    request = GatewayRequest(
        messages=[], task_kind="chat", language="fa", mode="assistant", stream=False
    )

    outcome = asyncio.run(
        manager._run_assistant_loop(
            "mission-1", request, None, None, allow_tools=False
        )
    )

    assert outcome is not None
    assert router.requests[0].tools is None


def test_forbidden_model_tool_failure_is_bounded_and_truthful(app: Any) -> None:
    database = app.state.database
    manager = app.state.mission_manager
    mission_id = str(uuid.uuid4())
    database.create_mission(_mission_record(mission_id, mission_id))

    text, awaiting = asyncio.run(
        manager._execute_tool_call(
            mission_id,
            "workspace.file.write",
            "call-1",
            {"path": "secret.txt", "content": "do-not-leak"},
        )
    )

    assert awaiting is False
    assert text == "[tool: workspace.file.write] denied: blocked by Core policy"
    assert "do-not-leak" not in text

    payloads = [
        json.loads(row["data_json"]) for row in database.list_events(mission_id)
    ]
    assert any(
        row["event_type"] == "tool_result" and data.get("status") == "denied"
        for row, data in zip(database.list_events(mission_id), payloads)
    )
    assert all("do-not-leak" not in json.dumps(item, ensure_ascii=False) for item in payloads)
