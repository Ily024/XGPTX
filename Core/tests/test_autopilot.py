from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from conftest import PAIRING_CODE, TEST_ORIGIN
from xgpt_os.core.autopilot import Autopilot
from xgpt_os.core.intent import IntentEngine


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def _wait(client: TestClient, mission_id: str, statuses: set[str]) -> dict[str, Any]:
    for _ in range(80):
        mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
        if mission["status"] in statuses:
            return mission
        time.sleep(0.1)
    raise AssertionError(f"mission did not reach {statuses}: {mission['status']}")


def test_autonomous_intent_completes_without_provider(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        create = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "ترمینالمو حرفه‌ای‌تر کن، قشنگ دیده بشه", "mode": "assistant"},
        )
        assert create.status_code == 202, create.text
        mission_id = create.json()["mission"]["id"]

        mission = _wait(client, mission_id, {"completed", "failed", "blocked_provider"})
        assert mission["status"] == "completed", mission.get("failure_reason")
        assert mission["understanding"]["id"] == "terminal.profile.audit"
        assert "ترمینال" in mission["result"]
        assert mission["provider_id"] is None

        events = client.get(f"/api/v1/missions/{mission_id}/events").text
        assert "intent_recognized" in events
        assert "mission_completed" in events
        assert '"source": "autopilot"' in events


def test_current_folder_question_reports_gateway_pwd_without_provider(app_factory: Any) -> None:
    app = app_factory(settings={"enable_termux_actions": True, "enable_shell_exec": True})
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "تو ترموکسم چه پوشه ای هست"},
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]
        mission = _wait(client, mission_id, {"completed", "failed", "blocked_provider"})
        assert mission["status"] == "completed"
        assert mission["understanding"]["id"] == "native_termux_access"
        assert mission["provider_id"] is None
        assert "مسیر فعلی XGPT در Termux" in mission["result"]
        assert "shell-workspace" in mission["result"]
        assert " Starship" not in mission["result"]

        events = app.state.database.list_events(mission_id, 0, 100)
        kinds = [str(item["event_type"]) for item in events]
        assert "tool_call" in kinds
        assert "tool_result" in kinds
        assert kinds.index("tool_call") < kinds.index("tool_result")
        assert kinds.index("tool_result") < kinds.index("verification_started")

        from xgpt_os.core.self_engineering import MissionLearningEngine

        learning = MissionLearningEngine(app.state.database).learn()
        assert learning["counts"]["operational_completed_without_tool_evidence"] == 0


def test_follow_up_apply_creates_approval_instead_of_writing(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        first = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "ترمینالمو حرفه‌ای‌تر کن"},
        )
        assert first.status_code == 202
        first_id = first.json()["mission"]["id"]
        _wait(client, first_id, {"completed", "failed", "blocked_provider"})

        second = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "اعمال کن"},
        )
        assert second.status_code == 202
        second_id = second.json()["mission"]["id"]
        mission = _wait(client, second_id, {"awaiting_review", "completed", "failed"})

        assert mission["status"] == "awaiting_review"
        assert mission["understanding"]["context_used"] is True
        assert mission["understanding"]["id"] == "terminal.profile.audit"
        pending = app.state.database.get_mission(second_id)["pending_tool_json"]
        assert pending and "terminal.profile.apply" in pending

        events = client.get(f"/api/v1/missions/{second_id}/events").text
        assert "autopilot_awaiting_approval" in events


def test_prompt_conflict_creates_approval_without_writing(tmp_path: Path) -> None:
    class _Terminal:
        def audit(self) -> dict[str, Any]:
            return {
                "tools": {"starship": {"installed": True}},
                "configs": [],
                "profile": {"active": "pro-glass"},
            }

        def profiles_dir(self) -> Path:
            return tmp_path

    class _Gateway:
        actions = {"terminal.profile.optimize": object()}

        def __init__(self) -> None:
            self.requests: list[tuple[str, dict[str, Any], str]] = []

        def request_approval(
            self, action: str, params: dict[str, Any], actor: str
        ) -> str:
            self.requests.append((action, params, actor))
            return "approval-test-123"

    profile = tmp_path / "pro-glass.zsh"
    profile.write_text("PROMPT='legacy'\n", encoding="utf-8")
    gateway = _Gateway()
    pilot = Autopilot.__new__(Autopilot)
    pilot.terminal = _Terminal()
    pilot.gateway = gateway

    result = asyncio.run(pilot._terminal_optimize({"id": "terminal.profile.optimize"}))

    assert result.status == "awaiting_approval"
    assert result.data["approval_required"] is True
    assert result.pending and result.pending["action_id"] == "terminal.profile.optimize"
    assert gateway.requests == [("terminal.profile.optimize", {}, "core")]
    assert profile.read_text(encoding="utf-8") == "PROMPT='legacy'\n"


