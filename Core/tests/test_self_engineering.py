from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.core.intent import IntentEngine
from xgpt_os.core.self_engineering import (
    MissionLearningEngine,
    SelfCriticEngine,
    SelfEngineeringEngine,
)
from xgpt_os.database import Database

REPO_ROOT = Path(__file__).resolve().parents[1].parent


def _wait_status(
    client: TestClient, mission_id: str, headers: dict[str, str], timeout: float = 5.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        mission = client.get(
            f"/api/v1/missions/{mission_id}", headers=headers
        ).json()["mission"]
        if mission["status"] in {"completed", "failed", "needs_tool_execution", "awaiting_review"}:
            return mission
        time.sleep(0.05)
    raise AssertionError("mission did not reach a terminal status")


def test_engineering_questions_route_without_executing_shell() -> None:
    engine = IntentEngine()
    questions = (
        "چه قابلیت‌های اختصاصی جدیدی می‌توانی برای خودت بسازی؟",
        "سه ضعف واقعی معماری خودت را با مدرک پیدا کن.",
        "کدام قابلیت‌های فعلی خودت استفاده نمی‌شوند؟",
        "اگر مسئول ارتقای خودت بودی، چه نقشه راهی میساختی؟",
        "بزرگترین مشکل قابل اصلاح خودت را پیدا کن.",
        "یک قابلیت جدید برای خودت طراحی و در محیط آزمایشی پیادهسازی کن.",
        "از شکستهای قبلی مأموریتها چه چیزی یاد گرفتهای؟",
        "بررسی کن ارتقای اخیر واقعاً عملکردت را بهتر کرده یا نه.",
        "خودت و تمام قابلیت های واقعی ات رو بهصورت حرفه ای بررسی کن و مشکلات واقعی رو بگو",
        "تشخیص محیط و مشکل داشبورد را بررسی کن",
    )
    for text in questions:
        result = engine.analyze(text)
        assert result.id == "self.engineering", (text, result.id)
        assert result.autonomous is True
        assert not result.actions
        assert all(step["kind"] != "action" for step in result.plan)


def test_plain_creative_request_stays_conversational() -> None:
    result = IntentEngine().analyze("چند قابلیت حرفه ای پیشنهاد بده")
    assert result.id == "general.chat"
    assert result.autonomous is False


def test_self_engineering_snapshot_is_evidence_bound(tmp_path: Path) -> None:
    database = Database(tmp_path / "engineering.sqlite3")
    database.initialize()
    engine = SelfEngineeringEngine(project_root=REPO_ROOT, database=database)
    snapshot = engine.snapshot(refresh=True)

    assert snapshot["read_only"] is True
    graph = snapshot["knowledge_graph"]
    assert graph["counts"]["source_modules"] >= 20
    assert graph["counts"]["test_files"] >= 10
    assert graph["claims"]
    for claim in graph["claims"]:
        assert claim["source"]
        assert claim["verification_status"]
        assert claim["confidence"]
        assert claim["last_validated_at"]
    assert snapshot["self_critic"]
    for finding in snapshot["self_critic"]:
        for key in ("what", "where", "why", "impact", "severity", "repair", "dependencies", "measurement", "evidence"):
            assert key in finding
    assert all(item["status"] == "PROPOSED" for item in snapshot["innovations"])
    assert snapshot["improvements"]
    for plan in snapshot["improvements"]:
        assert plan["root_cause"]
        assert plan["test_plan"]
        assert plan["rollback_plan"]
        assert plan["approval_requirements"]
    assert snapshot["safety"]["model_prose_is_not_evidence"] is True
    assert snapshot["safety"]["no_new_execution_engine"] is True


def test_environment_diagnosis_is_evidence_bound_and_read_only(tmp_path: Path) -> None:
    database = Database(tmp_path / "environment.sqlite3")
    database.initialize()
    engine = SelfEngineeringEngine(project_root=REPO_ROOT, database=database)
    report = engine.environment_diagnosis()

    assert report["read_only"] is True
    assert report["dimensions"]
    assert {item["id"] for item in report["dimensions"]} >= {
        "process_dashboard",
        "repository_read",
        "repository_write",
        "shell_execution",
        "native_termux",
        "gateway_actions",
        "permission_grants",
        "database",
        "frontend_build",
        "providers",
        "terminal",
        "missions",
        "tests",
    }
    for item in report["dimensions"]:
        assert item["state"]
        assert item["source"]
        assert item["evidence"]
        assert item["can_prove"]
        assert item["cannot_prove"]
        assert isinstance(item["approval_required"], bool)
    dimensions = {item["id"]: item for item in report["dimensions"]}
    read = dimensions["repository_read"]
    if read["state"] == "VERIFIED":
        assert any("sha256=" in evidence for evidence in read["evidence"])
    assert dimensions["repository_write"]["state"] != "VERIFIED"
    assert dimensions["shell_execution"]["state"] != "VERIFIED"
    assert dimensions["tests"]["state"] == "NOT_COLLECTED"
    assert report["limits"]


def test_environment_diagnosis_exposes_snapshot_age(tmp_path: Path) -> None:
    database = Database(tmp_path / "environment-age.sqlite3")
    database.initialize()
    audit_stamp = (datetime.now(UTC) - timedelta(seconds=180)).isoformat()
    diagnostics_stamp = (datetime.now(UTC) - timedelta(seconds=90)).isoformat()

    class FakeAudit:
        def report(self) -> dict[str, Any]:
            return {
                "state": "DEGRADED",
                "checked_at": audit_stamp,
                "evidence": {
                    "diagnostics": {"checked_at": diagnostics_stamp, "checks": []}
                },
            }

    engine = SelfEngineeringEngine(
        project_root=REPO_ROOT, database=database, self_audit=FakeAudit()
    )
    report = engine.environment_diagnosis()

    assert report["audit_checked_at"] == audit_stamp
    assert 150 <= int(report["audit_age_seconds"]) <= 240
    assert report["diagnostics_checked_at"] == diagnostics_stamp
    assert 60 <= int(report["diagnostics_age_seconds"]) <= 150


def test_snapshot_includes_cached_environment_diagnosis(tmp_path: Path) -> None:
    database = Database(tmp_path / "environment-cache.sqlite3")
    database.initialize()
    engine = SelfEngineeringEngine(project_root=REPO_ROOT, database=database)
    first = engine.snapshot(refresh=True)
    second = engine.snapshot()

    assert first["cache"] == "miss"
    assert second["cache"] == "hit"
    assert "environment_diagnosis" in first
    assert first["environment_diagnosis"]["dimensions"] == second["environment_diagnosis"]["dimensions"]


def test_environment_answer_routes_without_actions(tmp_path: Path) -> None:
    database = Database(tmp_path / "environment-answer.sqlite3")
    database.initialize()
    question = "تشخیص محیط و مشکل داشبورد را بررسی کن"
    result = IntentEngine().analyze(question)
    assert result.id == "self.engineering"
    assert result.autonomous is True
    assert not result.actions
    assert all(step["kind"] != "action" for step in result.plan)

    answer = SelfEngineeringEngine(project_root=REPO_ROOT, database=database).answer(question)
    assert answer["focus"] == "environment_diagnosis"
    assert answer["answer"]["read_only"] is True
    assert answer["answer"]["items"]
    assert answer["answer"]["evidence_ids"]


def test_engineering_answer_separates_current_from_novel_capabilities(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "answers.sqlite3")
    database.initialize()
    engine = SelfEngineeringEngine(project_root=REPO_ROOT, database=database)

    current = engine.answer("قابلیت های فعلی خودت را با شواهد بگو")
    assert current["focus"] == "current_capabilities"
    assert current["answer"]["read_only"] is True

    novel = engine.answer("چه قابلیت اختصاصی جدیدی برای خودت میسازی؟")
    assert novel["focus"] == "innovations"
    assert novel["answer"]["items"]
    assert all(item["status"] == "PROPOSED" for item in novel["answer"]["items"])


def test_mission_learning_uses_events_not_prose(tmp_path: Path) -> None:
    database = Database(tmp_path / "learning.sqlite3")
    database.initialize()
    now = datetime.now(UTC)
    rows = (
        ("with-evidence", "completed", "shell.execute"),
        ("without-evidence", "completed", "filesystem.write"),
    )
    for mission_id, status, intent_id in rows:
        database.create_mission(
            {
                "id": mission_id,
                "conversation_id": mission_id,
                "title": "test",
                "intent": intent_id,
                "mode": "assistant",
                "use_memory": 0,
                "status": status,
                "language": "fa",
                "task_kind": "chat",
                "provider_id": None,
                "model_id": None,
                "result": "model said success",
                "plan_json": None,
                "intent_json": json.dumps({"id": intent_id}, ensure_ascii=False),
                "failure_reason": None,
                "created_at": (now - timedelta(seconds=5)).isoformat(),
                "updated_at": now.isoformat(),
            }
        )
    database.add_event("with-evidence", "tool_call", "call", {"name": "termux.shell.exec"})
    database.add_event("with-evidence", "tool_result", "ok", {"name": "termux.shell.exec"})
    database.add_event("without-evidence", "assistant", "success", {})

    learning = MissionLearningEngine(database).learn()
    assert learning["counts"]["operational_completed_without_tool_evidence"] == 1
    outcomes = {item["mission_id"]: item for item in learning["outcomes"]}
    assert outcomes["with-evidence"]["execution_evidence"] is True
    assert outcomes["without-evidence"]["execution_evidence"] is False
    assert learning["tools"]["termux.shell.exec"] == 1


def test_snapshot_redacts_mission_secret_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "verylongsecretvalue123"
    monkeypatch.setenv("XGPT_TEST_SECRET_VALUE", secret)
    database = Database(tmp_path / "redaction.sqlite3")
    database.initialize()
    now = datetime.now(UTC)
    for mission_id in ("failure-1", "failure-2"):
        database.create_mission(
            {
                "id": mission_id,
                "conversation_id": mission_id,
                "title": "test",
                "intent": "shell.execute",
                "mode": "assistant",
                "use_memory": 0,
                "status": "failed",
                "language": "fa",
                "task_kind": "chat",
                "provider_id": None,
                "model_id": None,
                "result": None,
                "plan_json": None,
                "intent_json": json.dumps({"id": "shell.execute"}, ensure_ascii=False),
                "failure_reason": f"provider rejected {secret}",
                "created_at": (now - timedelta(seconds=5)).isoformat(),
                "updated_at": now.isoformat(),
            }
        )

    snapshot = SelfEngineeringEngine(
        project_root=REPO_ROOT, database=database
    ).snapshot(refresh=True)
    payload = json.dumps(snapshot, ensure_ascii=False)
    assert secret not in payload
    assert "[REDACTED]" in payload


def test_dashboard_mission_and_api_are_read_only(client: Any, authenticated: Any) -> None:
    headers = authenticated(TEST_ORIGIN)
    snapshot = client.get("/api/v1/engineering", headers=headers)
    assert snapshot.status_code == 200
    payload = snapshot.json()
    assert payload["read_only"] is True
    assert payload["knowledge_graph"]["claims"]
    assert payload["environment_diagnosis"]["dimensions"]

    environment_answer = client.get(
        "/api/v1/engineering/answer",
        headers=headers,
        params={"q": "تشخیص محیط و مشکل داشبورد را بررسی کن"},
    )
    assert environment_answer.status_code == 200
    assert environment_answer.json()["focus"] == "environment_diagnosis"

    answer = client.get(
        "/api/v1/engineering/answer",
        headers=headers,
        params={"q": "سه ضعف واقعی معماری خودت را با مدرک پیدا کن"},
    )
    assert answer.status_code == 200
    assert answer.json()["focus"] == "weaknesses"

    created = client.post(
        "/api/v1/missions",
        headers=headers,
        json={"intent": "سه ضعف واقعی معماری خودت را با مدرک پیدا کن."},
    )
    assert created.status_code == 202
    mission_id = created.json()["mission"]["id"]
    mission = _wait_status(client, mission_id, headers)
    assert mission["status"] == "completed", mission
    assert mission["understanding"]["id"] == "self.engineering"

    messages = client.get(
        f"/api/v1/missions/{mission_id}/messages", headers=headers
    ).json()["messages"]
    assert any("فقطخواندنی" in item["content"] for item in messages)

    events = client.get(
        f"/api/v1/missions/{mission_id}/event-history", headers=headers
    ).json()["events"]
    assert not any(item["event_type"] == "tool_call" for item in events)
    assert any(item["event_type"] == "mission_completed" for item in events)


def test_environment_diagnosis_mission_is_read_only(client: Any, authenticated: Any) -> None:
    headers = authenticated(TEST_ORIGIN)
    created = client.post(
        "/api/v1/missions",
        headers=headers,
        json={"intent": "تشخیص محیط و مشکل داشبورد را بررسی کن"},
    )
    assert created.status_code == 202
    mission_id = created.json()["mission"]["id"]
    mission = _wait_status(client, mission_id, headers)
    assert mission["status"] == "completed", mission
    assert mission["understanding"]["id"] == "self.engineering"
    events = client.get(
        f"/api/v1/missions/{mission_id}/event-history", headers=headers
    ).json()["events"]
    assert not any(item["event_type"] == "tool_call" for item in events)


def test_engineering_api_requires_session(client: Any) -> None:
    assert client.get("/api/v1/engineering").status_code == 401
    assert client.get("/api/v1/engineering/answer?q=test").status_code == 401


SELF_ACCESS_QUESTIONS = (
    "آیا به ترموکس دسترسی داری؟",
    "آیا به Termux دسترسی داری؟",
    "آیا به پوشه اصلی XGPT دسترسی داری؟",
    "مسیر واقعی پروژه خودت را نشان بده.",
    "یک فایل واقعی از Core خودت را بخوان.",
    "مشکلات دسترسی خودت را بررسی کن.",
    "آیا به فایلهای پروژه خودت دسترسی داری؟",
    "پوشه اصلی XGPT کجاست؟",
    "می‌توانی سورس خودت را بخوانی؟",
    "خودت را بررسی کن و مشکلاتت را پیدا کن.",
)
TERMINAL_PROFILE_QUESTION = "پروفایل ترمینال من را بررسی کن."


def test_self_access_questions_do_not_route_to_terminal_profile() -> None:
    engine = IntentEngine()
    for text in SELF_ACCESS_QUESTIONS:
        result = engine.analyze(text)
        assert result.id == "self.access", (text, result.id)
        assert result.autonomous is True
        assert not result.actions
        assert all(step["kind"] != "action" for step in result.plan)

    terminal = engine.analyze(TERMINAL_PROFILE_QUESTION)
    assert terminal.id == "terminal.profile.audit"
    assert "terminal.profile.apply" in terminal.actions


def test_self_access_missions_report_evidence_without_terminal_profile(
    client: Any, authenticated: Any
) -> None:
    headers = authenticated(TEST_ORIGIN)
    forbidden = ("Starship", "Fastfetch", "پروفایل پیشنهادی", "اعمال پروفایل")

    for text in SELF_ACCESS_QUESTIONS[:6]:
        created = client.post(
            "/api/v1/missions", headers=headers, json={"intent": text}
        )
        assert created.status_code == 202, (text, created.text)
        mission_id = created.json()["mission"]["id"]
        mission = _wait_status(client, mission_id, headers)
        assert mission["status"] == "completed", (text, mission)
        assert mission["understanding"]["id"] == "self.access"

        messages = client.get(
            f"/api/v1/missions/{mission_id}/messages", headers=headers
        ).json()["messages"]
        report = "\n".join(item["content"] for item in messages if item["role"] == "assistant")
        assert "گزارش دسترسی واقعی XGPT" in report
        assert "تشخیص بومی Termux:" in report
        assert "دسترسی خواندن مخزن: VERIFIED" in report
        assert "هیچ تغییر فایلی" in report
        for marker in forbidden:
            assert marker not in report, (text, marker)

        events = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        ).json()["events"]
        assert not any(item["event_type"] == "tool_call" for item in events)
        assert not any("approval" in item["event_type"] for item in events)


