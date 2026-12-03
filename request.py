#!/usr/bin/env python3
"""Local XGPT entry point. The application implementation lives under ./Core."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
CORE = ROOT / "Core"
VENV = CORE / ".venv"

# Ensure Core/ is importable even when the xgpt-os package is not installed
# (e.g. on Termux where editable install may fail due to missing Rust toolchain).
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))


def _private_python() -> Path:
    if sys.platform == "win32":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def _venv_python_healthy(python: Path) -> bool:
    if not python.is_file():
        return False
    try:
        result = subprocess.run(
            [str(python), "-c", "import fastapi, uvicorn, httpx, dotenv"],
            check=False,
            capture_output=True,
            timeout=8,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _ensure_dependencies_installed() -> None:
    """Install or self-heal project dependencies when the private venv is missing or broken."""
    installer = ROOT / "Installer.py"
    if not _venv_python_healthy(_private_python()) and installer.is_file():
        print(
            "Private environment missing or broken; repairing dependencies automatically…"
        )
        subprocess.run(
            [sys.executable, str(installer), "--repair", "--skip-frontend"],
            check=True,
            cwd=ROOT,
        )


def _use_private_environment() -> None:
    """Run with dependencies installed by Installer.py, from any working directory."""
    python = _private_python()
    if _venv_python_healthy(python) and Path(sys.prefix).resolve() != VENV.resolve():
        os.execv(
            str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]]
        )


def _load_core() -> None:
    if not CORE.is_dir():
        raise SystemExit(
            "Core/ is missing. Run Installer.py --check or restore the project folder."
        )
    core_path = str(CORE)
    if core_path not in sys.path:
        sys.path.insert(0, core_path)
    from dotenv import load_dotenv

    load_dotenv(CORE / ".env", override=False)


def _status() -> int:
    from xgpt_os.config import Settings

    settings = Settings.from_env()
    hostname = f"[{settings.host}]" if ":" in settings.host else settings.host
    url = f"http://{hostname}:{settings.port}/api/v1/health"
    try:
        with urlopen(url, timeout=3) as response:
            if response.status != 200:
                print(f"XGPT API responded with HTTP {response.status}.")
                return 1
            body = response.read(8_192)
    except (OSError, URLError) as error:
        print(
            f"XGPT API is not reachable at {hostname}:{settings.port} ({error.__class__.__name__})."
        )
        return 1
    try:
        import json

        health = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        print("XGPT API returned an invalid health response.")
        return 1
    state = health.get("status", "unknown") if isinstance(health, dict) else "unknown"
    version = (
        health.get("version", "unknown") if isinstance(health, dict) else "unknown"
    )
    print(f"XGPT OS API: {state} · version {version} · loopback port {settings.port}")
    return 0 if state == "ok" else 1


def main() -> int:
    if "-h" not in sys.argv and "--help" not in sys.argv:
        _ensure_dependencies_installed()
    _use_private_environment()
    parser = argparse.ArgumentParser(
        prog="request.py",
        description=(
            "Start or inspect the local XGPT OS runtime. Main application files are in Core/."
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("run", "status", "pairing-code"),
        default="run",
        help=(
            "run the local API (default), check its health, "
            "or display an active one-time pairing code"
        ),
    )
    args = parser.parse_args()

    try:
        _load_core()
    except ImportError as error:
        print(
            f"XGPT dependencies are missing ({error.name}). Run Installer.py first.",
            file=sys.stderr,
        )
        return 2

    if args.command == "status":
        return _status()
    if args.command == "pairing-code":
        from xgpt_os.config import Settings
        from xgpt_os.security import read_pairing_code

        settings = Settings.from_env()
        code = read_pairing_code(settings.data_dir / "pairing-code.json")
        if code is None:
            print(
                "No active pairing code. Start or restart XGPT, then try again.",
                file=sys.stderr,
            )
            return 1
        print("One-time pairing code (private; share only with your own XGPT UI):")
        print(code)
        return 0

    from xgpt_os.__main__ import main as runtime_main

    runtime_main(["serve"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
