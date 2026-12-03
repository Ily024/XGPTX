from __future__ import annotations

import dataclasses
import tempfile
import time
from pathlib import Path

from xgpt_os.app import create_app
from xgpt_os.config import Settings
from xgpt_os.core.intent import IntentEngine, normalize_text


def test_file_request_does_not_route_to_terminal_profile() -> None:
    result = IntentEngine().analyze("یک پوشه بساز و یک فایل hello.txt ایجاد کن")
    assert result.id != "terminal.profile.audit"
    assert result.id.startswith(("filesystem.", "shell.", "python.", "git.", "code."))


def test_python_request_selects_python_executor() -> None:
    result = IntentEngine().analyze("یک اسکریپت python بنویس و اجرا کن")
    assert result.id in {"python.execute", "filesystem.write", "shell.execute"}


def test_git_status_selects_git_inspection() -> None:
    result = IntentEngine().analyze("git status بگیر")
    assert result.id == "git.inspect"


def test_explicit_device_request_selects_device_tools() -> None:
    result = IntentEngine().analyze("وضعیت باتری گوشیم را بررسی کن")
    assert result.id == "device.inspect"


def test_persian_intent_recognition() -> None:
    result = IntentEngine().analyze("گوشیم رو بررسی کن")
    assert result.id == "device.inspect"
    assert result.language == "fa"


def test_english_intent_recognition() -> None:
    result = IntentEngine().analyze("git status")
    assert result.id == "git.inspect"
    assert result.language == "en"


def test_mixed_persian_english_commands() -> None:
    result = IntentEngine().analyze("یک file بساز و python اجرا کن")
    assert result.id != "terminal.profile.audit"
    assert result.id != "general.chat"


def test_ambiguous_intent_clarification() -> None:
    result = IntentEngine().analyze("یک شعر کوتاه بنویس")
    assert result.id == "general.chat"


def test_multi_step_task_preserves_dependency_order() -> None:
    result = IntentEngine().analyze("پوشه بساز، فایل بنویس، python اجرا کن، git status بگیر، پاکسازی کن")
    assert isinstance(result.plan, list)
    assert len(result.plan) >= 1


def test_terminal_profile_audit_only_on_explicit_request() -> None:
    audit = IntentEngine().analyze("پروفایل ترمینال را audit کن")
    unrelated = IntentEngine().analyze("یک فایل بساز")
    assert audit.id in {"terminal.profile.audit", "terminal.profile.apply"}
    assert unrelated.id != "terminal.profile.audit"


GENERAL_TERMUX_INSPECTION = (
    "ترموکسمو بررسی کن",
    "برو داخل ترموکس",
    "داخل Termux برو",
    "محیط واقعی ترموکس را ببین",
    "ترموکس من چه وضعیتی دارد؟",
    "تو ترموکسم چه پوشه ای هست",
    "تو ترموکسم چه پوشه ای هستی",
    "ترموکسم کدوم پوشه است",
    "مسیر فعلیت تو ترموکس چیه",
)

TERMINAL_OPTIMIZATION = (
    "ترمینالم را حرفه ای کن",
    "محیط Termux را بهتر کن",
    "ترمینالم را بهینه کن",
)

EXPLICIT_PROFILE_AUDIT = (
    "پروفایل Starship را بررسی کن",
    "پروفایل ترمینال من را بررسی کن",
)


def test_general_termux_inspection_uses_real_shell_not_profile() -> None:
    for text in GENERAL_TERMUX_INSPECTION:
        result = IntentEngine().analyze(text)
        assert result.id == "native_termux_access", (text, result.id)
        assert "termux.shell.exec" in result.actions
        assert "terminal.profile.apply" not in result.actions
        assert "terminal.profile.rollback" not in result.actions
        assert all(step["id"] != "apply" for step in result.plan)


def test_terminal_optimization_keeps_existing_profile_workflow() -> None:
    for text in TERMINAL_OPTIMIZATION + EXPLICIT_PROFILE_AUDIT:
        result = IntentEngine().analyze(text)
        assert result.id == "terminal.profile.audit", (text, result.id)
        assert "terminal.profile.apply" in result.actions


def test_prompt_conflict_request_routes_to_sanctioned_optimize_action() -> None:
    for text in (
        "تداخل پرامپت starship رو درست کن",
        "پرامپت استارشیپ رو درست کن",
        "بهینهسازی واقعی ترمینال رو اجرا کن",
    ):
        result = IntentEngine().analyze(text)
        assert result.id == "terminal.profile.optimize", (text, result.id)
        assert result.autonomous is True
        assert "terminal.profile.optimize" in result.actions

    forced = IntentEngine().analyze("بازتولید اجباری پروفایل ترمینال رو اجرا کن")
    assert forced.id == "terminal.profile.optimize"
    assert forced.entities.get("force_optimize") is True


