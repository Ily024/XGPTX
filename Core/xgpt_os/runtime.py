"""Precise local runtime detection for XGPT OS.

This module is the single source of truth for answering four operational
questions without guessing:

* Is an XGPT API process actually running (and is it *our* process, not a
  recycled PID)?
* Who owns the configured loopback port?
* Which supervisor launched it (runit / systemd / launchd / none)?
* Are the on-disk runtime artifacts (PID file) stale or contradictory?

It is deliberately dependency-free and safe to import from the API process,
the CLI launcher, and tests. Detection never trusts a PID file on its own: the
recorded PID must still be alive *and* have an XGPT command line.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from xgpt_os import __version__

SERVICE_NAME = "xgpt"
CORE = Path(__file__).resolve().parent.parent
PID_FILE = CORE / ".xgpt-runtime.pid"

_RUNIT_RUN = re.compile(
    r"^run:\s+(?P<name>[^:]+):\s+\(pid\s+(?P<pid>\d+)\)\s+(?P<uptime>[\d.]+)s",
    re.MULTILINE,
)
_RUNIT_DOWN = re.compile(r"^(?:down|fail):\s+(?P<name>[^:]+):", re.MULTILINE)
_RUNIT_SUPERVISE = re.compile(r"^supervise:\s+(?P<name>[^:]+):", re.MULTILINE)


@dataclass(slots=True)
class ServiceInfo:
    """State reported by the process supervisor, when one is installed."""

    manager: str = "none"  # runit | systemd | launchd | none
    name: str = SERVICE_NAME
    state: str = "unknown"  # running | stopped | failed | not-installed | unknown
    pid: int | None = None
    uptime_seconds: float | None = None
    detail: str | None = None

    @property
    def managed(self) -> bool:
        return self.manager != "none" and self.state not in {"not-installed", "unknown"}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RuntimeInfo:
    """A reconciled view of the local runtime."""

    state: str = "STOPPED"  # RUNNING | DEGRADED | STARTING | STALE | FOREIGN | STOPPED
    mode: str = "none"  # service | daemon | foreground | external | none
    healthy: bool = False
    health_status: str | None = None
    version: str | None = None
    pid: int | None = None
    pid_source: str | None = None  # health | service | pid-file | proc-scan
    command: str | None = None
    uptime_seconds: float | None = None
    port: int = 0
    host: str = "127.0.0.1"
    port_open: bool = False
    service: ServiceInfo = field(default_factory=ServiceInfo)
    stale_artifacts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["service"] = self.service.as_dict()
        return payload


# ---------------------------------------------------------------------------
# Process inspection (Linux / Android / Termux)
# ---------------------------------------------------------------------------


def _proc(pid: int, name: str) -> Path:
    return Path("/proc") / str(pid) / name


def process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def read_cmdline(pid: int) -> str:
    try:
        raw = _proc(pid, "cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()


def process_state(pid: int) -> str | None:
    """Return the single-letter scheduler state from ``/proc/<pid>/stat``.

    ``None`` means the process is gone or /proc is unavailable. Field 2 (the
    command name) is parenthesized and may itself contain spaces or ')', so the
    state must be read after the *last* closing parenthesis rather than by
    splitting the whole record on whitespace.
    """

    if pid <= 0:
        return None
    try:
        record = _proc(pid, "stat").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    end = record.rfind(")")
    if end == -1:
        return None
    fields = record[end + 1 :].split()
    return fields[0] if fields else None


def is_process_stopped(pid: int) -> bool:
    """True when the process exists but is stopped by SIGSTOP/SIGTSTP.

    A stopped process keeps its listening socket, so the port looks occupied
    while the API cannot answer health checks. SIGTERM stays queued until
    SIGCONT, which makes naive cleanup time out — cleanup must use SIGKILL.
    """

    return process_state(pid) in {"T", "t"}


_RUNTIME_BINARIES = {"xgpt", "xgpt-os", "xgpt.py", "xgpt_os"}
_SHELLS = {"sh", "bash", "zsh", "dash", "fish", "ksh", "mksh", "tcsh", "csh"}
_TEXT_TOOLS = {
    "grep",
    "egrep",
    "rg",
    "ag",
    "sed",
    "awk",
    "cat",
    "tail",
    "head",
    "less",
    "more",
    "vi",
    "vim",
    "nvim",
    "nano",
    "code",
    "ps",
    "pgrep",
    "pkill",
    "kill",
    "sv",
    "runsv",
    "systemctl",
    "journalctl",
    "logcat",
    "git",
    "npm",
    "node",
    "curl",
    "wget",
}


def _runtime_argv(command: str) -> list[str]:
    """Split a command line and skip an ``env VAR=value`` prefix."""

    tokens = command.split()
    if tokens and os.path.basename(tokens[0]) == "env":
        tokens = tokens[1:]
        while tokens and ("=" in tokens[0] or tokens[0].startswith("-")):
            tokens = tokens[1:]
    return tokens


def is_xgpt_process(pid: int) -> bool:
    """True only for a live process whose command line is an XGPT runtime.

    This is the guard that prevents a recycled PID from being treated as the
    runtime (and, more importantly, from being killed by ``Xgpt stop``). A
    shell or a text tool whose arguments merely mention ``xgpt_os``/``launcher``
    (for example ``zsh -c 'grep -n xgpt_os launcher.py'``) is not a runtime and
    must never be signalled.
    """

    if not process_alive(pid):
        return False
    command = read_cmdline(pid).lower()
    if not command:
        return False
    argv = _runtime_argv(command)
    if not argv:
        return False
    program = os.path.basename(argv[0])
    if program in _SHELLS or program in _TEXT_TOOLS:
        return False
    if not (program.startswith("python") or program in _RUNTIME_BINARIES):
        return False
    identifies_xgpt = "xgpt_os" in command or "xgpt-os" in command
    if not identifies_xgpt and re.search(r"(^|[/\s])xgpt(?:\.py)?(\s|$)", command):
        identifies_xgpt = True
    runs_runtime = any(token in command for token in ("serve", "launcher", "uvicorn", "xgpt_os.app"))
    return identifies_xgpt and runs_runtime


def scan_xgpt_pids(*, exclude: int | None = None) -> list[int]:
    """Return live XGPT runtime PIDs found in /proc, newest scan order."""

    proc = Path("/proc")
    if not proc.is_dir():
        return []
    skip = {os.getpid()} if exclude is None else {exclude}
    found: list[int] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in skip:
            continue
        if is_xgpt_process(pid):
            found.append(pid)
    return sorted(found)


def read_pid_file(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Port inspection
# ---------------------------------------------------------------------------


def port_is_open(host: str, port: int, *, timeout: float = 0.35) -> bool:
    if port <= 0:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Supervisor detection
# ---------------------------------------------------------------------------


def _run(command: list[str], *, timeout: float = 2.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _runit_service_dir(name: str) -> Path | None:
    prefix = os.getenv("PREFIX") or "/data/data/com.termux/files/usr"
    candidates = [Path(prefix) / "var" / "service" / name, Path("/var/service") / name]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def detect_service(name: str = SERVICE_NAME) -> ServiceInfo:
    """Detect the active supervisor and its view of the XGPT service."""

    sv = shutil.which("sv")
    service_dir = _runit_service_dir(name)
    if sv and service_dir is not None:
        result = _run([sv, "status", name])
        output = ((result.stdout if result else "") + (result.stderr if result else "")).strip()
        info = ServiceInfo(manager="runit", name=name, detail=str(service_dir))
        run_match = _RUNIT_RUN.search(output)
        if run_match:
            info.state = "running"
            info.pid = int(run_match.group("pid"))
            try:
                info.uptime_seconds = float(run_match.group("uptime"))
            except ValueError:
                info.uptime_seconds = None
        elif _RUNIT_DOWN.search(output):
            info.state = "failed" if output.startswith("fail:") else "stopped"
        elif _RUNIT_SUPERVISE.search(output):
            info.state = "unknown"
        elif result is not None and result.returncode != 0 and "unsupervised" in output:
            info.state = "stopped"
        return info

    systemctl = shutil.which("systemctl")
    if systemctl:
        result = _run([systemctl, "--user", "is-active", name])
        state = (result.stdout or "").strip() if result else ""
        if state:
            info = ServiceInfo(
                manager="systemd",
                name=name,
                state="running" if state == "active" else "stopped",
            )
            show = _run([systemctl, "--user", "show", "-p", "MainPID", "--value", name])
            if show and show.stdout.strip().isdigit():
                info.pid = int(show.stdout.strip())
            return info

    launchctl = shutil.which("launchctl")
    if launchctl:
        result = _run([launchctl, "list"])
        output = result.stdout if result else ""
        if re.search(rf"\b{re.escape(name)}\b", output or ""):
            return ServiceInfo(manager="launchd", name=name, state="running")
        return ServiceInfo(manager="launchd", name=name, state="stopped")

    return ServiceInfo(manager="none", name=name, state="not-installed")


def service_action(action: str, name: str = SERVICE_NAME) -> bool:
    """Ask the active supervisor to start/stop/restart the service.

    Returns False when no supervisor manages XGPT, so callers can fall back to
    direct process control instead of assuming the action happened.
    """

    if action not in {"up", "down", "restart", "status"}:
        raise ValueError(f"unsupported service action: {action}")
    info = detect_service(name)
    if not info.managed:
        return False
    if info.manager == "runit":
        sv = shutil.which("sv")
        return bool(sv) and _run([sv, action, name]) is not None
    if info.manager == "systemd":
        systemctl = shutil.which("systemctl")
        return bool(systemctl) and _run([systemctl, "--user", action, name]) is not None
    if info.manager == "launchd":
        launchctl = shutil.which("launchctl")
        if not launchctl:
            return False
        if action == "restart":
            _run([launchctl, "stop", name])
            action = "start"
        return _run([launchctl, action, name]) is not None
    return False


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def _as_int(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def detect_runtime(
    settings: Any,
    *,
    health: dict[str, Any] | None = None,
    pid_file: Path | None = PID_FILE,
    service: ServiceInfo | None = None,
) -> RuntimeInfo:
    """Reconcile API health, supervisor state, PID artifacts, and the port.

    ``health`` is the payload of ``GET /api/v1/health`` when already fetched;
    passing it avoids a second HTTP request and makes the result authoritative.
    """

    info = RuntimeInfo(
        host=getattr(settings, "host", "127.0.0.1"),
        port=int(getattr(settings, "port", 0)),
    )
    info.service = service or detect_service()
    pid_file = Path(pid_file) if pid_file is not None else None

    health_pid = _as_int(health.get("pid")) if health else None
    if health_pid is not None and is_xgpt_process(health_pid):
        info.pid, info.pid_source = health_pid, "health"
    elif info.service.state == "running" and info.service.pid and is_xgpt_process(info.service.pid):
        info.pid, info.pid_source = info.service.pid, "service"

    file_pid = read_pid_file(pid_file) if pid_file is not None else None
    if info.pid is None and file_pid is not None and is_xgpt_process(file_pid):
        info.pid, info.pid_source = file_pid, "pid-file"

    if info.pid is None:
        scanned = scan_xgpt_pids()
        if scanned:
            info.pid, info.pid_source = scanned[0], "proc-scan"
        if len(scanned) > 1:
            info.warnings.append(
                f"{len(scanned)} XGPT runtime processes detected: "
                + ", ".join(str(pid) for pid in scanned)
            )

    if info.pid is not None:
        info.command = read_cmdline(info.pid) or None
        if is_process_stopped(info.pid):
            info.warnings.append(
                f"XGPT process PID {info.pid} is stopped by SIGSTOP/SIGTSTP; "
                "it cannot answer health checks"
            )

    info.port_open = health is not None or port_is_open(info.host, info.port)
    if health is not None:
        info.healthy = health.get("status") == "ok"
        info.health_status = str(health.get("status", "unknown"))
        info.version = str(health["version"]) if health.get("version") else None
        uptime = health.get("uptime_seconds")
        if isinstance(uptime, (int, float)):
            info.uptime_seconds = float(uptime)
    if info.uptime_seconds is None and info.service.uptime_seconds is not None:
        info.uptime_seconds = info.service.uptime_seconds

    # --- stale artifacts ---------------------------------------------------
    if pid_file is not None and pid_file.exists():
        if file_pid is None:
            info.stale_artifacts.append(f"{pid_file.name}: unreadable PID record")
        elif not process_alive(file_pid):
            info.stale_artifacts.append(f"{pid_file.name}: PID {file_pid} is no longer running")
        elif not is_xgpt_process(file_pid):
            info.stale_artifacts.append(
                f"{pid_file.name}: PID {file_pid} belongs to a non-XGPT process"
            )
        elif info.pid is not None and file_pid != info.pid:
            info.warnings.append(
                f"PID file says {file_pid} but the runtime is PID {info.pid}"
            )

    if info.service.state == "running" and info.service.pid and info.pid:
        if info.service.pid != info.pid:
            info.warnings.append(
                f"Supervisor reports PID {info.service.pid} but the runtime is PID {info.pid}"
            )
    if info.service.state == "stopped" and info.pid is not None:
        info.warnings.append("Supervisor says the service is stopped but an XGPT process is alive")

    # --- state -------------------------------------------------------------
    if info.healthy:
        info.state = "RUNNING"
    elif health is not None:
        info.state = "DEGRADED"
    elif info.pid is not None:
        # A known XGPT process holding the port is our own stale runtime, not a
        # foreign owner. Classifying it as FOREIGN hid the real recovery path.
        info.state = "STALE"
        info.warnings.append("An XGPT process is alive but its API is not responding")
    elif info.port_open:
        info.state = "FOREIGN"
        info.warnings.append(
            f"Port {info.port} is accepting connections but did not answer as an XGPT API"
        )
    elif info.service.state == "running":
        info.state = "STARTING"
        info.warnings.append("The supervisor reports a running service but no XGPT API process was found")
    else:
        info.state = "STOPPED"

    if info.version and info.version != __version__:
        info.warnings.append(
            f"Running API version {info.version} differs from installed code {__version__}"
        )

    # --- mode --------------------------------------------------------------
    if (
        info.service.state == "running"
        and info.service.pid is not None
        and info.service.pid == info.pid
    ):
        info.mode = "service"
    elif info.pid is None:
        info.mode = "none"
    elif info.pid_source == "pid-file":
        info.mode = "daemon"
    elif info.pid_source in {"health", "service"}:
        info.mode = "external"
    else:
        info.mode = "foreground"

    return info


def runtime_mode_for_self(*, pid: int | None = None, service: ServiceInfo | None = None) -> str:
    """Cheap mode classification for the API process itself (no /proc scan)."""

    pid = os.getpid() if pid is None else pid
    service = service or ServiceInfo()
    if service.state == "running" and service.pid == pid:
        return "service"
    if read_pid_file(PID_FILE) == pid:
        return "daemon"
    return "foreground"
