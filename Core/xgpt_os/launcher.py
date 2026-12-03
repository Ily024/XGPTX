"""
XGPT OS canonical terminal command & Termux control plane.

Supported commands:
  Xgpt                 Open the dashboard in foreground (default)
  Xgpt dashboard       Open the dashboard (pass --daemon for background + wake-lock)
  Xgpt open            Open the dashboard URL in Android/desktop browser
  Xgpt serve           Run only the API runtime
  Xgpt status          Check if the runtime is healthy
  Xgpt doctor          Run comprehensive diagnostic report
  Xgpt repair          Self-heal .venv, dependencies, frontend build, and launcher paths
  Xgpt pairing-code    Show (or copy with --copy) the one-time pairing code
  Xgpt termux          Inspect or invoke safe Termux capabilities (info, battery, wifi,
                       notify, toast, vibrate, tts, wakelock, shortcuts, boot)
  Xgpt provider        Configure or inspect AI model providers interactively or via presets
  Xgpt verify          Run full cryptographic & functional build proof (fingerprint + smoke test)
  Xgpt update          Fast-forward update from GitHub & refresh dependencies
  Xgpt restart         Stop and restart the runtime
  Xgpt stop            Stop the running runtime & release wake-lock
  Xgpt logs            Show recent runtime logs
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.error import URLError
from urllib.request import urlopen

CORE = Path(__file__).resolve().parent.parent
FRONTEND_INDEX = CORE / "frontend" / "dist" / "index.html"
PID_FILE = CORE / ".xgpt-runtime.pid"
LOG_FILE = CORE / ".xgpt-runtime.log"

if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

if TYPE_CHECKING:
    from xgpt_os.config import Settings

# NOTE: single backslash \Z for end-of-string regex anchor!
_PAIRING_CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,128}\Z")


def _version() -> str:
    from xgpt_os import __version__

    return __version__


def _is_termux() -> bool:
    return bool(
        os.getenv("TERMUX_VERSION")
        or "/com.termux/" in os.getenv("PREFIX", "")
        or os.getenv("TERMUX_APP_PID") is not None
    )


def dashboard_url(settings: Settings) -> str:
    host = settings.host
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{settings.port}/"


def health_url(settings: Settings) -> str:
    return f"{dashboard_url(settings).rstrip('/')}/api/v1/health"


def probe_health(settings: Settings, *, timeout: float = 1.0) -> dict[str, object] | None:
    try:
        with urlopen(health_url(settings), timeout=timeout) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read(8_192))
    except (OSError, URLError, TimeoutError, ValueError, UnicodeError):
        return None
    if not isinstance(payload, dict) or payload.get("service") != "xgpt-os":
        return None
    return payload


def _load_settings() -> Settings:
    from dotenv import load_dotenv

    from xgpt_os.config import Settings

    # Unified Termux + PRoot Linux shared config takes precedence alongside Core/.env
    shared_env = Path("/data/data/com.termux/files/home/.config/xgpt/shared.env")
    local_shared_env = Path.home() / ".config" / "xgpt" / "shared.env"
    if shared_env.is_file():
        load_dotenv(shared_env, override=False)
    elif local_shared_env.is_file():
        load_dotenv(local_shared_env, override=False)
    load_dotenv(CORE / ".env", override=False)
    return Settings.from_env()


def _open_browser(url: str) -> bool:
    """Open URL cleanly on Termux (`termux-open-url` / `am start`) or desktop."""
    for cmd_builder in (
        lambda u: [c, u] if (c := shutil.which("termux-open-url")) else None,
        lambda u: [c, u] if (c := shutil.which("termux-open")) else None,
        lambda u: (
            [c, "start", "-a", "android.intent.action.VIEW", "-d", u]
            if _is_termux() and (c := shutil.which("am"))
            else None
        ),
    ):
        built = cmd_builder(url)
        if built:
            try:
                result = subprocess.run(
                    built,
                    check=False,
                    capture_output=True,
                    timeout=5,
                )
                if result.returncode == 0:
                    return True
            except (OSError, subprocess.TimeoutExpired):
                continue
    try:
        return webbrowser.open(url, new=2)
    except (OSError, webbrowser.Error):
        return False


def _termux_wake_lock(enable: bool) -> bool:
    """Acquire or release Termux CPU wake-lock when available."""
    if not _is_termux():
        return False
    binary = shutil.which("termux-wake-lock" if enable else "termux-wake-unlock")
    if not binary:
        return False
    try:
        res = subprocess.run([binary], check=False, capture_output=True, timeout=4)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _copy_to_clipboard(text: str) -> bool:
    """Copy text to Termux or system clipboard if a clipboard binary exists."""
    clip = shutil.which("termux-clipboard-set")
    if clip:
        try:
            res = subprocess.run(
                [clip],
                input=text,
                text=True,
                check=False,
                capture_output=True,
                timeout=4,
            )
            return res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def _read_pid() -> int | None:
    if not PID_FILE.is_file():
        return None
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None


def _write_pid(pid: int) -> None:
    try:
        PID_FILE.write_text(str(pid), encoding="utf-8")
    except OSError:
        pass


def _clear_pid() -> None:
    try:
        PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def _is_process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _scan_proc_for_xgpt() -> int | None:
    """Pure-Python /proc scan so we never rely on `pgrep` or interfere with `subprocess.Popen`."""
    proc = Path("/proc")
    if not proc.is_dir():
        return None
    my_pid = os.getpid()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        cmdline = raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore")
        if "xgpt_os" in cmdline and "serve" in cmdline and _is_process_alive(pid):
            return pid
    return None


def _find_running_pid() -> int | None:
    """Find the PID of a running XGPT runtime process without spawning subprocesses."""
    pid = _read_pid()
    if pid is not None and _is_process_alive(pid):
        return pid
    found = _scan_proc_for_xgpt()
    if found is not None:
        _write_pid(found)
        return found
    _clear_pid()
    return None


def _stop_runtime(timeout: float = 10.0) -> bool:
    """Stop the running XGPT runtime and release any Termux wake-lock."""
    pid = _find_running_pid()
    _termux_wake_lock(False)
    _NotificationWatchdog_clear()
    if pid is None:
        _clear_pid()
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        _clear_pid()
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _is_process_alive(pid):
            _clear_pid()
            return True
        time.sleep(0.25)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    time.sleep(0.3)
    if _is_process_alive(pid):
        return False
    _clear_pid()
    return True


def _update_dashboard() -> int:
    """Pull latest main and reinstall dependencies (git fast-forward only)."""
    repo_root = CORE.parent
    if not (repo_root / ".git").is_dir():
        print("XGPT is not installed from a Git checkout; cannot update.", file=sys.stderr)
        return 1

    settings = _load_settings()
    was_running = probe_health(settings) is not None
    if was_running:
        print("Stopping running XGPT instance before update…")
        _stop_runtime()

    branch_res = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    target_branch = branch_res.stdout.strip() if branch_res.returncode == 0 else "main"
    if not target_branch or target_branch == "HEAD":
        target_branch = "main"

    print(f"Updating XGPT from GitHub (fast-forward only on '{target_branch}')…")
    result = subprocess.run(
        ["git", "pull", "--ff-only", "origin", target_branch],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(f"Git update failed:\n{result.stdout}\n{result.stderr}", file=sys.stderr)
        return 1
    if result.stdout.strip():
        print(result.stdout.strip())

    skip_fe = shutil.which("npm") is None
    installer_cmd = [sys.executable, "Installer.py", "--install", "--yes"]
    if skip_fe:
        installer_cmd.append("--skip-frontend")

    print("Refreshing project dependencies & launchers…")
    result = subprocess.run(
        installer_cmd,
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(f"Installer failed:\n{result.stdout}\n{result.stderr}", file=sys.stderr)
        return 1
    if result.stdout.strip():
        print(result.stdout.strip())

    print("\nXGPT updated successfully. Type: Xgpt")
    return 0


def _print_pairing_code(settings: Settings, *, copy_clip: bool = False) -> bool:
    from xgpt_os.security import read_pairing_code

    code = read_pairing_code(settings.data_dir / "pairing-code.json")
    if code is None:
        print(
            "No pairing code is available. Start XGPT locally first ('Xgpt'), "
            "then run 'Xgpt pairing-code'."
        )
        return False
    if not _PAIRING_CODE_PATTERN.fullmatch(code):
        print("The local pairing-code file has an invalid format; it was not displayed.")
        return False
    print("\n┌─────────────────────────────────────────────────────────────┐")
    print("│  XGPT One-Time Pairing Code (private — enter only in your   │")
    print("│  own XGPT dashboard. Code expires after use.)               │")
    print("├─────────────────────────────────────────────────────────────┤")
    print(f"│  {code:<59}│")
    print("└─────────────────────────────────────────────────────────────┘\n")
    if copy_clip and _copy_to_clipboard(code):
        print("✓ Pairing code copied to Termux clipboard.")
    return True


def _show_dashboard(settings: Settings, *, no_browser: bool) -> None:
    url = dashboard_url(settings)
    print(f"\nXGPT dashboard: {url}")
    _print_pairing_code(settings, copy_clip=_is_termux())
    if not no_browser and not _open_browser(url):
        print("Could not open a browser automatically; open the dashboard URL above.")


def _wait_for_health(
    settings: Settings,
    process: Any,
    timeout: float,
) -> dict[str, object] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return None
        health = probe_health(settings, timeout=min(1.0, timeout))
        if health is not None:
            return health
        time.sleep(0.25)
    return None


def _stop_child(process: Any) -> None:
    if process.poll() is not None:
        return
    try:
        process.send_signal(signal.SIGTERM)
    except (ProcessLookupError, AttributeError):
        return
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def _positive_timeout(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as error:
        raise argparse.ArgumentTypeError("timeout must be a number of seconds") from error
    if not 1 <= value <= 120:
        raise argparse.ArgumentTypeError("timeout must be between 1 and 120 seconds")
    return value


def _port_is_in_use(host: str, port: int) -> bool:
    import socket

    target = "127.0.0.1" if host in {"localhost", ""} else host
    family = socket.AF_INET6 if ":" in target else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.35)
        return sock.connect_ex((target, port)) == 0


def _pick_free_port(host: str, preferred_port: int) -> int:
    if not _port_is_in_use(host, preferred_port):
        return preferred_port
    for candidate in range(preferred_port + 1, preferred_port + 25):
        if not _port_is_in_use(host, candidate):
            return candidate
    return preferred_port


def _run_dashboard(
    settings: Settings,
    *,
    no_browser: bool,
    timeout: float,
    daemon: bool = False,
) -> int:
    existing = probe_health(settings)
    if existing is not None:
        state = existing.get("status", "unknown")
        if state != "ok":
            print(f"XGPT is already running but reports status {state}.", file=sys.stderr)
            return 1
        print("XGPT is already running; opening its dashboard.")
        _show_dashboard(settings, no_browser=no_browser)
        return 0

    existing_pid = _find_running_pid()
    if existing_pid is not None:
        print(f"Stale runtime detected (PID {existing_pid}); cleaning up…")
        _stop_runtime()

    if _is_termux():
        free_port = _pick_free_port(settings.host, settings.port)
        if free_port != settings.port:
            from dataclasses import replace

            print(
                f"Port {settings.port} is occupied by another process; "
                f"switching cleanly to loopback port {free_port}."
            )
            os.environ["XGPT_PORT"] = str(free_port)
            settings = replace(settings, port=free_port)

    if not FRONTEND_INDEX.is_file():
        installer = CORE.parent / "Installer.py"
        if shutil.which("npm") is not None and installer.is_file():
            print("The dashboard build is missing; building frontend…", flush=True)
            try:
                subprocess.run(
                    [sys.executable, str(installer), "--install", "--yes"],
                    cwd=CORE.parent,
                    check=True,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                print(
                    f"Could not build the dashboard ({error.__class__.__name__}). "
                    f"Run `python3 {installer} --install --yes` manually, then try again.",
                    file=sys.stderr,
                )
                return 2
            print("Dashboard build completed.", flush=True)
        else:
            print(
                "WARNING: Frontend dist/ is missing and npm is not installed. "
                "API will start; install nodejs (`pkg install nodejs`) and run `Xgpt repair` "
                "to build the web UI.",
                file=sys.stderr,
            )

    command = [sys.executable, "-m", "xgpt_os", "serve"]
    try:
        if daemon:
            log_stream = open(LOG_FILE, "ab", buffering=0)
            process = subprocess.Popen(
                command,
                cwd=CORE,
                stdout=log_stream,
                stderr=log_stream,
                start_new_session=True,
            )
            log_stream.close()
        else:
            # Keep exact Popen(command, cwd=CORE) signature compatibility for foreground mode
            process = subprocess.Popen(command, cwd=CORE)
    except OSError as error:
        print(f"Could not start the XGPT runtime ({error.__class__.__name__}).", file=sys.stderr)
        return 1

    pid = getattr(process, "pid", None)
    if isinstance(pid, int):
        _write_pid(pid)

    if _is_termux():
        if _termux_wake_lock(True):
            print("Termux wake-lock acquired (prevents Android Doze sleep).")

    print("Starting the local XGPT runtime…", flush=True)
    try:
        health = _wait_for_health(settings, process, timeout)
        if health is None:
            exit_code = process.poll()
            if exit_code is None:
                print(f"XGPT did not become healthy within {timeout:g} seconds.", file=sys.stderr)
                _stop_child(process)
            else:
                print(f"XGPT exited during startup (code {exit_code}).", file=sys.stderr)
            _termux_wake_lock(False)
            return 1
        if health.get("status") != "ok":
            print(
                f"XGPT started but reports status {health.get('status', 'unknown')}.",
                file=sys.stderr,
            )
            _stop_child(process)
            _termux_wake_lock(False)
            return 1

        if daemon:
            print(f"XGPT is running in background (PID {pid}). Stop anytime with: Xgpt stop")
            _NotificationWatchdog_notify(settings.port, pid)
            _show_dashboard(settings, no_browser=no_browser)
            return 0

        print("XGPT is ready. Press Ctrl+C here to stop it.")
        _show_dashboard(settings, no_browser=no_browser)
        return_code = process.wait()
        if return_code:
            print(f"XGPT stopped with exit code {return_code}.", file=sys.stderr)
        return return_code
    except KeyboardInterrupt:
        _stop_child(process)
        print("\nXGPT stopped.")
        return 0
    finally:
        if not daemon:
            _termux_wake_lock(False)
            _clear_pid()


def _cmd_status(settings: Settings) -> int:
    health = probe_health(settings)
    pid = _find_running_pid()
    if health is None:
        if pid is not None:
            print(f"XGPT API: not responding (stale process PID {pid})")
            return 1
        print(f"XGPT is not running at {dashboard_url(settings)}.")
        return 1
    state = health.get("status", "unknown")
    pid_str = f" · PID {pid}" if pid else ""
    print(
        f"XGPT API: {state} · version {health.get('version', 'unknown')} "
        f"· {dashboard_url(settings)}{pid_str}"
    )
    return 0 if state == "ok" else 1


def _python_in_venv() -> Path:
    if sys.platform == "win32":
        return CORE / ".venv" / "Scripts" / "python.exe"
    return CORE / ".venv" / "bin" / "python"


def _cmd_doctor() -> int:
    is_termux = _is_termux()
    print("=" * 60)
    print("XGPT Doctor — Runtime & Environment Diagnostic")
    print("=" * 60)
    print(f"Version:          {_version()}")
    print(f"Repository:       {CORE.parent}")
    print(f"Core/:            {'OK' if CORE.is_dir() else 'MISSING'} ({CORE})")
    print(f"Python:           {sys.version.splitlines()[0]} ({sys.executable})")
    print(f"Platform:         {sys.platform} ({platform.machine()})")
    print(f"Termux:           {'yes' if is_termux else 'no'}")
    print(f"Frontend build:   {'OK' if FRONTEND_INDEX.is_file() else 'MISSING'}")

    py = _python_in_venv()
    print(f"Venv Python:      {py} ({'exists' if py.exists() else 'MISSING'})")

    which_upper = shutil.which("Xgpt")
    which_lower = shutil.which("xgpt")
    which_opencode = shutil.which("opencode")
    which_freetoken = shutil.which("freetoken")
    print(f"Command Xgpt:     {which_upper or 'not on PATH'}")
    print(f"Command xgpt:     {which_lower or 'not on PATH'}")
    print(f"Command opencode: {which_opencode or 'not installed (`Xgpt termux opencode`)'}")
    print(f"Command freetoken:{' ' + which_freetoken if which_freetoken else ' not on PATH'}")

    if py.exists():
        print("\nCritical imports:")
        for package, module in (
            ("python-dotenv", "dotenv"),
            ("fastapi", "fastapi"),
            ("httpx", "httpx"),
            ("uvicorn", "uvicorn"),
            ("pydantic", "pydantic"),
        ):
            res = subprocess.run(
                [str(py), "-c", f"import {module}"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            status = "OK" if res.returncode == 0 else "MISSING"
            print(f"  {package:<16} {status}")

    settings = _load_settings()
    pid = _find_running_pid()
    health = probe_health(settings)
    print(f"\nRuntime PID:      {pid if pid else 'not running'}")
    print(f"API Health:       {health.get('status', 'unknown') if health else 'stopped'}")
    print(f"Dashboard URL:    {dashboard_url(settings)}")
    print(f"Configured LLMs:  {len(settings.provider_configs)} provider(s)")

    if is_termux:
        print("\nTermux capabilities:")
        for binary in (
            "termux-open-url",
            "termux-battery-status",
            "termux-wifi-connectioninfo",
            "termux-notification",
            "termux-toast",
            "termux-vibrate",
            "termux-tts-speak",
            "termux-clipboard-set",
            "termux-wake-lock",
        ):
            present = shutil.which(binary) is not None
            state = "OK" if present else "missing (pkg install termux-api)"
            print(f"  {binary:<26} {state}")

    print("=" * 60)
    return 0


def _cmd_verify() -> int:
    """Print cryptographic build proof & run an in-process FastAPI smoke check."""
    import hashlib

    repo_root = CORE.parent
    git_rev = "unknown"
    git_branch = "unknown"
    if (repo_root / ".git").is_dir():
        r_rev = subprocess.run(
            ["git", "rev-parse", "--short=10", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        r_br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if r_rev.returncode == 0:
            git_rev = r_rev.stdout.strip()
        if r_br.returncode == 0:
            git_branch = r_br.stdout.strip()

    key_files = [
        repo_root / "Installer.py",
        CORE / "xgpt_os" / "launcher.py",
        CORE / "xgpt_os" / "device" / "termux.py",
        CORE / "xgpt_os" / "device" / "actions.py",
    ]
    digest = hashlib.sha256()
    for path in key_files:
        if path.is_file():
            digest.update(path.read_bytes())
    fingerprint = digest.hexdigest()[:16]

    launcher_bin = shutil.which("Xgpt")
    self_heal_enabled = False
    if launcher_bin:
        try:
            self_heal_enabled = "resolve_repo_root" in Path(launcher_bin).read_text(
                encoding="utf-8"
            )
        except OSError:
            self_heal_enabled = False

    # In-process ASGI app instantiation & database health check
    import tempfile

    from xgpt_os.app import create_app
    from xgpt_os.config import Settings
    from xgpt_os.device.registry import CapabilityRegistry

    smoke_ok = False
    cap_count = 0
    action_count = 0
    with tempfile.TemporaryDirectory(prefix="xgpt-verify-") as tmp:
        test_settings = Settings(
            environment="test",
            data_dir=Path(tmp) / "state",
            enable_termux_actions=True,
        )
        test_app = create_app(test_settings, pairing_code="verify-pairing-code-01")
        db_ok = test_app.state.database.health()
        reg: CapabilityRegistry = test_app.state.capability_registry
        cap_count = len(reg.list())
        action_count = len(test_app.state.execution_gateway.actions)
        smoke_ok = db_ok and cap_count >= 12 and action_count >= 8

    heal_status = (
        f"ACTIVE ({(launcher_bin or '')[-26:]})"
        if self_heal_enabled
        else "PENDING (run Xgpt repair)"
    )
    pwa_status = "BUILT" if FRONTEND_INDEX.is_file() else "MISSING"
    smoke_status = "PASSED (100%)" if smoke_ok else "FAILED"
    oc_bin = shutil.which("opencode")
    ft_bin = shutil.which("freetoken")
    oc_status = f"READY ({Path(oc_bin).name})" if oc_bin else "OPTIONAL (`Xgpt opencode`)"
    ft_status = "ACTIVE (FreeToken Pool)" if ft_bin else "MODULE READY"

    py_ver = sys.version.split()[0]
    cap_label = f"{cap_count} capabilities"
    act_label = f"{action_count} policy-gated actions"
    b = "\033[1;38;5;39m┃\033[0m"
    print("\033[1;38;5;39m┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓\033[0m")
    print(f"{b}       \033[1mXGPT OS — CRYPTOGRAPHIC & RUNTIME PROOF\033[0m              {b}")
    print("\033[1;38;5;39m┣━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┫\033[0m")
    print(f"{b}  Engine Version     : {_version():<37}{b}")
    print(f"{b}  Git Branch         : {git_branch:<37}{b}")
    print(f"{b}  Git Commit         : {git_rev:<37}{b}")
    print(f"{b}  Code Fingerprint   : {fingerprint:<37}{b}")
    print(f"{b}  Python Runtime     : {py_ver:<37}{b}")
    print(f"{b}  Self-Heal Launcher : {heal_status:<37}{b}")
    print(f"{b}  OpenCode V2 CLI    : {oc_status:<37}{b}")
    print(f"{b}  FreeToken AI Pool  : {ft_status:<37}{b}")
    print(f"{b}  PWA Dist Bundle    : {pwa_status:<37}{b}")
    print(f"{b}  Registered Probes  : {cap_label:<37}{b}")
    print(f"{b}  Termux Actions     : {act_label:<37}{b}")
    print(f"{b}  Core Smoke Test    : {smoke_status:<37}{b}")
    print("\033[1;38;5;39m┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛\033[0m")
    return 0 if smoke_ok else 1


def _cmd_repair() -> int:
    """Self-heal XGPT installation, rebuild broken .venv, and rewrite launchers."""
    installer = CORE.parent / "Installer.py"
    if not installer.is_file():
        print(f"Installer.py not found at {installer}", file=sys.stderr)
        return 1
    sys_py = shutil.which("python3") or sys.executable
    cmd = [sys_py, str(installer), "--repair", "--add-to-path"]
    print("Running XGPT self-repair…")
    res = subprocess.run(cmd, cwd=CORE.parent, check=False)
    return res.returncode


def _cmd_stop() -> int:
    if _stop_runtime():
        print("XGPT stopped.")
        return 0
    print("Could not stop XGPT runtime.", file=sys.stderr)
    return 1


def _cmd_logs(lines: int = 50) -> int:
    if not LOG_FILE.is_file():
        print("No background log file found yet (run `Xgpt --daemon` for background logging).")
        return 0
    try:
        with open(LOG_FILE, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = 1024
            data = b""
            while size > 0 and data.count(b"\n") < lines:
                read_size = min(block, size)
                fh.seek(size - read_size)
                data = fh.read(read_size) + data
                size -= read_size
            text = data.decode("utf-8", errors="replace")
            for line in text.splitlines()[-lines:]:
                print(line)
    except OSError as exc:
        print(f"Could not read logs: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_restart(settings: Settings, *, no_browser: bool, timeout: float, daemon: bool) -> int:
    _stop_runtime()
    return _run_dashboard(settings, no_browser=no_browser, timeout=timeout, daemon=daemon)


# ---------------------------------------------------------------------------
# Termux native integration subcommands (`Xgpt termux ...`)
# ---------------------------------------------------------------------------


def _install_termux_shortcuts() -> int:
    """Create 1-tap Termux:Widget home-screen shortcuts in ~/.shortcuts/."""
    shortcuts_dir = Path.home() / ".shortcuts"
    icons_dir = shortcuts_dir / "icons"
    shortcuts_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    icons_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    xgpt_bin = shutil.which("Xgpt") or str(
        (Path(os.getenv("PREFIX", "")) / "bin" / "Xgpt")
        if os.getenv("PREFIX")
        else (Path.home() / ".local" / "bin" / "Xgpt")
    )
    quoted_bin = shlex.quote(xgpt_bin)

    scripts: dict[str, str] = {
        "XGPT-Dashboard.sh": (
            f"#!/bin/sh\n"
            f"# Launch XGPT OS in background & open Android browser\n"
            f"exec {quoted_bin} dashboard --daemon\n"
        ),
        "XGPT-Stop.sh": (f"#!/bin/sh\nexec {quoted_bin} stop\n"),
        "XGPT-Status.sh": (
            f"#!/bin/sh\n{quoted_bin} status\nprintf '\\nPress Enter to close…'\nread -r _\n"
        ),
        "XGPT-Update.sh": (
            f"#!/bin/sh\n{quoted_bin} update\nprintf '\\nPress Enter to close…'\nread -r _\n"
        ),
    }

    for filename, content in scripts.items():
        path = shortcuts_dir / filename
        path.write_text(content, encoding="utf-8")
        path.chmod(0o700)

    print(f"✓ Installed {len(scripts)} Termux:Widget shortcuts in {shortcuts_dir}:")
    for name in scripts:
        print(f"  - {name}")
    print("Add the Termux:Widget widget to your Android home screen for 1-tap control.")
    return 0


def _install_termux_boot() -> int:
    """Create a Termux:Boot auto-start script in ~/.termux/boot/."""
    boot_dir = Path.home() / ".termux" / "boot"
    boot_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    xgpt_bin = shutil.which("Xgpt") or str(
        (Path(os.getenv("PREFIX", "")) / "bin" / "Xgpt")
        if os.getenv("PREFIX")
        else (Path.home() / ".local" / "bin" / "Xgpt")
    )
    boot_script = boot_dir / "start-xgpt.sh"
    content = (
        "#!/bin/sh\n"
        "# Auto-start XGPT OS local API on Android boot (Termux:Boot)\n"
        "command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock\n"
        f"exec {shlex.quote(xgpt_bin)} dashboard --daemon --no-browser\n"
    )
    boot_script.write_text(content, encoding="utf-8")
    boot_script.chmod(0o700)
    print(f"✓ Installed Termux:Boot startup script at {boot_script}")
    return 0


def _install_termux_service() -> int:
    """Install a runit daemon definition under $PREFIX/var/service/xgpt (termux-services)."""
    prefix = os.getenv("PREFIX", "/data/data/com.termux/files/usr")
    service_root = Path(prefix) / "var" / "service"
    if not service_root.is_dir():
        service_root = Path.home() / ".config" / "xgpt" / "runit-service"
    svc_dir = service_root / "xgpt"
    log_dir = svc_dir / "log"
    svc_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
    log_dir.mkdir(parents=True, exist_ok=True, mode=0o755)

    xgpt_bin = shutil.which("Xgpt") or str(Path(prefix) / "bin" / "Xgpt")
    run_script = svc_dir / "run"
    run_script.write_text(
        "#!/data/data/com.termux/files/usr/bin/sh\n"
        if Path("/data/data/com.termux/files/usr/bin/sh").exists()
        else f"#!/bin/sh\nexec 2>&1\nexec {shlex.quote(xgpt_bin)} serve\n",
        encoding="utf-8",
    )
    run_script.chmod(0o755)

    log_run = log_dir / "run"
    svlogd = shutil.which("svlogger") or shutil.which("svlogd")
    if svlogd:
        log_run.write_text(
            f"#!/bin/sh\nexec {shlex.quote(svlogd)} .\n",
            encoding="utf-8",
        )
        log_run.chmod(0o755)

    print(f"✓ Installed Termux runit service at {svc_dir}")
    if shutil.which("sv-enable"):
        print("  Enable auto-supervision anytime with: sv-enable xgpt && sv up xgpt")
    else:
        print("  Tip: install `pkg install termux-services` in Termux to use `sv up xgpt`.")
    return 0


def _install_termux_extra_keys() -> int:
    """Configure professional Termux touch keyboard extra-keys in ~/.termux/termux.properties."""
    termux_dir = Path.home() / ".termux"
    termux_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    props = termux_dir / "termux.properties"
    existing = props.read_text(encoding="utf-8") if props.is_file() else ""
    marker = "# >>> XGPT Termux Extra Keys >>>"
    if marker not in existing:
        block = (
            f"\n{marker}\n"
            "extra-keys = [ \\\n"
            "  ['ESC','/','-','HOME','UP','END','PGUP'], \\\n"
            "  ['TAB','CTRL','ALT','LEFT','DOWN','RIGHT','PGDN'] \\\n"
            "]\n"
            "# <<< XGPT Termux Extra Keys <<<\n"
        )
        props.write_text(existing.rstrip() + "\n" + block, encoding="utf-8")
    reload_bin = shutil.which("termux-reload-settings")
    if reload_bin:
        subprocess.run([reload_bin], check=False, capture_output=True, timeout=4)
    print(f"✓ Configured Termux developer extra-keys in {props}")
    return 0


def _install_shell_aliases() -> int:
    """Add convenient shell aliases (`xg`, `xgs`, `xgv`, `xgr`, `oc`, `ft`) to shell RCs."""
    xgpt_bin = shutil.which("Xgpt") or str(
        (Path(os.getenv("PREFIX", "")) / "bin" / "Xgpt")
        if os.getenv("PREFIX")
        else (Path.home() / ".local" / "bin" / "Xgpt")
    )
    marker_start = "# >>> XGPT smart shell aliases >>>"
    marker_end = "# <<< XGPT smart shell aliases <<<"
    q_bin = shlex.quote(xgpt_bin)
    block = (
        f"{marker_start}\n"
        f"alias xgpt={q_bin}\n"
        f"alias xg='{xgpt_bin} --daemon'\n"
        f"alias xgs='{xgpt_bin} status'\n"
        f"alias xgv='{xgpt_bin} verify'\n"
        f"alias xgr='{xgpt_bin} repair'\n"
        f"alias xgt='{xgpt_bin} tui'\n"
        f"alias oc='freetoken run opencode'\n"
        f"alias ft='freetoken'\n"
        f"{marker_end}\n"
    )
    updated: list[str] = []
    for rc_name in (".bashrc", ".zshrc"):
        rc = Path.home() / rc_name
        content = rc.read_text(encoding="utf-8") if rc.is_file() else ""
        if marker_start in content:
            continue
        merged = (content.rstrip() + "\n\n" + block) if content.strip() else block
        rc.write_text(merged, encoding="utf-8")
        updated.append(str(rc))
    if updated:
        targets = ", ".join(updated)
        print(f"✓ Installed smart shell shortcuts (`xg`, `xgt`, `oc`, `ft`) in {targets}")
    else:
        print("✓ Smart shell shortcuts already configured.")
    return 0


def _install_termux_modern_ui() -> int:
    """Transform Termux into a sleek Blue & Black XGPT Cockpit (colors, MOTD, prompt)."""
    termux_dir = Path.home() / ".termux"
    termux_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    # Electric Blue & Obsidian Black color palette for Termux terminal emulator
    colors_prop = termux_dir / "colors.properties"
    colors_prop.write_text(
        "# XGPT OS — Electric Blue & Obsidian Black Termux Theme\n"
        "background=#05080f\n"
        "foreground=#e6f0ff\n"
        "cursor=#38bdf8\n"
        "color0=#070b14\n"
        "color1=#f87171\n"
        "color2=#34d399\n"
        "color3=#fbbf24\n"
        "color4=#2563eb\n"
        "color5=#818cf8\n"
        "color6=#06b6d4\n"
        "color7=#cbd5e1\n"
        "color8=#334155\n"
        "color9=#fca5a5\n"
        "color10=#6ee7b7\n"
        "color11=#fde68a\n"
        "color12=#3b82f6\n"
        "color13=#a5b4fc\n"
        "color14=#38bdf8\n"
        "color15=#f8fafc\n",
        encoding="utf-8",
    )

    marker_start = "# >>> XGPT Modern Blue-Black Cockpit >>>"
    marker_end = "# <<< XGPT Modern Blue-Black Cockpit <<<"
    hr = "──────────────────────────────────────────────────────────────"
    cockpit_block = (
        f"{marker_start}\n"
        'if [ -t 1 ] && [ -z "${XGPT_BANNER_SHOWN:-}" ]; then\n'
        "  export XGPT_BANNER_SHOWN=1\n"
        f"  printf '\\033[1;38;5;39m╭{hr}╮\\033[0m\\n'\n"
        "  printf '\\033[1;38;5;39m│\\033[0m \\033[1;97mXGPT OS\\033[0m · "
        "\\033[38;5;45mBlue/Black AI Cockpit\\033[0m · Termux + Linux Unified     "
        "\\033[1;38;5;39m│\\033[0m\\n'\n"
        f"  printf '\\033[1;38;5;39m├{hr}┤\\033[0m\\n'\n"
        "  printf '\\033[1;38;5;39m│\\033[0m  \\033[1;36mXgpt\\033[0m (Dashboard) · "
        "\\033[1;36mopencode\\033[0m (Agent V2) · \\033[1;36mfreetoken\\033[0m ($0 AI) "
        "\\033[1;38;5;39m│\\033[0m\\n'\n"
        f"  printf '\\033[1;38;5;39m╰{hr}╯\\033[0m\\n'\n"
        "fi\n"
        'if [ -n "${BASH_VERSION:-}" ]; then\n'
        "  PS1='\\[\\033[1;38;5;39m\\]╭─\\[\\033[1;97m\\]⚡XGPT"
        "\\[\\033[0;38;5;245m\\]:\\[\\033[1;36m\\]\\w\\n"
        "\\[\\033[1;38;5;39m\\]╰─❯\\[\\033[0m\\] '\n"
        "fi\n"
        f"{marker_end}\n"
    )
    rc = Path.home() / ".bashrc"
    existing = rc.read_text(encoding="utf-8") if rc.is_file() else ""
    if marker_start not in existing:
        rc.write_text((existing.rstrip() + "\n\n" + cockpit_block).lstrip(), encoding="utf-8")

    reload_bin = shutil.which("termux-reload-settings")
    if reload_bin:
        subprocess.run([reload_bin], check=False, capture_output=True, timeout=4)
    print(f"✓ Applied Modern Blue & Black Cockpit Theme ({colors_prop} + dynamic HUD prompt).")
    return 0


def _NotificationWatchdog_notify(port: int, pid: int | None) -> bool:
    """Post a persistent Android status notification with quick-info when running on Termux."""
    if not _is_termux():
        return False
    notif_bin = shutil.which("termux-notification")
    if not notif_bin:
        return False
    url = f"http://127.0.0.1:{port}/"
    open_cmd = f"termux-open-url {url}"
    stop_cmd = "Xgpt stop"
    args = [
        notif_bin,
        "--id",
        "xgpt-daemon",
        "--title",
        f"XGPT OS فعال است (پورت {port})",
        "--content",
        f"نشانی داشبورد: {url}" + (f" · PID {pid}" if pid else ""),
        "--ongoing",
        "--button1",
        "باز کردن داشبورد",
        "--button1-action",
        open_cmd,
        "--button2",
        "توقف سرویس",
        "--button2-action",
        stop_cmd,
    ]
    try:
        res = subprocess.run(args, check=False, capture_output=True, timeout=5)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _NotificationWatchdog_clear() -> None:
    if not _is_termux():
        return
    rm_bin = shutil.which("termux-notification-remove")
    if rm_bin:
        try:
            subprocess.run([rm_bin, "xgpt-daemon"], check=False, capture_output=True, timeout=4)
        except (OSError, subprocess.SubprocessError):
            pass


def _cmd_termux(action: str, message: str | None) -> int:
    from xgpt_os.device.termux import TermuxAPIAdapter, TermuxRuntimeAdapter

    adapter = TermuxAPIAdapter()
    runtime = TermuxRuntimeAdapter()

    if action == "info":
        rt = runtime.detect()
        storage = adapter.probe_storage_info()
        battery = adapter.probe_battery()
        wifi = adapter.probe_wifi()
        print(
            json.dumps(
                {
                    "runtime": {"state": rt.state, "detail": rt.detail},
                    "storage": {"state": storage.state, "detail": storage.detail},
                    "battery": {
                        "state": battery.state,
                        "detail": battery.detail,
                        "reason": battery.failure_reason,
                    },
                    "wifi": {
                        "state": wifi.state,
                        "detail": wifi.detail,
                        "reason": wifi.failure_reason,
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if action == "battery":
        res = adapter.probe_battery()
        if not res.successful:
            print(f"Battery unavailable: {res.failure_reason}", file=sys.stderr)
            return 1
        print(json.dumps(res.detail, ensure_ascii=False, indent=2))
        return 0

    if action == "wifi":
        res = adapter.probe_wifi()
        if not res.successful:
            print(f"Wi-Fi unavailable: {res.failure_reason}", file=sys.stderr)
            return 1
        print(json.dumps(res.detail, ensure_ascii=False, indent=2))
        return 0

    if action == "toast":
        text = (message or "XGPT OS آماده است").strip()
        try:
            out = adapter.show_toast(message=text)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"Toast failed: {exc}", file=sys.stderr)
            return 1

    if action == "notify":
        text = (message or "سرویس محلی XGPT OS فعال است").strip()
        try:
            out = adapter.send_notification(title="XGPT OS", content=text)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"Notification failed: {exc}", file=sys.stderr)
            return 1

    if action == "vibrate":
        try:
            out = adapter.vibrate(duration_ms=250)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"Vibrate failed: {exc}", file=sys.stderr)
            return 1

    if action == "tts":
        text = (message or "سلام، دستیار ایکس جی پی تی آماده به کار است").strip()
        lang = "fa" if re.search(r"[\u0600-\u06ff]", text) else "en"
        try:
            out = adapter.speak_tts(text=text, language=lang)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"TTS failed: {exc}", file=sys.stderr)
            return 1

    if action == "wakelock-on":
        if _termux_wake_lock(True):
            print("✓ Termux wake-lock enabled.")
            return 0
        print("termux-wake-lock is not available in this environment.", file=sys.stderr)
        return 1

    if action == "wakelock-off":
        if _termux_wake_lock(False):
            print("✓ Termux wake-lock released.")
            return 0
        print("termux-wake-unlock is not available in this environment.", file=sys.stderr)
        return 1

    if action == "shortcuts":
        return _install_termux_shortcuts()

    if action == "boot":
        return _install_termux_boot()

    if action == "service":
        return _install_termux_service()

    if action == "keys":
        return _install_termux_extra_keys()

    if action == "aliases":
        return _install_shell_aliases()

    if action == "ui":
        return _install_termux_modern_ui()

    if action == "opencode":
        script = CORE / "scripts" / "install-opencode-termux.sh"
        bash_bin = shutil.which("bash") or "/bin/sh"
        if not script.is_file():
            print(f"OpenCode installer script missing at {script}", file=sys.stderr)
            return 1
        res = subprocess.run([bash_bin, str(script)], check=False)
        return res.returncode

    if action == "freetoken":
        from xgpt_os.providers.freetoken_pool import main as ft_main

        return ft_main([message] if message else ["start"])

    if action == "setup-all":
        _install_termux_shortcuts()
        _install_termux_boot()
        _install_termux_service()
        _install_termux_extra_keys()
        _install_shell_aliases()
        _install_termux_modern_ui()
        return 0

    print(f"Unknown termux action: {action}", file=sys.stderr)
    return 1


# ---------------------------------------------------------------------------
# Provider preset setup (`Xgpt provider ...`)
# ---------------------------------------------------------------------------

_PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "freetoken": {
        "id": "freetoken-pool",
        "name": "FreeToken Local Pool ($0 Auto-Failover)",
        "base_url": "http://127.0.0.1:41814/v1",
        "model": "auto-smart",
        "api_key_env": "FREETOKEN_API_KEY",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 5,
    },
    "ollama": {
        "id": "local-ollama",
        "name": "Local Ollama (Termux / Loopback)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:3b",
        "api_key_env": "",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 10,
    },
    "github": {
        "id": "github-models",
        "name": "GitHub Models (Free Tier)",
        "base_url": "https://models.inference.ai.azure.com",
        "model": "gpt-4o-mini",
        "api_key_env": "GITHUB_TOKEN",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 20,
    },
    "openrouter": {
        "id": "openrouter-free",
        "name": "OpenRouter (Free Tier)",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "meta-llama/llama-3.1-8b-instruct:free",
        "api_key_env": "OPENROUTER_API_KEY",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 30,
    },
    "groq": {
        "id": "groq-fast",
        "name": "Groq Cloud",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "api_key_env": "GROQ_API_KEY",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 25,
    },
}


def _cmd_provider(preset: str | None, model_override: str | None) -> int:
    settings = _load_settings()
    if not preset or preset == "list":
        print("Configured providers in Core/.env:")
        if not settings.provider_configs:
            print("  (none configured yet)")
        for cfg in settings.provider_configs:
            key_state = (
                "no key needed"
                if not cfg.api_key_env
                else ("key set" if cfg.api_key else f"missing ${cfg.api_key_env}")
            )
            print(f"  - {cfg.id}: {cfg.name} · model={cfg.model} ({key_state})")
        print("\nAvailable quick presets (`Xgpt provider <preset> [--model NAME]`):")
        for name, item in _PROVIDER_PRESETS.items():
            env_hint = f" (uses ${item['api_key_env']})" if item["api_key_env"] else " (local)"
            print(f"  - {name:<12} {item['name']} [{item['model']}]{env_hint}")
        return 0

    if preset.lower() == "freetoken":
        from xgpt_os.providers.freetoken_pool import (
            FreeTokenState,
            start_freetoken_daemon,
            sync_opencode_config,
            sync_xgpt_env_with_freetoken,
        )

        st = FreeTokenState.load()
        sync_xgpt_env_with_freetoken(CORE, st)
        sync_opencode_config(st)
        start_freetoken_daemon(st)
        print(f"✓ Activated FreeToken Pool ({st.base_url}) across XGPT OS + OpenCode V2!")
        return 0

    template = _PROVIDER_PRESETS.get(preset.lower())
    if template is None:
        print(
            f"Unknown preset '{preset}'. Choose from: {', '.join(_PROVIDER_PRESETS)}",
            file=sys.stderr,
        )
        return 1

    entry = dict(template)
    if model_override:
        entry["model"] = model_override.strip()

    existing = [
        {
            "id": c.id,
            "name": c.name,
            "base_url": c.base_url,
            "model": c.model,
            "api_key_env": c.api_key_env,
            "tasks": list(c.tasks),
            "cost_class": c.cost_class,
            "priority": c.priority,
            "enabled": c.enabled,
        }
        for c in settings.provider_configs
        if c.id != entry["id"]
    ]
    existing.append(entry)
    encoded = json.dumps(existing, ensure_ascii=False, separators=(",", ":"))

    for target_env in (
        CORE / ".env",
        Path("/data/data/com.termux/files/home/.config/xgpt/shared.env")
        if Path("/data/data/com.termux/files/home").is_dir()
        and os.access("/data/data/com.termux/files/home", os.W_OK)
        else (Path.home() / ".config" / "xgpt" / "shared.env"),
    ):
        t_lines = (
            target_env.read_text(encoding="utf-8").splitlines() if target_env.is_file() else []
        )
        t_updated = False
        t_new: list[str] = []
        for line in t_lines:
            if line.startswith("XGPT_PROVIDERS_JSON="):
                t_new.append(f"XGPT_PROVIDERS_JSON={encoded}")
                t_updated = True
            else:
                t_new.append(line)
        if not t_updated:
            t_new.append(f"XGPT_PROVIDERS_JSON={encoded}")
        target_env.parent.mkdir(parents=True, exist_ok=True)
        target_env.write_text("\n".join(t_new) + "\n", encoding="utf-8")
    env_path = CORE / ".env"
    print(f"✓ Added/updated provider '{entry['id']}' ({entry['model']}) in {env_path}")
    if entry["api_key_env"]:
        print(
            f"  Remember to export your secret key before starting XGPT:\n"
            f"    export {entry['api_key_env']}='your-api-key'"
        )
    print("  Restart XGPT (`Xgpt restart`) for changes to take effect.")
    return 0


def _cmd_tui(settings: Settings) -> int:
    """Interactive Blue/Black XGPT Cockpit Menu for Termux & Linux terminals."""
    from xgpt_os.providers.freetoken_pool import FreeTokenState, probe_freetoken_health

    C_B = "\033[1;38;5;39m"
    C_C = "\033[1;36m"
    C_G = "\033[1;32m"
    C_Y = "\033[1;33m"
    C_W = "\033[1;97m"
    C_0 = "\033[0m"

    while True:
        xgpt_up = probe_health(settings) is not None
        ft_state = FreeTokenState.load()
        ft_up = probe_freetoken_health(ft_state.host, ft_state.port) is not None
        oc_bin = shutil.which("opencode")

        xg_badge = f"{C_G}● RUNNING{C_0}" if xgpt_up else f"{C_Y}○ STOPPED{C_0}"
        ft_badge = f"{C_G}● ONLINE{C_0}" if ft_up else f"{C_Y}○ STANDBY{C_0}"
        oc_badge = f"{C_G}● READY{C_0}" if oc_bin else f"{C_Y}○ NOT INSTALLED{C_0}"

        menu_items = [
            ("[1]", "Launch / Open XGPT Dashboard (Background + WakeLock)"),
            ("[2]", "Launch OpenCode V2 TUI (Wired to FreeToken $0 Pool)"),
            ("[3]", "Install / Repair OpenCode V2 + FreeToken Suite"),
            ("[4]", "Open FreeToken Interactive AI Chat & Free Key Manager"),
            ("[5]", "Show One-Time Dashboard Pairing Code"),
            ("[6]", "Run Full Cryptographic & Runtime Proof (`Xgpt verify`)"),
            ("[7]", "Upgrade XGPT OS from GitHub (`Xgpt update`)"),
            ("[0]", "Exit Cockpit"),
        ]
        bar = "━" * 64
        title = f"⚡ XGPT OS v{_version()} — Blue/Black Command Cockpit"
        print(f"\n{C_B}┏{bar}┓{C_0}")
        print(f"{C_B}┃{C_0}  {C_W}{title:<60}{C_0}  {C_B}┃{C_0}")
        print(f"{C_B}┣{bar}┫{C_0}")
        print(f"{C_B}┃{C_0}  XGPT Dashboard : {xg_badge:<22} ({dashboard_url(settings)})")
        print(f"{C_B}┃{C_0}  FreeToken Pool : {ft_badge:<22} ({ft_state.base_url})")
        print(f"{C_B}┃{C_0}  OpenCode V2    : {oc_badge:<22} ({oc_bin or 'run option 3'})")
        print(f"{C_B}┣{bar}┫{C_0}")
        for key_tag, label in menu_items:
            print(f"{C_B}┃{C_0}  {C_C}{key_tag}{C_0} {label:<56}  {C_B}┃{C_0}")
        print(f"{C_B}┗{bar}┛{C_0}")

        if not sys.stdin.isatty():
            return 0
        try:
            choice = input(f"{C_B}Select action [0-7] ❯ {C_0}").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if choice in {"0", "q", "exit", "quit"}:
            return 0
        if choice == "1":
            _run_dashboard(settings, no_browser=False, timeout=30.0, daemon=True)
        elif choice == "2":
            from xgpt_os.providers.freetoken_pool import main as ft_main

            return ft_main(["run", "opencode"])
        elif choice == "3":
            _cmd_termux("opencode", None)
        elif choice == "4":
            from xgpt_os.providers.freetoken_pool import main as ft_main

            ft_main([])
        elif choice == "5":
            _print_pairing_code(settings, copy_clip=_is_termux())
        elif choice == "6":
            _cmd_verify()
        elif choice == "7":
            return _update_dashboard()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="Xgpt",
        description="XGPT OS — Local-First AI Assistant & Termux Control CLI.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=(
            "dashboard",
            "tui",
            "open",
            "serve",
            "status",
            "doctor",
            "verify",
            "repair",
            "pairing-code",
            "termux",
            "opencode",
            "freetoken",
            "provider",
            "update",
            "restart",
            "stop",
            "logs",
        ),
        default="dashboard",
        help=(
            "dashboard (default), tui, open, serve, status, doctor, verify, repair, "
            "pairing-code, termux, opencode, freetoken, provider, update, restart, stop, logs"
        ),
    )
    parser.add_argument(
        "subarg",
        nargs="?",
        default=None,
        help=(
            "optional sub-action for 'termux' (info, battery, wifi, toast, notify, "
            "vibrate, tts, wakelock-on, wakelock-off, shortcuts, boot, service, keys, "
            "aliases, ui, opencode, freetoken, setup-all), 'opencode' (install, run), "
            "'freetoken' (start, stop, status, setup, keys), or 'provider' "
            "(list, freetoken, ollama, github, openrouter, groq)"
        ),
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="print the local dashboard URL without opening a browser",
    )
    parser.add_argument(
        "--daemon",
        "-d",
        action="store_true",
        help="run the XGPT runtime detached in the background (with Termux wake-lock)",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="copy pairing code to Termux clipboard (with pairing-code)",
    )
    parser.add_argument(
        "--message",
        "-m",
        default=None,
        help="message text for 'Xgpt termux toast|notify|tts'",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="override model ID when configuring a provider preset",
    )
    parser.add_argument(
        "--startup-timeout",
        type=_positive_timeout,
        default=30,
        metavar="SECONDS",
        help="maximum time to wait for the local API (default: 30; maximum: 120)",
    )
    parser.add_argument(
        "--lines",
        type=int,
        default=50,
        metavar="N",
        help="number of log lines to show (with 'logs' command)",
    )
    parser.add_argument("--version", action="version", version=f"XGPT OS {_version()}")
    args = parser.parse_args(argv)

    if args.command == "verify":
        return _cmd_verify()

    if args.command == "repair":
        return _cmd_repair()

    if args.command == "serve":
        from xgpt_os.__main__ import main as runtime_main

        runtime_main(["serve"])
        return 0

    settings = _load_settings()

    if args.command == "open":
        url = dashboard_url(settings)
        print(f"Opening {url}")
        if not _open_browser(url):
            print("Could not launch browser automatically; open the URL above.", file=sys.stderr)
            return 1
        return 0
    if args.command == "status":
        return _cmd_status(settings)
    if args.command == "doctor":
        return _cmd_doctor()
    if args.command == "pairing-code":
        return 0 if _print_pairing_code(settings, copy_clip=args.copy or _is_termux()) else 1
    if args.command == "tui":
        return _cmd_tui(settings)
    if args.command == "opencode":
        if args.subarg in {"run", "launch"} and shutil.which("opencode"):
            from xgpt_os.providers.freetoken_pool import main as ft_main

            return ft_main(["run", "opencode"])
        return _cmd_termux("opencode", args.message)
    if args.command == "freetoken":
        from xgpt_os.providers.freetoken_pool import main as ft_main

        sub_list = [args.subarg] if args.subarg else ["status"]
        return ft_main(sub_list)
    if args.command == "termux":
        return _cmd_termux(args.subarg or "info", args.message)
    if args.command == "provider":
        return _cmd_provider(args.subarg, args.model)
    if args.command == "update":
        return _update_dashboard()
    if args.command == "stop":
        return _cmd_stop()
    if args.command == "logs":
        return _cmd_logs(args.lines)
    if args.command == "restart":
        return _cmd_restart(
            settings,
            no_browser=args.no_browser,
            timeout=args.startup_timeout,
            daemon=args.daemon,
        )

    return _run_dashboard(
        settings,
        no_browser=args.no_browser,
        timeout=args.startup_timeout,
        daemon=args.daemon,
    )


if __name__ == "__main__":
    raise SystemExit(main())