def test_explicit_terminal_profile_request_keeps_its_workflow(app: Any) -> None:
    result = IntentEngine().analyze(TERMINAL_PROFILE_QUESTION)
    assert result.id == "terminal.profile.audit"
    assert app.state.autopilot.handles(result.to_dict()) is True

    outcome = asyncio.run(app.state.autopilot.run("terminal-profile-test", result.to_dict()))
    assert outcome.status == "completed"
    assert "محیط ترمینال" in outcome.report
    assert "بررسی شد." in outcome.report
    assert "Starship:" in outcome.report
    assert "گزارش دسترسی واقعی XGPT" not in outcome.report
    assert outcome.data.get("verified") is True


def test_terminal_optimization_does_not_suggest_a_default_profile(app: Any) -> None:
    result = IntentEngine().analyze("ترمینالم را حرفه ای کن")
    assert result.id == "terminal.profile.audit"
    assert result.entities.get("terminal_optimization_requested") is True

    outcome = asyncio.run(app.state.autopilot.run("terminal-optimization-test", result.to_dict()))
    assert outcome.status == "completed"
    assert "محیط ترمینال" in outcome.report
    assert "Starship:" in outcome.report
    assert "پروفایل پیشنهادی" not in outcome.report
    assert "cyber" not in outcome.report.lower()
    assert "pro glass" not in outcome.report.lower()
    assert outcome.data.get("preview") is None


