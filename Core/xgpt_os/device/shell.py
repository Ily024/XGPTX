"""Sandboxed shell execution for the Termux Runtime.

The service never accepts an arbitrary shell string blindly: it executes only
typed commands through the ExecutionGateway, in a dedicated workspace directory
with a scrubbed environment, a hard timeout and output caps. Every command is
classified so the policy engine can auto-run read-only commands and require a
human approval for anything that writes or changes the device.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import threading
import time
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xgpt_os.config import Settings
from xgpt_os.database import Database, utc_now
from xgpt_os.schemas import RiskLevel
from xgpt_os.security import redact_secrets

MAX_COMMAND_LENGTH = 8_192
MAX_OUTPUT_CHARS = 12_000
HISTORY_OUTPUT_CHARS = 2_000

# Missions execute shell actions in a worker thread. Binding the mission id in
# the caller's context lets ShellService map a live subprocess back to the one
# mission that is allowed to cancel it, without exposing an unauthenticated
# process-killing endpoint.
_MISSION_CONTEXT: ContextVar[str | None] = ContextVar(
    "xgpt_shell_mission_id", default=None
)


def bind_mission(mission_id: str | None) -> Token[str | None]:
    """Bind a mission id for the current execution context."""

    return _MISSION_CONTEXT.set(mission_id)


def unbind_mission(token: Token[str | None]) -> None:
    """Restore the previous mission context."""

    _MISSION_CONTEXT.reset(token)


# Commands that are never auto-executed. Anything else defaults to MEDIUM so a
# human reviews it.
_RESTRICTED_WORDS = frozenset(
    {
        "rm", "sudo", "su", "reboot", "shutdown", "poweroff", "halt", "init",
        "kill", "pkill", "killall", "dd", "mkfs", "mke2fs", "wipefs", "mkswap",
        "swapon", "swapoff", "mount", "umount", "fusermount", "chmod", "chown",
        "chgrp", "chsh", "mknod", "truncate", "systemctl", "service",
        "iptables", "nft", "tc", "curl", "wget", "ssh", "scp", "sftp", "telnet",
        "nc", "nmap", "pip", "pip3", "pipx", "apt", "apt-get", "apk", "pacman",
        "brew", "conda", "uv", "poetry", "termux-setup", "pkg", "vpncli",
    }
)
_GIT_WRITING_SUBCOMMANDS = frozenset(
    {"push", "reset", "clean", "rebase", "merge", "checkout", "restore", "gc", "prune", "clone"}
)
_GIT_READONLY_SUBCOMMANDS = frozenset(
    {"status", "log", "diff", "show", "branch", "stash", "rev-parse", "version"}
)
# Read-only Termux:API queries: they only report device state and change
# nothing on the phone, so the assistant may answer "how much battery / what
# is my wifi signal" without an approval round-trip. Anything that changes
# device state (toast, vibrate, notification, torch, clipboard-set, tts,
# brightness, volume, wake-lock, open/share) or reads private data
# (location, contacts, clipboard-get, call logs, camera, microphone) is
# deliberately NOT in this set and stays behind explicit user approval.
_SAFE_TERMUX_WORDS = frozenset(
    {
        "termux-battery-status",
        "termux-wifi-connectioninfo",
        "termux-wifi-scaninfo",
        "termux-telephony-deviceinfo",
        "termux-telephony-cellinfo",
        "termux-sensor",
    }
)
_SAFE_WORDS = frozenset(
    {
        "pwd", "ls", "cat", "head", "tail", "wc", "echo", "printf", "grep",
        "rg", "find", "date", "whoami", "id", "df", "du", "file", "readlink",
        "realpath", "uname", "which", "true", "false", "sleep", "sort", "uniq",
        "nl",
        # Pure system-status queries: they report state, change nothing, and
        # read nothing private, so the assistant can answer "how long up /
        # how many processes / how much memory" without an approval round.
        "uptime", "ps", "free", "nproc", "hostname",
        # `env` is deliberately absent: even a scrubbed child environment can
        # expose DATABASE_URL / *_DSN / webhook style secrets, so printing the
        # environment always needs an explicit approval.
    }
) | _SAFE_TERMUX_WORDS

# Options that write a path, read an arbitrary file, or spawn a helper
# program. A command whose *name* is read-only stops being LOW as soon as one
# of these appears: `sort --output=/abs` previously escaped the workspace.
_UNSAFE_OPTIONS: dict[str, tuple[str, ...]] = {
    "sort": (
        "-o",
        "--output",
        "--compress-program",
        "--files0-from",
        "--random-source",
        "--temporary-directory",
        "-T",
    ),
    "wc": ("--files0-from",),
    "du": ("--files0-from",),
    "grep": ("-f", "--file", "--exclude-from", "--include-from"),
    "rg": ("-f", "--file", "--pre", "--pre-glob"),
    "find": (
        "-fprint",
        "-fprint0",
        "-fprintf",
        "-fls",
        "-exec",
        "-execdir",
        "-delete",
        "-quit",
        "-ok",
        "-okdir",
    ),
    "file": ("-C", "--compile", "--uncompress", "-m", "--magic-file"),
    "date": ("-s", "--set", "-f", "--file"),
}
_GIT_UNSAFE_OPTIONS = ("--output", "--ext-diff", "--textconv", "--no-index")
_GIT_BRANCH_WRITE_OPTIONS = (
    "-d",
    "-D",
    "-m",
    "-M",
    "-c",
    "-C",
    "-u",
    "-f",
    "--delete",
    "--move",
    "--copy",
    "--force",
    "--set-upstream-to",
    "--unset-upstream",
    "--edit-description",
    "--track",
    "--no-track",
)
_HOSTNAME_READ_OPTIONS = frozenset(
    {
        "-s",
        "-f",
        "-d",
        "-i",
        "-I",
        "--short",
        "--fqdn",
        "--domain",
        "--ip-address",
        "--all-ip-addresses",
    }
)


def _option_token_matches(token: str, option: str) -> bool:
    """Match an option including attached values and short flag clusters."""

    if token == option:
        return True
    if option.startswith("--"):
        return token.startswith(option + "=")
    if not token.startswith("-") or token.startswith("--"):
        return False
    letters = option[1:]
    body = token[1:]
    # `-o FILE`, `-oFILE` and `-ro FILE` must all match `-o`.
    return bool(letters) and all(letter in body for letter in letters)


def _unsafe_option_present(first: str, tokens: list[str]) -> bool:
    options = _UNSAFE_OPTIONS.get(first, ())
    if not options:
        return False
    for token in tokens[1:]:
        if token == "--":
            break
        if any(_option_token_matches(token, option) for option in options):
            return True
    return False


def _git_is_safe_readonly(tokens: list[str]) -> bool:
    if len(tokens) < 2:
        return False
    subcommand = Path(tokens[1]).name.lower()
    if subcommand not in _GIT_READONLY_SUBCOMMANDS:
        return False
    args = tokens[2:]
    if any(
        _option_token_matches(token, option)
        for token in args
        for option in _GIT_UNSAFE_OPTIONS
    ):
        return False
    if subcommand == "branch":
        return not any(
            _option_token_matches(token, option)
            for token in args
            for option in _GIT_BRANCH_WRITE_OPTIONS
        )
    if subcommand == "stash":
        return not args or Path(args[0]).name.lower() in {"list", "show"}
    return True


def _date_is_safe_readonly(tokens: list[str]) -> bool:
    if _unsafe_option_present("date", tokens):
        return False
    # `date +%Y` is a format (read-only); a bare date argument sets the clock.
    return all(token.startswith(("-", "+")) for token in tokens[1:])


def _hostname_is_safe_readonly(tokens: list[str]) -> bool:
    return all(token in _HOSTNAME_READ_OPTIONS for token in tokens[1:])
# World-readable kernel status files with no user data in them. Reading them
# cannot leak anything private and cannot escape into user storage, so path
# confinement may be satisfied by these exact paths for status questions.
_SAFE_SYSTEM_PATHS = frozenset(
    {
        "/proc/uptime",
        "/proc/loadavg",
        "/proc/meminfo",
        "/proc/cpuinfo",
        "/proc/version",
        "/proc/stat",
        "/proc/pressure/cpu",
        "/proc/pressure/io",
        "/proc/pressure/memory",
    }
)
# Commands that can disclose file contents/locations. Auto-running them with an
# absolute path would let a model escape the shell workspace even though cwd is
# confined. Such paths are allowed only after explicit human approval.
_PATH_READ_WORDS = frozenset(
    {
        "cat", "head", "tail", "grep", "rg", "find", "ls", "wc", "du", "file",
        "readlink", "realpath", "nl", "sort", "uniq",
    }
)


def _path_stays_in_workspace(value: str, workspace: Path | None) -> bool:
    if value in _SAFE_SYSTEM_PATHS:
        return True
    if value.startswith("~") or ".." in Path(value).parts:
        return False
    if not value.startswith("/"):
        return True
    if workspace is None:
        return False
    try:
        resolved = Path(value).resolve()
    except OSError:
        return False
    return resolved == workspace or workspace in resolved.parents


def _has_unconfined_path(tokens: list[str], workspace: Path | None) -> bool:
    first = Path(tokens[0]).name.lower()
    if first not in _PATH_READ_WORDS:
        return False
    return any(
        not token.startswith("-") and not _path_stays_in_workspace(token, workspace)
        for token in tokens[1:]
    )


def classify_command(command: str, workspace: Path | None = None) -> RiskLevel:
    """Classify a command for policy gating.

    LOW: known read-only commands confined to the shell workspace (auto-run).
    MEDIUM/HIGH: everything else (human approval).
    RESTRICTED: dangerous binaries or shell constructs (never auto-run).
    """

    text = (command or "").strip()
    if not text:
        return RiskLevel.MEDIUM
    segments = [seg.strip() for seg in re.split(r"[;|&]+", text) if seg.strip()]
    for segment in segments:
        try:
            segment_tokens = shlex.split(segment)
        except ValueError:
            segment_tokens = []
        if not segment_tokens:
            continue
        first = Path(segment_tokens[0]).name.lower()
        if first in _RESTRICTED_WORDS:
            return RiskLevel.RESTRICTED
        if first == "git" and len(segment_tokens) > 1 and (
            Path(segment_tokens[1]).name.lower() in _GIT_WRITING_SUBCOMMANDS
        ):
            return RiskLevel.RESTRICTED
    if segments and all(
        _is_safe_readonly(_shlex_tokens(seg), workspace) for seg in segments
    ):
        # Redirections, backgrounding or substitutions still need a human.
        if not re.search(r"[<>`$(\n]", text):
            return RiskLevel.LOW
    return RiskLevel.MEDIUM


def _shlex_tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return []


def _is_safe_readonly(tokens: list[str], workspace: Path | None = None) -> bool:
    if not tokens:
        return False
    first = Path(tokens[0]).name.lower()
    if first == "git":
        return _git_is_safe_readonly(tokens)
    if first == "date":
        return _date_is_safe_readonly(tokens)
    if first == "hostname":
        return _hostname_is_safe_readonly(tokens)
    if first in _SAFE_WORDS:
        # Path-writing/executing options (`sort -o`, `grep -f`, `find -exec`,
        # `rg --pre`, …) disqualify an otherwise read-only command name.
        if _unsafe_option_present(first, tokens):
            return False
        return not _has_unconfined_path(tokens, workspace)
    return False


def _shell_executable() -> str:
    prefix = os.getenv("PREFIX", "")
    candidates = [
        f"{prefix}/bin/sh" if prefix else "",
        "/bin/sh",
        "/usr/bin/sh",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return "/bin/sh"


@dataclass(slots=True)
class _ActiveProcess:
    process: subprocess.Popen[str] | None
    cancel_event: threading.Event


@dataclass(frozen=True, slots=True)
class ShellResult:
    command: str
    cwd: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    truncated: bool
    backgrounded: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "cwd": self.cwd,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": self.duration_ms,
            "truncated": self.truncated,
            "backgrounded": self.backgrounded,
        }


class ShellService:
    """Sandboxed, logged shell execution inside the XGPT workspace."""

    def __init__(self, database: Database, settings: Settings):
        self.database = database
        self.settings = settings
        self.workspace = settings.shell_workspace
        self.max_output_chars = MAX_OUTPUT_CHARS
        self._active_lock = threading.RLock()
        self._active: dict[str, _ActiveProcess] = {}

    def workspace_path(self) -> Path:
        try:
            self.workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.workspace.chmod(0o700)
        except OSError:
            pass
        return self.workspace

    # Environment names that must never reach a shell child process, even when
    # a command is auto-classified as LOW risk (`env`, `printenv`, `set`, …).
    _DENIED_ENV_HINTS = (
        "KEY",
        "TOKEN",
        "SECRET",
        "PASSWORD",
        "CREDENTIAL",
        "PROVIDERS_JSON",
        "DSN",
        "DATABASE_URL",
        "WEBHOOK",
        "AUTH",
        "PRIVATE",
        "CONN",
        "SESSION",
        "COOKIE",
        "BEARER",
        "OPENCODE",
        "XGPT_",
    )

    def _safe_env(self, cwd: Path) -> dict[str, str]:
        env = os.environ.copy()
        for key in list(env):
            upper = key.upper()
            if any(hint in upper for hint in self._DENIED_ENV_HINTS):
                env.pop(key, None)
        env["PWD"] = str(cwd)
        env.setdefault("PATH", "/data/data/com.termux/files/usr/bin:/usr/bin:/bin")
        return env

    def _resolve_cwd(self, cwd: str | None) -> Path:
        workspace = self.workspace_path()
        if cwd is None:
            return workspace
        text = cwd.strip()
        if not text:
            return workspace
        path = Path(text)
        if path.is_absolute():
            resolved = path.resolve()
            if resolved == workspace or workspace in resolved.parents:
                return resolved
            raise ValueError("cwd must stay inside the XGPT workspace")
        resolved = (workspace / path).resolve()
        if workspace not in resolved.parents and resolved != workspace:
            raise ValueError("cwd must stay inside the XGPT workspace")
        if not resolved.is_dir():
            raise ValueError(f"cwd does not exist in the workspace: {text}")
        return resolved

    @staticmethod
    def _signal_group(process: subprocess.Popen[str], sig: int) -> None:
        """Signal the shell and any children it spawned, never unrelated PIDs."""

        try:
            os.killpg(process.pid, sig)
        except (AttributeError, ProcessLookupError, PermissionError, OSError):
            try:
                process.send_signal(sig)
            except (ProcessLookupError, OSError):
                pass

    def cancel_mission(self, mission_id: str) -> bool:
        """Interrupt only the live subprocess owned by this mission."""

        with self._active_lock:
            active = self._active.pop(mission_id, None)
        if active is None:
            return False
        active.cancel_event.set()
        process = active.process
        if process is not None and process.poll() is None:
            self._signal_group(process, signal.SIGTERM)
        return True

    def execute(
        self,
        command: str,
        *,
        cwd: str | None = None,
        timeout_ms: int | None = None,
    ) -> ShellResult:
        if not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND_LENGTH:
            raise ValueError("command must be a non-empty string of at most 8192 characters")
        target_cwd = self._resolve_cwd(cwd)
        timeout_seconds = max(0.25, min((timeout_ms or 8_000) / 1000.0, 30.0))
        started = time.monotonic()
        mission_id = _MISSION_CONTEXT.get()
        key = mission_id or f"anonymous-{id(command)}"
        cancel_event = threading.Event()
        active = _ActiveProcess(process=None, cancel_event=cancel_event)
        with self._active_lock:
            self._active[key] = active
        process: subprocess.Popen[str] | None = None
        collected: dict[str, str] = {"stdout": "", "stderr": ""}
        exit_code = 127
        backgrounded = False
        try:
            process = subprocess.Popen(
                [_shell_executable(), "-c", command],
                cwd=str(target_cwd),
                env=self._safe_env(target_cwd),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                start_new_session=True,
            )
            active.process = process
            if cancel_event.is_set():
                self._signal_group(process, signal.SIGTERM)

            def collect() -> None:
                try:
                    out, err = process.communicate()
                except Exception as exc:  # noqa: BLE001 - recorded below
                    collected["stderr"] = f"Could not read command output: {exc}"
                else:
                    collected["stdout"] = out or ""
                    collected["stderr"] = err or ""

            reader = threading.Thread(
                target=collect, name="xgpt-shell-output-reader", daemon=True
            )
            reader.start()
            cancelled = False
            cancelled_at: float | None = None
            timed_out = False
            shell_exit_at: float | None = None
            while reader.is_alive():
                if cancel_event.is_set() and not cancelled:
                    cancelled = True
                    cancelled_at = time.monotonic()
                    self._signal_group(process, signal.SIGTERM)
                if (
                    cancelled
                    and cancelled_at is not None
                    and time.monotonic() - cancelled_at >= 0.5
                ):
                    self._signal_group(process, signal.SIGKILL)
                if (
                    not cancelled
                    and time.monotonic() - started >= timeout_seconds
                    and not timed_out
                ):
                    timed_out = True
                    self._signal_group(process, signal.SIGKILL)
                # A backgrounded command (`server &`, `setsid nohup …`) exits at
                # once, but its detached child keeps the inherited stdout/stderr
                # pipes open, so waiting for EOF would report a fake timeout for
                # a command that actually succeeded. Once the shell itself has
                # exited, allow a short drain window and return its exit code.
                if not cancelled and not timed_out:
                    if process.poll() is not None:
                        if shell_exit_at is None:
                            shell_exit_at = time.monotonic()
                        elif time.monotonic() - shell_exit_at >= 0.4:
                            backgrounded = True
                            break
                reader.join(0.05)
            # A backgrounded shell already exited; its daemon-like child may
            # hold the pipe for hours, so never wait a full second for it.
            reader.join(0.05 if backgrounded else 1.0)
            if reader.is_alive() and not backgrounded:
                self._signal_group(process, signal.SIGKILL)
                reader.join(1.0)
            if cancel_event.is_set() and not cancelled:
                cancelled = True
            exit_code = int(process.returncode)
            if cancelled:
                exit_code = 130
                collected["stderr"] += "Command cancelled by user\n"
            elif timed_out:
                exit_code = 124
                collected["stderr"] = (
                    f"Command timed out after {timeout_seconds:g}s\n"
                    + collected["stderr"]
                )
        except OSError as exc:
            exit_code = 127
            collected["stderr"] = f"Could not run the command: {exc}"
        finally:
            with self._active_lock:
                if self._active.get(key) is active:
                    self._active.pop(key, None)
        duration_ms = int((time.monotonic() - started) * 1000)
        stdout = redact_secrets(collected["stdout"][:MAX_OUTPUT_CHARS])
        stderr = redact_secrets(collected["stderr"][:MAX_OUTPUT_CHARS])
        truncated = (
            len(collected["stdout"]) > MAX_OUTPUT_CHARS
            or len(collected["stderr"]) > MAX_OUTPUT_CHARS
        )
        return ShellResult(
            command=command.strip(),
            cwd=str(target_cwd),
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration_ms=duration_ms,
            truncated=truncated,
            backgrounded=backgrounded,
        )

    def record(
        self, actor: str, params: dict[str, Any], result: ShellResult | dict[str, Any] | None
    ) -> None:
        """Best-effort append to the shell execution history (audit trail)."""

        if result is None:
            return
        if isinstance(result, dict):
            command = str(result.get("command", ""))
            cwd = str(result.get("cwd", ""))
            exit_code = int(result.get("exit_code", 0))
            duration_ms = int(result.get("duration_ms", 0))
            truncated = bool(result.get("truncated", False))
            stdout = str(result.get("stdout", ""))
            stderr = str(result.get("stderr", ""))
        else:
            command = result.command
            cwd = result.cwd
            exit_code = result.exit_code
            duration_ms = result.duration_ms
            truncated = result.truncated
            stdout = result.stdout
            stderr = result.stderr
        try:
            self.database.add_shell_execution(
                {
                    "actor": actor,
                    "command": command[:MAX_COMMAND_LENGTH],
                    "cwd": cwd,
                    "exit_code": exit_code,
                    "duration_ms": duration_ms,
                    "truncated": 1 if truncated else 0,
                    "output_json": json.dumps(
                        {
                            "stdout": stdout[:HISTORY_OUTPUT_CHARS],
                            "stderr": stderr[:HISTORY_OUTPUT_CHARS],
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    "created_at": utc_now(),
                }
            )
        except Exception:
            # Recording must never break a completed execution.
            pass

    def list_history(self, limit: int = 100) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for row in self.database.list_shell_executions(limit):
            try:
                output = json.loads(row["output_json"])
            except (ValueError, TypeError):
                output = {}
            stdout = output.get("stdout") if isinstance(output, dict) else None
            stderr = output.get("stderr") if isinstance(output, dict) else None
            items.append(
                {
                    "id": row["id"],
                    "actor": row["actor"],
                    "command": row["command"],
                    "cwd": row["cwd"],
                    "exit_code": row["exit_code"],
                    "duration_ms": row["duration_ms"],
                    "truncated": bool(row["truncated"]),
                    "stdout": (stdout or "")[:HISTORY_OUTPUT_CHARS],
                    "stderr": (stderr or "")[:HISTORY_OUTPUT_CHARS],
                    "created_at": row["created_at"],
                }
            )
        return items
