from __future__ import annotations

import json
import signal
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from xgpt_os import launcher
from xgpt_os.config import ProviderConfig, Settings


@pytest.fixture(autouse=True)
def _skip_dashboard_auto_sync(monkeypatch: Any) -> None:
    """Launcher startup tests must not touch Git or the real remote."""

    monkeypatch.setattr(launcher, "_auto_sync_before_dashboard", lambda: None)


class _Response:
    status = 200

    def __init__(self, payload: object):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self, _limit: int) -> bytes:
        return self.payload


def test_provider_list_distinguishes_optional_keys_from_missing_keys(
    monkeypatch: Any, capsys: Any
) -> None:
    monkeypatch.delenv("XGPT_OPTIONAL_TEST_KEY", raising=False)
    monkeypatch.delenv("XGPT_REQUIRED_TEST_KEY", raising=False)
    providers = [
        ProviderConfig(
            id="optional-gateway",
            name="Optional Gateway",
            base_url="https://example.invalid/v1",
            model="free-model",
            api_key_env="XGPT_OPTIONAL_TEST_KEY",
            key_optional=True,
        ),
        ProviderConfig(
            id="required-gateway",
            name="Required Gateway",
            base_url="https://example.invalid/v1",
            model="paid-model",
            api_key_env="XGPT_REQUIRED_TEST_KEY",
        ),
    ]
    monkeypatch.setattr(
        launcher, "_load_settings", lambda: SimpleNamespace(provider_configs=providers)
    )

    assert launcher._cmd_provider("list", None) == 0

    output = capsys.readouterr().out
    assert "optional-gateway" in output
    assert "no key needed (optional key unset)" in output
    assert "missing $XGPT_OPTIONAL_TEST_KEY" not in output
    assert "missing $XGPT_REQUIRED_TEST_KEY" in output


def test_dashboard_and_health_urls_format_ipv6_loopback() -> None:
    settings = Settings(host="::1", port=41813)
    assert launcher.dashboard_url(settings) == "http://[::1]:41813/"
    assert launcher.health_url(settings) == "http://[::1]:41813/api/v1/health"


def test_probe_health_accepts_only_the_xgpt_service(monkeypatch: Any) -> None:
    settings = Settings()
    monkeypatch.setattr(
        launcher,
        "urlopen",
        lambda _url, timeout: _Response({"service": "xgpt-os", "status": "ok"}),
    )
    assert launcher.probe_health(settings) == {"service": "xgpt-os", "status": "ok"}

    monkeypatch.setattr(
        launcher,
        "urlopen",
        lambda _url, timeout: _Response({"service": "unrelated", "status": "ok"}),
    )
    assert launcher.probe_health(settings) is None


def test_probe_health_rejects_invalid_json(monkeypatch: Any) -> None:
    class InvalidResponse(_Response):
        def read(self, _limit: int) -> bytes:
            return b"not-json"

    monkeypatch.setattr(launcher, "urlopen", lambda _url, timeout: InvalidResponse({}))
    assert launcher.probe_health(Settings()) is None


def test_probe_health_retries_one_transient_transport_failure(monkeypatch: Any) -> None:
    calls = 0

    def flaky(_url: str, timeout: float) -> _Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("runtime busy with startup catalog refresh")
        return _Response({"service": "xgpt-os", "status": "ok"})

    monkeypatch.setattr(launcher, "urlopen", flaky)
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)

    assert launcher.probe_health(Settings())["status"] == "ok"
    assert calls == 2


def test_probe_health_reports_stopped_only_after_all_attempts_fail(
    monkeypatch: Any,
) -> None:
    calls = 0

    def down(_url: str, timeout: float) -> _Response:
        nonlocal calls
        calls += 1
        raise OSError("connection refused")

    monkeypatch.setattr(launcher, "urlopen", down)
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)

    assert launcher.probe_health(Settings()) is None
    assert calls == 2