def _seed_learning_mission(
    database: Database,
    mission_id: str,
    *,
    intent_id: str = "general.chat",
    status: str = "failed",
    reason: str | None = None,
    when: datetime | None = None,
) -> None:
    stamp = when or datetime.now(UTC)
    database.create_mission(
        {
            "id": mission_id,
            "conversation_id": mission_id,
            "title": "test",
            "intent": intent_id,
            "mode": "assistant",
            "use_memory": 0,
            "status": status,
            "language": "fa",
            "task_kind": "chat",
            "provider_id": None,
            "model_id": None,
            "result": None,
            "plan_json": None,
            "intent_json": json.dumps({"id": intent_id}, ensure_ascii=False),
            "failure_reason": reason,
            "created_at": stamp.isoformat(),
            "updated_at": stamp.isoformat(),
        }
    )


def test_learning_counts_historical_autopilot_execution_as_evidence(tmp_path: Path) -> None:
    database = Database(tmp_path / "historical-evidence.sqlite3")
    database.initialize()
    stamp = datetime.now(UTC) - timedelta(days=3)
    _seed_learning_mission(
        database,
        "native-1",
        intent_id="native_termux_access",
        status="completed",
        when=stamp,
    )
    database.add_event(
        "native-1",
        "verification_passed",
        "ok",
        {"check": "autopilot_evidence", "verified": True},
    )
    database.add_event(
        "native-1",
        "mission_completed",
        "done",
        {
            "source": "autopilot",
            "intent": "native_termux_access",
            "verified": True,
            "evidence": {
                "intent": "native_termux_access",
                "verified": True,
                "exit_code": 0,
            },
        },
    )

    learning = MissionLearningEngine(database).learn()
    assert learning["counts"]["operational_completed_without_tool_evidence"] == 0
    assert learning["outcomes"][0]["execution_evidence"] is True
    findings = SelfCriticEngine().analyze({"claims": []}, learning)
    assert not any(item["id"] == "critic:evidence-gap" for item in findings)


