from __future__ import annotations

from typing import Any

import pytest

from xgpt_os.device.shizuku import RishResult, ShizukuRishAdapter


def test_shizuku_probe_fails_closed_when_rish_is_missing(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(adapter, "rish_path", lambda: None)
    result = adapter.probe()
    assert result.state == "NOT_INSTALLED"
    assert result.successful is False
    assert result.detail is None


def test_shizuku_probe_reports_the_android_shell_uid(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            0, "uid=2000(shell) gid=2000(shell) groups=2000(shell)", ""
        ),
    )
    result = adapter.probe()
    assert result.state == "AVAILABLE"
    assert result.successful is True
    assert (result.detail or {}).get("uid") == "uid=2000(shell)"


def test_shizuku_probe_explains_a_disconnected_service(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(1, "", "Shizuku service is not running"),
    )
    result = adapter.probe()
    assert result.state == "DISCONNECTED"
    assert result.successful is False
    # The owner must get the exact step, not an English system string.
    assert "Shizuku" in (result.failure_reason or "")
    assert "Start" in (result.failure_reason or "")
    assert (result.detail or {}).get("remediation") == "shizuku_server"
    assert (result.detail or {}).get("raw") == "Shizuku service is not running"


def test_shizuku_probe_classifies_a_doze_blocked_connection(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            1,
            "",
            "Request timeout. The connection ... may be blocked ... disable all battery optimization",
        ),
    )
    result = adapter.probe()
    assert result.state == "BLOCKED_BY_SYSTEM"
    assert result.successful is False
    assert (result.detail or {}).get("remediation") == "shizuku_server_or_battery"


def test_shizuku_whitelist_is_idempotent_and_fixed(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    commands: list[str] = []

    def fake_run(command: str, *, timeout: float = 12.0) -> RishResult:
        commands.append(command)
        if command == "cmd deviceidle whitelist":
            # The verification re-read proves the allowlist actually changed.
            return RishResult(
                0,
                "com.termux,com.termux.api,moe.shizuku.privileged.api,com.xgpt.os",
                "",
            )
        return RishResult(0, "", "")

    monkeypatch.setattr(adapter, "_run", fake_run)
    outcome = adapter.whitelist_packages()
    assert outcome["ok"] is True
    assert outcome["verified"] is True
    assert commands == [
        "cmd deviceidle whitelist +com.termux",
        "cmd deviceidle whitelist +com.termux.api",
        "cmd deviceidle whitelist +moe.shizuku.privileged.api",
        "cmd deviceidle whitelist +com.xgpt.os",
        "cmd deviceidle whitelist",
    ]


def test_shizuku_whitelist_fails_when_verification_still_missing(
    monkeypatch: Any,
) -> None:
    """Exit code 0 alone is not success: a silent rejection must not pass."""

    adapter = ShizukuRishAdapter(rish_path="/bin/true")

    def fake_run(command: str, *, timeout: float = 12.0) -> RishResult:
        if command == "cmd deviceidle whitelist":
            # Only one of three packages is actually exempt after the writes.
            return RishResult(0, "com.termux", "")
        return RishResult(0, "", "")

    monkeypatch.setattr(adapter, "_run", fake_run)
    outcome = adapter.whitelist_packages()
    assert outcome["ok"] is False
    assert outcome["verified"] is False
    assert outcome["missing_after"] == [
        "com.termux.api",
        "moe.shizuku.privileged.api",
        "com.xgpt.os",
    ]
    assert outcome["reason"]


def test_shizuku_readonly_battery_probe_parses_fixed_dumpsys(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    commands: list[str] = []

    def fake_run(command: str, *, timeout: float = 12.0) -> RishResult:
        commands.append(command)
        return RishResult(
            0,
            "Current Battery Service state:\n"
            "  AC powered: true\n"
            "  USB powered: false\n"
            "  status: 2\n"
            "  health: 2\n"
            "  level: 35\n"
            "  scale: 100\n"
            "  temperature: 371\n",
            "",
        )

    monkeypatch.setattr(adapter, "_run", fake_run)
    result = adapter.probe_readonly("termux_api.battery.read")
    assert commands == ["dumpsys battery"]
    assert result is not None
    assert result.state == "AVAILABLE"
    assert result.detail is not None
    assert result.detail["percentage"] == 35
    assert result.detail["plugged"] == "AC"
    assert result.detail["status"] == "CHARGING"
    assert result.detail["health"] == "GOOD"
    assert result.detail["temperature_c"] == 37.1


def test_shizuku_readonly_wifi_treats_disabled_as_a_successful_read(
    monkeypatch: Any,
) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            0, "Wifi is disabled\nWifi scanning is always available\n", ""
        ),
    )
    result = adapter.probe_readonly("termux_api.wifi.read")
    assert result is not None
    assert result.successful is True
    assert result.detail is not None
    assert result.detail["enabled"] is False
    assert result.detail["supplicant_state"] == "DISABLED"


