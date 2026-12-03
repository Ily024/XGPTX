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