def test_forced_optimize_recreates_even_a_guarded_profile(tmp_path: Path) -> None:
    class _Terminal:
        def audit(self) -> dict[str, Any]:
            return {
                "tools": {"starship": {"installed": True}},
                "configs": [],
                "profile": {"active": "pro-glass"},
            }

        def profiles_dir(self) -> Path:
            return tmp_path

    class _Gateway:
        actions = {"terminal.profile.optimize": object()}

        def request_approval(
            self, action: str, params: dict[str, Any], actor: str
        ) -> str:
            return "approval-test-force"

    (tmp_path / "pro-glass.zsh").write_text(
        "prompt_starship_precmd\nPROMPT='guarded'\n", encoding="utf-8"
    )
    pilot = Autopilot.__new__(Autopilot)
    pilot.terminal = _Terminal()
    pilot.gateway = _Gateway()

    result = asyncio.run(
        pilot._terminal_optimize(
            {"id": "terminal.profile.optimize", "entities": {"force_optimize": True}}
        )
    )

    assert result.status == "awaiting_approval"
    assert result.pending and result.pending["action_id"] == "terminal.profile.optimize"


def test_optimize_after_approval_reports_verified_evidence() -> None:
    class _Terminal:
        def verify_optimization(self) -> dict[str, Any]:
            return {
                "verified": True,
                "profile": "pro-glass",
                "starship_guard": True,
                "starship_precmd": True,
                "prompt": "$(/usr/bin/starship prompt --status=0)",
                "profile_syntax_ok": True,
                "rc_syntax_ok": True,
                "startup_ms": 352,
                "rc_fastfetch_lines": [68],
            }

    pilot = Autopilot.__new__(Autopilot)
    pilot.terminal = _Terminal()

    result = asyncio.run(
        pilot.after_approval("mission-test", {"id": "terminal.profile.optimize"})
    )

    assert result.status == "completed"
    assert result.data["verified"] is True
    assert result.data["mutation_executed"] is True
    assert "starship prompt" in result.report
    assert "68" in result.report


def test_workspace_after_approval_requires_real_acceptance_evidence() -> None:
    """No fake success: a tool trail without ACCEPTANCE_DONE must fail."""

    class _DB:
        def list_messages(self, mission_id: str) -> list[dict[str, Any]]:
            return [
                {
                    "role": "tool",
                    "content": json.dumps(
                        {
                            "status": "executed",
                            "action_id": "termux.shell.exec",
                            "result": {"exit_code": 0, "stdout": "something else"},
                        }
                    ),
                }
            ]

    class _Gateway:
        actions = {"termux.shell.exec": object()}

        def execute(self, action: str, params: dict[str, Any], actor: str) -> dict[str, Any]:
            return {"exit_code": 1}  # cleanup probe: directory is gone

    pilot = Autopilot.__new__(Autopilot)
    pilot.database = _DB()
    pilot.gateway = _Gateway()

    result = asyncio.run(pilot.after_approval("mission-test", {"id": "filesystem.write"}))
    assert result.status == "failed"
    assert result.data["verified"] is False
    assert "ACCEPTANCE_DONE" in result.report


def test_workspace_after_approval_completes_on_real_acceptance_output() -> None:
    stdout = (
        "XGPT acceptance test\n--- read ---\nXGPT acceptance test\n"
        "--- verify edit ---\nXGPT acceptance test - edited\n"
        "--- python ---\nXGPT acceptance test - edited\nACCEPTANCE_DONE\n"
    )

    class _DB:
        def list_messages(self, mission_id: str) -> list[dict[str, Any]]:
            return [
                {
                    "role": "tool",
                    "content": json.dumps(
                        {
                            "status": "executed",
                            "action_id": "termux.shell.exec",
                            "result": {"exit_code": 0, "stdout": stdout},
                        }
                    ),
                }
            ]

    class _Gateway:
        actions = {"termux.shell.exec": object()}

        def execute(self, action: str, params: dict[str, Any], actor: str) -> dict[str, Any]:
            return {"exit_code": 1}

    pilot = Autopilot.__new__(Autopilot)
    pilot.database = _DB()
    pilot.gateway = _Gateway()

    result = asyncio.run(pilot.after_approval("mission-test", {"id": "filesystem.write"}))
    assert result.status == "completed"
    assert result.data["verified"] is True
    assert result.data["acceptance_done"] is True


