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
import base64
import json
import os
import platform
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import venv
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
CORE = ROOT / "Core"
VENV = CORE / ".venv"
DATA_DIR = Path.home() / ".local/share/xgpt-os"
INSTALL_META_FILE = Path.home() / ".config/xgpt/install.json"
# Explicit launcher destination (``--command-dir``). When set, the installer
# never rewrites launchers in other PATH/prefix directories, so an isolated or
# CI installation cannot damage an existing one.
COMMAND_DIR_OVERRIDE: Path | None = None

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
# Live terminal UI (Termux/mobile friendly)
# ---------------------------------------------------------------------------

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SIZE_NUM = r"(\d+(?:[.,]\d+)?)"
_SIZE_UNIT = r"(B|kB|KB|MB|GB|KiB|MiB|GiB|TB)"
_PIP_SIZE = rf"{_SIZE_NUM}\s*{_SIZE_UNIT}"
_PIP_DOWNLOADING = re.compile(rf"Downloading\s+(?:.*?\s+)?\({_PIP_SIZE}\)")
_PIP_RATIO = re.compile(rf"{_PIP_SIZE}\s*/\s*{_PIP_SIZE}")
# pip renders `435.0/435.0 kB` with one shared unit; support both shapes.
_PIP_RATIO_SHARED = re.compile(rf"{_SIZE_NUM}\s*/\s*{_SIZE_NUM}\s*{_SIZE_UNIT}")
_PIP_SPEED = re.compile(rf"{_SIZE_NUM}\s*{_SIZE_UNIT}/s")
_NPM_FETCH = re.compile(r"http fetch GET\s+\d+\s+(\S+)")
_NPM_ADDED = re.compile(r"added\s+(\d+)\s+packages?", re.IGNORECASE)


def _strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE.sub("", text)


def _human_bytes(value: float | int | None) -> str:
    if value is None:
        return "—"
    number = float(max(0.0, value))
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if number < 1000.0 or unit == "TB":
            if unit == "B":
                return f"{int(number)} B"
            return f"{number:.1f} {unit}"
        number /= 1000.0
    return f"{number:.1f} TB"


def _pip_bytes(number: str, unit: str) -> float:
    value = float(number.replace(",", "."))
    unit = unit.upper()
    factors = {
        "B": 1.0,
        "KB": 1_000.0,
        "MB": 1_000_000.0,
        "GB": 1_000_000_000.0,
        "TB": 1_000_000_000_000.0,
        "KIB": 1_024.0,
        "MIB": 1_048_576.0,
        "GIB": 1_073_741_824.0,
    }
    return value * factors.get(unit, 1.0)


class _PipProgress:
    """Parse pip's real download bar (bytes, speed, active package)."""

    def __init__(self) -> None:
        self.completed = 0.0
        self.current_total = 0.0
        self.current_downloaded = 0.0
        self.speed_bps: float | None = None
        self.stage = "resolving packages"
        self.package = ""

    @property
    def downloaded(self) -> float:
        return self.completed + self.current_downloaded

    @property
    def total(self) -> float:
        return self.completed + self.current_total

    def _roll_over(self) -> None:
        if self.current_total > 0:
            self.completed += self.current_total
        self.current_total = 0.0
        self.current_downloaded = 0.0

    def feed(self, line: str) -> None:
        text = _strip_ansi(line).strip()
        if not text:
            return
        if "Installing collected packages" in text:
            self._roll_over()
            self.stage = "installing packages"
            return
        if text.startswith("Successfully installed"):
            self.stage = "installed"
            return
        if text.startswith("Requirement already satisfied"):
            self.stage = "cached dependency"
            return
        download = _PIP_DOWNLOADING.search(text)
        if download:
            self._roll_over()
            self.current_total = _pip_bytes(download.group(1), download.group(2))
            name = text.split("Downloading", 1)[-1].strip()
            name = name.split("(", 1)[0].strip()
            self.package = name.rsplit("/", 1)[-1][:48]
            self.stage = "downloading"
            return
        if text.startswith("Collecting "):
            self.stage = "resolving " + text.split("Collecting ", 1)[1].strip()[:48]
            return
        if text.startswith("Using cached "):
            self.stage = "cached " + text.split("Using cached ", 1)[1].strip()[:48]
            return
        ratio = _PIP_RATIO.search(text)
        if ratio:
            current = _pip_bytes(ratio.group(1), ratio.group(2))
            total = _pip_bytes(ratio.group(3), ratio.group(4))
        else:
            shared = _PIP_RATIO_SHARED.search(text)
            if shared:
                current = _pip_bytes(shared.group(1), shared.group(3))
                total = _pip_bytes(shared.group(2), shared.group(3))
            else:
                current = total = 0.0
        if total > 0:
            if self.current_total and total > self.current_total * 1.5:
                # A new file started without a fresh "Downloading" header.
                self._roll_over()
            self.current_total = max(self.current_total, total)
            self.current_downloaded = min(current, self.current_total)
            self.stage = "downloading"
        speed = _PIP_SPEED.search(text)
        if speed:
            self.speed_bps = _pip_bytes(speed.group(1), speed.group(2))

    def finish(self) -> None:
        if self.current_total > 0:
            self.completed += self.current_total
        self.current_total = 0.0
        self.current_downloaded = 0.0
        self.stage = "complete"


