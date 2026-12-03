"""Offline tests for the native Termux ↔ Ubuntu/PRoot Shizuku capability boundary.

Every privileged operation is mocked. These tests prove classification and
capability reporting; they never prove a real Android connection.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import xgpt_os.device.shizuku as shizuku_module
from xgpt_os.core.policy import ActionSpec, PolicyDecision, PolicyEngine
from xgpt_os.database import Database
from xgpt_os.device.registry import DEFINITIONS, CapabilityRegistry
from xgpt_os.device.shizuku import BridgeDiagnosis, RishResult, ShizukuRishAdapter
from xgpt_os.device.termux import ProbeResult, TermuxAPIAdapter, TermuxRuntimeAdapter
from xgpt_os.schemas import RiskLevel

_ENV_KEYS = (
    "TERMUX_VERSION",
    "TERMUX_APP_PID",
    "PREFIX",
    "container",
    "PROOT_L2S_DIR",
    "PROOT_ROOT",
    "PROOT",
    "ANDROID_ROOT",
)


def _clear_environment(monkeypatch: Any) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _success_probe(environment: str = "NATIVE_TERMUX") -> ProbeResult:
    return ProbeResult(
        "AVAILABLE",
        "GRANTED",
        None,
        True,
        {"uid": "uid=2000(shell)", "bridge": "rish", "environment": environment},
    )


def test_environment_classification_separates_native_termux_from_proot(
    monkeypatch: Any,
) -> None:
    _clear_environment(monkeypatch)
    monkeypatch.setenv("TERMUX_VERSION", "0.118.3")
    assert TermuxAPIAdapter.environment_classification() == "NATIVE_TERMUX"

    # proot-distro does not expose PROOT_ROOT or a readable /proc/1/cmdline.
    monkeypatch.setenv("container", "proot-distro")
    monkeypatch.setenv("PROOT_L2S_DIR", "/data/data/com.termux/files/usr/var/lib/proot-distro/containers/ubuntu/rootfs/.l2s")
    assert TermuxAPIAdapter.proot_environment_detected() is True
    assert TermuxAPIAdapter.environment_classification() == "UBUNTU_PROOT"


def test_rish_missing_marks_every_connection_flag_false(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter()
    monkeypatch.setattr(adapter, "rish_path", lambda: None)
    monkeypatch.setattr(adapter, "_shizuku_installed", lambda: True)

    diagnosis = adapter.diagnose_bridge()

    assert diagnosis.rish_executable_found is False
    assert diagnosis.rish_session_connected is False
    assert diagnosis.native_termux_bridge_available is False
    assert diagnosis.proot_bridge_available is False
    assert diagnosis.shizuku_installed is True  # installed ≠ connected
    assert diagnosis.device_mutation_capabilities is False


def test_missing_dex_is_reported_without_pretending_a_connection(
    monkeypatch: Any,
) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(adapter, "_dex_path", lambda: None)
    monkeypatch.setattr(adapter, "_shizuku_installed", lambda: True)
    monkeypatch.setattr(
        adapter,
        "probe",
        lambda: _success_probe(TermuxAPIAdapter.environment_classification()),
    )

    diagnosis = adapter.diagnose_bridge()

    assert diagnosis.dex_accessible is False
    assert diagnosis.rish_session_connected is True


def test_rish_timeout_is_blocked_not_permanently_unavailable(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")

    def _timeout(_command: str, *, timeout: float = 12.0) -> RishResult:
        raise subprocess.TimeoutExpired(["rish"], timeout)

    monkeypatch.setattr(adapter, "_run", _timeout)
    result = adapter.probe()
    diagnosis = adapter.diagnose_bridge(probe_result=result)

    assert result.state == "BLOCKED_BY_SYSTEM"
    assert result.successful is False
    assert diagnosis.rish_session_connected is False
    assert diagnosis.device_read_capabilities is False


def test_nonzero_rish_exit_is_disconnected(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(1, "", "Shizuku service is not running"),
    )
    result = adapter.probe()
    diagnosis = adapter.diagnose_bridge(probe_result=result)

    assert result.state == "DISCONNECTED"
    assert diagnosis.android_shell_identity_verified is False


def test_successful_session_verifies_remote_shell_uid(monkeypatch: Any) -> None:
    _clear_environment(monkeypatch)
    monkeypatch.setenv("TERMUX_VERSION", "0.118.3")
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(0, "uid=2000(shell) gid=2000(shell)", ""),
    )
    monkeypatch.setattr(adapter, "_shizuku_installed", lambda: True)

    diagnosis = adapter.diagnose_bridge()

    assert diagnosis.uid == "uid=2000(shell)"
    assert diagnosis.android_shell_identity_verified is True
    assert diagnosis.native_termux_bridge_available is True
    assert diagnosis.proot_bridge_available is False
    assert diagnosis.device_read_capabilities is True
    assert diagnosis.device_mutation_capabilities is False


def test_native_pass_does_not_become_proot_pass(monkeypatch: Any) -> None:
    _clear_environment(monkeypatch)
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(adapter, "_shizuku_installed", lambda: True)
    probe = _success_probe()

    monkeypatch.setenv("TERMUX_VERSION", "0.118.3")
    native = adapter.diagnose_bridge(probe_result=probe)

    monkeypatch.setenv("container", "proot-distro")
    proot = adapter.diagnose_bridge(probe_result=probe)

    assert native.environment == "NATIVE_TERMUX"
    assert native.native_termux_bridge_available is True
    assert native.proot_bridge_available is False
    assert proot.environment == "UBUNTU_PROOT"
    # The PASS was observed in native Termux; it must not become a PRoot PASS.
    assert proot.proot_bridge_available is False
    assert proot.native_termux_bridge_available is False
    assert proot.rish_session_connected is False

    proot_observed = adapter.diagnose_bridge(probe_result=_success_probe("UBUNTU_PROOT"))
    assert proot_observed.proot_bridge_available is True


def test_wrong_rish_path_is_rejected(monkeypatch: Any, tmp_path: Path) -> None:
    wrong = tmp_path / "rish"
    wrong.write_text("#!/bin/sh\nexit 0\n")
    adapter = ShizukuRishAdapter(rish_path=str(wrong))
    monkeypatch.setattr(adapter, "_shizuku_installed", lambda: False)

    diagnosis = adapter.diagnose_bridge()

    assert diagnosis.rish_executable_found is False  # not executable
    assert diagnosis.shizuku_installed is False
    assert diagnosis.rish_session_connected is False


def test_capability_registry_maps_installed_but_blocked_bridge_correctly(
    monkeypatch: Any, tmp_path: Path
) -> None:
    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    blocked = ProbeResult("BLOCKED_BY_SYSTEM", "UNKNOWN", "Request timeout", False)
    monkeypatch.setattr(registry.shizuku, "probe", lambda: blocked)
    monkeypatch.setattr(registry.shizuku, "_shizuku_installed", lambda: True)

    record, _detail = registry.check("termux.shizuku")
    diagnosis = registry.shizuku.diagnose_bridge()

    assert record is not None
    assert record["state"] == "BLOCKED_BY_SYSTEM"
    assert CapabilityRegistry.availability_for(record["state"]) == "BLOCKED"
    assert diagnosis.shizuku_installed is True
    assert diagnosis.rish_session_connected is False


def test_bridge_diagnosis_never_invokes_a_mutation(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    called: list[str] = []

    def _forbidden() -> dict[str, Any]:
        called.append("mutation")
        return {"ok": True}

    monkeypatch.setattr(adapter, "whitelist_packages", _forbidden)
    monkeypatch.setattr(
        adapter,
        "_run",
        lambda _command, timeout=12.0: RishResult(0, "uid=2000(shell)", ""),
    )
    diagnosis = adapter.diagnose_bridge()

    assert called == []
    assert diagnosis.device_mutation_capabilities is False
    assert diagnosis.host_side_bridge_available is False


def test_doze_mutation_still_requires_explicit_approval() -> None:
    action = ActionSpec(
        id="shizuku.doze.whitelist",
        description="typed Doze mutation",
        risk=RiskLevel.MEDIUM,
        handler=lambda _params: {"ok": True},
        validate=lambda params: dict(params),
        model_callable=False,
    )
    engine = PolicyEngine()

    assert engine.decide(action, "user", {}) == PolicyDecision.REQUIRE_APPROVAL
    assert engine.decide(action, "model", {}) == PolicyDecision.DENY
    assert engine.decide(None, "core", {}) == PolicyDecision.DENY


def test_diagnosis_shape_is_explicit_and_not_a_single_boolean() -> None:
    fields = set(BridgeDiagnosis.__dataclass_fields__)
    assert {
        "shizuku_installed",
        "rish_executable_found",
        "dex_accessible",
        "rish_session_connected",
        "android_shell_identity_verified",
        "native_termux_bridge_available",
        "proot_bridge_available",
        "host_side_bridge_available",
        "device_read_capabilities",
        "device_mutation_capabilities",
    }.issubset(fields)


class _Completed:
    returncode = 0
    stdout = "uid=2000(shell)"
    stderr = ""


def _capture_run(monkeypatch: Any) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake_run(argv: list[str], **kwargs: Any) -> _Completed:
        captured["argv"] = argv
        captured["env"] = kwargs["env"]
        return _Completed()

    monkeypatch.setattr(shizuku_module.subprocess, "run", fake_run)
    return captured


def test_proot_false_writability_uses_fixed_android_loader(monkeypatch: Any) -> None:
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(
        TermuxAPIAdapter,
        "environment_classification",
        staticmethod(lambda: "UBUNTU_PROOT"),
    )
    monkeypatch.setattr(adapter, "_dex_path", lambda: "/tmp/fake-rish.dex")
    monkeypatch.setattr(
        adapter, "_dex_writability_misdetected", lambda dex, environment: True
    )
    monkeypatch.setattr(shizuku_module, "APP_PROCESS", "/bin/true")
    monkeypatch.setenv("RISH_APPLICATION_ID", "com.termux")
    captured = _capture_run(monkeypatch)

    result = adapter._run("id")

    assert result.returncode == 0
    argv = captured["argv"]
    assert argv[0] == shizuku_module.APP_PROCESS
    assert argv[1] == "-Djava.class.path=/tmp/fake-rish.dex"
    assert argv[2:5] == ["/system/bin", "--nice-name=rish", shizuku_module.SHIZUKU_SHELL_LOADER]
    assert argv[5:] == ["-c", "id"]
    assert captured["env"]["RISH_APPLICATION_ID"] == "com.termux"


def test_native_environment_never_uses_proot_loader_workaround(
    monkeypatch: Any,
) -> None:
    _clear_environment(monkeypatch)
    monkeypatch.setenv("TERMUX_VERSION", "0.118.3")
    adapter = ShizukuRishAdapter(rish_path="/bin/true")
    monkeypatch.setattr(adapter, "_dex_path", lambda: "/tmp/fake-rish.dex")
    # Even if the DEX looks writable, the workaround is PRoot-only.
    monkeypatch.setattr(
        adapter, "_dex_writability_misdetected", lambda dex, environment: True
    )
    captured = _capture_run(monkeypatch)

    result = adapter._run("id")

    assert result.returncode == 0
    assert captured["argv"] == ["/bin/true", "-c", "id"]


def test_capability_model_reports_runtime_environment_from_evidence(
    monkeypatch: Any, tmp_path: Path
) -> None:
    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))

    def fake_list() -> list[dict[str, Any]]:
        return [
            {
                "id": definition["id"],
                "state": "AVAILABLE",
                "permission_state": "GRANTED",
                "last_checked_at": "2026-11-27T00:00:00+00:00",
                "test_detail": {"environment": "UBUNTU_PROOT"},
                "failure_reason": None,
            }
            for definition in DEFINITIONS
        ]

    monkeypatch.setattr(registry, "list", fake_list)
    described = registry.describe_all()
    bridge = next(item for item in described if item["capability_id"] == "termux.shizuku")

    # The existing contract is preserved while the evidence-backed runtime
    # classification is exposed separately.
    assert bridge["environment"] == "Android System / Shizuku"
    assert bridge["runtime_environment"] == "UBUNTU_PROOT"


def test_runtime_probe_uses_canonical_environment(monkeypatch: Any) -> None:
    adapter = TermuxRuntimeAdapter()

    _clear_environment(monkeypatch)
    monkeypatch.setattr(
        TermuxAPIAdapter, "termux_environment_detected", staticmethod(lambda: True)
    )
    monkeypatch.setenv("PREFIX", "/data/data/com.termux/files/usr")
    native = adapter.detect()
    assert native.detail is not None
    assert native.detail["environment"] == "NATIVE_TERMUX"

    _clear_environment(monkeypatch)
    monkeypatch.setattr(
        TermuxAPIAdapter, "termux_environment_detected", staticmethod(lambda: False)
    )
    monkeypatch.setattr(
        TermuxAPIAdapter, "proot_environment_detected", staticmethod(lambda: True)
    )
    proot = adapter.detect()
    assert proot.detail is not None
    assert proot.detail["environment"] == "UBUNTU_PROOT"


def test_shizuku_telemetry_inherits_bridge_environment(
    monkeypatch: Any, tmp_path: Path
) -> None:
    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))

    def fake_list() -> list[dict[str, Any]]:
        rows = []
        for definition in DEFINITIONS:
            detail = (
                {"bridge": "rish", "environment": "NATIVE_TERMUX", "uid": "uid=2000(shell)"}
                if definition["id"] == "termux.shizuku"
                else {"bridge": "rish"}
            )
            rows.append(
                {
                    "id": definition["id"],
                    "state": "AVAILABLE",
                    "permission_state": "GRANTED",
                    "last_checked_at": "2026-11-27T00:00:00+00:00",
                    "test_detail": detail,
                    "failure_reason": None,
                }
            )
        return rows

    monkeypatch.setattr(registry, "list", fake_list)
    by_id = {item["capability_id"]: item for item in registry.describe_all()}

    assert by_id["termux.shizuku"]["runtime_environment"] == "NATIVE_TERMUX"
    assert by_id["shizuku.device.info"]["runtime_environment"] == "NATIVE_TERMUX"
    assert by_id["shizuku.doze.whitelist"]["runtime_environment"] == "NATIVE_TERMUX"


def test_shizuku_diagnostic_exposes_honest_evidence_age(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A stored bridge row must show its age; stale evidence forces a recheck."""

    from xgpt_os.core.diagnostics import SystemDiagnostics

    registry = CapabilityRegistry(Database(tmp_path / "state" / "xgpt.sqlite3"))
    monkeypatch.setattr(
        registry,
        "_probe",
        lambda _id: ProbeResult("AVAILABLE", "GRANTED", None, True, {"bridge": "rish"}),
    )
    registry.check("termux.shizuku")

    import sqlite3
    from datetime import UTC, datetime, timedelta

    # Evidence from two hours ago must be reported as stale (> 900 s).
    old_iso = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    with sqlite3.connect(tmp_path / "state" / "xgpt.sqlite3") as conn:
        conn.execute(
            "UPDATE capability_checks SET last_checked_at=? "
            "WHERE capability_id='termux.shizuku'",
            (old_iso,),
        )
        conn.commit()

    diagnostics = SystemDiagnostics(
        settings=None,  # type: ignore[arg-type]
        database=None,  # type: ignore[arg-type]
        registry=registry,
        router=None,  # type: ignore[arg-type]
        terminal=None,  # type: ignore[arg-type]
        shell=None,  # type: ignore[arg-type]
        gateway=None,
    )
    result = diagnostics._shizuku()
    evidence = result["evidence"]
    assert evidence["from_last_check_at"] == old_iso
    assert isinstance(evidence["evidence_age_seconds"], int)
    assert evidence["evidence_age_seconds"] > 3600
    assert evidence["evidence_stale"] is True
    assert result["repair"] == "capabilities.recheck"
    assert "پیش" in result["detail"]