def test_status_command_reports_unavailable_without_starting_runtime(
    monkeypatch: Any, capsys: Any
) -> None:
    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(launcher, "probe_health", lambda _settings: None)
    # A real runtime may be running elsewhere on Termux; this test is about the
    # reporting path, so isolate the process scan as well.
    monkeypatch.setattr(launcher, "_find_running_pid", lambda: None)
    assert launcher.main(["status"]) == 1
    assert "XGPT is not running" in capsys.readouterr().out


def test_pairing_code_command_displays_only_a_valid_unexpired_code(
    monkeypatch: Any, capsys: Any, tmp_path: Path
) -> None:
    settings = Settings(data_dir=tmp_path)
    code = "Aa9_-0123456789xyz"
    expiry = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    (tmp_path / "pairing-code.json").write_text(
        json.dumps({"code": code, "expires_at": expiry}), encoding="utf-8"
    )
    monkeypatch.setattr(launcher, "_load_settings", lambda: settings)

    assert launcher.main(["pairing-code"]) == 0
    output = capsys.readouterr().out
    assert code in output
    assert "private" in output

    (tmp_path / "pairing-code.json").write_text(
        json.dumps({"code": "\u001b[31munsafe", "expires_at": expiry}),
        encoding="utf-8",
    )
    assert launcher.main(["pairing-code"]) == 1
    assert "unsafe" not in capsys.readouterr().out


def test_dashboard_command_reuses_an_existing_healthy_instance(
    monkeypatch: Any, tmp_path: Path
) -> None:
    index = tmp_path / "index.html"
    index.write_text("dashboard", encoding="utf-8")
    monkeypatch.setattr(launcher, "FRONTEND_INDEX", index)
    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(
        launcher,
        "probe_health",
        lambda _settings: {"service": "xgpt-os", "status": "ok"},
    )
    shown: list[tuple[Settings, bool]] = []
    monkeypatch.setattr(
        launcher,
        "_show_dashboard",
        lambda settings, *, no_browser: shown.append((settings, no_browser)),
    )

    assert launcher.main(["dashboard", "--no-browser"]) == 0
    assert shown == [(Settings(), True)]


def test_dashboard_command_starts_runtime_from_core_and_waits_for_exit(
    monkeypatch: Any, tmp_path: Path
) -> None:
    index = tmp_path / "index.html"
    index.write_text("dashboard", encoding="utf-8")
    monkeypatch.setattr(launcher, "FRONTEND_INDEX", index)
    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(launcher, "probe_health", lambda _settings: None)
    monkeypatch.setattr(launcher, "_find_running_pid", lambda: None)
    # Port selection depends on the live loopback state; keep this unit test
    # deterministic even while the real XGPT runtime occupies 41813.
    monkeypatch.setattr(launcher, "_pick_free_port", lambda _host, port: port)
    # On Termux this subprocess.run would call Popen internally and collide with
    # the fake Popen installed below; wake-lock behaviour is tested separately.
    monkeypatch.setattr(launcher, "_termux_wake_lock", lambda _enable: True)
    monkeypatch.setattr(
        launcher,
        "_wait_for_health",
        lambda _settings, _process, _timeout: {"service": "xgpt-os", "status": "ok"},
    )
    shown: list[Settings] = []
    monkeypatch.setattr(
        launcher,
        "_show_dashboard",
        lambda settings, *, no_browser: shown.append(settings),
    )

    class FakeProcess:
        def poll(self) -> None:
            return None

        def wait(self) -> int:
            return 0

    launched: list[tuple[list[str], Path]] = []

    def fake_popen(command: list[str], *, cwd: Path) -> FakeProcess:
        launched.append((command, cwd))
        return FakeProcess()

    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
    assert launcher.main(["--no-browser"]) == 0
    assert launched == [([sys.executable, "-m", "xgpt_os", "serve"], launcher.CORE)]
    assert shown == [Settings()]


