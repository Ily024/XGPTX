from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.termux import TermuxAPIAdapter


def test_capability_remediate_endpoint_returns_updated_evidence(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    registry = client.app.state.capability_registry
    monkeypatch.setattr(
        registry,
        "remediate",
        lambda _cap: (
            {
                "id": "termux_api.battery.read",
                "state": "AVAILABLE",
                "permission_state": "GRANTED",
                "failure_reason": None,
            },
            {"percentage": 91},
        ),
    )
    response = client.post(
        "/api/v1/capabilities/termux_api.battery.read/remediate",
        headers=authenticated(),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["capability"]["state"] == "AVAILABLE"
    assert payload["test_detail"] == {"percentage": 91}


def test_capability_registry_exposes_only_real_probeable_capabilities(tmp_path: Path) -> None:
    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    records = {item["id"]: item for item in registry.list()}
    assert set(records) == {
        "termux.runtime",
        "termux.storage",
        "termux_api.battery.read",
        "termux_api.wifi.read",
        "termux_api.audio.read",
        "termux_api.location.read",
        "termux_api.camera.info",
        "termux_api.sensors.read",
        "termux_api.notifications.read",
        "termux_api.storage.read",
        "termux_api.torch.capability",
        "termux_api.clipboard",
        "termux_api.feedback",
        "termux_api.telephony.read",
        "termux.shizuku",
        "shizuku.device.info",
        "shizuku.screen.state",
        "shizuku.battery",
        "shizuku.storage",
        "shizuku.network",
        "shizuku.doze.whitelist",
    }
    assert all(item["state"] == "UNKNOWN" for item in records.values())
    for removed in (
        "android.companion",
        "android.shizuku",
        "android.accessibility",
        "android.notifications",
    ):
        assert registry.check(removed) == (None, None)


def test_scrubbed_env_keeps_android_runtime_roots_and_drops_secrets(
    monkeypatch: Any,
) -> None:
    adapter = TermuxAPIAdapter()
    runtime_roots = {
        "ANDROID_ART_ROOT": "/apex/com.android.art",
        "ANDROID_I18N_ROOT": "/apex/com.android.i18n",
        "ANDROID_TZDATA_ROOT": "/apex/com.android.tzdata",
        "BOOTCLASSPATH": "/apex/com.android.art/javalib/core-oj.jar",
        "DEX2OATBOOTCLASSPATH": "/apex/com.android.art/javalib/core-oj.jar",
    }
    for key, value in runtime_roots.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("UNRELATED_SECRET", "must-not-leak")

    env = adapter._scrubbed_env()

    for key, value in runtime_roots.items():
        assert env[key] == value
    assert "UNRELATED_SECRET" not in env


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


def test_termux_timeout_is_classified_as_system_blocked_not_generic(
    monkeypatch: Any,
) -> None:
    from xgpt_os.device.termux import ProbeResult

    adapter = TermuxAPIAdapter()
    TermuxAPIAdapter.clear_probe_cache()
    timeout = ProbeResult(
        "DEGRADED", "UNKNOWN", "termux-battery-status timed out (ensure app is installed)", False
    )
    monkeypatch.setattr(adapter, "_run_fixed", lambda *_a, **_kw: (None, timeout))
    monkeypatch.setattr(
        TermuxAPIAdapter, "termux_api_app_installed", classmethod(lambda _cls: True)
    )
    monkeypatch.setattr(
        TermuxAPIAdapter, "reap_stale_waiters", staticmethod(lambda: None)
    )
    result = adapter.probe_battery()
    assert result.state == "BLOCKED_BY_SYSTEM"
    assert result.successful is False
    assert (result.detail or {}).get("remediation") == "termux_api_bridge"
    assert (result.detail or {}).get("fallback") == "shizuku"


def test_termux_timeout_distinguishes_a_missing_android_app(monkeypatch: Any) -> None:
    from xgpt_os.device.termux import ProbeResult

    adapter = TermuxAPIAdapter()
    TermuxAPIAdapter.clear_probe_cache()
    timeout = ProbeResult(
        "DEGRADED", "UNKNOWN", "termux-battery-status timed out (ensure app is installed)", False
    )
    monkeypatch.setattr(adapter, "_run_fixed", lambda *_a, **_kw: (None, timeout))
    monkeypatch.setattr(
        TermuxAPIAdapter, "termux_api_app_installed", classmethod(lambda _cls: False)
    )
    result = adapter.probe_battery()
    assert result.state == "NOT_INSTALLED"
    assert (result.detail or {}).get("remediation") == "install_app"


def test_registry_falls_back_to_shizuku_when_the_termux_socket_is_blocked(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from xgpt_os.device.termux import ProbeResult

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    blocked = ProbeResult(
        "BLOCKED_BY_SYSTEM",
        "UNKNOWN",
        "Termux:API bridge blocked",
        False,
        {"remediation": "termux_api_bridge"},
    )
    monkeypatch.setattr(registry.termux_api, "probe_battery", lambda: blocked)
    monkeypatch.setattr(
        registry.shizuku,
        "probe_readonly",
        lambda capability_id: ProbeResult(
            "AVAILABLE", "GRANTED", None, True, {"percentage": 57, "status": "CHARGING"}
        ),
    )
    record, detail = registry.check("termux_api.battery.read")
    assert record is not None
    assert record["state"] == "AVAILABLE"
    assert detail is not None
    assert detail["percentage"] == 57
    assert detail["transport"] == "shizuku"
    assert detail["primary_transport"] == "termux-api"
    assert detail["primary_failure"] == "Termux:API bridge blocked"


def test_registry_keeps_the_honest_blocked_state_when_shizuku_also_fails(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from xgpt_os.device.termux import ProbeResult

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    blocked = ProbeResult(
        "BLOCKED_BY_SYSTEM",
        "UNKNOWN",
        "Termux:API bridge blocked",
        False,
        {"remediation": "termux_api_bridge"},
    )
    monkeypatch.setattr(registry.termux_api, "probe_wifi", lambda: blocked)
    monkeypatch.setattr(
        registry.shizuku,
        "probe_readonly",
        lambda _capability_id: ProbeResult("DISCONNECTED", "UNKNOWN", "no bridge", False),
    )
    record, detail = registry.check("termux_api.wifi.read")
    assert record is not None
    assert record["state"] == "BLOCKED_BY_SYSTEM"
    assert (detail or {}).get("remediation") == "termux_api_bridge"


def test_registry_remediate_reprobes_without_mutating_device(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from xgpt_os.device.termux import ProbeResult

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    whitelisted: list[bool] = []
    monkeypatch.setattr(
        registry.shizuku,
        "probe",
        lambda: ProbeResult("AVAILABLE", "GRANTED", None, True, {"uid": "uid=2000(shell)"}),
    )
    monkeypatch.setattr(
        registry.shizuku,
        "whitelist_packages",
        lambda: whitelisted.append(True) or {"ok": True, "packages": {}},
    )
    monkeypatch.setattr(
        registry,
        "_probe",
        lambda _cap: ProbeResult("AVAILABLE", "GRANTED", None, True, {"percentage": 80}),
    )
    record, detail = registry.remediate("termux_api.battery.read")
    assert record is not None
    assert record["state"] == "AVAILABLE"
    assert detail == {"percentage": 80}
    # Remediation is read-only: the Doze mutation must go through the gateway.
    assert whitelisted == []


def test_registry_exposes_the_shizuku_rish_bridge(tmp_path: Path, monkeypatch: Any) -> None:
    from xgpt_os.device.termux import ProbeResult

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    records = {item["id"]: item for item in registry.list()}
    assert records["termux.shizuku"]["adapter"] == "shizuku-rish"
    assert records["termux.shizuku"]["state"] == "UNKNOWN"

    monkeypatch.setattr(
        registry.shizuku,
        "probe",
        lambda: ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"uid": "uid=2000(shell)"},
        ),
    )
    record, detail = registry.check("termux.shizuku")
    assert record is not None
    assert record["state"] == "AVAILABLE"
    assert detail == {"uid": "uid=2000(shell)"}


def test_registry_exposes_real_shizuku_telemetry_probes(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from xgpt_os.device.termux import ProbeResult

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    monkeypatch.setattr(
        registry.shizuku,
        "probe_device_info",
        lambda: ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"manufacturer": "Xiaomi", "model": "test", "android_version": "16", "sdk": "36"},
        ),
    )
    monkeypatch.setattr(
        registry.shizuku,
        "probe_screen_state",
        lambda: ProbeResult(
            "AVAILABLE", "GRANTED", None, True, {"wakefulness": "Awake", "screen_on": True}
        ),
    )
    device, device_detail = registry.check("shizuku.device.info")
    screen, screen_detail = registry.check("shizuku.screen.state")
    assert device is not None and device["state"] == "AVAILABLE"
    assert device_detail is not None and device_detail["model"] == "test"
    assert screen is not None and screen["state"] == "AVAILABLE"
    assert screen_detail is not None and screen_detail["wakefulness"] == "Awake"


def test_registry_reprobes_the_doze_allowlist_without_mutating(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from xgpt_os.device.termux import ProbeResult

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    whitelisted: list[bool] = []
    monkeypatch.setattr(
        registry.shizuku,
        "probe",
        lambda: ProbeResult("AVAILABLE", "GRANTED", None, True, {"uid": "uid=2000(shell)"}),
    )
    monkeypatch.setattr(
        registry.shizuku,
        "whitelist_packages",
        lambda: whitelisted.append(True) or {"ok": True, "packages": {}},
    )
    monkeypatch.setattr(
        registry.shizuku,
        "probe_doze_whitelist",
        lambda: ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"packages": {"com.termux": True}, "missing": []},
        ),
    )
    record, detail = registry.remediate("shizuku.doze.whitelist")
    assert record is not None
    assert record["state"] == "AVAILABLE"
    assert detail is not None and detail["missing"] == []
    # Remediation only re-probes; the typed action owns the mutation.
    assert whitelisted == []


def test_registry_translates_raw_shizuku_failures_for_the_dashboard(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from xgpt_os.device.termux import ProbeResult

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    monkeypatch.setattr(
        registry.shizuku,
        "probe_device_info",
        lambda: ProbeResult(
            "BLOCKED_BY_SYSTEM",
            "UNKNOWN",
            "Request timeout. The connection may be blocked by your system.",
            False,
        ),
    )
    record, _detail = registry.check("shizuku.device.info")
    assert record is not None
    assert record["state"] == "BLOCKED_BY_SYSTEM"
    reason = record["failure_reason"] or ""
    assert "پل شیزوکو پاسخ نداد" in reason
    assert "Start" in reason
    assert "Request timeout" in reason


def test_revoked_permission_group_stops_capability_probes(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A DENIED group vetoes probing: no device command, no fake evidence."""

    from xgpt_os.device.permissions import PermissionCenter
    from xgpt_os.device.termux import ProbeResult

    center = PermissionCenter(tmp_path)
    center.grant("shizuku.bridge", acknowledge=True)
    center.deny("shizuku.bridge")

    registry = CapabilityRegistry(
        Database(tmp_path / "state" / "xgpt.sqlite3"), permission_center=center
    )
    probed: list[str] = []

    def _record_probe(capability_id: str) -> ProbeResult:
        probed.append(capability_id)
        return ProbeResult("AVAILABLE", "GRANTED", None, True, {"bridge": "rish"})

    monkeypatch.setattr(registry, "_probe", _record_probe)

    record, detail = registry.check("termux.shizuku")
    assert record is not None
    assert "probe_refused" in record
    assert "لغو شده" in record["probe_refused"]
    assert record["user_consent"] == "DENIED"
    assert detail == {"probe_refused": record["probe_refused"]}
    # The revoked capability was never probed and no evidence row was written.
    assert probed == []
    assert registry.database.get_capability_check("termux.shizuku") is None

    record2, _detail2 = registry.remediate("termux.shizuku")
    assert record2 is not None
    assert "probe_refused" in record2
    assert probed == []

    # The check-all path flows through the same gate for the denied group.
    checked = registry.check_all_termux()
    refused_ids = {
        row["capability"]["id"]
        for row in checked
        if "probe_refused" in row["capability"]
    }
    assert "termux.shizuku" in refused_ids
    assert "termux.shizuku" not in probed
    assert all(
        row["capability"]["user_consent"] == "DENIED"
        for row in checked
        if "probe_refused" in row["capability"]
    )


def test_capability_persist_records_permission_center_consent(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """user_consent comes from the Permission Center, never a hard-coded lie."""

    from xgpt_os.device.permissions import PermissionCenter
    from xgpt_os.device.termux import ProbeResult

    center = PermissionCenter(tmp_path)
    center.grant("shizuku.bridge", acknowledge=True)
    registry = CapabilityRegistry(
        Database(tmp_path / "state" / "xgpt.sqlite3"), permission_center=center
    )
    monkeypatch.setattr(
        registry,
        "_probe",
        lambda _id: ProbeResult("AVAILABLE", "GRANTED", None, True, {"bridge": "rish"}),
    )

    record, _detail = registry.check("termux.shizuku")
    assert record is not None
    assert record["state"] == "AVAILABLE"
    assert record["user_consent"] == "GRANTED"
    saved = registry.database.get_capability_check("termux.shizuku")
    assert saved is not None
    assert saved["user_consent"] == "GRANTED"

    # A capability whose grant group is still unanswered stays NOT_REQUESTED.
    record2, _detail2 = registry.check("termux.runtime")
    assert record2 is not None
    assert record2["user_consent"] == "NOT_REQUESTED"