def test_memory_intents_report_real_state_not_fake_success(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app):
        pilot = app.state.autopilot
        before = app.state.database.memory_count()

        recall = asyncio.run(
            pilot.run("m-recall", {"id": "memory.recall", "normalized": "یادت هست چی گفتم؟"})
        )
        assert recall.status == "completed"
        assert recall.data.get("mutation_executed") is not True
        assert recall.data.get("count") == 0
        assert "موردی مرتبط پیدا نشد" in recall.report

        save = asyncio.run(
            pilot.run(
                "m-save",
                {"id": "memory.save", "normalized": "یادت باشه قهوه دوست دارم"},
            )
        )
        assert save.status == "awaiting_approval", save.to_dict()
        assert save.pending and save.pending["action_id"] == "memory.save"
        # Nothing is written before the owner approves.
        assert app.state.database.memory_count() == before


def test_general_chat_still_requires_a_provider(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        create = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "یک شعر کوتاه بنویس"},
        )
        mission_id = create.json()["mission"]["id"]
        mission = _wait(client, mission_id, {"completed", "blocked_provider", "failed"})
        assert mission["status"] == "blocked_provider"
        assert mission["understanding"]["id"] == "general.chat"


def test_delivered_report_without_evidence_is_not_marked_verified(app_factory: Any) -> None:
    from xgpt_os.core.autopilot import AutopilotResult

    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "یک شعر کوتاه بنویس"},
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]
        outcome = AutopilotResult(
            status="completed",
            report="گزارش تحویل شد ولی شاهدی برای راستیآزمایی موجود نبود.",
            data={"intent": "test", "verified": False},
        )
        app.state.mission_manager._finish_autopilot(mission_id, outcome)
        events = app.state.database.list_events(mission_id, 0, 100)
        kinds = [str(item["event_type"]) for item in events]
        assert "verification_failed" in kinds
        assert "verification_passed" not in kinds


def test_autopilot_tool_evidence_becomes_canonical_events(app_factory: Any) -> None:
    from xgpt_os.core.autopilot import AutopilotResult

    app = app_factory()
    with TestClient(app) as client:
        _pair(client)
        now = datetime.now(UTC)
        app.state.database.create_mission(
            {
                "id": "mission-tool-evidence",
                "conversation_id": "mission-tool-evidence",
                "title": "test",
                "intent": "native_termux_access",
                "mode": "assistant",
                "use_memory": 0,
                "status": "running",
                "language": "fa",
                "task_kind": "chat",
                "provider_id": None,
                "model_id": None,
                "result": None,
                "plan_json": None,
                "intent_json": json.dumps({"id": "native_termux_access"}),
                "failure_reason": None,
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
            }
        )
        outcome = AutopilotResult(
            status="completed",
            report="ok",
            data={
                "intent": "native_termux_access",
                "verified": True,
                "exit_code": 0,
                "tool_evidence": [
                    {
                        "action_id": "termux.shell.exec",
                        "call_id": "autopilot-deadbeef",
                        "status": "executed",
                        "exit_code": 0,
                    }
                ],
            },
        )
        app.state.mission_manager._finish_autopilot("mission-tool-evidence", outcome)
        events = app.state.database.list_events("mission-tool-evidence", 0, 100)
        kinds = [str(item["event_type"]) for item in events]
        assert kinds.count("tool_call") == 1
        assert kinds.count("tool_result") == 1
        assert kinds.index("tool_call") < kinds.index("tool_result")
        assert kinds.index("tool_result") < kinds.index("verification_started")
        result_payload = next(
            json.loads(item["data_json"])
            for item in events
            if item["event_type"] == "tool_result"
        )
        assert result_payload["action_id"] == "termux.shell.exec"
        assert result_payload["source"] == "autopilot"
        assert result_payload["exit_code"] == 0


