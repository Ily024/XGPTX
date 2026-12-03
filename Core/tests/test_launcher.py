from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from xgpt_os import launcher
from xgpt_os.config import Settings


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


def test_status_command_reports_unavailable_without_starting_runtime(
    monkeypatch: Any, capsys: Any
) -> None:
    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(launcher, "probe_health", lambda _settings: None)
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