def test_shizuku_readonly_volume_parses_the_music_stream(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            0,
            "[V] will get volume\n"
            "[V] will control stream=3 (STREAM_MUSIC)\n"
            "[V] volume is 7 in range [0..30]\n",
            "",
        ),
    )
    result = adapter.probe_readonly("termux_api.audio.read")
    assert result is not None
    assert result.successful is True
    assert result.detail is not None
    assert result.detail["streams"] == [
        {"stream": "STREAM_MUSIC", "volume": 7, "max_volume": 30}
    ]


def test_shizuku_readonly_telephony_never_leaks_identifiers(monkeypatch: Any) -> None:
    import json

    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            0,
            "mCallState=0\n"
            "mCallIncomingNumber=+989120000000\n"
            "mServiceState={mVoiceRegState=0(IN_SERVICE), mDataRegState=0(IN_SERVICE), "
            "mOperatorAlphaLong=MCI, getRilDataRadioTechnology=14(LTE), "
            "roamingType=NOT_ROAMING, rsrp=-61}\n"
            "mCellIdentity=CellIdentityLte:{ mAlphaLong=MCI }\n"
            "mIccId=8998000000000000000\n",
            "",
        ),
    )
    result = adapter.probe_readonly("termux_api.telephony.read")
    assert result is not None
    assert result.successful is True
    assert result.detail is not None
    assert result.detail["network_operator_name"] == "MCI"
    assert result.detail["network_type"] == "LTE"
    assert result.detail["voice_registration"] == "IN_SERVICE"
    assert result.detail["roaming"] is False
    serialized = json.dumps(result.detail)
    assert "989120000000" not in serialized
    assert "8998000000000000000" not in serialized


def test_shizuku_readonly_timeout_is_reported_as_system_blocked(monkeypatch: Any) -> None:
    import subprocess

    adapter = ShizukuRishAdapter(rish_path="/bin/true")

    def timeout_run(_command: str, *, timeout: float = 12.0) -> RishResult:
        raise subprocess.TimeoutExpired(cmd="rish", timeout=timeout)

    monkeypatch.setattr(adapter, "_run", timeout_run)
    result = adapter.probe_readonly("termux_api.battery.read")
    assert result is not None
    assert result.state == "BLOCKED_BY_SYSTEM"
    assert (result.detail or {}).get("remediation") == "shizuku_server_or_battery"


def test_shizuku_readonly_returns_none_for_unsupported_capabilities() -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    assert adapter.probe_readonly("termux_api.clipboard") is None


def test_shizuku_open_url_is_shell_quoted_and_rejects_unsafe_schemes(
    monkeypatch: Any,
) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    commands: list[str] = []

    def fake_run(command: str, *, timeout: float = 12.0) -> RishResult:
        commands.append(command)
        return RishResult(0, "Starting: Intent", "")

    monkeypatch.setattr(adapter, "_run", fake_run)
    url = "http://127.0.0.1:41813/#handoff=abc;touch /tmp/pwned"
    assert adapter.open_url(url) is True
    assert commands
    assert "am start -a android.intent.action.VIEW -d " in commands[0]
    assert "touch /tmp/pwned" in commands[0]
    assert "'" in commands[0]  # shlex.quote wrapped the URL

    with pytest.raises(ValueError):
        adapter.open_url("javascript:alert(1)")
    with pytest.raises(ValueError):
        adapter.open_url("http://127.0.0.1:1/\nmalicious")


