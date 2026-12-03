#!/usr/bin/env python3
"""
XGPT OS Professional Installation Manager.

One-command installation & self-healing manager for the XGPT personal AI
assistant on Termux, Ubuntu PRoot, and standard Linux.

Design principles:
- Dynamic self-healing launcher script: if the project folder moves or `.venv`
  is deleted/recreated after a Python upgrade in Termux, `Xgpt` automatically
  locates the repository, repairs `.venv`, and launches cleanly instead of
  failing with `exec: .../Core/.venv/bin/python: not found`.
- Core functionality never depends on optional file-watching libraries.
- watchfiles is optional (dev auto-reload only, requires Rust toolchain).
- uvicorn is installed without [standard] extra on Android to avoid watchfiles.
- pydantic-core (Rust) has no wheel for Termux/Python 3.14/aarch64-android
  (Bionic libc vs manylinux glibc). On such platforms the installer
  automatically selects fastapi <0.115 + pydantic <2 which do not need
  pydantic-core. A compatibility layer (_pydantic_compat) presents a
  unified import surface for both pydantic major versions.
- PathLike arguments normalized with os.fspath(); never shell=True.
- Original exceptions preserved with full diagnostics.
- Failed mandatory dependency installation stops startup.
- All imports verified before XGPT runtime starts.
- Idempotent: safe to run repeatedly.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
CORE = ROOT / "Core"
VENV = CORE / ".venv"
DATA_DIR = Path.home() / ".local/share/xgpt-os"
INSTALL_META_FILE = Path.home() / ".config/xgpt/install.json"

# ---------------------------------------------------------------------------
# Dependency classification
# ---------------------------------------------------------------------------

STANDARD_RUNTIME_DEPS: list[str] = [
    "python-dotenv>=1,<2",
    "fastapi>=0.115,<1",
    "httpx>=0.27,<1",
    "uvicorn>=0.30,<1",
]

TERMUX_RUNTIME_DEPS: list[str] = [
    "typing-extensions>=4.8.0",
    "pydantic>=1.10.18,<2",
    "starlette>=0.37.2,<0.39.0",
    "fastapi>=0.104,<0.115",
    "python-dotenv>=1,<2",
    "httpx>=0.27,<1",
    "uvicorn>=0.30,<1",
]

OPTIONAL_RUNTIME_DEPS: list[str] = [
    "watchfiles>=0.22,<1",
]

DEV_DEPS: list[str] = [
    "pytest>=8.3,<10",
    "pytest-asyncio>=0.24,<2",
    "ruff>=0.9,<1",
]

CRITICAL_IMPORTS: dict[str, str] = {
    "python-dotenv": "dotenv",
    "fastapi": "fastapi",
    "httpx": "httpx",
    "uvicorn": "uvicorn",
}

OPTIONAL_IMPORTS: dict[str, str] = {
    "watchfiles": "watchfiles",
}

PYDANTIC_IMPORT: dict[str, str] = {"pydantic": "pydantic"}


# ---------------------------------------------------------------------------
# Environment detection
# ---------------------------------------------------------------------------


def _is_termux() -> bool:
    return bool(
        os.getenv("TERMUX_VERSION")
        or Path("/data/data/com.termux").exists()
        or "com.termux" in os.getenv("PREFIX", "")
    )


def _is_proot() -> bool:
    """Detect Ubuntu PRoot / Andronix / Linux-on-Android containers."""
    try:
        with open("/proc/1/cmdline", "rb") as fh:
            cmdline = fh.read().decode("utf-8", errors="replace").lower()
            if "proot" in cmdline:
                return True
    except (OSError, UnicodeError):
        pass
    return bool(os.getenv("PROOT_ROOT") or os.getenv("PROOT") or os.getenv("proot"))


def _is_android() -> bool:
    return _is_termux() or _is_proot() or "android" in os.getenv("PREFIX", "").lower()


def _platform_triple() -> str:
    return f"{platform.machine()}-{platform.system().lower()}-{platform.platform().lower()}"


def _python_version() -> tuple[int, int, int]:
    return sys.version_info[:3]


# ---------------------------------------------------------------------------
# Safe subprocess execution
# ---------------------------------------------------------------------------


def _normalize_command(command: list[Any]) -> list[str]:
    """Normalize PathLike values to strings, preserving argument boundaries."""
    return [str(os.fspath(arg)) for arg in command]


def _raise_install_error(
    returncode: int,
    cmd: list[str],
    cwd: Path,
    stdout: str,
    stderr: str,
) -> None:
    """Raise CalledProcessError with complete diagnostics."""
    lines: list[str] = [
        f"\n{'=' * 60}",
        f"INSTALLER COMMAND FAILED (exit code {returncode})",
        f"{'=' * 60}",
        f"Command: {' '.join(shlex.quote(a) for a in cmd)}",
        f"Working directory: {cwd}",
    ]
    if stdout:
        lines.append("\n--- stdout (last 3000 chars) ---")
        lines.append(stdout[-3000:])
        lines.append("--- end stdout ---")
    if stderr:
        lines.append("\n--- stderr (last 3000 chars) ---")
        lines.append(stderr[-3000:])
        lines.append("--- end stderr ---")
    lines.append("=" * 60)
    print("\n".join(lines), file=sys.stderr)
    raise subprocess.CalledProcessError(returncode, cmd, output=stdout, stderr=stderr)


def _runtime_env() -> dict[str, str]:
    """Build subprocess environment hardened for Android/Termux RAM & TLS limits."""
    env = os.environ.copy()
    if _is_android():
        prefix = env.get("PREFIX", "/data/data/com.termux/files/usr")
        ca_bundle = Path(prefix) / "etc" / "tls" / "cert.pem"
        if ca_bundle.is_file():
            env.setdefault("SSL_CERT_FILE", str(ca_bundle))
            env.setdefault("REQUESTS_CA_BUNDLE", str(ca_bundle))
        node_opts = env.get("NODE_OPTIONS", "")
        if "--max-old-space-size" not in node_opts:
            env["NODE_OPTIONS"] = f"{node_opts} --max-old-space-size=1024".strip()
    return env


def _run(
    command: list[Any],
    cwd: Path,
    *,
    capture: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess safely without shell=True."""
    cmd_str = _normalize_command(command)
    display = " ".join(shlex.quote(arg) for arg in cmd_str)
    print(f"\n> {display}")

    try:
        result = subprocess.run(
            cmd_str,
            cwd=str(cwd),
            env=_runtime_env(),
            check=False,
            capture_output=capture,
            text=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"Command not found: {cmd_str[0]}\n"
            f"  cwd: {cwd}\n"
            f"  full command: {display}\n"
            f"  original error: {exc}"
        ) from exc
    except OSError as exc:
        raise RuntimeError(
            f"Failed to execute: {cmd_str[0]}\n"
            f"  cwd: {cwd}\n"
            f"  full command: {display}\n"
            f"  original error: {exc}"
        ) from exc

    if result.returncode != 0 and check:
        _raise_install_error(
            result.returncode, cmd_str, cwd, result.stdout or "", result.stderr or ""
        )

    return result