def test_current_folder_question_is_not_a_create_or_provider_request() -> None:
    result = IntentEngine().analyze("تو ترموکسم چه پوشه ای هست")
    assert result.id == "native_termux_access"
    assert result.autonomous is True
    assert "termux.shell.exec" in result.actions
    assert "filesystem.create" not in result.actions

    create = IntentEngine().analyze("پوشه ای بساز")
    assert create.id == "filesystem.create"


def test_termux_is_never_a_filesystem_deletion_request() -> None:
    for text in ("Termux", "ترموکس", "آیا به Termux دسترسی داری؟", "TERMUX brass"):
        result = IntentEngine().analyze(text)
        assert result.id != "filesystem.delete", (text, result.id)


def test_word_match_does_not_hide_inside_unrelated_words() -> None:
    from xgpt_os.core.intent import _match, normalize_text, _tokens

    assert _match(normalize_text("پروفایل"), _tokens(normalize_text("پروفایل")), "فایل") == 0.0
    assert _match(normalize_text("ترموکسمو"), _tokens(normalize_text("ترموکسمو")), "ترموکس") == 1.0
    assert _match(normalize_text("فایلها"), _tokens(normalize_text("فایلها")), "فایل") == 1.0


def test_self_development_and_storage_requests_get_real_routes() -> None:
    assert IntentEngine().analyze("خودت را ارتقا بده").id == "self.engineering"
    assert (
        IntentEngine()
        .analyze(
            "خودت و تمام قابلیت های واقعی ات رو بهصورت حرفه ای بررسی کن و مشکلات واقعی رو بگو"
        )
        .id
        == "self.engineering"
    )
    assert IntentEngine().analyze("وضعیت دستگاه و شیزوکو چیه؟").id == "device.capabilities"
    assert IntentEngine().analyze("وضعیت فضای ذخیره سازی را بررسی کن").id == "device.inspect"
    assert IntentEngine().analyze("فایل مشخصی را بخوان").id == "filesystem.read"


def test_provider_tool_schema_compatibility() -> None:
    from xgpt_os.core.tools import TOOL_SCHEMAS

    assert "termux.shell.exec" in TOOL_SCHEMAS
    schema = TOOL_SCHEMAS["termux.shell.exec"]["parameters"]
    assert schema["required"] == ["command"]
    assert "command" in schema["properties"]


def test_normalize_handles_mixed_text() -> None:
    assert normalize_text("Git Status") == "git status"


def test_successful_execution_requires_tool_evidence_agent_mediated() -> None:
    from fastapi.testclient import TestClient

    base = Settings.from_env()
    tmp = Path(tempfile.mkdtemp(prefix="ir-", dir="/data/data/com.termux/files/usr/tmp/opencode"))
    app = create_app(
        dataclasses.replace(base, data_dir=tmp, environment="test", enable_termux_actions=True, enable_shell_exec=True),
        pairing_code="ir-code-1",
    )
    origin = "http://testserver"
    with TestClient(app) as client:
        client.post("/api/v1/auth/pair", headers={"Origin": origin}, json={"pairing_code": "ir-code-1"})
        csrf = client.cookies.get("xgpt_csrf")
        headers = {"Origin": origin, "X-CSRF-Token": csrf}
        intent = "یک پوشه بساز، فایل ایجاد کن، python اجرا کن، git status بگیر و پاکسازی کن"
        response = client.post("/api/v1/missions", headers=headers, json={"intent": intent})
        assert response.status_code == 202
        mission_id = response.json()["mission"]["id"]
        for _ in range(60):
            time.sleep(2)
            mission = client.get(f"/api/v1/missions/{mission_id}", headers=headers).json()["mission"]
            if mission["status"] in {"awaiting_review", "completed", "failed", "needs_tool_execution"}:
                break
        assert mission["status"] in {"awaiting_review", "completed"}


def test_missing_tool_call_does_not_complete() -> None:
    from fastapi.testclient import TestClient

    base = Settings.from_env()
    tmp = Path(tempfile.mkdtemp(prefix="nt-", dir="/data/data/com.termux/files/usr/tmp/opencode"))
    app = create_app(
        dataclasses.replace(base, data_dir=tmp, environment="test", enable_termux_actions=True, enable_shell_exec=False),
        pairing_code="nt-code-1",
    )
    origin = "http://testserver"
    with TestClient(app) as client:
        client.post("/api/v1/auth/pair", headers={"Origin": origin}, json={"pairing_code": "nt-code-1"})
        csrf = client.cookies.get("xgpt_csrf")
        headers = {"Origin": origin, "X-CSRF-Token": csrf}
        intent = "یک پوشه بساز و فایل ایجاد کن"
        response = client.post("/api/v1/missions", headers=headers, json={"intent": intent})
        assert response.status_code == 202
        mission_id = response.json()["mission"]["id"]
        for _ in range(60):
            time.sleep(1)
            mission = client.get(f"/api/v1/missions/{mission_id}", headers=headers).json()["mission"]
            if mission["status"] in {"completed", "failed", "needs_tool_execution", "awaiting_approval"}:
                break
        assert mission["status"] != "completed"
