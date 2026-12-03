from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_repository_root_exposes_only_the_two_entrypoints_and_core_directory() -> None:
    visible_entries = {
        path.name for path in REPOSITORY_ROOT.iterdir() if not path.name.startswith(".")
    }
    assert visible_entries == {"request.py", "Installer.py", "Core"}
    assert (REPOSITORY_ROOT / "Core").is_dir()
    assert (REPOSITORY_ROOT / "request.py").is_file()
    assert (REPOSITORY_ROOT / "Installer.py").is_file()


def test_root_request_entrypoint_shows_help_without_starting_the_runtime() -> None:
    result = subprocess.run(
        [sys.executable, str(REPOSITORY_ROOT / "request.py"), "--help"],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0
    assert "{run,status,pairing-code}" in result.stdout
