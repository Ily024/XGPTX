from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

from xgpt_os.core.intent import IntentEngine
from xgpt_os.device.registry import SAFE_INSPECTION_CAPABILITIES, CapabilityRegistry
from xgpt_os.device.termux import ProbeResult, TermuxAPIAdapter

_FIELDS = {
    "capability_id",
    "provider",
    "environment",
    "runtime_environment",
    "availability",
    "permission_status",
    "last_verified_at",
    "evidence",
    "error",
    "supported_actions",
    "risk_level",
}


def _result(
    capability_id: str,
    state: str,
    *,
    detail: dict[str, Any] | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        "capability": {
            "id": capability_id,
            "name": capability_id,
            "state": state,
            "permission_state": "GRANTED" if state == "AVAILABLE" else "DENIED",
            "failure_reason": reason,
        },
        "detail": detail,
    }


def test_capability_model_exposes_exact_contract_with_five_states(app: Any) -> None:
    registry: CapabilityRegistry = app.state.capability_registry

    described = app.state.orchestrator.describe_capabilities()

    assert described
    assert all(set(item) >= _FIELDS for item in described)
    assert {item["availability"] for item in described} <= CapabilityRegistry.AVAILABILITY_STATES
    assert {"Android System / Termux:API", "Android System / Shizuku"} <= {
        item["environment"] for item in described
    }
    battery = next(item for item in described if item["capability_id"] == "termux_api.battery.read")
    assert battery["risk_level"] == "LOW"
    assert "read battery status" in battery["supported_actions"]
    assert registry.describe("does.not.exist") is None


def test_plan_is_explanation_only_and_never_executes(app: Any) -> None:
    orchestrator = app.state.orchestrator

    inspect = orchestrator.plan("گوشیم رو بررسی کن")
    terminal = orchestrator.plan("ترمینالمو حرفه‌ایتر کن")

    assert inspect.intent_id == "device.inspect"
    assert inspect.requires_approval is False
    assert all(step["kind"] != "action" for step in inspect.steps)
    assert inspect.capabilities
    assert all(item.availability in CapabilityRegistry.AVAILABILITY_STATES for item in inspect.capabilities)
    assert terminal.requires_approval is True
    assert terminal.risk_level in {"LOW", "MEDIUM", "HIGH"}


def test_inspection_report_is_grounded_in_probe_evidence(app: Any) -> None:
    orchestrator = app.state.orchestrator
    results = [
        _result("termux.runtime", "AVAILABLE", detail={"environment": "NATIVE_TERMUX"}),
        _result(
            "termux_api.battery.read",
            "BLOCKED_BY_SYSTEM",
            detail={
                "percentage": 64,
                "transport": "shizuku",
                "primary_transport": "termux-api",
                "primary_failure": "socket blocked",
            },
            reason="پل Termux:API پاسخ نداد",
        ),
        _result("termux_api.camera.info", "AVAILABLE", detail={"camera_count": 2}),
    ]

    report = orchestrator.inspection_report(results)

    assert "باتری" in report
    assert "محیط اجرا: Termux بومی" in report
    assert "محیط اجرا: termux" not in report
    assert "دوربین: 2" in report
    assert "termux_api." not in report
    assert "64" in report
    assert orchestrator.verify_device_check(results) is True


def test_inspection_report_states_bridge_environment_and_uid(app: Any) -> None:
    report = app.state.orchestrator.inspection_report(
        [
            _result(
                "termux.shizuku",
                "AVAILABLE",
                detail={
                    "environment": "UBUNTU_PROOT",
                    "uid": "uid=2000(shell)",
                    "bridge": "rish",
                },
            )
        ]
    )

    assert "UBUNTU_PROOT" in report
    assert "NATIVE_TERMUX" not in report
    assert "uid=2000(shell)" in report


