from __future__ import annotations

import subprocess
from typing import Any

from fastapi.testclient import TestClient

from conftest import TEST_ORIGIN
from xgpt_os.device.shizuku import ShizukuRishAdapter, RishResult
from xgpt_os.device.termux import ProbeResult, TermuxAPIAdapter


def _pair(client: TestClient) -> dict[str, str]:
    paired = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": "test-pairing-code-92"},
    )
    assert paired.status_code == 200
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}


# ---------------------------------------------------------------------------
# TermuxAPIAdapter: precise blocked diagnosis + self-heal auto-start
# ---------------------------------------------------------------------------
def test_termux_api_start_runs_the_fixed_helper(monkeypatch: Any) -> None:
    adapter = TermuxAPIAdapter()
    monkeypatch.setattr(
        adapter, "_resolve_termux_binary", lambda name: ("/bin/" + name, None)
    )
    seen: list[str] = []

    def fake_run(cmd: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert adapter.termux_api_start() is True
    assert seen == ["/bin/termux-api-start"]


def test_termux_api_start_returns_false_when_helper_missing(monkeypatch: Any) -> None:
    adapter = TermuxAPIAdapter()
    monkeypatch.setattr(
        adapter, "_resolve_termux_binary", lambda name: (None, ProbeResult("NOT_INSTALLED", "UNKNOWN", "missing", False))
    )
    assert adapter.termux_api_start() is False


def test_blocked_result_exposes_remediation_command() -> None:
    result = TermuxAPIAdapter._blocked_result()
    assert result.state == "BLOCKED_BY_SYSTEM"
    assert result.detail is not None
    assert result.detail["remediation_command"] == "termux-api-start"
    assert isinstance(result.detail["remediation_steps"], list)


def test_run_api_probe_self_heals_via_termux_api_start(monkeypatch: Any) -> None:
    adapter = TermuxAPIAdapter()
    calls: list[str] = []

    def fake_run_fixed(
        self: TermuxAPIAdapter,
        binary_name: str,
        args: Any = None,
        *,
        input_text: str | None = None,
        timeout: float = 6.0,
    ) -> tuple[subprocess.CompletedProcess[str] | None, ProbeResult | None]:
        calls.append(binary_name)
        if len(calls) == 1:
            return None, ProbeResult(
                "DEGRADED", "UNKNOWN", f"{binary_name} timed out", False
            )
        return subprocess.CompletedProcess(args or [], 0, "", ""), None

    monkeypatch.setattr(TermuxAPIAdapter, "_run_fixed", fake_run_fixed)
    monkeypatch.setattr(TermuxAPIAdapter, "termux_api_app_installed", classmethod(lambda cls: True))
    monkeypatch.setattr(TermuxAPIAdapter, "termux_api_start", lambda self: True)
    completed, error = adapter._run_api_probe("termux-battery-status")
    assert error is None and completed is not None
    assert calls == ["termux-battery-status", "termux-battery-status"]


def test_run_api_probe_reports_precise_block_detail(monkeypatch: Any) -> None:
    adapter = TermuxAPIAdapter()

    def fake_run_fixed(
        self: TermuxAPIAdapter,
        binary_name: str,
        args: Any = None,
        *,
        input_text: str | None = None,
        timeout: float = 6.0,
    ) -> tuple[None, ProbeResult | None]:
        return None, ProbeResult("DEGRADED", "UNKNOWN", f"{binary_name} timed out", False)

    monkeypatch.setattr(TermuxAPIAdapter, "_run_fixed", fake_run_fixed)
    monkeypatch.setattr(TermuxAPIAdapter, "termux_api_app_installed", classmethod(lambda cls: True))
    monkeypatch.setattr(TermuxAPIAdapter, "termux_api_start", lambda self: False)
    completed, error = adapter._run_api_probe("termux-battery-status")
    assert completed is None and error is not None
    assert error.state == "BLOCKED_BY_SYSTEM"
    assert error.detail is not None
    assert error.detail["remediation_command"] == "termux-api-start"
    assert "remediation_steps" in error.detail


# ---------------------------------------------------------------------------
# Shizuku: precise diagnosis + whitelist remediation
# ---------------------------------------------------------------------------
def test_shizuku_probe_ok_when_bridge_authorized(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(ShizukuRishAdapter, "rish_path", lambda self: "/bin/rish")
    monkeypatch.setattr(
        ShizukuRishAdapter,
        "_run",
        lambda self, command, *, timeout=12.0: RishResult(0, "uid=2000(shell)", ""),
    )
    result = adapter.probe()
    assert result.state == "AVAILABLE" and result.successful is True


def test_shizuku_probe_blocked_by_system_with_remediation(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(ShizukuRishAdapter, "rish_path", lambda self: "/bin/rish")
    monkeypatch.setattr(
        ShizukuRishAdapter,
        "_run",
        lambda self, command, *, timeout=12.0: RishResult(
            1,
            "",
            "Request timeout. The connection between the current app (com.termux) and "
            "Shizuku app may be blocked by your system. Please disable all battery "
            "optimization features for both current app (com.termux) and Shizuku app.",
        ),
    )
    result = adapter.probe()
    assert result.state == "BLOCKED_BY_SYSTEM"
    assert result.detail is not None
    assert "remediation_command" in result.detail
    assert "whitelist" in str(result.detail)


def test_shizuku_probe_maps_permission_denial_to_not_configured(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(ShizukuRishAdapter, "rish_path", lambda self: "/bin/rish")
    monkeypatch.setattr(
        ShizukuRishAdapter,
        "_run",
        lambda self, command, *, timeout=12.0: RishResult(
            1, "", "Permission Denial: shell access denied by Android"
        ),
    )
    result = adapter.probe()
    assert result.state == "NOT_CONFIGURED"


def test_shizuku_probe_missing_rish_is_not_installed(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(ShizukuRishAdapter, "rish_path", lambda self: None)
    result = adapter.probe()
    assert result.state == "NOT_INSTALLED"


def test_shizuku_readonly_reports_blocked_with_remediation_command(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(ShizukuRishAdapter, "rish_path", lambda self: "/bin/rish")
    monkeypatch.setattr(
        ShizukuRishAdapter,
        "_run",
        lambda self, command, *, timeout=20.0: RishResult(
            1, "", "Shizuku server is not running"
        ),
    )
    text, error = adapter._run_readonly("dumpsys battery")
    assert text is None
    assert error is not None
    assert error.detail is not None and "remediation_command" in error.detail


def test_shizuku_readonly_ok_when_authorized(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(ShizukuRishAdapter, "rish_path", lambda self: "/bin/rish")
    monkeypatch.setattr(
        ShizukuRishAdapter,
        "_run",
        lambda self, command, *, timeout=20.0: RishResult(0, "level: 80\nscale: 100", ""),
    )
    text, error = adapter._run_readonly("dumpsys battery")
    assert error is None and text is not None


# ---------------------------------------------------------------------------
# CapabilityRegistry.remediate + the remediate endpoint
# ---------------------------------------------------------------------------
def test_registry_remediate_returns_available_record(app_factory: Any, monkeypatch: Any) -> None:
    app = app_factory()
    registry = app.state.capability_registry
    monkeypatch.setattr(
        registry, "_probe", lambda capability_id: ProbeResult("AVAILABLE", "GRANTED", None, True, {})
    )
    record, detail = registry.remediate("termux_api.battery.read")
    assert record is not None and record["state"] == "AVAILABLE"
    assert detail == {}


def test_remediate_endpoint_reprobes_and_never_mutates(app_factory: Any, monkeypatch: Any) -> None:
    app = app_factory()
    registry = app.state.capability_registry
    whitelisted: list[bool] = []
    monkeypatch.setattr(
        registry, "_probe", lambda capability_id: ProbeResult("AVAILABLE", "GRANTED", None, True, {})
    )
    monkeypatch.setattr(
        registry,
        "shizuku",
        type(
            "FakeShizuku",
            (),
            {
                "probe": lambda self: ProbeResult("AVAILABLE", "GRANTED", None, True, {}),
                "whitelist_packages": lambda self: whitelisted.append(True)
                or {"ok": True},
            },
        )(),
    )
    with TestClient(app) as client:
        headers = _pair(client)
        response = client.post(
            "/api/v1/capabilities/termux_api.battery.read/remediate",
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["capability"]["state"] == "AVAILABLE"
        stored = client.get("/api/v1/capabilities").json()["capabilities"]
        saved = next(item for item in stored if item["id"] == "termux_api.battery.read")
        assert saved["state"] == "AVAILABLE"
        # The endpoint is an explicit re-check, not a device mutation.
        assert whitelisted == []


def test_one_timed_out_command_does_not_block_the_other_termux_api_probes(
    monkeypatch: Any,
) -> None:
    """Measured on device: a cold `termux-location` timeout marked four working
    Termux:API capabilities BLOCKED_BY_SYSTEM for a minute without probing them.
    """

    TermuxAPIAdapter.clear_probe_cache()
    monkeypatch.setenv("PREFIX", "/data/data/com.termux/files/usr")
    adapter = TermuxAPIAdapter()
    calls: list[str] = []

    def fake_run_fixed(
        binary_name: str, args: list[str] | None = None, *, timeout: float = 5.0
    ) -> tuple[subprocess.CompletedProcess[str] | None, ProbeResult | None]:
        calls.append(binary_name)
        if binary_name == "termux-location":
            return None, ProbeResult("DEGRADED", "UNKNOWN", "Command timed out after 5s", False)
        return (
            subprocess.CompletedProcess(
                args=[binary_name], returncode=0, stdout='{"ok": true}', stderr=""
            ),
            None,
        )

    monkeypatch.setattr(adapter, "_run_fixed", fake_run_fixed)
    monkeypatch.setattr(adapter, "termux_api_app_installed", lambda: True)
    monkeypatch.setattr(adapter, "termux_api_start", lambda: False)
    monkeypatch.setattr(
        TermuxAPIAdapter, "reap_stale_waiters", staticmethod(lambda: None)
    )

    first, first_error = adapter._run_api_probe("termux-location")
    assert first is None
    assert first_error is not None and first_error.state == "BLOCKED_BY_SYSTEM"

    second, second_error = adapter._run_api_probe("termux-camera-info")
    assert second is not None and second_error is None
    assert calls == ["termux-location", "termux-camera-info"]

    # The command that really timed out is still short-circuited (no new wait).
    third, third_error = adapter._run_api_probe("termux-location")
    assert third is None and third_error is not None
    assert third_error.detail is not None
    assert third_error.detail.get("cached") is True
    assert calls == ["termux-location", "termux-camera-info"]
    TermuxAPIAdapter.clear_probe_cache()