def test_unverified_autopilot_completion_is_still_an_evidence_gap(tmp_path: Path) -> None:
    database = Database(tmp_path / "unverified-evidence.sqlite3")
    database.initialize()
    _seed_learning_mission(
        database,
        "native-2",
        intent_id="native_termux_access",
        status="completed",
    )
    database.add_event(
        "native-2",
        "mission_completed",
        "done",
        {
            "source": "autopilot",
            "intent": "native_termux_access",
            "verified": False,
            "evidence": {"intent": "native_termux_access", "verified": False},
        },
    )

    learning = MissionLearningEngine(database).learn()
    assert learning["counts"]["operational_completed_without_tool_evidence"] == 1
    assert learning["outcomes"][0]["execution_evidence"] is False


def test_repeated_failure_severity_is_recency_aware(tmp_path: Path) -> None:
    database = Database(tmp_path / "recency.sqlite3")
    database.initialize()
    now = datetime.now(UTC)
    for index in range(3):
        _seed_learning_mission(
            database,
            f"old-{index}",
            intent_id="general.chat",
            status="failed",
            reason="provider timeout",
            when=now - timedelta(days=10 + index),
        )
    for index in range(3):
        _seed_learning_mission(
            database,
            f"new-{index}",
            intent_id="shell.execute",
            status="failed",
            reason="auth failure",
            when=now - timedelta(hours=1 + index),
        )

    learning = MissionLearningEngine(database).learn()
    patterns = {item["id"]: item for item in learning["patterns"]}
    assert patterns["repeated-failure:general.chat"]["active"] is False
    assert patterns["repeated-failure:general.chat"]["occurrences_recent"] == 0
    assert patterns["repeated-failure:shell.execute"]["active"] is True
    assert patterns["repeated-failure:shell.execute"]["occurrences_recent"] == 3
    assert learning["last_failure_at"]
    assert learning["success_after_last_failure"] is False

    findings = {item["id"]: item for item in SelfCriticEngine().analyze({"claims": []}, learning)}
    historical = findings["critic:repeated-failure:general.chat"]
    active = findings["critic:repeated-failure:shell.execute"]
    assert historical["severity"] == "low"
    assert historical["active"] is False
    assert "تاریخی" in historical["what"]
    assert active["severity"] == "high"
    assert active["active"] is True


