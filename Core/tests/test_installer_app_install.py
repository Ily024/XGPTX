from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
INSTALLER_PATH = REPOSITORY_ROOT / "Installer.py"


def _load_installer() -> ModuleType:
    module = ModuleType("xgpt_installer_app_test")
    module.__file__ = str(INSTALLER_PATH)
    source = INSTALLER_PATH.read_text(encoding="utf-8")
    exec(compile(source, str(INSTALLER_PATH), "exec"), module.__dict__)
    return module


def _fake_android_tree(root: Path, apk_bytes: bytes = b"PK\x03\x04fake-apk") -> Path:
    """Create a minimal android/ tree the installer will accept."""
    android = root / "android"
    (android / "app" / "build" / "outputs").mkdir(parents=True)
    (android / "build_apk.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (android / "app" / "build" / "outputs" / "xgpt.apk").write_bytes(apk_bytes)
    return android


class _Result:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_install_app_without_source_returns_nonzero(tmp_path: Path) -> None:
    installer = _load_installer()
    monkey_root = tmp_path / "empty_repo"
    monkey_root.mkdir()
    installer.ROOT = monkey_root  # no android/ directory at all
    assert installer._install_standalone_app() == 1


def test_install_app_does_not_report_success_from_a_previous_install(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Regression: an existing install must never make a failed route pass.

    Reproduction (pre-fix): `pm install` failed with MANAGE_USERS, yet the
    function printed "Installed" because `pm path` still found the old app.
    """
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)

    # Build is a no-op; the APK file already exists.
    monkeypatch.setattr(installer, "_run", lambda *a, **k: None)

    # lastUpdateTime never moves: the pre-existing install stays untouched.
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 10:00:00")

    # Every pm route fails (MIUI MANAGE_USERS behaviour).
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda *a, **k: _Result(returncode=255, stderr="SecurityException: MANAGE_USERS"),
    )
    # Keep the fast routes out of the way so the test never touches the device.
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)

    assert installer._install_standalone_app() == 1


def test_install_app_succeeds_only_when_the_install_stamp_moves(
    tmp_path: Path, monkeypatch: Any
) -> None:
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)
    monkeypatch.setattr(installer, "_run", lambda *a, **k: None)

    # First call = stamp before the routes; later calls = a genuinely new one.
    calls = {"n": 0}

    def _stamp() -> str:
        calls["n"] += 1
        return "" if calls["n"] == 1 else "2026-12-01 17:55:00"

    monkeypatch.setattr(installer, "_capsule_last_update", _stamp)

    def _run_ok(cmd: Any = None, **kwargs: Any) -> _Result:
        argv = list(cmd or [])
        if argv[:2] == ["pm", "path"]:
            return _Result(0, stdout="package:/data/app/com.xgpt.os/base.apk\n")
        if argv[:2] == ["pm", "install"]:
            return _Result(0, stdout="Success\n")
        return _Result(0, stdout="")

    monkeypatch.setattr(installer.subprocess, "run", _run_ok)
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)

    assert installer._install_standalone_app() == 0


def test_install_app_build_failure_returns_nonzero(tmp_path: Path, monkeypatch: Any) -> None:
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("build exploded")

    monkeypatch.setattr(installer, "_run", _boom)
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    assert installer._install_standalone_app() == 1


def test_route_succeeded_never_accepts_failure_output() -> None:
    installer = _load_installer()
    assert not installer._route_succeeded("", "2026-12-01 10:00:00")
    assert not installer._route_succeeded(None, "2026-12-01 10:00:00")
    assert not installer._route_succeeded(
        "Failure [INSTALL_FAILED_INVALID_APK]", "2026-12-01 10:00:00"
    )


def test_route_succeeded_uses_stamp_when_readable(tmp_path: Path, monkeypatch: Any) -> None:
    """Readable stamp + unchanged value = NOT a fresh install, even with 'Success'."""
    installer = _load_installer()
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: True)
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 10:00:00")
    assert not installer._route_succeeded("Success\n", "2026-12-01 10:00:00")

    # A moved stamp is a fresh install.
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 11:00:00")
    assert installer._route_succeeded("Success\n", "2026-12-01 10:00:00")


def test_route_succeeded_degrades_gracefully_when_stamp_unreadable(
    monkeypatch: Any,
) -> None:
    """No DUMP permission (Termux uid) must not block a genuine install.

    `pm install` prints `Success` only after the session commits, and stdout
    is captured per-call, so route-scoped Success + a resolvable package is
    already a fresh-install witness; the stamp is defence in depth on top of
    it, not a precondition.
    """
    installer = _load_installer()
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: True)
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "")
    # before and after both unreadable -> pm Success + pm path is the witness
    assert installer._route_succeeded("Success\n", "")
    # before readable, after unreadable (DUMP lost mid-run) -> still accepted:
    # the Success line itself is route-scoped and cannot come from an old run
    assert installer._route_succeeded("Success\n", "2026-12-01 10:00:00")
    # ... but Success without a resolvable package is never accepted
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: False)
    assert not installer._route_succeeded("Success\n", "")