class _NpmProgress:
    """Count real npm HTTP fetches; npm does not expose byte totals."""

    def __init__(self) -> None:
        self.fetched = 0
        self.stage = "resolving frontend packages"
        self.package = ""

    @property
    def downloaded(self) -> float:
        return 0.0

    @property
    def total(self) -> float:
        return 0.0

    @property
    def speed_bps(self) -> float | None:
        return None

    def feed(self, line: str) -> None:
        text = _strip_ansi(line).strip()
        if not text:
            return
        added = _NPM_ADDED.search(text)
        if added:
            self.stage = f"added {added.group(1)} packages"
            return
        fetch = _NPM_FETCH.search(text)
        if fetch:
            self.fetched += 1
            self.package = fetch.group(1).rsplit("/", 1)[-1][:48]
            self.stage = f"fetched {self.fetched} packages"
            return
        if "npm error" in text.lower() or text.startswith("ERR!"):
            self.stage = "npm reported an error"

    def finish(self) -> None:
        self.stage = "complete"


class _InstallerUI:
    """Compact, mobile-friendly installer renderer with honest live progress."""

    def __init__(self, *, stream: Any | None = None, color: bool | None = None) -> None:
        self.stream = stream or sys.stdout
        self.tty = bool(getattr(self.stream, "isatty", lambda: False)())
        term = (os.getenv("TERM", "") or "").lower()
        if color is None:
            color = self.tty and term != "dumb" and not os.getenv("NO_COLOR")
        self.color = bool(color)
        try:
            width = shutil.get_terminal_size((80, 24)).columns
        except OSError:
            width = 80
        self.width = max(52, min(int(width), 100))
        encoding = (getattr(self.stream, "encoding", "") or "").upper()
        self.utf8 = "UTF-8" in encoding or "UTF8" in encoding or not encoding
        self.block = "█" if self.utf8 else "#"
        self.empty = "░" if self.utf8 else "-"
        self.ok_mark = "✓" if self.utf8 else "OK"
        self.bad_mark = "✗" if self.utf8 else "!!"
        self.started = time.monotonic()
        self.steps: list[dict[str, Any]] = []
        self.index = 0
        self.fraction = 0.0
        self.step_started = 0.0
        self._last_pct = -1
        self._live = False
        self._activity = ""
        self.downloaded_total = 0.0
        self.failed = False

    # -- primitives -------------------------------------------------------
    def _paint(self, code: str, text: str) -> str:
        if not self.color:
            return text
        return f"\033[{code}m{text}\033[0m"

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, UnicodeError):
            pass

    def _line(self, text: str = "") -> None:
        self._write(text + "\n")

    def _clear_live(self) -> None:
        if self._live:
            self._write("\r\033[K")
            self._live = False

    def _fit(self, text: str) -> str:
        plain = _strip_ansi(text)
        if len(plain) <= self.width:
            return text
        return plain[: max(0, self.width - 1)] + "…" if self.utf8 else plain[: self.width]

    def _bar(self, fraction: float, width: int) -> str:
        fraction = max(0.0, min(1.0, fraction))
        filled = int(round(width * fraction))
        return self.block * filled + self.empty * (width - filled)

    def banner(self, *, version: str, environment: str, python: str, arch: str) -> None:
        line = "─" * self.width if self.utf8 else "-" * self.width
        self._line(self._paint("36", line))
        self._line(
            self._paint("1;36", " XGPT OS · Installer")
            + self._paint("2", f"   v{version}   {environment}")
        )
        self._line(self._paint("2", f" Python {python} · {arch} · {self.width} cols"))
        self._line(self._paint("36", line))

    # -- overall accounting ----------------------------------------------
    def begin(self, steps: list[tuple[str, int]]) -> None:
        self.steps = [
            {"title": title, "weight": max(1, int(weight)), "done": False, "seconds": 0.0, "note": ""}
            for title, weight in steps
        ]
        self.started = time.monotonic()

    def _overall(self) -> float:
        total = sum(step["weight"] for step in self.steps) or 1
        done = sum(step["weight"] for step in self.steps if step["done"])
        current = self.steps[self.index]["weight"] if 0 <= self.index < len(self.steps) else 0
        return max(0.0, min(1.0, (done + current * self.fraction) / total))

    def start_step(self, index: int) -> None:
        self.index = max(0, min(index, len(self.steps) - 1))
        self.fraction = 0.0
        self.step_started = time.monotonic()
        self._last_pct = -1
        title = self.steps[self.index]["title"]
        overall = int(round(self._overall() * 100))
        head = f"[{self.index + 1}/{len(self.steps)} · {overall:3d}%] {title}"
        self._line("")
        self._line(self._paint("1", self._fit(head)))

    def activity(
        self,
        stage: str,
        *,
        downloaded: float | None = None,
        total: float | None = None,
        speed_bps: float | None = None,
        fraction: float | None = None,
    ) -> None:
        if fraction is not None:
            self.fraction = max(0.0, min(1.0, fraction))
        self._activity = stage
        pct = int(round((downloaded / total) * 100)) if total and total > 0 else None
        if not self.tty:
            marker = pct if pct is not None else int(round(self.fraction * 100))
            if marker > self._last_pct and (
                marker >= self._last_pct + 20 or marker == 100
            ):
                self._last_pct = marker
                self._line(f"    {marker:3d}% · {stage}")
            return
        bar_width = max(12, min(28, self.width - 42))
        overall = int(round(self._overall() * 100))
        parts: list[str] = []
        if pct is not None:
            parts.append(self._bar(downloaded / total, bar_width))
            parts.append(f"{pct:3d}%")
            parts.append(f"{_human_bytes(downloaded)}/{_human_bytes(total)}")
        else:
            spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(time.monotonic() * 8) % 10] if self.utf8 else "|"
            parts.append(f"{spin} {self._bar(self.fraction, bar_width)} {overall:3d}%")
        if speed_bps and speed_bps > 0:
            parts.append(f"{_human_bytes(speed_bps)}/s")
        if stage:
            parts.append(stage)
        text = "    " + " · ".join(parts)
        self._write("\r\033[K" + self._fit(text))
        self._live = True

    def step_fraction(self, value: float) -> None:
        self.fraction = max(0.0, min(1.0, value))

    def note_downloaded(self, amount: float) -> None:
        self.downloaded_total += max(0.0, amount)

    def finish_step(self, note: str = "", *, ok: bool = True) -> None:
        self._clear_live()
        self.fraction = 1.0
        if 0 <= self.index < len(self.steps):
            step = self.steps[self.index]
            step["done"] = True
            step["seconds"] = max(0.0, time.monotonic() - self.step_started)
            step["note"] = note
        if not ok:
            self.failed = True
        mark = self._paint("32", self.ok_mark) if ok else self._paint("31", self.bad_mark)
        title = self.steps[self.index]["title"] if self.steps else ""
        seconds = self.steps[self.index]["seconds"] if self.steps else 0.0
        tail = f" · {seconds:.1f}s" + (f" · {note}" if note else "")
        self._line(f"[{self.index + 1}/{len(self.steps)}] {mark} {title}{self._paint('2', tail)}")

    def info(self, text: str) -> None:
        self._clear_live()
        self._line(self._paint("2", "    " + self._fit(text)))

    def warn(self, text: str) -> None:
        self._clear_live()
        self._line(self._paint("33", "    ! " + self._fit(text)))

    def error(self, text: str) -> None:
        self._clear_live()
        self._line(self._paint("31", "    ✗ " + self._fit(text)))

    def summary(self) -> None:
        self._clear_live()
        elapsed = max(0.0, time.monotonic() - self.started)
        line = "─" * self.width if self.utf8 else "-" * self.width
        self._line("")
        self._line(self._paint("36", line))
        self._line(self._paint("1;36", " Installation ranking (slowest step first)"))
        ranked = sorted(self.steps, key=lambda step: step["seconds"], reverse=True)
        for rank, step in enumerate(ranked, start=1):
            mark = self.ok_mark if step["done"] else "·"
            self._line(
                f"  {rank:2d}. {mark} {step['title']:<32} "
                f"{step['seconds']:6.1f}s  {step['note'][:32]}"
            )
        self._line("")
        state = (
            self._paint("32", "COMPLETE")
            if not self.failed
            else self._paint("31", "INCOMPLETE")
        )
        self._line(
            f"  {state} · total {elapsed:.1f}s · "
            f"downloaded {_human_bytes(self.downloaded_total)}"
        )
        self._line(self._paint("36", line))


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