def test_recent_failure_with_later_success_is_not_high(tmp_path: Path) -> None:
    database = Database(tmp_path / "recency-resolved.sqlite3")
    database.initialize()
    now = datetime.now(UTC)
    for index in range(3):
        _seed_learning_mission(
            database,
            f"fail-{index}",
            intent_id="general.chat",
            status="failed",
            reason="provider timeout",
            when=now - timedelta(hours=8 + index),
        )
    _seed_learning_mission(
        database,
        "success-1",
        intent_id="general.chat",
        status="completed",
        when=now - timedelta(hours=1),
    )

    learning = MissionLearningEngine(database).learn()
    pattern = {item["id"]: item for item in learning["patterns"]}[
        "repeated-failure:general.chat"
    ]
    assert pattern["active"] is True
    assert pattern["occurrences_recent"] == 3
    assert pattern["succeeded_since"] is True

    finding = {
        item["id"]: item for item in SelfCriticEngine().analyze({"claims": []}, learning)
    }["critic:repeated-failure:general.chat"]
    assert finding["severity"] == "medium"
    assert finding["active"] is True
    assert finding["succeeded_since"] is True
    assert "موفقیت ثبت شده" in finding["what"]


def test_user_cancelled_missions_do_not_raise_failure_alarms(tmp_path: Path) -> None:
    database = Database(tmp_path / "cancelled.sqlite3")
    database.initialize()
    now = datetime.now(UTC)
    for index in range(3):
        _seed_learning_mission(
            database,
            f"cancel-{index}",
            intent_id="shell.execute",
            status="cancelled",
            reason="Cancelled by user",
            when=now - timedelta(hours=1 + index),
        )
    _seed_learning_mission(
        database,
        "ok-1",
        intent_id="shell.execute",
        status="completed",
        when=now - timedelta(minutes=30),
    )

    learning = MissionLearningEngine(database).learn()
    assert learning["counts"]["cancelled"] == 3
    assert learning["counts"]["failed"] == 0
    assert learning["patterns"] == []
    assert learning["last_failure_at"] is None
    assert learning["success_after_last_failure"] is True

    findings = SelfCriticEngine().analyze({"claims": []}, learning)
    assert [item for item in findings if item["id"].startswith("critic:repeated")] == []


def test_unused_actions_finding_ignores_approval_only_actions() -> None:
    graph = {
        "claims": [
            {
                "category": "action",
                "subject": "termux.clipboard.set",
                "statement": "registered typed action; risk=low; model_callable=True",
            },
            {
                "category": "action",
                "subject": "shizuku.doze.whitelist",
                "statement": "registered typed action; risk=high; model_callable=False",
            },
        ],
        "counts": {"claims": 2},
    }
    findings = SelfCriticEngine().analyze(graph, {"tools": {}, "patterns": []})
    unused = [item for item in findings if item["id"] == "critic:unused-actions"]
    assert unused, findings
    finding = unused[0]
    assert finding["severity"] == "low"
    assert any("termux.clipboard.set" in item for item in finding["evidence"])
    assert not any("shizuku.doze.whitelist" in item for item in finding["evidence"])