def test_shizuku_device_info_reads_fixed_getprop_values(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    commands: list[str] = []

    def fake_run(command: str, *, timeout: float = 12.0) -> RishResult:
        commands.append(command)
        return RishResult(
            0,
            "[ro.product.manufacturer]: [Xiaomi]\n"
            "[ro.product.model]: [2412DPC0AG]\n"
            "[ro.build.version.release]: [16]\n"
            "[ro.build.version.sdk]: [36]\n",
            "",
        )

    monkeypatch.setattr(adapter, "_run", fake_run)
    result = adapter.probe_device_info()
    assert result.state == "AVAILABLE"
    assert result.detail == {
        "manufacturer": "Xiaomi",
        "model": "2412DPC0AG",
        "android_version": "16",
        "sdk": "36",
        "bridge": "rish",
    }
    assert commands == ["getprop"]


def test_shizuku_doze_probe_reports_missing_packages_without_pretending(
    monkeypatch: Any,
) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            0,
            "system-excidle,com.termux,10329\n"
            "system-excidle,com.termux.api,10330\n",
            "",
        ),
    )
    result = adapter.probe_doze_whitelist()
    assert result.state == "PERMISSION_REQUIRED"
    assert result.successful is False
    assert result.detail is not None
    assert result.detail["packages"]["com.termux"] is True
    assert result.detail["packages"]["com.termux.api"] is True
    assert result.detail["missing"] == [
        "moe.shizuku.privileged.api",
        "com.xgpt.os",
    ]
    assert "moe.shizuku.privileged.api" in (result.failure_reason or "")


def test_shizuku_doze_probe_is_available_when_all_packages_are_exempt(
    monkeypatch: Any,
) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            0,
            "com.termux,10329\n"
            "com.termux.api,10330\n"
            "moe.shizuku.privileged.api,10331\n"
            "com.xgpt.os,10332\n",
            "",
        ),
    )
    result = adapter.probe_doze_whitelist()
    assert result.state == "AVAILABLE"
    assert result.successful is True
    assert result.detail is not None
    assert result.detail["missing"] == []


def test_shizuku_screen_state_parses_fixed_dumpsys_power(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(
            0,
            "  mWakefulness=Awake\n"
            "  mHalInteractiveModeEnabled=true\n",
            "",
        ),
    )
    result = adapter.probe_screen_state()
    assert result.state == "AVAILABLE"
    assert result.detail is not None
    assert result.detail["wakefulness"] == "Awake"
    assert result.detail["interactive"] is True
    assert result.detail["screen_on"] is True


def test_shizuku_actions_are_typed_and_only_register_with_rish(
    tmp_path: Any, monkeypatch: Any
) -> None:
    from xgpt_os.core.policy import ApprovalManager, ExecutionGateway, PolicyEngine
    from xgpt_os.database import Database
    from xgpt_os.device.actions import register_shizuku_actions
    from xgpt_os.device.termux import ProbeResult

    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "probe",
        lambda: ProbeResult("AVAILABLE", "GRANTED", None, True, {"uid": "uid=2000(shell)"}),
    )
    opened: list[str] = []
    monkeypatch.setattr(adapter, "open_url", lambda url: opened.append(url) or True)
    monkeypatch.setattr(adapter, "bring_termux_to_front", lambda: True)
    monkeypatch.setattr(adapter, "whitelist_packages", lambda: {"ok": True, "packages": {}})

    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    gateway = ExecutionGateway(database, PolicyEngine(), ApprovalManager(database))
    register_shizuku_actions(
        gateway,
        dashboard_url="http://127.0.0.1:41813/",
        data_dir=tmp_path,
        adapter=adapter,
    )
    assert set(gateway.actions) == {
        "shizuku.dashboard.open",
        "shizuku.termux.foreground",
        "shizuku.doze.whitelist",
    }

    opened_result = gateway.execute("shizuku.dashboard.open", {}, actor="user")
    assert opened_result["opened"] is True
    assert opened and opened[0].startswith("http://127.0.0.1:41813/#handoff=")

    foreground = gateway.execute("shizuku.termux.foreground", {}, actor="user")
    assert foreground == {"foreground": True, "package": "com.termux", "transport": "shizuku"}

    missing_rish = ShizukuRishAdapter()
    monkeypatch.setattr(missing_rish, "rish_path", lambda: None)
    empty_gateway = ExecutionGateway(database, PolicyEngine(), ApprovalManager(database))
    register_shizuku_actions(
        empty_gateway,
        dashboard_url="http://127.0.0.1:41813/",
        data_dir=tmp_path,
        adapter=missing_rish,
    )
    assert empty_gateway.actions == {}
