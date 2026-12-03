"""Typed, policy-gated workspace tools for XGPT's own codebase.

These are real tools backed by filesystem reads, a bounded literal search, git
and pytest. They are not a second execution engine: every tool is registered as
an ``ActionSpec`` on the existing ``ExecutionGateway`` so the Core policy,
approval, audit and observer paths stay authoritative.

Safety boundaries:
- paths are relative to the project root; ``..``, VCS internals and secret
  files are rejected;
- binary files, oversized reads and unsafe writes are refused;
- writes keep a timestamped backup and are HIGH risk (explicit approval);
- tests run with an argv list, never through a shell.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from xgpt_os.core.policy import ActionSpec, ExecutionGateway
from xgpt_os.device.terminal_intel import PROFILE_IDS as _TERMINAL_PROFILES
from xgpt_os.schemas import RiskLevel

MAX_READ_BYTES = 262_144
MAX_WRITE_BYTES = 524_288
MAX_OUTPUT_CHARS = 14_000
MAX_SEARCH_RESULTS = 120
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".idea",
        ".gradle",
    }
)
_SECRET_NAMES = re.compile(
    r"(^\.env|\.env$|\.pem$|\.key$|id_rsa|id_ed25519|pairing-code|cookies?\.txt|"
    r"\.sqlite3?$|\.db$|credentials|secret)",
    re.IGNORECASE,
)
_TEST_TARGET = re.compile(r"^[A-Za-z0-9_./\-]{1,160}$")

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "workspace.file.read": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path inside the project"},
                "max_bytes": {"type": "integer", "minimum": 1, "maximum": MAX_READ_BYTES},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["read project files"],
        "category": "file",
    },
    "workspace.file.list": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative directory (default .)"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["list project files"],
        "category": "file",
    },
    "workspace.code.search": {
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 200},
                "include": {"type": "string", "description": "Glob such as *.py"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "timeout_ms": 10_000,
        "permissions": ["read project files"],
        "category": "search",
    },
    "workspace.git.status": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 8_000,
        "permissions": ["read git metadata"],
        "category": "git",
    },
    "workspace.test.run": {
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Optional tests/ path or file"},
                "timeout_ms": {"type": "integer", "minimum": 5_000, "maximum": 180_000},
            },
            "additionalProperties": False,
        },
        "timeout_ms": 180_000,
        "permissions": ["execute the project test suite"],
        "category": "test",
    },
    "workspace.file.write": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string", "maxLength": MAX_WRITE_BYTES},
                "expected_sha256": {"type": "string", "minLength": 64, "maxLength": 64},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        "timeout_ms": 10_000,
        "permissions": ["write a project file with a timestamped backup"],
        "category": "file",
    },
    "workspace.frontend.build": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 240_000,
        "permissions": ["rebuild the dashboard bundle with the project's own build script"],
        "category": "file",
    },
    # ------------------------------------------------------- device / Termux:API
    "termux.toast": {
        "parameters": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "minLength": 1, "maxLength": 200},
                "short": {"type": "boolean", "default": True},
            },
            "required": ["message"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["show a short Android toast"],
        "category": "device",
    },
    "termux.vibrate": {
        "parameters": {
            "type": "object",
            "properties": {
                "duration_ms": {"type": "integer", "minimum": 50, "maximum": 2500, "default": 250},
                "force": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["vibrate the device briefly"],
        "category": "device",
    },
    "termux.tts.speak": {
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 600},
                "language": {"type": "string", "enum": ["fa", "en"], "default": "fa"},
                "rate": {"type": "number", "minimum": 0.5, "maximum": 2.0, "default": 1.0},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        "timeout_ms": 15_000,
        "permissions": ["speak text with the Android speech engine"],
        "category": "device",
    },
    "termux.notification": {
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 120},
                "content": {"type": "string", "minLength": 1, "maxLength": 500},
                "notification_id": {"type": "string", "maxLength": 40, "default": "xgpt-os"},
                "priority": {
                    "type": "string",
                    "enum": ["high", "default", "low", "min", "max"],
                    "default": "default",
                },
            },
            "required": ["title", "content"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["post a local Android notification"],
        "category": "device",
    },
    "termux.torch": {
        "parameters": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean"}},
            "required": ["enabled"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["toggle the camera torch"],
        "category": "device",
    },
    "termux.wake_lock": {
        "parameters": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean"}},
            "required": ["enabled"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["toggle the Termux wake lock"],
        "category": "device",
    },
    "termux.clipboard.set": {
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 8192}},
            "required": ["text"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["write to the Android clipboard"],
        "category": "device",
    },
    "termux.clipboard.get": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 5_000,
        "permissions": ["read the Android clipboard behind a one-time approval"],
        "category": "device",
    },
    # ------------------------------------------------------------ shell (opt-in)
    "termux.shell.exec": {
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "minLength": 1, "maxLength": 8192},
                "cwd": {"type": "string", "maxLength": 256},
                "timeout_ms": {"type": "integer", "minimum": 500, "maximum": 30000, "default": 8000},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
        "timeout_ms": 30_000,
        "permissions": ["run a classified shell command inside the XGPT workspace"],
        "category": "shell",
    },
    "termux.shell.classify": {
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string", "minLength": 1, "maxLength": 8192}},
            "required": ["command"],
            "additionalProperties": False,
        },
        "timeout_ms": 3_000,
        "permissions": ["read the policy risk of a shell command"],
        "category": "shell",
    },
    "termux.shell.history": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 3_000,
        "permissions": ["read the XGPT shell history"],
        "category": "shell",
    },
    # ----------------------------------------------------------- terminal profile
    "terminal.profile.preview": {
        "parameters": {
            "type": "object",
            "properties": {"profile": {"type": "string", "enum": _TERMINAL_PROFILES}},
            "required": ["profile"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["preview a terminal profile without writing files"],
        "category": "terminal",
    },
    "terminal.profile.apply": {
        "parameters": {
            "type": "object",
            "properties": {"profile": {"type": "string", "enum": _TERMINAL_PROFILES}},
            "required": ["profile"],
            "additionalProperties": False,
        },
        "timeout_ms": 10_000,
        "permissions": ["apply a terminal profile with automatic rollback"],
        "category": "terminal",
    },
    "terminal.profile.optimize": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 10_000,
        "permissions": ["regenerate the active terminal profile with a Starship guard"],
        "category": "terminal",
    },
    "terminal.profile.rollback": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 10_000,
        "permissions": ["restore the last terminal rc backup"],
        "category": "terminal",
    },
    # ------------------------------------------------------------------ memory
    "memory.save": {
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 160},
                "content": {"type": "string", "minLength": 1, "maxLength": 12000},
                "category": {"type": "string", "maxLength": 60, "default": "note"},
                "tags": {"type": "array", "items": {"type": "string", "maxLength": 60}},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.8},
            },
            "required": ["title", "content"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["persist a memory behind a one-time approval"],
        "category": "memory",
    },
    "memory.update": {
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "minLength": 1, "maxLength": 80},
                "patch": {"type": "object"},
            },
            "required": ["memory_id"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["update a memory behind a one-time approval"],
        "category": "memory",
    },
    "memory.delete": {
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "minLength": 1, "maxLength": 80},
                "hard": {"type": "boolean", "default": False},
            },
            "required": ["memory_id"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["delete a memory behind a one-time approval"],
        "category": "memory",
    },
}


def _validate_read(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"path", "max_bytes"}):
        raise ValueError("Unexpected parameters for workspace.file.read")
    path = params.get("path")
    if not isinstance(path, str) or not path.strip() or len(path) > 400:
        raise ValueError("path must be a non-empty relative path")
    max_bytes = params.get("max_bytes", MAX_READ_BYTES)
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= MAX_READ_BYTES:
        raise ValueError(f"max_bytes must be between 1 and {MAX_READ_BYTES}")
    return {"path": path.strip(), "max_bytes": max_bytes}


def _validate_list(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"path", "limit"}):
        raise ValueError("Unexpected parameters for workspace.file.list")
    path = params.get("path", ".")
    if not isinstance(path, str) or not path or len(path) > 400:
        raise ValueError("path must be a non-empty relative path")
    limit = params.get("limit", 200)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    return {"path": path, "limit": limit}


def _validate_search(params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"query", "include", "max_results"}
    if not isinstance(params, dict) or not set(params).issubset(allowed):
        raise ValueError("Unexpected parameters for workspace.code.search")
    query = params.get("query")
    if not isinstance(query, str) or not 2 <= len(query) <= 200:
        raise ValueError("query must be 2–200 characters")
    include = params.get("include", "*")
    if not isinstance(include, str) or not 1 <= len(include) <= 80:
        raise ValueError("include must be a glob of 1–80 characters")
    max_results = params.get("max_results", 50)
    if (
        isinstance(max_results, bool)
        or not isinstance(max_results, int)
        or not 1 <= max_results <= MAX_SEARCH_RESULTS
    ):
        raise ValueError(f"max_results must be between 1 and {MAX_SEARCH_RESULTS}")
    return {"query": query, "include": include, "max_results": max_results}


def _validate_git(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or params:
        raise ValueError("No parameters are accepted for workspace.git.status")
    return {}


def _validate_frontend_build(params: dict[str, Any]) -> dict[str, Any]:
    # Deliberately parameterless: the owner approves a rebuild, never an
    # arbitrary command line or a free-form build target.
    if not isinstance(params, dict) or params:
        raise ValueError("workspace.frontend.build takes no parameters")
    return {}


def _validate_test(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"target", "timeout_ms"}):
        raise ValueError("Unexpected parameters for workspace.test.run")
    target = params.get("target")
    if target is not None:
        if not isinstance(target, str) or not _TEST_TARGET.match(target):
            raise ValueError("target must be a safe relative tests/ path")
        if not target.startswith("tests/"):
            raise ValueError("target must stay inside tests/")
    timeout_ms = params.get("timeout_ms", 120_000)
    if (
        isinstance(timeout_ms, bool)
        or not isinstance(timeout_ms, int)
        or not 5_000 <= timeout_ms <= 180_000
    ):
        raise ValueError("timeout_ms must be between 5000 and 180000")
    return {"target": target, "timeout_ms": timeout_ms}


def _validate_write(params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"path", "content", "expected_sha256"}
    if not isinstance(params, dict) or not set(params).issubset(allowed):
        raise ValueError("Unexpected parameters for workspace.file.write")
    path = params.get("path")
    if not isinstance(path, str) or not path.strip() or len(path) > 400:
        raise ValueError("path must be a non-empty relative path")
    content = params.get("content")
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError(f"content must be UTF-8 text up to {MAX_WRITE_BYTES} bytes")
    expected = params.get("expected_sha256")
    if expected is not None and (
        not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)
    ):
        raise ValueError("expected_sha256 must be a lowercase SHA-256 hex digest")
    return {"path": path.strip(), "content": content, "expected_sha256": expected}


class WorkspaceTools:
    def __init__(self, root: Path, data_dir: Path):
        self.root = Path(root).resolve()
        self.data_dir = Path(data_dir)
        self.backups = self.data_dir / "workspace-backups"

    # ------------------------------------------------------------------ safety
    def _resolve(self, relative: str) -> Path:
        text = relative.strip().replace("\\", "/")
        if not text or text.startswith("/") or "\x00" in text:
            raise ValueError("path must be a relative path inside the project")
        parts = [part for part in text.split("/") if part not in {"", "."}]
        if any(part == ".." for part in parts):
            raise ValueError("path traversal is not allowed")
        if any(part in SKIP_DIRS for part in parts):
            raise ValueError("this directory is excluded from workspace tools")
        if any(_SECRET_NAMES.search(part) for part in parts):
            raise ValueError("secret and database files are excluded from workspace tools")
        resolved = (self.root / Path(*parts)).resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise ValueError("path escapes the project root")
        return resolved

    @staticmethod
    def _text(data: bytes) -> str | None:
        if b"\x00" in data:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return None

    # ------------------------------------------------------------------- tools
    def read(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self._resolve(params["path"])
        if not path.is_file():
            raise ValueError("file does not exist")
        size = path.stat().st_size
        data = path.read_bytes()[: params["max_bytes"]]
        text = self._text(data)
        if text is None:
            raise ValueError("binary files cannot be read as text")
        return {
            "path": str(path.relative_to(self.root)),
            "bytes": size,
            "truncated": size > len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "content": text[:MAX_OUTPUT_CHARS],
        }

    def list(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self._resolve(params["path"])
        if not path.is_dir():
            raise ValueError("directory does not exist")
        entries: list[dict[str, Any]] = []
        for child in sorted(path.iterdir(), key=lambda item: item.name.lower()):
            if child.name in SKIP_DIRS or _SECRET_NAMES.search(child.name):
                continue
            try:
                stat = child.stat()
            except OSError:
                continue
            entries.append(
                {
                    "name": child.name,
                    "type": "dir" if child.is_dir() else "file",
                    "bytes": stat.st_size if child.is_file() else None,
                }
            )
            if len(entries) >= params["limit"]:
                break
        return {
            "path": str(path.relative_to(self.root)) if path != self.root else ".",
            "entries": entries,
            "truncated": len(entries) >= params["limit"],
        }

    def search(self, params: dict[str, Any]) -> dict[str, Any]:
        needle = params["query"]
        include = params["include"]
        results: list[dict[str, Any]] = []
        scanned = 0
        for current, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in SKIP_DIRS and not _SECRET_NAMES.search(name)
            )
            for name in sorted(filenames):
                if not fnmatch.fnmatch(name, include) or _SECRET_NAMES.search(name):
                    continue
                file_path = Path(current) / name
                try:
                    if file_path.stat().st_size > MAX_READ_BYTES:
                        continue
                    text = file_path.read_text(encoding="utf-8", errors="strict")
                except (OSError, UnicodeDecodeError):
                    continue
                scanned += 1
                for number, line in enumerate(text.splitlines(), start=1):
                    if needle in line:
                        results.append(
                            {
                                "path": str(file_path.relative_to(self.root)),
                                "line": number,
                                "text": line.strip()[:240],
                            }
                        )
                        if len(results) >= params["max_results"]:
                            return {
                                "query": needle,
                                "results": results,
                                "scanned_files": scanned,
                                "truncated": True,
                            }
        return {
            "query": needle,
            "results": results,
            "scanned_files": scanned,
            "truncated": False,
        }

    def git_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        status = self._git(["status", "--short", "--branch"])
        log = self._git(["log", "--oneline", "-5"])
        lines = status["stdout"].strip().splitlines()
        return {
            "root": str(self.root),
            "branch_status": status["stdout"].strip(),
            "recent_commits": log["stdout"].strip().splitlines(),
            "clean": len(lines) <= 1 if lines else None,
            "exit_code": status["exit_code"],
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    def _git(self, args: list[str]) -> dict[str, Any]:
        try:
            completed = subprocess.run(
                ["git", "-C", str(self.root), *args],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=6.0,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"exit_code": 124, "stdout": "", "stderr": str(exc)[:300]}
        return {
            "exit_code": int(completed.returncode),
            "stdout": (completed.stdout or "")[:MAX_OUTPUT_CHARS],
            "stderr": (completed.stderr or "")[:2_000],
        }

    def run_tests(self, params: dict[str, Any]) -> dict[str, Any]:
        core = self.root / "Core"
        python = core / ".venv" / "bin" / "python"
        executable = str(python) if python.exists() else "python"
        argv = [executable, "-m", "pytest", "-o", "addopts=", "-p", "no:warnings", "-q"]
        if params.get("target"):
            argv.append(params["target"])
        started = time.monotonic()
        try:
            completed = subprocess.run(
                argv,
                cwd=str(core),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=params["timeout_ms"] / 1000.0,
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "ok": False,
                "timed_out": True,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "stdout": (exc.stdout or "")[:MAX_OUTPUT_CHARS]
                if isinstance(exc.stdout, str)
                else "",
                "stderr": "pytest timed out",
            }
        except OSError as exc:
            return {"ok": False, "timed_out": False, "stderr": str(exc)[:300]}
        output = ((completed.stdout or "") + (completed.stderr or ""))[:MAX_OUTPUT_CHARS]
        tail = output.strip().splitlines()[-1] if output.strip() else ""
        return {
            "ok": completed.returncode == 0,
            "exit_code": int(completed.returncode),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "summary": tail[:200],
            "output": output,
            "timed_out": False,
        }

    def build_frontend(self, params: dict[str, Any]) -> dict[str, Any]:
        """Rebuild the dashboard bundle with the project's own ``npm run build``.

        A real capability, not a convenience: after any source change the owner
        can ask XGPT to rebuild the dashboard and see the same evidence the
        release flow uses (exit code, duration, emitted assets). The build runs
        as an argv list with a fixed working directory, so the model can never
        turn it into a shell.
        """

        _validate_frontend_build(params)
        frontend = self.root / "Core" / "frontend"
        manifest = frontend / "package.json"
        if not manifest.is_file():
            raise ValueError("Core/frontend/package.json is missing")
        npm = shutil.which("npm")
        if not npm:
            return {
                "ok": False,
                "exit_code": 127,
                "summary": "npm not found on PATH",
                "output": "",
                "timed_out": False,
            }
        started = time.monotonic()
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in {"NODE_OPTIONS"}
        }
        env["CI"] = "1"
        env["NPM_CONFIG_UPDATE_NOTIFIER"] = "false"
        try:
            completed = subprocess.run(
                [npm, "run", "build"],
                cwd=str(frontend),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=230.0,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "timed_out": True,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "summary": "build timed out after 230s",
                "output": "",
            }
        except OSError as exc:
            return {
                "ok": False,
                "timed_out": False,
                "summary": f"cannot start npm: {exc}"[:200],
                "output": "",
            }
        output = ((completed.stdout or "") + (completed.stderr or ""))[:MAX_OUTPUT_CHARS]
        lines = [line.strip() for line in output.strip().splitlines() if line.strip()]
        assets_dir = frontend / "dist" / "assets"
        assets = (
            sorted(path.name for path in assets_dir.iterdir() if path.is_file())
            if assets_dir.is_dir()
            else []
        )
        return {
            "ok": completed.returncode == 0,
            "exit_code": int(completed.returncode),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "summary": (lines[-1] if lines else "no build output")[:200],
            "assets": assets[:20],
            "dist_index": (frontend / "dist" / "index.html").is_file(),
            "output": output,
            "timed_out": False,
        }

    def write(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self._resolve(params["path"])
        content = params["content"]
        encoded = content.encode("utf-8")
        if path.exists() and not path.is_file():
            raise ValueError("target is not a regular file")
        current = path.read_bytes() if path.is_file() else b""
        if params.get("expected_sha256") and hashlib.sha256(current).hexdigest() != params["expected_sha256"]:
            raise RuntimeError("file changed since it was read; refusing to overwrite")
        backup: Path | None = None
        if path.is_file():
            self.backups.mkdir(parents=True, exist_ok=True, mode=0o700)
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            backup = self.backups / f"{stamp}-{path.name}.bak"
            backup.write_bytes(current)
            try:
                backup.chmod(0o600)
            except OSError:
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encoded)
        return {
            "path": str(path.relative_to(self.root)),
            "bytes": len(encoded),
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "backup": str(backup) if backup else None,
            "created": not bool(current),
        }

    # --------------------------------------------------------------- registry
    def register(self, gateway: ExecutionGateway) -> None:
        gateway.register(
            ActionSpec(
                id="workspace.file.read",
                description="خواندن یک فایل متنی پروژه با محدودیت اندازه و مسیر امن",
                risk=RiskLevel.LOW,
                validate=_validate_read,
                handler=self.read,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.file.list",
                description="فهرست کردن یک پوشهٔ پروژه با فیلتر فایل‌های حساس",
                risk=RiskLevel.LOW,
                validate=_validate_list,
                handler=self.list,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.code.search",
                description="جستجوی متنی در کد پروژه با محدودیت نتایج و اندازه",
                risk=RiskLevel.LOW,
                validate=_validate_search,
                handler=self.search,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.git.status",
                description="خواندن وضعیت شاخه و آخرین کامیت‌های مخزن پروژه",
                risk=RiskLevel.LOW,
                validate=_validate_git,
                handler=self.git_status,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.test.run",
                description="اجرای مجموعهٔ تست پروژه با تأیید کاربر و خروجی محدود",
                risk=RiskLevel.MEDIUM,
                validate=_validate_test,
                handler=self.run_tests,
                model_callable=False,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.frontend.build",
                description=(
                    "ساخت دوبارهٔ بستهٔ داشبورد با اسکریپت ساخت خود پروژه و گزارش "
                    "کد خروج، زمان و فایل‌های تولیدشده"
                ),
                risk=RiskLevel.MEDIUM,
                validate=_validate_frontend_build,
                handler=self.build_frontend,
                model_callable=False,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.file.write",
                description=(
                    "نوشتن فایل پروژه با پشتیبان‌گیری خودکار؛ فقط با تأیید صریح "
                    "و در صورت تطابق هش فایل فعلی"
                ),
                risk=RiskLevel.HIGH,
                validate=_validate_write,
                handler=self.write,
                model_callable=False,
            )
        )


def tool_parameters(action_id: str) -> dict[str, Any]:
    """JSON schema describing one action's parameters.

    The dashboard renders its input form from this single source of truth, so
    a button can never silently send a payload Core would reject.
    """

    schema = TOOL_SCHEMAS.get(action_id, {}).get("parameters")
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    return schema


def tool_registry(gateway: ExecutionGateway) -> list[dict[str, Any]]:
    """Describe every registered action with real schema and policy metadata."""

    items: list[dict[str, Any]] = []
    for action_id, spec in sorted(gateway.actions.items()):
        schema = TOOL_SCHEMAS.get(action_id, {})
        items.append(
            {
                "id": action_id,
                "description": spec.description,
                "risk": spec.risk.value,
                "requires_approval": spec.risk in {RiskLevel.MEDIUM, RiskLevel.HIGH},
                "model_callable": spec.model_callable,
                "parameters": schema.get("parameters", {"type": "object"}),
                "timeout_ms": schema.get("timeout_ms"),
                "permissions": schema.get("permissions", []),
                "category": schema.get("category", "device"),
                "backend": "execution_gateway",
            }
        )
    return items
