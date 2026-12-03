from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bootstrap-ubuntu.sh"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run(
        [bash, str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_ubuntu_bootstrap_script_has_valid_bash_syntax() -> None:
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(
        [bash, "-n", str(SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_bootstrap_help_is_available_without_running_setup() -> None:
    result = _run("--help")
    assert result.returncode == 0, result.stderr
    assert "--system-deps" in result.stdout
    assert "--add-to-path" in result.stdout


def test_bootstrap_refuses_existing_unrelated_paths_without_deleting_data() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert 'if [[ -e "$DEST" || -L "$DEST" ]]' in script
    assert 'fail "${DEST} exists and is not XGPT; left untouched.' in script
    assert "git clone --depth 1 --branch main" in script
    assert "rm -rf" not in script
    assert "mv --" not in script
    assert "reset --hard" not in script


def test_system_and_path_changes_require_separate_authorization() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert "INSTALL_SYSTEM_DEPS=0" in script
    assert "AUTHORIZE_PROJECT_INSTALL=0" in script
    assert "ADD_TO_PATH=0" in script
    assert "--system-deps" in script
    assert "--add-to-path" in script
    assert "python3-venv" in script
    assert "Install git, Python, Node.js and npm via apt" in script
    assert "confirm_path_setup_if_needed" in script