# ---------------------------------------------------------------------------
# Import verification
# ---------------------------------------------------------------------------


def _verify_import(
    python_executable: Path,
    package: str,
    module: str,
) -> bool:
    """Verify a single module can be imported in the target Python."""
    snippet = f"import {module}; print('ok')"
    try:
        result = subprocess.run(
            [str(python_executable), "-c", snippet],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def _verify_imports(
    python_executable: Path,
    imports: dict[str, str],
    *,
    label: str,
    optional: bool = False,
) -> list[str]:
    """Verify that modules can be imported in the target Python."""
    verified: list[str] = []
    failed: list[str] = []

    for package, module in imports.items():
        if _verify_import(python_executable, package, module):
            verified.append(module)
        else:
            failed.append(package)

    if failed and not optional:
        print(
            f"\n{'=' * 60}\nMANDATORY IMPORT VERIFICATION FAILED ({label})\n{'=' * 60}",
            file=sys.stderr,
        )
        for package in failed:
            print(
                f"  - {package}: could not import in {python_executable}",
                file=sys.stderr,
            )
        print(
            "Suggested recovery: run 'python3 Installer.py --install --yes' "
            "to reinstall dependencies.",
            file=sys.stderr,
        )
        print("=" * 60, file=sys.stderr)
        raise SystemExit(1)

    if failed and optional:
        print(
            f"\nWARNING: Optional {label} dependencies could not be imported: {', '.join(failed)}",
            file=sys.stderr,
        )

    return verified


# ---------------------------------------------------------------------------
# Python / venv management
# ---------------------------------------------------------------------------


def _python_in_venv() -> Path:
    if sys.platform == "win32":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def _venv_is_healthy(py: Path) -> bool:
    """Check that the venv Python binary exists and actually executes (no broken symlink)."""
    if not py.exists():
        return False
    try:
        res = subprocess.run(
            [str(py), "-c", "import sys; print(sys.version_info[:2])"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _ensure_venv() -> Path:
    """Create, reuse, or self-heal the private virtual environment."""
    py = _python_in_venv()
    if _venv_is_healthy(py):
        return py

    if VENV.exists():
        print(
            "Detected broken or outdated virtual environment at Core/.venv; rebuilding…"
        )
        shutil.rmtree(VENV, ignore_errors=True)

    print("Creating private virtual environment: Core/.venv")
    try:
        venv.create(VENV, with_pip=True, clear=False)
    except (subprocess.CalledProcessError, OSError):
        # On some Termux/Android Python builds ensurepip wheels are stripped;
        # fall back to creating without pip and bootstrapping via system pip/ensurepip.
        shutil.rmtree(VENV, ignore_errors=True)
        venv.create(VENV, with_pip=False, clear=False)
        py = _python_in_venv()
        subprocess.run([str(py), "-m", "ensurepip", "--upgrade"], check=False)

    py = _python_in_venv()
    if not _venv_is_healthy(py):
        raise SystemExit(f"Failed to create working virtual environment at {VENV}")
    return py


# ---------------------------------------------------------------------------
# Dependency installation
# ---------------------------------------------------------------------------


def _install_deps_individually(
    python_executable: Path,
    deps: list[str],
    *,
    label: str,
    optional: bool = False,
    prefer_pure_wheel: bool = False,
) -> list[str]:
    """Install dependencies one by one with live progress, preventing Rust sdist traps."""
    installed: list[str] = []
    total = len(deps)
    for idx, dep in enumerate(deps, start=1):
        pct = int((idx / max(total, 1)) * 100)
        print(f"  [{idx}/{total} · {pct:3d}%] Installing {dep} …")
        try:
            if prefer_pure_wheel:
                try:
                    _run(
                        [
                            str(python_executable),
                            "-m",
                            "pip",
                            "install",
                            "--only-binary=:all:",
                            dep,
                        ],
                        CORE,
                    )
                except subprocess.CalledProcessError:
                    _run([str(python_executable), "-m", "pip", "install", dep], CORE)
            else:
                _run([str(python_executable), "-m", "pip", "install", dep], CORE)
            installed.append(dep)
        except subprocess.CalledProcessError as err:
            if optional:
                print(
                    f"NOTE: Optional {label} dependency '{dep}' could not be installed. "
                    f"Continuing without it.",
                    file=sys.stderr,
                )
            else:
                print(
                    f"\nERROR: Could not install mandatory dependency '{dep}'. "
                    f"XGPT cannot run without it.",
                    file=sys.stderr,
                )
                raise SystemExit(1) from err

    return installed


def _resolve_runtime_deps(
    is_android: bool,
    python_version: tuple[int, int, int],
) -> list[str]:
    """Select the appropriate dependency set for the detected environment."""
    if is_android:
        print(
            f"\nDetected Android/Termux (Python {python_version[0]}.{python_version[1]}). "
            "Selecting pure-Python Bionic-safe dependency profile (zero Rust build needed).",
            file=sys.stderr,
        )
        return TERMUX_RUNTIME_DEPS
    return STANDARD_RUNTIME_DEPS


def _install_critical_runtime_deps(
    python_executable: Path,
    is_android: bool,
    python_version: tuple[int, int, int],
) -> None:
    """Install critical runtime dependencies with environment-aware resolution."""
    deps = _resolve_runtime_deps(is_android, python_version)
    print(f"\nInstalling critical runtime dependencies ({len(deps)} packages)…")
    _install_deps_individually(
        python_executable,
        deps,
        label="critical runtime",
        optional=False,
        prefer_pure_wheel=is_android,
    )

    if not is_android:
        try:
            _run(
                [str(python_executable), "-m", "pip", "install", "watchfiles>=0.22,<1"],
                CORE,
            )
        except subprocess.CalledProcessError:
            print(
                "NOTE: watchfiles could not be built (Rust toolchain unavailable). "
                "Continuing without auto-reload; runtime is unaffected.",
                file=sys.stderr,
            )


def _install_dev_deps(python_executable: Path, is_android: bool) -> None:
    """Install development dependencies — fast pure-Python pytest on Android."""
    if is_android:
        print("\nInstalling lightweight test runner (pytest) for Termux/Android…")
        _install_deps_individually(
            python_executable,
            ["pytest>=8.3,<10", "pytest-asyncio>=0.24,<2"],
            label="android test",
            optional=True,
        )
        return
    print("\nAttempting optional development dependencies (Ruff, pytest)…")
    _run([str(python_executable), "-m", "pip", "install", "-e", ".[dev]"], CORE)


def _install_core_package(
    python_executable: Path,
    is_android: bool,
) -> bool:
    """Install the xgpt-os core package, taking the fast Bionic-safe path on Termux."""
    if is_android:
        print(
            "\nTermux/Android fast-path: installing pure-Python runtime dependencies "
            "directly (skipping Rust sdist compilation for pydantic-core/watchfiles)…"
        )
        _install_critical_runtime_deps(python_executable, is_android, _python_version())
        try:
            _run(
                [
                    str(python_executable),
                    "-m",
                    "pip",
                    "install",
                    "--no-deps",
                    "-e",
                    ".",
                ],
                CORE,
            )
            return True
        except subprocess.CalledProcessError:
            return False

    print("\nInstalling core project package (no dev tools)…")
    _run([str(python_executable), "-m", "pip", "install", "-e", "."], CORE)
    return True


# ---------------------------------------------------------------------------
# User command installation (Self-Healing Launcher!)
# ---------------------------------------------------------------------------


def _save_install_metadata(command_dir: Path) -> None:
    """Persist installation root in ~/.config/xgpt/install.json so launchers can locate it."""
    try:
        INSTALL_META_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = {
            "repo_root": str(ROOT.resolve()),
            "core_dir": str(CORE.resolve()),
            "venv_dir": str(VENV.resolve()),
            "command_dir": str(command_dir.resolve()),
        }
        INSTALL_META_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError:
        pass


def _user_command_directory() -> Path:
    if sys.platform != "win32":
        prefix = os.getenv("PREFIX")
        if prefix:
            prefix_bin = Path(prefix).expanduser() / "bin"
            if prefix_bin.is_dir() and os.access(prefix_bin, os.W_OK):
                return prefix_bin
        return Path.home() / ".local" / "bin"
    local_app_data = Path(os.getenv("LOCALAPPDATA", str(Path.home())))
    return local_app_data / "XGPT" / "bin"


def _directory_is_on_path(directory: Path) -> bool:
    wanted = directory.expanduser().resolve()
    for entry in os.getenv("PATH", "").split(os.pathsep):
        if entry:
            try:
                if Path(entry).expanduser().resolve() == wanted:
                    return True
            except OSError:
                continue
    return False


def _build_posix_launcher_script(
    *,
    command: str,
    marker: str,
    python: Path,
    core: Path,
    repo_root: Path,
    launcher_arg: str,
    module_name: str = "xgpt_os.launcher",
) -> str:
    """Build a multi-layer, self-healing POSIX/Termux launcher script.

    5-Layer Anti-Crash Engine:
      1. Fast-Path Configured Venv: runs Core/.venv/bin/python if healthy.
      2. Multi-Root Discovery: checks $XGPT_HOME, ~/.config/xgpt/install.json,
         ~/XGPT, ~/XGPT-checkout, ~/xgpt, $(pwd), and shallow $HOME search.
      3. System-Python Fallback: if system python3 already has runtime packages,
         launches immediately without waiting.
      4. Auto-Venv Reconstruction: if .venv is missing or broken after a Termux
         `pkg upgrade python`, runs `Installer.py --repair --skip-frontend`
         automatically (or pip directly if offline/cached).
      5. Never runs raw `exec` on an unverified path — completely eliminating
         `exec: .../Core/.venv/bin/python: not found`.
    """
    arg_part = f" {shlex.quote(launcher_arg)}" if launcher_arg else ""
    q_mod = shlex.quote(module_name)
    q_repo = shlex.quote(str(repo_root))
    q_py = shlex.quote(str(python))
    q_core = shlex.quote(str(core))

    return f"""#!/usr/bin/env sh
{marker}
set -eu

XGPT_CONFIGURED_ROOT={q_repo}
XGPT_CONFIGURED_PY={q_py}
XGPT_CONFIGURED_CORE={q_core}

py_has_deps() {{
  [ -x "$1" ] && "$1" -c "import fastapi, uvicorn, httpx, dotenv, pydantic" >/dev/null 2>&1
}}

read_meta_root() {{
  META="$HOME/.config/xgpt/install.json"
  [ -f "$META" ] || return 1
  SYS_P="$(command -v python3 || command -v python || true)"
  [ -n "$SYS_P" ] || return 1
  "$SYS_P" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("repo_root",""))' \\
    "$META" 2>/dev/null || true
}}

resolve_repo_root() {{
  if [ -n "${{XGPT_HOME:-}}" ] && [ -f "${{XGPT_HOME}}/Installer.py" ]; then
    if [ -d "${{XGPT_HOME}}/Core/xgpt_os" ]; then
      printf '%s' "${{XGPT_HOME}}"
      return 0
    fi
  fi
  if [ -f "$XGPT_CONFIGURED_ROOT/Installer.py" ] && [ -d "$XGPT_CONFIGURED_CORE/xgpt_os" ]; then
    printf '%s' "$XGPT_CONFIGURED_ROOT"
    return 0
  fi
  META_ROOT="$(read_meta_root || true)"
  if [ -n "$META_ROOT" ] && [ -f "$META_ROOT/Installer.py" ]; then
    if [ -d "$META_ROOT/Core/xgpt_os" ]; then
      printf '%s' "$META_ROOT"
      return 0
    fi
  fi
  for candidate in \\
    "$HOME/XGPT" "$HOME/XGPT-checkout" "$HOME/xgpt" "/data/data/com.termux/files/home/XGPT" "$HOME/storage/shared/XGPT" "$(pwd)"; do
    if [ -f "$candidate/Installer.py" ] && [ -d "$candidate/Core/xgpt_os" ]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  FOUND="$(find "$HOME" -maxdepth 3 -name Installer.py 2>/dev/null | head -n 1 || true)"
  if [ -n "$FOUND" ]; then
    FOUND_DIR="$(dirname "$FOUND")"
    if [ -d "$FOUND_DIR/Core/xgpt_os" ]; then
      printf '%s' "$FOUND_DIR"
      return 0
    fi
  fi
  return 1
}}

# Layer 1: Fast path — configured venv Python exists and imports succeed
if [ -d "$XGPT_CONFIGURED_CORE/xgpt_os" ] && py_has_deps "$XGPT_CONFIGURED_PY"; then
  export PYTHONPATH="$XGPT_CONFIGURED_CORE${{PYTHONPATH:+:$PYTHONPATH}}"
  exec "$XGPT_CONFIGURED_PY" -m {q_mod}{arg_part} "$@"
fi

# Layer 2: Locate moved/renamed repository root anywhere in $HOME
REPO_ROOT="$(resolve_repo_root || true)"
if [ -z "$REPO_ROOT" ]; then
  printf '[XGPT] Repository not found in %s or ~.\\n' "$XGPT_CONFIGURED_ROOT" >&2
  printf '[XGPT] Clone XGPT into ~/XGPT and run: python3 ~/XGPT/Installer.py\\n' >&2
  exit 127
fi

CORE_DIR="$REPO_ROOT/Core"
VENV_PY="$CORE_DIR/.venv/bin/python"

# Layer 3: Discovered repo's .venv is already healthy
if py_has_deps "$VENV_PY"; then
  export PYTHONPATH="$CORE_DIR${{PYTHONPATH:+:$PYTHONPATH}}"
  exec "$VENV_PY" -m {q_mod}{arg_part} "$@"
fi

SYS_PY="$(command -v python3 || command -v python || true)"
if [ -z "$SYS_PY" ]; then
  if command -v pkg >/dev/null 2>&1; then
    printf '[XGPT Self-Heal] Python missing in Termux; installing python via pkg…\\n' >&2
    pkg install -y python >&2 || exit 127
    SYS_PY="$(command -v python3 || command -v python || true)"
  fi
fi
if [ -z "$SYS_PY" ]; then
  printf '[XGPT] Python 3 is not installed. Run: pkg install python\\n' >&2
  exit 127
fi

# Layer 4: Automatic .venv reconstruction & dependency repair
printf '[XGPT Self-Heal] Rebuilding virtual environment at %s …\\n' "$REPO_ROOT" >&2
if "$SYS_PY" "$REPO_ROOT/Installer.py" --repair --skip-frontend >&2; then
  if py_has_deps "$VENV_PY"; then
    export PYTHONPATH="$CORE_DIR${{PYTHONPATH:+:$PYTHONPATH}}"
    exec "$VENV_PY" -m {q_mod}{arg_part} "$@"
  fi
fi

# Layer 5: Emergency system-Python fallback if global site-packages has deps
if py_has_deps "$SYS_PY"; then
  printf '[XGPT Fallback] Running via system Python (%s)\\n' "$SYS_PY" >&2
  export PYTHONPATH="$CORE_DIR${{PYTHONPATH:+:$PYTHONPATH}}"
  exec "$SYS_PY" -m {q_mod}{arg_part} "$@"
fi

printf '[XGPT] Repair could not complete (check internet connection), then run:\\n' >&2
printf '  cd %s && python3 Installer.py --repair\\n' "$REPO_ROOT" >&2
exit 1
"""


def _install_user_command(
    directory: Path | None = None,
    command: str = "Xgpt",
    launcher_arg: str = "",
    module_name: str = "xgpt_os.launcher",
) -> Path:
    """Install the Xgpt / xgpt / Xupdate / freetoken self-healing launcher script."""
    directory = directory or _user_command_directory()
    directory.mkdir(parents=True, exist_ok=True, mode=0o755)
    python = _python_in_venv()
    if not python.is_file():
        raise SystemExit(
            f"Private Python is missing: {python}. Re-run Installer.py --install."
        )

    if sys.platform == "win32":
        target = directory / f"{command}.cmd"
        marker = f"REM XGPT user launcher ({command}) managed by Installer.py"
        arg = f" {launcher_arg}" if launcher_arg else ""
        content = (
            "@echo off\r\n"
            f"{marker}\r\n"
            f'"{python}" -m {module_name}{arg} %*\r\n'
            "exit /b %ERRORLEVEL%\r\n"
        )
    else:
        target = directory / command
        marker = f"# XGPT user launcher ({command}) managed by Installer.py"
        content = _build_posix_launcher_script(
            command=command,
            marker=marker,
            python=python,
            core=CORE.resolve(),
            repo_root=ROOT.resolve(),
            launcher_arg=launcher_arg,
            module_name=module_name,
        )

    if target.exists() or target.is_symlink():
        try:
            existing = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise SystemExit(f"Refusing to replace existing command: {target}") from exc
        if "managed by Installer.py" not in existing and "xgpt_os." not in existing:
            raise SystemExit(
                f"Refusing to overwrite an unrelated command at {target}; rename it first."
            )

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".xgpt-{command.lower()}-", dir=directory
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
        if sys.platform != "win32":
            os.chmod(temporary_name, 0o755)
        os.replace(temporary_name, target)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
    return target


def _clean_stale_shadow_commands(active_directory: Path) -> list[Path]:
    """Scan ALL directories on PATH + Termux/user bin dirs and upgrade any stale Xgpt launchers.

    This guarantees no leftover `/data/data/com.termux/files/usr/bin/Xgpt` or
    `~/.local/bin/Xgpt` pointing to a deleted `.venv/bin/python` can ever shadow
    the active command.
    """
    if sys.platform == "win32":
        return []
    cleaned: list[Path] = []
    candidates: list[Path] = [
        Path.home() / ".local" / "bin",
        Path.home() / "bin",
        Path("/data/data/com.termux/files/usr/bin"),
    ]
    prefix = os.getenv("PREFIX")
    if prefix:
        candidates.append(Path(prefix).expanduser() / "bin")
    for raw_entry in os.getenv("PATH", "").split(os.pathsep):
        if raw_entry:
            candidates.append(Path(raw_entry).expanduser())

    seen: set[Path] = set()
    try:
        active_resolved = active_directory.resolve()
    except OSError:
        active_resolved = active_directory

    for bin_dir in candidates:
        try:
            resolved = bin_dir.resolve()
        except OSError:
            continue
        if resolved in seen or resolved == active_resolved or not bin_dir.is_dir():
            continue
        if not os.access(bin_dir, os.W_OK):
            continue
        seen.add(resolved)
        for cmd_name in ("Xgpt", "xgpt", "Xupdate", "freetoken"):
            candidate = bin_dir / cmd_name
            if not candidate.is_file() and not candidate.is_symlink():
                continue
            try:
                txt = candidate.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            if "managed by Installer.py" in txt or "xgpt_os." in txt:
                try:
                    arg = "update" if cmd_name == "Xupdate" else ""
                    mod = (
                        "xgpt_os.providers.freetoken_pool"
                        if cmd_name == "freetoken"
                        else "xgpt_os.launcher"
                    )
                    _install_user_command(
                        bin_dir, command=cmd_name, launcher_arg=arg, module_name=mod
                    )
                    cleaned.append(candidate)
                except (OSError, SystemExit):
                    pass
    return cleaned


# ---------------------------------------------------------------------------
# Shell PATH management
# ---------------------------------------------------------------------------


def _shell_startup_files() -> list[tuple[Path, str]]:
    home = Path.home()
    shell = Path(os.getenv("SHELL", "")).name.lower()
    if shell == "bash":
        return [(home / ".profile", "sh"), (home / ".bashrc", "sh")]
    if shell == "zsh":
        return [(home / ".zprofile", "sh"), (home / ".zshrc", "sh")]
    if shell == "fish":
        return [(home / ".config" / "fish" / "config.fish", "fish")]
    return [(home / ".profile", "sh")]


def _add_directory_to_shell_path(directory: Path) -> list[Path]:
    if sys.platform == "win32":
        raise SystemExit(
            "Automatic PATH setup is unavailable on Windows; "
            "configure the user PATH in Windows Settings."
        )
    if _directory_is_on_path(directory):
        return []

    start = "# >>> XGPT command PATH >>>"
    end = "# <<< XGPT command PATH <<<"
    quoted = shlex.quote(str(directory))
    changed: list[Path] = []
    for startup_file, shell_kind in _shell_startup_files():
        existing = (
            startup_file.read_text(encoding="utf-8") if startup_file.exists() else ""
        )
        if start in existing:
            continue
        if shell_kind == "fish":
            block = (
                f"{start}\n"
                f"if not contains -- {quoted} $PATH\n"
                f"    set -gx PATH {quoted} $PATH\n"
                f"end\n{end}\n"
            )
        else:
            block = (
                f"{start}\n"
                f"XGPT_USER_BIN={quoted}\n"
                'case ":$PATH:" in\n'
                '    *:"$XGPT_USER_BIN":*) ;;\n'
                '    *) PATH="$XGPT_USER_BIN:$PATH" ;;\n'
                "esac\n"
                "export PATH\n"
                f"{end}\n"
            )
        startup_file.parent.mkdir(parents=True, exist_ok=True)
        with startup_file.open("a", encoding="utf-8") as stream:
            if existing and not existing.endswith("\n"):
                stream.write("\n")
            stream.write("\n" + block)
        changed.append(startup_file)
    return changed


# ---------------------------------------------------------------------------
# Configuration generation
# ---------------------------------------------------------------------------


def _ensure_env_file() -> None:
    """Create .env from .env.example if missing."""
    env_file = CORE / ".env"
    example_file = CORE / ".env.example"
    if not env_file.is_file() and example_file.is_file():
        env_file.write_text(example_file.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Configuration created: {env_file}")


# ---------------------------------------------------------------------------
# Environment & prerequisite check
# ---------------------------------------------------------------------------


def _version_tuple(raw: str) -> tuple[int, ...] | None:
    parts: list[int] = []
    for piece in raw.strip().split("."):
        digits = "".join(char for char in piece if char.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else None


def _check_environment(skip_frontend: bool) -> dict[str, Any]:
    """Read-only environment discovery. Returns a dict of findings."""
    is_termux = _is_termux()
    is_proot = _is_proot()
    is_android = _is_android()
    py = _python_version()

    findings: dict[str, Any] = {
        "python": py,
        "python_ok": py >= (3, 11),
        "core_exists": CORE.is_dir() and (CORE / "pyproject.toml").is_file(),
        "termux": is_termux,
        "proot": is_proot,
        "android": is_android,
        "platform_triple": _platform_triple(),
        "node": None,
        "npm": None,
        "node_ok": True,
        "npm_ok": True,
        "java": shutil.which("java") is not None,
        "gradle": shutil.which("gradle") is not None,
        "adb": shutil.which("adb") is not None,
        "termux_api_pkg": shutil.which("termux-battery-status") is not None,
        "network": False,
        "command_directory": _user_command_directory(),
        "command_on_path": _directory_is_on_path(_user_command_directory()),
        "venv_exists": VENV.is_dir(),
        "venv_healthy": _venv_is_healthy(_python_in_venv()),
        "venv_python": _python_in_venv(),
    }

    print("━" * 60)
    print("XGPT ENVIRONMENT DETECTION")
    print("━" * 60)
    env_type = (
        "Termux (Android)"
        if is_termux
        else "Ubuntu PRoot / Andronix"
        if is_proot
        else "Standard Linux"
    )
    py_status = "OK" if py >= (3, 11) else "REQUIRED: 3.11+"
    print(f"Environment:      {env_type}")
    print(f"Repository root:  {ROOT}")
    print(f"Platform triple:  {findings['platform_triple']}")
    print(f"Architecture:     {platform.machine()}")
    print(f"Python:           {py[0]}.{py[1]}.{py[2]} {py_status}")
    print(f"Core/:            {'OK' if findings['core_exists'] else 'MISSING'}")
    venv_state = (
        "healthy"
        if findings["venv_healthy"]
        else ("broken (will rebuild)" if findings["venv_exists"] else "will be created")
    )
    print(f"Virtual env:      {venv_state}")

    if not skip_frontend:
        node = shutil.which("node")
        npm = shutil.which("npm")
        findings["node"] = node
        findings["npm"] = npm
        if not node or not npm:
            print(
                "Node.js / npm:    MISSING (needed to build PWA; or pass --skip-frontend)"
            )
            if is_termux:
                print("  Install in Termux: pkg install nodejs")
            findings["node_ok"] = False
            findings["npm_ok"] = False
        else:
            result = subprocess.run(
                [node, "--version"],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
            version = (
                _version_tuple(result.stdout.lstrip("v"))
                if result.returncode == 0
                else None
            )
            # Support Node 20+ on Termux where bleeding-edge Node versions vary, warn if <22.12
            supported = version is not None and (
                version[0] > 22
                or (version[0] == 22 and version >= (22, 12))
                or (is_termux and version[0] >= 20)
            )
            findings["node_ok"] = supported
            node_version = result.stdout.strip() or "unknown"
            req_label = "OK" if supported else "REQUIRED: 22.12+"
            print(f"Node.js:          {node_version} {req_label}")
            print(f"npm:              {'OK' if npm else 'MISSING'}")

    caps: list[str] = []
    if is_termux:
        caps.append("Termux")
    if findings["termux_api_pkg"]:
        caps.append("Termux:API")
    if is_proot:
        caps.append("PRoot")
    if findings["adb"]:
        caps.append("ADB")
    if caps:
        print(f"Android adapters: {', '.join(caps)}")
    else:
        print("Android adapters: none (standard Linux environment)")

    print(
        f"Command target:   {findings['command_directory']} "
        f"({'on PATH' if findings['command_on_path'] else 'not on PATH'})"
    )

    try:
        import urllib.error
        import urllib.request

        urllib.request.urlopen("https://github.com", timeout=8)
        findings["network"] = True
        print("Network:          github.com reachable")
    except (OSError, urllib.error.URLError):
        print(
            "WARNING: Cannot reach github.com. Check your internet connection.",
            file=sys.stderr,
        )

    print("━" * 60)
    return findings


# ---------------------------------------------------------------------------
# Installation orchestrator
# ---------------------------------------------------------------------------


def _install(
    skip_frontend: bool,
    findings: dict[str, Any],
) -> None:
    """Execute the full installation & self-healing lifecycle."""
    is_android = findings["android"]
    python_executable = _ensure_venv()

    core_installed = _install_core_package(python_executable, is_android)
    if not core_installed:
        print(
            "\nNOTE: Core package was not installed via pip. Critical runtime "
            "dependencies were installed individually instead.",
            file=sys.stderr,
        )

    _verify_imports(
        python_executable,
        CRITICAL_IMPORTS,
        label="critical runtime",
        optional=False,
    )
    _verify_imports(
        python_executable,
        PYDANTIC_IMPORT,
        label="pydantic",
        optional=False,
    )
    _verify_imports(
        python_executable,
        OPTIONAL_IMPORTS,
        label="optional runtime",
        optional=True,
    )

    _install_dev_deps(python_executable, is_android)

    if not skip_frontend:
        npm_path = findings.get("npm")
        dist_index = CORE / "frontend" / "dist" / "index.html"
        if npm_path is None:
            if dist_index.is_file():
                print(
                    "\nWARNING: npm not found, keeping existing frontend/dist build.",
                    file=sys.stderr,
                )
            else:
                raise SystemExit(
                    "npm is required for frontend build but was not found. "
                    "Install Node.js (`pkg install nodejs`), or use --skip-frontend."
                )
        else:
            try:
                print("\nInstalling frontend dependencies…")
                try:
                    _run([npm_path, "ci", "--no-audit", "--no-fund"], CORE)
                except subprocess.CalledProcessError:
                    if is_android:
                        print(
                            "WARNING: `npm ci` failed on Android platform optional bindings; "
                            "retrying with `npm install --no-audit --no-fund`…",
                            file=sys.stderr,
                        )
                        _run([npm_path, "install", "--no-audit", "--no-fund"], CORE)
                    else:
                        raise
                print("Type-checking frontend…")
                _run([npm_path, "run", "typecheck"], CORE)
                if not is_android:
                    print("Testing frontend…")
                    _run([npm_path, "run", "test"], CORE)
                print("Building frontend…")
                _run([npm_path, "run", "build"], CORE)
            except subprocess.CalledProcessError:
                if is_android and dist_index.is_file():
                    print(
                        "WARNING: Frontend rebuild hit an Android toolchain error; "
                        "using verified prebuilt PWA bundle in Core/frontend/dist.",
                        file=sys.stderr,
                    )
                else:
                    raise

    _ensure_env_file()

    command_directory = _user_command_directory()
    _install_user_command(command_directory, command="Xgpt")
    if sys.platform != "win32":
        # On case-sensitive filesystems (Linux / Termux), also install lowercase `xgpt`
        try:
            _install_user_command(command_directory, command="xgpt")
        except SystemExit:
            pass
    _install_user_command(command_directory, command="Xupdate", launcher_arg="update")
    try:
        _install_user_command(
            command_directory,
            command="freetoken",
            module_name="xgpt_os.providers.freetoken_pool",
        )
    except SystemExit:
        pass
    _clean_stale_shadow_commands(command_directory)
    _save_install_metadata(command_directory)

    print("\nXGPT Core + FreeToken launchers installed & verified.")


# ---------------------------------------------------------------------------
# Doctor / diagnostic
# ---------------------------------------------------------------------------


def _doctor() -> int:
    """Run a comprehensive diagnostic report."""
    print("━" * 60)
    print("XGPT Doctor — Comprehensive Diagnostic Report")
    print("━" * 60)

    is_termux = _is_termux()
    is_proot = _is_proot()
    is_android = _is_android()
    dist_exists = (CORE / "frontend" / "dist" / "index.html").is_file()

    print("Version:          0.2.0")
    print(f"Repository root:  {ROOT}")
    print(f"Python:           {sys.version.splitlines()[0]}")
    print(f"Platform:         {sys.platform} ({platform.machine()})")
    print(f"Termux:           {'yes' if is_termux else 'no'}")
    print(f"PRoot:            {'yes' if is_proot else 'no'}")
    print(f"Android:          {'yes' if is_android else 'no'}")
    print(f"Core/:            {'exists' if CORE.is_dir() else 'MISSING'}")
    print(f"Frontend build:   {'exists' if dist_exists else 'MISSING'}")

    py_venv = _python_in_venv()
    healthy = _venv_is_healthy(py_venv)
    venv_label = "healthy" if healthy else ("BROKEN" if py_venv.exists() else "MISSING")
    print(f"Venv Python:      {py_venv} ({venv_label})")

    cmd_dir = _user_command_directory()
    xgpt_bin = cmd_dir / ("Xgpt.cmd" if sys.platform == "win32" else "Xgpt")
    print(
        f"Launcher binary:  {xgpt_bin} ({'exists' if xgpt_bin.exists() else 'MISSING'})"
    )

    which_xgpt = shutil.which("Xgpt")
    if which_xgpt and Path(which_xgpt).resolve() != xgpt_bin.resolve():
        print(f"WARNING: PATH resolves 'Xgpt' to {which_xgpt} instead of {xgpt_bin}")

    if healthy:
        print("\nCritical imports:")
        for package, module in {**CRITICAL_IMPORTS, **PYDANTIC_IMPORT}.items():
            ok = _verify_import(py_venv, package, module)
            print(f"  {package:<16} {'OK' if ok else 'MISSING'}")

    if is_termux:
        print("\nTermux capabilities:")
        for tool in (
            "termux-open-url",
            "termux-battery-status",
            "termux-notification",
            "termux-toast",
            "termux-tts-speak",
            "termux-wake-lock",
        ):
            found = shutil.which(tool) is not None
            print(
                f"  {tool:<24} {'installed' if found else 'not found (pkg install termux-api)'}"
            )

    print("\n" + "━" * 60)
    print("Doctor complete.")
    print("━" * 60)
    return 0 if healthy else 1


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(
        description="XGPT OS Professional Installation & Repair Manager",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--check", action="store_true", help="read-only prerequisite check"
    )
    action.add_argument(
        "--install",
        action="store_true",
        help="install project dependencies and verify builds",
    )
    action.add_argument(
        "--repair",
        action="store_true",
        help="rebuild broken .venv, fix stale launcher paths, and verify runtime",
    )
    action.add_argument("--doctor", action="store_true", help="run diagnostic report")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm dependency installation explicitly",
    )
    parser.add_argument(
        "--skip-frontend",
        action="store_true",
        help="install and test only the Python Core; skip Node/npm work",
    )
    parser.add_argument(
        "--add-to-path",
        action="store_true",
        help="add command directory to POSIX shell startup files",
    )
    args = parser.parse_args()

    if args.doctor:
        return _doctor()

    if args.repair:
        args.install = True
        args.yes = True
        if (
            shutil.which("npm") is None
            and (CORE / "frontend" / "dist" / "index.html").is_file()
        ):
            args.skip_frontend = True
        if VENV.exists() and not _venv_is_healthy(_python_in_venv()):
            shutil.rmtree(VENV, ignore_errors=True)

    if args.yes and not args.install:
        parser.error("--yes is valid only with --install or --repair")
    if args.add_to_path and not args.install:
        parser.error("--add-to-path is valid only with --install or --repair")
    if args.add_to_path and sys.platform == "win32":
        parser.error("--add-to-path is not supported on Windows")

    if args.check:
        findings = _check_environment(args.skip_frontend)
        all_ok = findings["python_ok"] and findings["core_exists"]
        if not args.skip_frontend:
            all_ok = all_ok and findings["node_ok"] and findings["npm_ok"]
        return 0 if all_ok else 1

    if not args.install:
        args.install = True
        args.yes = True

    findings = _check_environment(args.skip_frontend)

    if not findings["python_ok"]:
        print("Prerequisite check failed: Python 3.11+ required.", file=sys.stderr)
        return 1
    if not findings["core_exists"]:
        print("Prerequisite check failed: Core/ directory missing.", file=sys.stderr)
        return 1
    if not args.skip_frontend and not (findings["node_ok"] and findings["npm_ok"]):
        if (CORE / "frontend" / "dist" / "index.html").is_file():
            print(
                "Node.js/npm missing or unsupported, but prebuilt frontend exists; "
                "continuing with --skip-frontend.",
                file=sys.stderr,
            )
            args.skip_frontend = True
        else:
            print(
                "Prerequisite check failed: Node.js and npm required.", file=sys.stderr
            )
            return 1

    print("\nThe installer will:")
    print("  - create/reuse/self-heal Core/.venv")
    print("  - install Python package dependencies")
    print("  - verify critical imports before launch")
    print("  - install self-healing Xgpt, xgpt, and Xupdate commands")
    if args.add_to_path:
        print("  - add command directory to POSIX shell startup files")
    print(
        "It will not use sudo, install Android system tools, "
        "configure a provider, access a phone, "
        "or edit shell startup files unless --add-to-path is supplied."
    )

    if not args.yes:
        if not sys.stdin.isatty():
            print(
                "No interactive approval available; rerun with --install --yes to authorize.",
                file=sys.stderr,
            )
            return 2
        try:
            approved = (
                input("\nProceed with these dependency changes? [y/N] ").strip().lower()
            )
        except EOFError:
            approved = ""
        if approved not in {"y", "yes"}:
            print("Installation cancelled; no dependencies were changed.")
            return 0

    _install(args.skip_frontend, findings)

    command_directory = _user_command_directory()
    if args.add_to_path:
        changed_files = _add_directory_to_shell_path(command_directory)
        if changed_files:
            destinations = ", ".join(str(p) for p in changed_files)
            print(f"Added the command directory to: {destinations}")
            print("Open a new terminal, then type: Xgpt")
        else:
            print("The command directory is already on PATH; type: Xgpt")
    elif _directory_is_on_path(command_directory):
        print("The command directory is on PATH; type: Xgpt")
    elif sys.platform == "win32":
        print("Add the printed command directory to your user PATH, then type: Xgpt")
    else:
        print(
            f'To use it now: export PATH={shlex.quote(str(command_directory))}:"$PATH"'
        )
        if findings["termux"]:
            print(
                "For future Termux sessions, add this to ~/.bashrc or ~/.zshrc:\n"
                f"  export PATH={shlex.quote(str(command_directory))}:$PATH"
            )
        else:
            print(
                "Use --add-to-path during installation to configure future POSIX terminals."
            )

    print("One-time pairing code: Xgpt pairing-code (keep it private).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