def test_serve_clears_a_stopped_runtime_instead_of_reporting_a_foreign_port(
    monkeypatch: Any, capsys: Any
) -> None:
    from xgpt_os import server as server_module

    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(launcher, "probe_health", lambda _settings: None)
    monkeypatch.setattr(launcher.runtime_state, "scan_xgpt_pids", lambda **_kw: [4242])
    monkeypatch.setattr(launcher.runtime_state, "is_process_stopped", lambda pid: pid == 4242)
    monkeypatch.setattr(launcher.runtime_state, "port_is_open", lambda *_a, **_kw: False)
    monkeypatch.setattr(launcher, "_clear_pid", lambda: None)
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(launcher.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    started: list[bool] = []
    monkeypatch.setattr(server_module, "run_server", lambda: started.append(True))

    assert launcher.main(["serve"]) == 0
    assert killed == [(4242, signal.SIGKILL)]
    assert started == [True]
    assert "stopped" in capsys.readouterr().out.lower()


def test_serve_still_refuses_a_genuinely_occupied_port(monkeypatch: Any, capsys: Any) -> None:
    from xgpt_os import server as server_module

    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(launcher, "probe_health", lambda _settings: None)
    monkeypatch.setattr(launcher.runtime_state, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(launcher.runtime_state, "port_is_open", lambda *_a, **_kw: True)
    started: list[bool] = []
    monkeypatch.setattr(server_module, "run_server", lambda: started.append(True))

    assert launcher.main(["serve"]) == 1
    assert started == []
    assert "non-XGPT process" in capsys.readouterr().err


def test_show_dashboard_opens_a_single_use_auto_pair_fragment(
    monkeypatch: Any, tmp_path: Path
) -> None:
    from xgpt_os.security import consume_handoff_token

    settings = Settings(data_dir=tmp_path)
    opened: list[str] = []

    def fake_open(url: str) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(launcher, "_open_browser", fake_open)
    launcher._show_dashboard(settings, no_browser=False)

    assert opened and opened[0].startswith("http://127.0.0.1:41813/#handoff=")
    token = opened[0].split("#handoff=", 1)[1]
    assert token
    assert consume_handoff_token(tmp_path, token) is True
    # The token is single-use and is removed from disk after exchange.
    assert consume_handoff_token(tmp_path, token) is False


def test_show_dashboard_without_browser_never_writes_a_handoff_secret(
    monkeypatch: Any, tmp_path: Path
) -> None:
    from xgpt_os.security import HANDOFF_FILENAME

    settings = Settings(data_dir=tmp_path)
    monkeypatch.setattr(
        launcher, "_open_browser", lambda _url: (_ for _ in ()).throw(AssertionError)
    )
    launcher._show_dashboard(settings, no_browser=True)
    assert not (tmp_path / HANDOFF_FILENAME).exists()


def test_update_refuses_to_run_outside_a_git_checkout(
    monkeypatch: Any, tmp_path: Path, capsys: Any
) -> None:
    monkeypatch.setattr(launcher, "CORE", tmp_path / "Core")
    assert launcher._update_dashboard(check_only=True) == 1
    assert "not installed from a Git checkout" in capsys.readouterr().err


def test_termux_service_run_script_executes_xgpt_serve(
    tmp_path: Path, monkeypatch: Any
) -> None:
    prefix = tmp_path / "prefix"
    (prefix / "var" / "service").mkdir(parents=True)
    (prefix / "bin").mkdir()
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setattr(launcher.shutil, "which", lambda name: None)

    assert launcher._install_termux_service() == 0
    script = (prefix / "var" / "service" / "xgpt" / "run").read_text()
    assert script.startswith("#!")
    assert "exec" in script
    assert "serve" in script
    assert len(script.splitlines()) >= 3


def test_import_legacy_command_uses_canonical_database_path(
    monkeypatch: Any, tmp_path: Path, capsys: Any
) -> None:
    source = tmp_path / "old.sqlite3"
    source.write_bytes(b"sqlite")
    seen: dict[str, Any] = {}

    class FakeDatabase:
        def __init__(self, path: Path) -> None:
            seen["path"] = path

        def import_legacy_database(self, source_path: Path) -> dict[str, int]:
            seen["source"] = source_path
            return {"missions": 1, "messages": 1, "mission_events": 0, "approvals": 0, "memories": 0}

    monkeypatch.setattr("xgpt_os.database.Database", FakeDatabase)
    settings = Settings(environment="test", data_dir=tmp_path / "state")
    monkeypatch.setattr(launcher, "_load_settings", lambda: settings)

    assert launcher.main(["import-legacy", str(source)]) == 0

    output = capsys.readouterr().out
    assert "Legacy import complete" in output
    assert "missions=1" in output
    assert seen["path"] == settings.database_path
    assert seen["source"].name == "old.sqlite3"


def test_backup_command_uses_canonical_database_path(
    monkeypatch: Any, tmp_path: Path, capsys: Any
) -> None:
    seen: dict[str, Any] = {}

    class FakeDatabase:
        def __init__(self, path: Path) -> None:
            seen["path"] = path

        def backup_to(self, destination: Path) -> Path:
            seen["destination"] = destination
            return destination

    monkeypatch.setattr("xgpt_os.database.Database", FakeDatabase)
    settings = Settings(environment="test", data_dir=tmp_path / "state")
    monkeypatch.setattr(launcher, "_load_settings", lambda: settings)
    destination = tmp_path / "copy.sqlite3"

    assert launcher.main(["backup", str(destination)]) == 0

    output = capsys.readouterr().out
    assert "Verified backup" in output
    assert seen["path"] == settings.database_path
    assert seen["destination"] == destination


# --------------------------------------------------------------------------
# Termux:Boot must prefer runit supervision. A runtime killed by Android's
# low-memory killer has to come back on its own, which the unsupervised
# daemon cannot do.
# --------------------------------------------------------------------------
def test_boot_script_prefers_runit_supervision(
    tmp_path: Path, monkeypatch: Any
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    prefix = tmp_path / "prefix"
    (prefix / "var" / "service" / "xgpt").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setattr(launcher.shutil, "which", lambda name: "/usr/bin/Xgpt")

    assert launcher._install_termux_boot() == 0
    script = (home / ".termux" / "boot" / "start-xgpt.sh").read_text()
    assert "sv up xgpt" in script
    assert 'SVDIR="$PREFIX/var/service"' in script
    assert "down" in script  # an explicit `Xgpt stop` survives a reboot
    assert "dashboard --daemon --no-browser" in script  # fallback only
    assert oct((home / ".termux" / "boot" / "start-xgpt.sh").stat().st_mode)[-3:] == "700"


def test_boot_script_falls_back_without_runit(
    tmp_path: Path, monkeypatch: Any
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setattr(launcher.shutil, "which", lambda name: "/usr/bin/Xgpt")

    assert launcher._install_termux_boot() == 0
    script = (home / ".termux" / "boot" / "start-xgpt.sh").read_text()
    assert "sv up xgpt" in script  # guarded by the directory check
    assert 'if [ -d "$SVDIR/xgpt" ]' in script
    assert "dashboard --daemon --no-browser" in script


def test_provider_list_reads_the_private_credential_store(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    """The CLI must not report "missing $KEY" for a key the runtime already has."""
    import json as _json

    data_dir = tmp_path / "state"
    data_dir.mkdir()
    (data_dir / "provider-credentials.json").write_text(
        _json.dumps({"version": 1, "keys": {"GROQ_API_KEY": "test-key-value"}}),
        encoding="utf-8",
    )
    settings = Settings(
        environment="test",
        data_dir=data_dir,
        provider_configs=(
            ProviderConfig(
                id="groq-auto",
                name="Groq",
                base_url="https://api.groq.com/openai/v1",
                model="llama-3.3-70b-versatile",
                api_key_env="GROQ_API_KEY",
            ),
        ),
    )
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(launcher, "_load_settings", lambda: settings)

    assert launcher._cmd_provider(None, None) == 0
    out = capsys.readouterr().out
    assert "key set" in out
    assert "missing $GROQ_API_KEY" not in out
    assert "1 key(s) loaded from the private credential store" in out
    assert "test-key-value" not in out
