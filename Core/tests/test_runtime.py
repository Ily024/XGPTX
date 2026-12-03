"""Runtime detection: precise, reconciled, and safe against recycled PIDs."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from xgpt_os import launcher, runtime
from xgpt_os.config import Settings


def test_is_xgpt_process_requires_both_identity_and_runtime_command(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "process_alive", lambda _pid: True)
    monkeypatch.setattr(
        runtime,
        "read_cmdline",
        lambda _pid: "/data/.../python -m xgpt_os.launcher serve",
    )
    assert runtime.is_xgpt_process(4242) is True

    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "python -m pytest -q")
    assert runtime.is_xgpt_process(4242) is False

    monkeypatch.setattr(runtime, "process_alive", lambda _pid: False)
    assert runtime.is_xgpt_process(4242) is False


def test_detect_service_parses_runit_status(monkeypatch: Any, tmp_path: Path) -> None:
    service_dir = tmp_path / "xgpt"
    service_dir.mkdir()
    monkeypatch.setattr(runtime, "_runit_service_dir", lambda _name: service_dir)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/usr/bin/sv" if name == "sv" else None)

    class Result:
        stdout = "run: xgpt: (pid 30982) 632s; run: log: (pid 30981) 632s"
        stderr = ""
        returncode = 0

    monkeypatch.setattr(runtime, "_run", lambda _cmd, **_kw: Result())
    info = runtime.detect_service()
    assert info.manager == "runit"
    assert info.state == "running"
    assert info.pid == 30982
    assert info.uptime_seconds == 632.0

    class Down:
        stdout = "down: xgpt: 12s, normally up"
        stderr = ""
        returncode = 0

    monkeypatch.setattr(runtime, "_run", lambda _cmd, **_kw: Down())
    assert runtime.detect_service().state == "stopped"


def test_detect_runtime_reports_stopped_without_any_source(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: False)
    info = runtime.detect_runtime(Settings(), pid_file=None)
    assert info.state == "STOPPED"
    assert info.pid is None
    assert info.mode == "none"


def test_detect_runtime_flags_a_foreign_port_owner(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: True)
    info = runtime.detect_runtime(Settings(), pid_file=None)
    assert info.state == "FOREIGN"
    assert any("XGPT API" in warning for warning in info.warnings)


def test_process_state_detects_a_stopped_runtime_from_proc(monkeypatch: Any, tmp_path: Path) -> None:
    stat = tmp_path / "stat"
    # A command name may itself contain ')'; the state must come after the
    # final closing parenthesis, not from a naive whitespace split.
    stat.write_text("4242 (xgpt) odd (name) T 1 1 1", encoding="utf-8")
    monkeypatch.setattr(runtime, "_proc", lambda _pid, _name: stat)
    assert runtime.process_state(4242) == "T"
    assert runtime.is_process_stopped(4242) is True

    stat.write_text("4242 (xgpt serve) S 1 1 1", encoding="utf-8")
    assert runtime.process_state(4242) == "S"
    assert runtime.is_process_stopped(4242) is False


def test_detect_runtime_marks_stopped_xgpt_as_stale_not_foreign(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [4242])
    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "python -m xgpt_os serve")
    monkeypatch.setattr(runtime, "is_process_stopped", lambda pid: pid == 4242)
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: True)
    info = runtime.detect_runtime(Settings(), pid_file=None)
    assert info.state == "STALE"
    assert info.pid == 4242
    assert any("stopped by SIGSTOP" in warning for warning in info.warnings)
    assert not any("did not answer as an XGPT API" in warning for warning in info.warnings)


def test_detect_runtime_trusts_health_pid_and_reports_service_mode(monkeypatch: Any) -> None:
    service = runtime.ServiceInfo(manager="runit", state="running", pid=30982)
    monkeypatch.setattr(runtime, "is_xgpt_process", lambda pid: pid == 30982)
    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "python -m xgpt_os.launcher serve")
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    info = runtime.detect_runtime(
        Settings(),
        health={"status": "ok", "version": runtime.__version__, "pid": 30982, "uptime_seconds": 12.5},
        pid_file=None,
        service=service,
    )
    assert info.state == "RUNNING"
    assert info.mode == "service"
    assert info.pid == 30982
    assert info.pid_source == "health"
    assert info.uptime_seconds == 12.5
    assert info.warnings == []


def test_detect_runtime_marks_stale_pid_file(monkeypatch: Any, tmp_path: Path) -> None:
    pid_file = tmp_path / ".xgpt-runtime.pid"
    pid_file.write_text("999999", encoding="utf-8")
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: False)
    monkeypatch.setattr(runtime, "process_alive", lambda _pid: False)
    info = runtime.detect_runtime(Settings(), pid_file=pid_file)
    assert info.state == "STOPPED"
    assert any("999999" in artifact for artifact in info.stale_artifacts)


def test_launcher_find_running_pid_never_trusts_a_recycled_pid(
    monkeypatch: Any, tmp_path: Path
) -> None:
    pid_file = tmp_path / ".xgpt-runtime.pid"
    # A PID that belongs to this pytest process, not to an XGPT runtime.
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    monkeypatch.setattr(launcher, "PID_FILE", pid_file)
    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: False)

    assert launcher._find_running_pid() is None
    assert not pid_file.exists()


def test_launcher_stop_runtime_refuses_to_signal_a_non_xgpt_pid(monkeypatch: Any) -> None:
    monkeypatch.setattr(launcher, "_find_running_pid", lambda: 4242)
    monkeypatch.setattr(launcher, "_termux_wake_lock", lambda _enable: True)
    monkeypatch.setattr(launcher, "_NotificationWatchdog_clear", lambda: None)
    monkeypatch.setattr(runtime, "service_action", lambda *_a, **_kw: False)
    monkeypatch.setattr(runtime, "is_xgpt_process", lambda _pid: False)
    monkeypatch.setattr(launcher, "_clear_pid", lambda: None)

    def fail_kill(*_args: Any) -> None:
        raise AssertionError("must not signal a recycled PID")

    monkeypatch.setattr(launcher.os, "kill", fail_kill)
    assert launcher._stop_runtime() is True


def test_health_endpoint_reports_runtime_identity(client: TestClient) -> None:
    payload = client.get("/api/v1/health").json()
    assert payload["service"] == "xgpt-os"
    assert isinstance(payload["pid"], int)
    assert payload["pid"] > 0
    assert payload["uptime_seconds"] >= 0
    assert payload["mode"] in {"service", "daemon", "foreground", "external"}
    assert "supervisor" in payload


def test_runtime_endpoint_requires_session(client: TestClient) -> None:
    assert client.get("/api/v1/runtime").status_code == 401


def test_system_endpoint_reports_a_reconciled_runtime(
    client: TestClient, authenticated: Any
) -> None:
    headers = authenticated()
    payload = client.get("/api/v1/system", headers=headers).json()
    runtime_info = payload["runtime"]
    assert runtime_info["state"] in {"RUNNING", "DEGRADED"}
    assert runtime_info["port"] == 41813
    assert "service" in runtime_info
    assert isinstance(runtime_info["warnings"], list)


def test_system_endpoint_derives_state_instead_of_printing_literals(
    app_factory: Any,
) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": "http://testserver"},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert headers.status_code == 200, headers.text
        auth = {
            "Origin": "http://testserver",
            "X-CSRF-Token": client.cookies.get("xgpt_csrf"),
        }
        payload = client.get("/api/v1/system", headers=auth).json()

    # No mission has run, so the in-process supervisor is idle, not "RUNNING".
    assert payload["supervisor"]["state"] == "IDLE"
    assert payload["supervisor"]["active_tasks"] == 0
    assert payload["api"]["state"] == "SERVING"
    assert payload["api"]["origin_policy"] == "strict"
    assert payload["api"]["remote_binding"] is False
    assert payload["policy"]["state"] == "ACTIVE"
    assert payload["policy"]["registered_actions"] == len(
        payload["execution_gateway"]["registered_actions"]
    )


def test_run_server_loads_core_env_before_starting(monkeypatch: Any) -> None:
    import dotenv
    import uvicorn

    from xgpt_os import server

    loaded: list[Path] = []
    started: list[dict[str, Any]] = []
    monkeypatch.setattr(
        dotenv, "load_dotenv", lambda path, override=False: loaded.append(Path(path))
    )
    monkeypatch.setattr(uvicorn, "run", lambda *_a, **kw: started.append(kw))
    monkeypatch.setattr(server.Settings, "from_env", classmethod(lambda _cls: Settings()))

    server.run_server()

    assert loaded and loaded[0].name == ".env"
    assert started and started[0]["port"] == 41813


def test_shell_or_tool_mentioning_xgpt_is_not_a_runtime(monkeypatch: Any) -> None:
    """A recycled PID whose command line merely mentions the project is safe."""

    monkeypatch.setattr(runtime, "process_alive", lambda _pid: True)

    monkeypatch.setattr(
        runtime,
        "read_cmdline",
        lambda _pid: "zsh -c cd /home/XGPT && grep -n xgpt_os launcher.py serve",
    )
    assert runtime.is_xgpt_process(4242) is False

    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "grep -rn xgpt_os launcher.py")
    assert runtime.is_xgpt_process(4242) is False

    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "/usr/bin/env python3 -m xgpt_os serve")
    assert runtime.is_xgpt_process(4242) is True