def _core_version() -> str:
    """Read the version from the runtime package so CLI and installer never diverge."""
    version_file = CORE / "xgpt_os" / "__init__.py"
    try:
        for line in version_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("__version__"):
                return line.split("=", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return "0.3.0"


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


def _run_stream(
    command: list[Any],
    cwd: Path,
    *,
    ui: _InstallerUI | None = None,
    kind: str = "generic",
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a command with a live byte/activity display.

    A pseudo-terminal is used when available so pip keeps its real progress bar
    (pipes disable it).  The parser reads only sizes and package names; it never
    prints URLs, tokens, or raw provider data.
    """

    cmd_str = _normalize_command(command)
    display = " ".join(shlex.quote(arg) for arg in cmd_str)
    progress: Any
    if kind == "pip":
        progress = _PipProgress()
    elif kind == "npm":
        progress = _NpmProgress()
    else:
        progress = _NpmProgress()
        progress.stage = "working"

    if ui is not None:
        ui.activity(progress.stage)

    master_fd, slave_fd = -1, -1
    pty_available = False
    try:
        import fcntl  # noqa: PLC0415 - POSIX only
        import pty  # noqa: PLC0415
        import termios  # noqa: PLC0415

        if ui is not None and ui.tty and sys.platform != "win32":
            master_fd, slave_fd = pty.openpty()
            try:
                fcntl.ioctl(
                    slave_fd,
                    termios.TIOCSWINSZ,
                    struct.pack("HHHH", 30, max(40, ui.width), 0, 0),
                )
            except OSError:
                pass
            pty_available = True
    except (ImportError, OSError):
        pty_available = False

    stdout_target: Any = subprocess.PIPE
    stderr_target: Any = subprocess.STDOUT
    if pty_available:
        stdout_target = slave_fd
        stderr_target = slave_fd
    try:
        process = subprocess.Popen(
            cmd_str,
            cwd=str(cwd),
            env=_runtime_env(),
            stdin=subprocess.DEVNULL,
            stdout=stdout_target,
            stderr=stderr_target,
            bufsize=0,
        )
    except FileNotFoundError as exc:
        for fd in (master_fd, slave_fd):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        raise RuntimeError(
            f"Command not found: {cmd_str[0]}\n"
            f"  cwd: {cwd}\n"
            f"  full command: {display}\n"
            f"  original error: {exc}"
        ) from exc
    except OSError as exc:
        for fd in (master_fd, slave_fd):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        raise RuntimeError(
            f"Failed to execute: {cmd_str[0]}\n"
            f"  cwd: {cwd}\n"
            f"  full command: {display}\n"
            f"  original error: {exc}"
        ) from exc
    finally:
        if slave_fd >= 0:
            try:
                os.close(slave_fd)
            except OSError:
                pass

    if pty_available:
        read_fd: int = master_fd
    else:
        if process.stdout is None:
            raise RuntimeError(f"No output pipe for {cmd_str[0]}")
        read_fd = process.stdout.fileno()
    tail = ""
    pending = ""

    def consume(text: str) -> None:
        nonlocal tail, pending
        pending += text
        parts = re.split(r"[\r\n]+", pending)
        pending = parts.pop() if parts else ""
        for raw in parts:
            line = _strip_ansi(raw).strip()
            if not line:
                continue
            tail = (tail + line + "\n")[-12_000:]
            progress.feed(line)
            if ui is not None:
                ui.activity(
                    f"{progress.stage}" + (f" · {progress.package}" if progress.package else ""),
                    downloaded=getattr(progress, "downloaded", 0.0),
                    total=getattr(progress, "total", 0.0),
                    speed_bps=getattr(progress, "speed_bps", None),
                )

    try:
        while True:
            try:
                chunk = os.read(read_fd, 8192)
            except OSError:
                break
            if not chunk:
                break
            consume(chunk.decode("utf-8", errors="replace"))
    finally:
        if pending.strip():
            consume("\n")
        if pty_available and master_fd >= 0:
            try:
                os.close(master_fd)
            except OSError:
                pass
        elif process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass

    returncode = process.wait()
    if returncode == 0:
        progress.finish()
        if ui is not None:
            ui.note_downloaded(getattr(progress, "downloaded", 0.0))
            ui.activity(progress.stage)
    if returncode != 0 and check:
        _raise_install_error(returncode, cmd_str, cwd, tail, "")
    return subprocess.CompletedProcess(cmd_str, returncode, stdout=tail, stderr="")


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
    ui: _InstallerUI | None = None,
) -> list[str]:
    """Verify that modules can be imported in the target Python."""
    verified: list[str] = []
    failed: list[str] = []
    total = len(imports)

    for index, (package, module) in enumerate(imports.items(), start=1):
        if ui is not None:
            ui.activity(f"verifying {package} ({index}/{total})")
            ui.step_fraction((index - 1) / max(total, 1))
        if _verify_import(python_executable, package, module):
            verified.append(module)
        else:
            failed.append(package)
        if ui is not None:
            ui.step_fraction(index / max(total, 1))

    if failed and not optional:
        print(
            f"\n{'=' * 60}\n"
            f"MANDATORY IMPORT VERIFICATION FAILED ({label})\n"
            f"{'=' * 60}",
            file=sys.stderr,
        )
        for package in failed:
            print(f"  - {package}: could not import in {python_executable}", file=sys.stderr)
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
        print("Detected broken or outdated virtual environment at Core/.venv; rebuilding…")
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
    ui: _InstallerUI | None = None,
) -> list[str]:
    """Install dependencies one by one with live progress, preventing Rust sdist traps."""
    installed: list[str] = []
    total = len(deps)
    pip_flags = [
        "-m",
        "pip",
        "install",
        "--no-input",
        "--disable-pip-version-check",
        "--progress-bar",
        "on",
    ]
    for idx, dep in enumerate(deps, start=1):
        pct = int((idx / max(total, 1)) * 100)
        if ui is not None:
            ui.step_fraction((idx - 1) / max(total, 1))
            ui.activity(f"package {idx}/{total} · {dep}")
        else:
            print(f"  [{idx}/{total} · {pct:3d}%] Installing {dep} …")
        try:
            if prefer_pure_wheel:
                try:
                    _run_stream(
                        [str(python_executable), *pip_flags, "--only-binary=:all:", dep],
                        CORE,
                        ui=ui,
                        kind="pip",
                    )
                except subprocess.CalledProcessError:
                    if ui is not None:
                        ui.warn(f"no pure wheel for {dep}; retrying with source allowed")
                    _run_stream(
                        [str(python_executable), *pip_flags, dep],
                        CORE,
                        ui=ui,
                        kind="pip",
                    )
            else:
                _run_stream(
                    [str(python_executable), *pip_flags, dep],
                    CORE,
                    ui=ui,
                    kind="pip",
                )
            installed.append(dep)
        except subprocess.CalledProcessError as err:
            if optional:
                if ui is not None:
                    ui.warn(
                        f"optional {label} dependency '{dep}' skipped; continuing without it"
                    )
                else:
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
        if ui is not None:
            ui.step_fraction(idx / max(total, 1))

    return installed


def _resolve_runtime_deps(
    is_android: bool,
    python_version: tuple[int, int, int],
) -> list[str]:
    """Select the appropriate dependency set for the detected environment."""
    if is_android:
        # The live UI already reports the platform profile; no duplicate print.
        return TERMUX_RUNTIME_DEPS
    return STANDARD_RUNTIME_DEPS


def _install_critical_runtime_deps(
    python_executable: Path,
    is_android: bool,
    python_version: tuple[int, int, int],
    *,
    ui: _InstallerUI | None = None,
) -> None:
    """Install critical runtime dependencies with environment-aware resolution."""
    deps = _resolve_runtime_deps(is_android, python_version)
    if ui is not None:
        ui.info(f"Installing {len(deps)} critical runtime packages…")
    else:
        print(f"\nInstalling critical runtime dependencies ({len(deps)} packages)…")
    _install_deps_individually(
        python_executable,
        deps,
        label="critical runtime",
        optional=False,
        prefer_pure_wheel=is_android,
        ui=ui,
    )

    if not is_android:
        try:
            _run_stream(
                [
                    str(python_executable),
                    "-m",
                    "pip",
                    "install",
                    "--no-input",
                    "--disable-pip-version-check",
                    "--progress-bar",
                    "on",
                    "watchfiles>=0.22,<1",
                ],
                CORE,
                ui=ui,
                kind="pip",
                check=False,
            )
        except RuntimeError:
            if ui is not None:
                ui.warn("watchfiles unavailable; auto-reload stays disabled")
            else:
                print(
                    "NOTE: watchfiles could not be built (Rust toolchain unavailable). "
                    "Continuing without auto-reload; runtime is unaffected.",
                    file=sys.stderr,
                )


def _install_dev_deps(
    python_executable: Path,
    is_android: bool,
    *,
    ui: _InstallerUI | None = None,
) -> None:
    """Install development dependencies — fast pure-Python pytest on Android."""
    if is_android:
        if ui is not None:
            ui.info("Installing lightweight test runner (pytest)…")
        else:
            print("\nInstalling lightweight test runner (pytest) for Termux/Android…")
        _install_deps_individually(
            python_executable,
            ["pytest>=8.3,<10", "pytest-asyncio>=0.24,<2"],
            label="android test",
            optional=True,
            ui=ui,
        )
        return
    if ui is not None:
        ui.info("Installing optional development tools (pytest, ruff)…")
    else:
        print("\nAttempting optional development dependencies (Ruff, pytest)…")
    _run_stream(
        [str(python_executable), "-m", "pip", "install", "-e", ".[dev]"],
        CORE,
        ui=ui,
        kind="pip",
        check=False,
    )


def _install_core_package(
    python_executable: Path,
    is_android: bool,
    *,
    ui: _InstallerUI | None = None,
) -> bool:
    """Install the xgpt-os core package, taking the fast Bionic-safe path on Termux."""
    if is_android:
        if ui is not None:
            ui.info(
                "Termux fast path: pure-Python wheels, no Rust/pydantic-core build"
            )
        else:
            print(
                "\nTermux/Android fast-path: installing pure-Python runtime dependencies "
                "directly (skipping Rust sdist compilation for pydantic-core/watchfiles)…"
            )
        _install_critical_runtime_deps(
            python_executable, is_android, _python_version(), ui=ui
        )
        try:
            _run_stream(
                [
                    str(python_executable),
                    "-m",
                    "pip",
                    "install",
                    "--no-input",
                    "--disable-pip-version-check",
                    "--progress-bar",
                    "on",
                    "--no-deps",
                    "-e",
                    ".",
                ],
                CORE,
                ui=ui,
                kind="pip",
            )
            return True
        except subprocess.CalledProcessError:
            return False

    if ui is not None:
        ui.info("Installing core project package (no dev tools)…")
    else:
        print("\nInstalling core project package (no dev tools)…")
    _run_stream(
        [str(python_executable), "-m", "pip", "install", "-e", "."],
        CORE,
        ui=ui,
        kind="pip",
    )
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
    if COMMAND_DIR_OVERRIDE is not None:
        return COMMAND_DIR_OVERRIDE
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

# v0.3.0: a minimal PATH (Android app, cron, ADB shell) must not break repair.
find_system_python() {{
  for CANDIDATE in \
    "$(command -v python3 || true)" \
    "$(command -v python || true)" \
    "${{PREFIX:-}}/bin/python3" \
    "/data/data/com.termux/files/usr/bin/python3" \
    "/usr/local/bin/python3" \
    "/usr/bin/python3" \
    "$XGPT_CONFIGURED_PY"; do
    if [ -n "$CANDIDATE" ] && [ -x "$CANDIDATE" ]; then
      printf '%s' "$CANDIDATE"
      return 0
    fi
  done
  return 1
}}

read_meta_root() {{
  META="$HOME/.config/xgpt/install.json"
  [ -f "$META" ] || return 1
  SYS_P="$(find_system_python || true)"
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
    "$HOME/XGPT" "$HOME/XGPT-checkout" "$HOME/xgpt" "$HOME/storage/shared/XGPT" "$(pwd)"; do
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
  exec "$XGPT_CONFIGURED_PY" -m xgpt_os.launcher{arg_part} "$@"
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
  exec "$VENV_PY" -m xgpt_os.launcher{arg_part} "$@"
fi

SYS_PY="$(find_system_python || true)"
if [ -z "$SYS_PY" ]; then
  if command -v pkg >/dev/null 2>&1; then
    printf '[XGPT Self-Heal] Python missing in Termux; installing python via pkg…\\n' >&2
    pkg install -y python >&2 || exit 127
    SYS_PY="$(find_system_python || true)"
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
    exec "$VENV_PY" -m xgpt_os.launcher{arg_part} "$@"
  fi
fi

# Layer 5: Emergency system-Python fallback if global site-packages has deps
if py_has_deps "$SYS_PY"; then
  printf '[XGPT Fallback] Running via system Python (%s)\\n' "$SYS_PY" >&2
  export PYTHONPATH="$CORE_DIR${{PYTHONPATH:+:$PYTHONPATH}}"
  exec "$SYS_PY" -m xgpt_os.launcher{arg_part} "$@"
fi

printf '[XGPT] Repair could not complete (check internet connection), then run:\\n' >&2
printf '  cd %s && python3 Installer.py --repair\\n' "$REPO_ROOT" >&2
exit 1
"""


def _install_user_command(
    directory: Path | None = None,
    command: str = "Xgpt",
    launcher_arg: str = "",
) -> Path:
    """Install the Xgpt / xgpt / Xupdate self-healing launcher script."""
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
            f'"{python}" -m xgpt_os.launcher{arg} %*\r\n'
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
        )

    if target.exists() or target.is_symlink():
        try:
            existing = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise SystemExit(f"Refusing to replace existing command: {target}") from exc
        if "managed by Installer.py" not in existing and "xgpt_os.launcher" not in existing:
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


def _clean_stale_shadow_commands(
    active_directory: Path, *, scoped: bool = False
) -> list[Path]:
    """Scan ALL directories on PATH + Termux/user bin dirs and upgrade any stale Xgpt launchers.

    This guarantees no leftover `/data/data/com.termux/files/usr/bin/Xgpt` or
    `~/.local/bin/Xgpt` pointing to a deleted `.venv/bin/python` can ever shadow
    the active command.

    ``scoped`` restricts the scan to ``active_directory``; it is used when the
    operator chose an explicit ``--command-dir`` so an isolated installation can
    never rewrite a different, existing installation.
    """
    if sys.platform == "win32":
        return []
    if scoped:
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
        for cmd_name in ("Xgpt", "xgpt", "Xupdate"):
            candidate = bin_dir / cmd_name
            if not candidate.is_file() and not candidate.is_symlink():
                continue
            try:
                txt = candidate.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            if "managed by Installer.py" in txt or "xgpt_os.launcher" in txt:
                try:
                    arg = "update" if cmd_name == "Xupdate" else ""
                    _install_user_command(bin_dir, command=cmd_name, launcher_arg=arg)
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
        existing = startup_file.read_text(encoding="utf-8") if startup_file.exists() else ""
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
            print("Node.js / npm:    MISSING (needed to build PWA; or pass --skip-frontend)")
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
            version = _version_tuple(result.stdout.lstrip("v")) if result.returncode == 0 else None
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
        print("WARNING: Cannot reach github.com. Check your internet connection.", file=sys.stderr)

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
    ui = _InstallerUI()
    steps: list[tuple[str, int]] = [
        ("Virtual environment", 8),
        ("Core package & runtime", 34),
        ("Import verification", 8),
        ("Development tools", 8),
    ]
    if not skip_frontend:
        steps.append(("Frontend build", 30))
    steps.append(("Launchers & metadata", 6))
    index = {title: position for position, (title, _) in enumerate(steps)}

    ui.banner(
        version=_core_version(),
        environment="Android/Termux" if is_android else (sys.platform or platform.system()),
        python=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        arch=platform.machine(),
    )
    ui.begin(steps)

    ui.start_step(index["Virtual environment"])
    python_executable = _ensure_venv()
    ui.info(f"interpreter: {python_executable}")
    ui.finish_step("venv ready")

    ui.start_step(index["Core package & runtime"])
    core_installed = _install_core_package(python_executable, is_android, ui=ui)
    if not core_installed:
        ui.warn(
            "Core package was not installed via pip; critical runtime "
            "dependencies were installed individually instead."
        )
    ui.finish_step("core installed" if core_installed else "runtime-only install")

    ui.start_step(index["Import verification"])
    _verify_imports(
        python_executable,
        CRITICAL_IMPORTS,
        label="critical runtime",
        optional=False,
        ui=ui,
    )
    _verify_imports(
        python_executable,
        PYDANTIC_IMPORT,
        label="pydantic",
        optional=False,
        ui=ui,
    )
    _verify_imports(
        python_executable,
        OPTIONAL_IMPORTS,
        label="runtime",
        optional=True,
        ui=ui,
    )
    ui.finish_step("imports verified")

    ui.start_step(index["Development tools"])
    _install_dev_deps(python_executable, is_android, ui=ui)
    ui.finish_step("dev tools ready")

    if not skip_frontend:
        ui.start_step(index["Frontend build"])
        npm_path = findings.get("npm")
        dist_index = CORE / "frontend" / "dist" / "index.html"
        frontend_note = "built"
        if npm_path is None:
            if dist_index.is_file():
                ui.warn("npm not found; keeping the existing frontend/dist build")
                frontend_note = "prebuilt kept"
            else:
                raise SystemExit(
                    "npm is required for frontend build but was not found. "
                    "Install Node.js (`pkg install nodejs`), or use --skip-frontend."
                )
        else:
            try:
                ui.activity("installing frontend packages")
                try:
                    _run_stream(
                        [npm_path, "ci", "--no-audit", "--no-fund"],
                        CORE,
                        ui=ui,
                        kind="npm",
                    )
                except subprocess.CalledProcessError:
                    if is_android:
                        ui.warn(
                            "`npm ci` failed on Android optional bindings; "
                            "retrying with `npm install --no-audit --no-fund`"
                        )
                        _run_stream(
                            [npm_path, "install", "--no-audit", "--no-fund"],
                            CORE,
                            ui=ui,
                            kind="npm",
                        )
                    else:
                        raise
                ui.activity("type-checking frontend")
                _run_stream([npm_path, "run", "typecheck"], CORE, ui=ui, kind="npm")
                if not is_android:
                    ui.activity("testing frontend")
                    _run_stream([npm_path, "run", "test"], CORE, ui=ui, kind="npm")
                ui.activity("building frontend bundle")
                _run_stream([npm_path, "run", "build"], CORE, ui=ui, kind="npm")
            except subprocess.CalledProcessError:
                if is_android and dist_index.is_file():
                    ui.warn(
                        "Frontend rebuild hit an Android toolchain error; "
                        "using the verified prebuilt PWA bundle in Core/frontend/dist"
                    )
                    frontend_note = "prebuilt kept"
                else:
                    ui.finish_step("frontend build failed", ok=False)
                    raise
        ui.finish_step(frontend_note)

    ui.start_step(index["Launchers & metadata"])
    _ensure_env_file()
    command_directory = _user_command_directory()
    _install_user_command(command_directory, command="Xgpt")
    if sys.platform != "win32":
        # On case-sensitive filesystems (Linux / Termux), install the documented
        # `XGPT` command plus the lowercase convenience alias.
        for command in ("XGPT", "xgpt"):
            try:
                _install_user_command(command_directory, command=command)
            except SystemExit:
                pass
    _install_user_command(command_directory, command="Xupdate", launcher_arg="update")
    _clean_stale_shadow_commands(
        command_directory, scoped=COMMAND_DIR_OVERRIDE is not None
    )
    _save_install_metadata(command_directory)
    ui.finish_step(f"commands in {command_directory}")

    ui.summary()
    if ui.failed:
        raise SystemExit("Installation finished with failures; review the log above.")
    ui.info("XGPT Core installation & self-healing launchers completed.")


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

    print(f"Version:          {_core_version()}")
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
    print(f"Launcher binary:  {xgpt_bin} ({'exists' if xgpt_bin.exists() else 'MISSING'})")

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
            print(f"  {tool:<24} {'installed' if found else 'not found (pkg install termux-api)'}")

    print("\n" + "━" * 60)
    print("Doctor complete.")
    print("━" * 60)
    return 0 if healthy else 1


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Standalone Android capsule (com.xgpt.os) — build + install
# ---------------------------------------------------------------------------

XGPT_PACKAGE_ID = "com.xgpt.os"


def _capsule_apk_installed() -> bool:
    """True when the XGPT capsule is present in the local package database.

    `pm path` is read-only and works without elevated rights, so this is safe
    to call on every route as the single source of install truth.
    """
    try:
        result = subprocess.run(
            ["pm", "path", XGPT_PACKAGE_ID],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0 and "package:" in (result.stdout or "")


def _capsule_last_update() -> str:
    """`lastUpdateTime` of the installed capsule ("" when unreadable).

    This is the fresh-install witness: a route only counts as successful when
    this value actually changes, so a pre-existing install can never make a
    failed route look successful.

    Two access paths are tried, because neither is universally available:
      - direct `dumpsys` — not on Termux's PATH, and uid 10329 lacks the
        DUMP permission ("Permission Denial: can't dump PackageManager");
      - Shizuku `rish` (uid 2000 shell) — has DUMP, but needs Shizuku.
    Returns "" when neither works; callers must then fall back to the
    package manager's own "Success" line plus `pm path` as the witness.
    """
    candidates: list[list[str]] = []
    dumpsys = shutil.which("dumpsys") or "/system/bin/dumpsys"
    candidates.append([dumpsys, "package", XGPT_PACKAGE_ID])
    rish = shutil.which("rish")
    if rish:
        env = os.environ.copy()
        env.setdefault("RISH_APPLICATION_ID", "com.termux")
        candidates.append(
            [rish, "-c", f"dumpsys package {XGPT_PACKAGE_ID} | grep lastUpdateTime"],
        )
    for argv in candidates:
        try:
            result = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
                **({"env": env} if argv[0] == rish else {}),
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            continue
        output = (result.stdout or "") + (result.stderr or "")
        if "Permission Denial" in output:
            continue
        for line in output.splitlines():
            if "lastUpdateTime" in line and "=" in line:
                return line.split("=", 1)[-1].strip()
    return ""


def _route_succeeded(stdout: str, stamp_before: str) -> bool:
    """True only when *this route* really installed the capsule.

    Witnesses, in order of strength:
      1. the package manager printed `Success` for this very command;
      2. `pm path` still resolves the package;
      3. if `lastUpdateTime` was readable before and after, it must have moved.
    A missing stamp (no DUMP permission) degrades to (1)+(2) — it must never
    be read as "unchanged", which is what made the first version of this
    function report success from a stale install.
    """
    if "Success" not in (stdout or ""):
        return False
    if not _capsule_apk_installed():
        return False
    stamp_after = _capsule_last_update()
    if stamp_before and stamp_after:
        return stamp_after != stamp_before
    return True


def _install_standalone_app() -> int:
    """Build the Android capsule from this repository and install it.

    Running this flag *is* the operator's approval for the device install.
    Scope guards honoured here:
      - only the APK produced from this repository's android/ tree is used;
      - only the local package manager installs it (no store, no remote APK);
      - success is reported only when `lastUpdateTime` moved (fresh install
        or genuine upgrade), never merely because an older install exists;
      - no user data, config or credentials are touched.
    """
    android_dir = ROOT / "android"
    build_script = android_dir / "build_apk.sh"
    apk = android_dir / "app" / "build" / "outputs" / "xgpt.apk"

    if not build_script.is_file():
        print("Standalone app source not found: android/build_apk.sh", file=sys.stderr)
        return 1

    print("\nBuilding the XGPT standalone app (com.xgpt.os) from source ...")
    try:
        _run(["bash", str(build_script)], cwd=android_dir)
    except RuntimeError as exc:
        print(f"APK build failed: {exc}", file=sys.stderr)
        return 1
    if not apk.is_file():
        print(f"APK missing after build: {apk}", file=sys.stderr)
        return 1

    stamp_before = _capsule_last_update()
    if stamp_before:
        print(f"Replacing the existing install (lastUpdateTime={stamp_before}).")
    else:
        print("Install stamp not readable from this uid; "
              "will witness success via pm Success + pm path.")

    # Route 1 — direct install (works on stock devices).
    print("\nRoute 1/3: pm install (direct)")
    direct = subprocess.run(
        ["pm", "install", "-r", str(apk)],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    print(((direct.stdout or direct.stderr or "").strip() or "(no output)"))
    if _route_succeeded(direct.stdout or "", stamp_before):
        print("\nInstalled: com.xgpt.os")
        print("Launch: am start -n com.xgpt.os/.MainActivity")
        return 0

    # Route 2 — Shizuku shell: Termux cannot write /data/local/tmp and the
    # shell cannot read /data/data/com.termux, so the APK travels as base64.
    rish = shutil.which("rish")
    if rish:
        print("\nRoute 2/3: Shizuku (rish) -> /data/local/tmp -> pm install")
        payload = base64.b64encode(apk.read_bytes()).decode("ascii")
        script = (
            f"printf '%s' '{payload}' | base64 -d > /data/local/tmp/xgpt.apk && "
            "chmod 644 /data/local/tmp/xgpt.apk && "
            "pm install -r /data/local/tmp/xgpt.apk"
        )
        env = os.environ.copy()
        env.setdefault("RISH_APPLICATION_ID", "com.termux")
        try:
            via_shizuku = subprocess.run(
                [rish, "-c", script],
                capture_output=True,
                text=True,
                check=False,
                env=env,
                timeout=300,
            )
            print(((via_shizuku.stdout or via_shizuku.stderr or "").strip() or "(no output)"))
            if _route_succeeded(via_shizuku.stdout or "", stamp_before):
                print("\nInstalled via Shizuku: com.xgpt.os")
                print("Launch: am start -n com.xgpt.os/.MainActivity")
                return 0
        except (subprocess.TimeoutExpired, OSError) as exc:
            print(f"Shizuku route unavailable: {exc}")

    # Route 3 — hand the APK to the system installer (needs one tap).
    print("\nRoute 3/3: system installer (one tap on the device).")
    opener = shutil.which("termux-open")
    if opener:
        subprocess.Popen(
            [opener, "--content-type", "application/vnd.android.package-archive", str(apk)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        print("Approve the install prompt now; waiting briefly to verify ...")
        # No pm stdout exists for a GUI install: the witness here is a moved
        # stamp (or, when the stamp is unreadable, nothing can be claimed —
        # returning 1 rather than guessing is the honest outcome).
        for _ in range(5):
            time.sleep(2)
            stamp_now = _capsule_last_update()
            if stamp_now and stamp_now != stamp_before and _capsule_apk_installed():
                print("\nInstalled after approval: com.xgpt.os")
                print("Launch: am start -n com.xgpt.os/.MainActivity")
                return 0
        print("Not confirmed yet. Approve the prompt, then re-run:\n"
              "  python3 Installer.py --install-app")
        if stamp_before:
            print("Note: the previous install is still in place (not upgraded).")
        return 1
    print(f"No system installer bridge found; open this file manually:\n  {apk}")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="XGPT OS Professional Installation & Repair Manager",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="read-only prerequisite check")
    action.add_argument(
        "--install", action="store_true", help="install project dependencies and verify builds"
    )
    action.add_argument(
        "--repair",
        action="store_true",
        help="rebuild broken .venv, fix stale launcher paths, and verify runtime",
    )
    action.add_argument("--doctor", action="store_true", help="run diagnostic report")
    parser.add_argument(
        "--install-app",
        action="store_true",
        help="build the standalone XGPT Android app from android/ and install it",
    )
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
    parser.add_argument(
        "--command-dir",
        metavar="PATH",
        help=(
            "install launchers into PATH and never rewrite launchers in other "
            "prefix/PATH directories (isolated or CI installation)"
        ),
    )
    args = parser.parse_args()

    if args.command_dir:
        target = Path(args.command_dir).expanduser()
        if not target.is_absolute():
            parser.error("--command-dir must be an absolute path")
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            parser.error(f"--command-dir is not creatable: {exc}")
        if not os.access(target, os.W_OK):
            parser.error("--command-dir is not writable")
        global COMMAND_DIR_OVERRIDE
        COMMAND_DIR_OVERRIDE = target

    # The standalone app is a device-facing action with its own scope: it runs
    # on its own so `--install-app` never triggers a dependency migration.
    if args.install_app:
        return _install_standalone_app()

    if args.doctor:
        return _doctor()

    if args.repair:
        args.install = True
        args.yes = True
        if shutil.which("npm") is None and (CORE / "frontend" / "dist" / "index.html").is_file():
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
            print("Prerequisite check failed: Node.js and npm required.", file=sys.stderr)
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
            approved = input("\nProceed with these dependency changes? [y/N] ").strip().lower()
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
        print(f'To use it now: export PATH={shlex.quote(str(command_directory))}:"$PATH"')
        if findings["termux"]:
            print(
                "For future Termux sessions, add this to ~/.bashrc or ~/.zshrc:\n"
                f"  export PATH={shlex.quote(str(command_directory))}:$PATH"
            )
        else:
            print("Use --add-to-path during installation to configure future POSIX terminals.")

    print(
        "Dashboard: type `Xgpt` — it opens already signed in (no pairing code needed)."
    )
    print("Fallback only: `Xgpt pairing-code` (keep it private).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
