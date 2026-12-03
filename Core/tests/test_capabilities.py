from __future__ import annotations

from pathlib import Path
from typing import Any

from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.termux import TermuxAPIAdapter


def test_capability_registry_never_defaults_native_features_to_available(tmp_path: Path) -> None:
    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    records = {item["id"]: item for item in registry.list()}
    assert records["android.shizuku"]["state"] == "UNKNOWN"
    assert records["android.accessibility"]["state"] == "UNKNOWN"
    assert records["android.companion"]["state"] == "UNKNOWN"

    record, detail = registry.check("android.shizuku")
    assert record is not None
    assert record["state"] == "DISCONNECTED"
    assert detail is None
    assert "native companion" in record["failure_reason"]


def test_termux_battery_probe_fails_closed_outside_termux(monkeypatch: Any) -> None:
    monkeypatch.delenv("TERMUX_VERSION", raising=False)
    monkeypatch.delenv("TERMUX_APP_PID", raising=False)
    monkeypatch.delenv("PREFIX", raising=False)
    result = TermuxAPIAdapter().probe_battery()
    assert result.state == "DISCONNECTED"
    assert result.successful is False
    assert result.detail is None


def test_termux_battery_probe_runs_only_fixed_command_inside_prefix(
    monkeypatch: Any, tmp_path: Path
) -> None:
    prefix = tmp_path / "termux"
    binary_dir = prefix / "bin"
    binary_dir.mkdir(parents=True)
    command = binary_dir / "termux-battery-status"
    script = """#!/bin/sh
printf '%s' '{"percentage":88,"status":"DISCHARGING","plugged":"UNPLUGGED"}'
"""
    command.write_text(script, encoding="utf-8")
    command.chmod(0o700)
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setenv("PATH", str(binary_dir))
    monkeypatch.setenv("UNRELATED_SECRET", "must-not-be-forwarded")

    result = TermuxAPIAdapter().probe_battery()
    assert result.state == "AVAILABLE"
    assert result.permission_state == "GRANTED"
    assert result.detail == {
        "percentage": 88,
        "status": "DISCHARGING",
        "plugged": "UNPLUGGED",
    }


def test_termux_command_outside_prefix_is_not_executed(monkeypatch: Any, tmp_path: Path) -> None:
    prefix = tmp_path / "termux"
    outside = tmp_path / "outside"
    prefix.mkdir()
    outside.mkdir()
    command = outside / "termux-battery-status"
    command.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    command.chmod(0o700)
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setenv("PATH", str(outside))

    result = TermuxAPIAdapter().probe_battery()
    assert result.state == "UNSUPPORTED"
    assert result.successful is False


def test_termux_api_response_is_validated_and_bounded(monkeypatch: Any, tmp_path: Path) -> None:
    prefix = tmp_path / "termux"
    binary_dir = prefix / "bin"
    binary_dir.mkdir(parents=True)
    command = binary_dir / "termux-battery-status"
    command.write_text(
        '#!/bin/sh\nprintf \'%s\' \'{"percentage":999,"status":"x","plugged":"y"}\'\n',
        encoding="utf-8",
    )
    command.chmod(0o700)
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setenv("PATH", str(binary_dir))

    result = TermuxAPIAdapter().probe_battery()
    assert result.detail is not None
    assert result.detail["percentage"] == 100
    assert len(result.detail["status"]) <= 32
    assert len(result.detail["plugged"]) <= 32