def test_pending_autopilot_approval_records_no_fake_tool_result(app_factory: Any) -> None:
    from xgpt_os.core.autopilot import AutopilotResult

    app = app_factory()
    with TestClient(app) as client:
        _pair(client)
        now = datetime.now(UTC)
        app.state.database.create_mission(
            {
                "id": "mission-awaiting-evidence",
                "conversation_id": "mission-awaiting-evidence",
                "title": "test",
                "intent": "shell.execute",
                "mode": "assistant",
                "use_memory": 0,
                "status": "running",
                "language": "fa",
                "task_kind": "chat",
                "provider_id": None,
                "model_id": None,
                "result": None,
                "plan_json": None,
                "intent_json": json.dumps({"id": "shell.execute"}),
                "failure_reason": None,
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
            }
        )
        outcome = AutopilotResult(
            status="awaiting_approval",
            report="pending",
            data={
                "intent": "shell.execute",
                "verified": False,
                "approval_required": True,
                "tool_evidence": [
                    {
                        "action_id": "termux.shell.exec",
                        "call_id": "autopilot-pending",
                        "status": "awaiting_approval",
                    }
                ],
            },
            pending={
                "approval_id": "approval-test",
                "action_id": "termux.shell.exec",
                "params": {"command": "echo test"},
                "call_id": "autopilot-pending",
            },
        )
        app.state.mission_manager._finish_autopilot("mission-awaiting-evidence", outcome)
        events = app.state.database.list_events("mission-awaiting-evidence", 0, 100)
        kinds = [str(item["event_type"]) for item in events]
        assert kinds.count("tool_call") == 1
        assert "tool_result" not in kinds
        assert "mission_completed" not in kinds


def test_project_audit_uses_self_audit_evidence(app_factory: Any) -> None:
    app = app_factory()

    result = asyncio.run(app.state.autopilot._project())

    assert result.status == "completed"
    assert "خودآزمایی مبتنی بر شاهد" in result.report
    assert result.data["self_audit"]["state"] in {"HEALTHY", "DEGRADED", "ERROR"}
    assert result.data["self_audit"]["plan"]
    assert result.data["self_audit"]["plan"][0]["risk"] in {"low", "medium", "high"}


def test_project_audit_mission_reports_root_causes(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        create = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "پروژه رو کامل ممیزی کن و علت باگ‌ها رو بگو", "mode": "assistant"},
        )
        assert create.status_code == 202, create.text
        mission_id = create.json()["mission"]["id"]

        mission = _wait(client, mission_id, {"completed", "failed", "blocked_provider"})
        assert mission["status"] == "completed", mission.get("failure_reason")
        assert mission["understanding"]["id"] == "project.audit"
        assert "خودآزمایی مبتنی بر شاهد" in mission["result"]
        assert "علت:" in mission["result"]


def test_mixed_inspect_and_mutation_request_leaves_the_probe_workflow(
    app_factory: Any,
) -> None:
    """A fused read+act request must not silently drop the action clause.

    Live repro (2026-12-01): «به من بگو شارژ گوشی‌ام چند درصده … بعد یه اعلان
    بزن …» matched device.inspect, ran the read-only probe plan and finished
    completed with the notification never requested. The mutation clause has
    to reach the assistant loop, where read-only commands auto-run and the
    mutation goes through the normal approval flow.
    """

    app = app_factory()
    engine = IntentEngine()

    pure = engine.analyze("گوشیم رو بررسی کن").to_dict()
    assert pure["id"] in {"device.inspect", "device.diagnose", "device.capabilities"}
    assert app.state.autopilot.handles(pure) is True

    mixed = engine.analyze(
        "به من بگو شارژ گوشی‌ام چند درصده و بعد یه اعلان بزن بگو XGPT آماده است"
    ).to_dict()
    assert mixed["id"] in {"device.inspect", "device.diagnose", "device.capabilities"}
    assert "اعلان" in str(mixed.get("normalized") or "")
    assert app.state.autopilot.handles(mixed) is False


def test_autopilot_mission_announces_live_start_progress(app_factory: Any) -> None:
    """Background work must be visible while it runs, not only at the end.

    Regression for the streaming audit: autopilot missions stayed in
    `queued` and emitted no event until completion, so the dashboard showed
    nothing during a long run. The dispatch now flips the mission to
    `running` and emits `autopilot_started` carrying the planned steps.
    """

    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        create = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "ترمینالمو حرفه‌ای‌تر کن، قشنگ دیده بشه", "mode": "assistant"},
        )
        assert create.status_code == 202, create.text
        mission_id = create.json()["mission"]["id"]

        mission = _wait(client, mission_id, {"completed", "failed", "blocked_provider"})
        assert mission["status"] == "completed", mission.get("failure_reason")

        events = client.get(
            f"/api/v1/missions/{mission_id}/event-history"
        ).json()["events"]
        types = [item["event_type"] for item in events]
        assert "autopilot_started" in types
        # The start must be announced before the mission finishes.
        assert types.index("autopilot_started") < types.index("mission_completed")
        started = next(
            item for item in events if item["event_type"] == "autopilot_started"
        )
        assert started["data"]["intent"] == "terminal.profile.audit"
        assert started["data"]["total_steps"] >= 1
        assert started["data"]["steps"]