def test_conversational_inspection_never_touches_private_endpoints(
    app: Any, monkeypatch: Any
) -> None:
    registry: CapabilityRegistry = app.state.capability_registry
    seen: list[str] = []

    def fake_check(capability_id: str, *, fresh: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
        seen.append(capability_id)
        return (
            _result(capability_id, "AVAILABLE", detail={"environment": "termux"})["capability"],
            {"environment": "termux"},
        )

    monkeypatch.setattr(registry, "check", fake_check)
    results = registry.check_inspection()

    assert len(results) == len(SAFE_INSPECTION_CAPABILITIES)
    assert set(seen) == set(SAFE_INSPECTION_CAPABILITIES)
    for private in (
        "termux_api.location.read",
        "termux_api.camera.info",
        "termux_api.notifications.read",
        "termux_api.clipboard",
        "termux_api.telephony.read",
    ):
        assert private not in seen


def test_empty_or_unevidenced_checks_are_never_marked_verified(app: Any) -> None:
    orchestrator = app.state.orchestrator

    assert orchestrator.verify_device_check([]) is False
    assert orchestrator.verify_device_check(
        [_result("termux_api.battery.read", "AVAILABLE", detail=None)]
    ) is False
    assert orchestrator.verify_device_check(
        [_result("termux_api.battery.read", "BLOCKED_BY_SYSTEM", reason=None)]
    ) is False


def test_new_termux_api_probes_are_individual_and_store_no_private_payload(
    monkeypatch: Any,
) -> None:
    adapter = TermuxAPIAdapter()
    payloads = {
        adapter.LOCATION_COMMAND: {"latitude": 35.7, "longitude": 51.4, "accuracy": 20},
        adapter.CAMERA_COMMAND: [{"id": 0}, {"id": 1}],
        adapter.SENSOR_COMMAND: {"sensors": [{"name": "accelerometer"}]},
        adapter.NOTIFICATION_LIST_COMMAND: [{"title": "private message"}],
    }

    def fake_run(
        _self: Any,
        binary_name: str,
        args: list[str] | None = None,
        **_: Any,
    ) -> tuple[subprocess.CompletedProcess[str] | None, ProbeResult | None]:
        return (
            subprocess.CompletedProcess(
                args=[binary_name, *(args or [])],
                returncode=0,
                stdout=json.dumps(payloads[binary_name]),
                stderr="",
            ),
            None,
        )

    monkeypatch.setattr(TermuxAPIAdapter, "_run_api_probe", fake_run)

    location = adapter.probe_location()
    camera = adapter.probe_camera()
    sensors = adapter.probe_sensors()
    notifications = adapter.probe_notifications()

    assert location.successful and location.detail is not None
    assert "latitude" not in location.detail and "longitude" not in location.detail
    assert location.detail["location_provider"] == "network"
    assert camera.detail == {"camera_available": True, "camera_count": 2}
    assert sensors.detail == {"sensor_count": 1}
    assert notifications.detail == {"notification_count": 1}
    assert "private message" not in json.dumps(notifications.detail)


def test_api_exposes_assistant_layer_without_executing_actions(
    client: Any, authenticated: Any, monkeypatch: Any
) -> None:
    headers = authenticated()
    model = client.get("/api/v1/assistant/capability-model", headers=headers)
    assert model.status_code == 200
    assert set(model.json()["states"]) == set(CapabilityRegistry.AVAILABILITY_STATES)

    plan = client.post(
        "/api/v1/assistant/plan",
        headers=headers,
        json={"text": "گوشیم رو بررسی کن"},
    )
    assert plan.status_code == 200
    assert plan.json()["executed"] is False
    assert plan.json()["plan"]["intent_id"] == "device.inspect"

    registry = client.app.state.capability_registry
    monkeypatch.setattr(
        registry,
        "check_inspection",
        lambda: [_result("termux.runtime", "AVAILABLE", detail={"environment": "termux"})],
    )
    inspected = client.post("/api/v1/assistant/inspect", headers=headers)
    assert inspected.status_code == 200
    assert inspected.json()["verified"] is True
    assert "محیط اجرا" in inspected.json()["report"]

    assert client.post("/api/v1/assistant/plan", json={"text": "سلام"}).status_code in {401, 403}


def test_plain_phone_check_reaches_the_autopilot_without_a_shell_command(
    app: Any, monkeypatch: Any
) -> None:
    intent = IntentEngine().analyze("گوشیم رو بررسی کن").to_dict()
    assert app.state.autopilot.handles(intent) is True

    monkeypatch.setattr(
        app.state.capability_registry,
        "check_inspection",
        lambda: [
            _result(
                "termux_api.battery.read",
                "AVAILABLE",
                detail={"percentage": 72, "status": "DISCHARGING"},
            )
        ],
    )
    outcome = asyncio.run(app.state.autopilot.run("mission-1", intent))

    assert outcome.status == "completed"
    assert "باتری: 72٪" in outcome.report
    assert outcome.data["verified"] is True
    assert "termux_api.battery.read" not in outcome.report


def test_location_probe_uses_supported_termux_cli_flags(monkeypatch: Any) -> None:
    """`termux-location` has no `-o`; a bad flag made the capability permanently
    DEGRADED even though the endpoint worked (measured on device)."""

    adapter = TermuxAPIAdapter()
    seen: dict[str, Any] = {}

    def fake_run(_self: Any, binary_name: str, args: list[str] | None = None, **_: Any):
        seen["binary"] = binary_name
        seen["args"] = list(args or [])
        return (
            subprocess.CompletedProcess(
                args=[binary_name, *(args or [])],
                returncode=0,
                stdout=json.dumps({"latitude": 1.0, "longitude": 2.0}),
                stderr="",
            ),
            None,
        )

    monkeypatch.setattr(TermuxAPIAdapter, "_run_api_probe", fake_run)
    result = adapter.probe_location()

    assert seen["binary"] == "termux-location"
    assert "-o" not in seen["args"]
    assert seen["args"] == ["-p", "network", "-r", "once"]
    assert result.successful
