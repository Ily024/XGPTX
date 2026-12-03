from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
INSTALLER_PATH = REPOSITORY_ROOT / "Installer.py"


def _load_installer() -> ModuleType:
    module = ModuleType("xgpt_installer_test")
    module.__file__ = str(INSTALLER_PATH)
    source = INSTALLER_PATH.read_text(encoding="utf-8")
    exec(compile(source, str(INSTALLER_PATH), "exec"), module.__dict__)
    return module


def test_pip_progress_reports_real_bytes_speed_and_running_total() -> None:
    installer = _load_installer()
    progress = installer._PipProgress()

    progress.feed("Downloading pydantic-2.9.2-py3-none-any.whl (435 kB)")
    progress.feed("  \u2501\u2501\u2501 435.0/435.0 kB 3.2 MB/s eta 0:00:00")
    assert progress.total == 435_000
    assert progress.downloaded == 435_000
    assert progress.speed_bps == 3_200_000
    assert "pydantic" in progress.package

    progress.feed("Downloading httpcore-1.0.7-py3-none-any.whl (78 kB)")
    assert progress.total == 513_000
    assert progress.downloaded == 435_000

    progress.finish()
    assert progress.downloaded == 513_000
    assert progress.stage == "complete"


def test_npm_progress_counts_real_fetches_not_invented_bytes() -> None:
    installer = _load_installer()
    progress = installer._NpmProgress()
    progress.feed("npm http fetch GET 200 https://registry.npmjs.org/vite 12ms")
    progress.feed("npm http fetch GET 200 https://registry.npmjs.org/react 9ms")
    progress.feed("added 231 packages in 18s")
    assert progress.fetched == 2
    assert progress.downloaded == 0.0
    assert progress.total == 0.0
    assert "231" in progress.stage


def test_installer_ui_writes_honest_non_tty_progress() -> None:
    import io

    installer = _load_installer()
    stream = io.StringIO()
    ui = installer._InstallerUI(stream=stream, color=False)
    ui.banner(version="test", environment="Termux", python="3.14.0", arch="arm64")
    ui.begin([("Virtual environment", 1), ("Core package", 1)])
    ui.start_step(0)
    ui.activity("downloading", downloaded=2_000_000, total=4_000_000)
    ui.finish_step("venv ready")
    ui.start_step(1)
    ui.finish_step("core installed")
    ui.summary()
    output = stream.getvalue()

    assert "XGPT OS" in output
    assert "50%" in output
    assert "COMPLETE" in output
    assert "Installation ranking" in output
    assert "\x1b[" not in output

    sized = io.StringIO()
    live_ui = installer._InstallerUI(stream=sized, color=False)
    live_ui.tty = True
    live_ui.begin([("Core package", 1)])
    live_ui.start_step(0)
    live_ui.activity("downloading", downloaded=2_000_000, total=4_000_000)
    assert "2.0 MB/4.0 MB" in sized.getvalue()
    assert "50%" in sized.getvalue()


def test_installer_writes_exact_case_user_command_to_requested_directory(
    monkeypatch: Any, tmp_path: Path
) -> None:
    installer = _load_installer()
    python = tmp_path / "private python"
    python.write_text("test interpreter", encoding="utf-8")
    monkeypatch.setattr(installer, "_python_in_venv", lambda: python)
    target = installer._install_user_command(tmp_path / "bin")

    expected_name = "Xgpt.cmd" if sys.platform == "win32" else "Xgpt"
    assert target.name == expected_name
    assert "-m xgpt_os.launcher" in target.read_text(encoding="utf-8")
    if sys.platform != "win32":
        assert target.stat().st_mode & 0o111


def test_installer_refuses_to_overwrite_unrelated_user_command(
    monkeypatch: Any, tmp_path: Path
) -> None:
    installer = _load_installer()
    python = tmp_path / "python"
    python.write_text("test interpreter", encoding="utf-8")
    monkeypatch.setattr(installer, "_python_in_venv", lambda: python)
    directory = tmp_path / "bin"
    directory.mkdir()
    target = directory / ("Xgpt.cmd" if sys.platform == "win32" else "Xgpt")
    target.write_text("user-owned command", encoding="utf-8")

    with pytest.raises(SystemExit, match="Refusing to overwrite"):
        installer._install_user_command(directory)
    assert target.read_text(encoding="utf-8") == "user-owned command"


@pytest.mark.skipif(sys.platform == "win32", reason="shell startup files are POSIX-specific")
def test_add_to_path_is_idempotent_and_only_touches_user_shell_files(
    monkeypatch: Any, tmp_path: Path
) -> None:
    installer = _load_installer()
    directory = tmp_path / "custom tools" / "bin"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    changed = installer._add_directory_to_shell_path(directory)
    assert changed == [tmp_path / ".profile", tmp_path / ".bashrc"]
    for startup_file in changed:
        contents = startup_file.read_text(encoding="utf-8")
        assert "# >>> XGPT command PATH >>>" in contents
        assert str(directory) in contents

    shell = shutil.which("sh")
    if shell:
        result = subprocess.run(
            [shell, "-c", '. "$1"; printf "%s" "$PATH"', "sh", str(tmp_path / ".profile")],
            check=False,
            capture_output=True,
            text=True,
            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
            timeout=5,
        )
        assert result.returncode == 0
        assert result.stdout.split(":", maxsplit=1)[0] == str(directory)

    assert installer._add_directory_to_shell_path(directory) == []
    assert all((tmp_path / name).exists() for name in (".profile", ".bashrc"))


def test_command_dir_override_controls_launcher_destination(tmp_path: Path) -> None:
    installer = _load_installer()
    target = tmp_path / "isolated-b8d1" / "bin"
    installer.COMMAND_DIR_OVERRIDE = target
    assert installer._user_command_directory() == target


def test_scoped_cleanup_never_rewrites_an_existing_installation(
    tmp_path: Path,
) -> None:
    installer = _load_installer()
    active = tmp_path / "active-bin"
    active.mkdir()
    other = tmp_path / "other-bin"
    other.mkdir()
    decoy = other / "Xgpt"
    original = "#!/bin/sh\nexec '/real/install/Core/.venv/bin/python' -m xgpt_os.launcher \"$@\"\n"
    decoy.write_text(original, encoding="utf-8")

    result = installer._clean_stale_shadow_commands(active, scoped=True)

    assert result == []
    assert decoy.read_text(encoding="utf-8") == original
