from __future__ import annotations

from xgpt_os.core.intent import IntentContext, IntentEngine, normalize_text


def test_normalize_persian_letters_and_zwnj() -> None:
    assert normalize_text("ترمینال‌مو حرفه‌اي") == "ترمینال مو حرفه ای"
    assert normalize_text("مشكل") == "مشکل"


def test_terminal_request_is_autonomous_and_names_real_action() -> None:
    result = IntentEngine().analyze("ترمینالمو حرفه‌ای‌تر کن، قشنگ دیده بشه")
    assert result.id == "terminal.profile.audit"
    assert result.autonomous is True
    assert result.confidence >= 0.8
    assert "terminal.profile.apply" in result.actions
    assert any(step["kind"] == "action" for step in result.plan)


def test_device_diagnosis_matches_persian_problem_statement() -> None:
    result = IntentEngine().analyze("چرا گوشیم درست به XGPT وصل نیست؟")
    assert result.id == "device.diagnose"
    assert result.autonomous is True


def test_plain_persian_phone_check_runs_a_real_read_only_plan() -> None:
    result = IntentEngine().analyze("گوشیم رو بررسی کن")

    assert result.id == "device.inspect"
    assert result.autonomous is True
    assert not result.actions
    assert all(step["kind"] != "action" for step in result.plan)
    capability_ids = {
        capability
        for step in result.plan
        for capability in step["capabilities"]
    }
    assert {"termux.runtime", "termux_api.battery.read", "termux.shizuku"} <= capability_ids
    assert all(
        capability.startswith(("termux.", "shizuku.", "termux_api."))
        for capability in capability_ids
    )


def test_status_question_is_not_mistaken_for_a_device_change() -> None:
    inspect = IntentEngine().analyze("چعیبی باتری من چقدره؟")
    optimize = IntentEngine().analyze("بهینه باتری گوشیم")

    assert inspect.id == "device.inspect"
    assert not inspect.actions
    assert optimize.id == "device.optimize"
    assert "shizuku.doze.whitelist" in optimize.actions


def test_typo_tolerance_is_bounded() -> None:
    engine = IntentEngine()
    assert engine.analyze("وضعیت شیزوکو چطوره؟").id == "device.capabilities"
    # A completely unrelated sentence must not be forced into a device intent.
    assert engine.analyze("یک شعر کوتاه بنویس").id == "general.chat"


def test_follow_up_uses_recent_context() -> None:
    engine = IntentEngine()
    result = engine.analyze("اعمال کن", IntentContext(last_intent="terminal.profile.audit"))
    assert result.id == "terminal.profile.audit"
    assert result.context_used is True
    assert result.entities.get("repair_requested") is True


def test_fix_request_after_inspection_switches_to_diagnosis() -> None:
    engine = IntentEngine()
    result = engine.analyze("درستش کن", IntentContext(last_intent="device.inspect"))
    assert result.id == "device.diagnose"
    assert result.context_used is True
    assert result.entities.get("repair_requested") is True


def test_small_talk_does_not_inherit_previous_action() -> None:
    engine = IntentEngine()
    context = IntentContext(last_intent="terminal.profile.audit")
    for text in ("چطوری", "حالت چژوره", "سلام خوبی"):
        result = engine.analyze(text, context)
        assert result.id == "general.chat", text
        assert result.context_used is False


def test_vague_praise_is_not_a_terminal_command() -> None:
    engine = IntentEngine()
    # "professional" alone must not trigger a real terminal profile change.
    assert engine.analyze("داشبوردمو حرفه ای تر کن").id == "general.chat"
    assert engine.analyze("چند قابلیت حرفه ای پیشنهاد بده").id == "general.chat"


def test_explicit_follow_up_still_inherits() -> None:
    engine = IntentEngine()
    context = IntentContext(last_intent="terminal.profile.audit")
    for text in ("ادامه بده", "اعمال کن"):
        result = engine.analyze(text, context)
        assert result.id == "terminal.profile.audit", text
        assert result.context_used is True


def test_entities_are_extracted_from_real_text() -> None:
    result = IntentEngine().analyze(
        "پروفایل cyber را برای shizuku.doze.whitelist بررسی کن و 50 درصد بهترش کن"
    )
    assert "cyber" in result.entities.get("profiles", [])
    assert "shizuku.doze.whitelist" in result.entities.get("capabilities", [])
    assert result.entities.get("percentages") == [50]


def test_engine_never_invents_unknown_capabilities() -> None:
    result = IntentEngine().analyze("قابلیت‌های دستگاه را نشان بده")
    assert result.id == "device.capabilities"
    for step in result.plan:
        for capability in step["capabilities"]:
            assert capability.startswith(("termux.", "shizuku.", "termux_api."))


def test_result_is_json_safe() -> None:
    payload = IntentEngine().analyze("پروژه را بررسی کن").to_dict()
    assert payload["language"] == "fa"
    assert isinstance(payload["confidence"], float)
    assert isinstance(payload["plan"], list)
