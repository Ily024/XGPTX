"""Canonical XGPT update engine.

One engine, one repository, one runtime.  ``Xupdate`` (and ``Xgpt update``)
delegate here.  The design goal is evidence, not optimism: every stage records
its real exit code/duration and a final state is only ``COMPLETED`` or
``UP_TO_DATE`` when Git sync, dependency repair, frontend build/validation,
backend verification and *live runtime* verification all passed.

Nothing here performs a destructive Git operation.  A dirty tree, a diverged
history or a failed verification is reported with exact paths/reasons and no
automatic ``reset``/``clean``/``stash``/``checkout``/merge/rebase.

All external effects are injectable (``git_fn``, ``run_fn``, ``http_get``,
``runtime_probe``, ``restart_fn``, ``sleep_fn``, ``time_fn``) so the full state
machine can be tested against temporary repositories without touching the
live XGPT checkout, database or runtime.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# The GitHub repository was renamed (``ilya024as`` -> ``Ily024``); the old URL
# still redirects, so both names address the same history. Accepting both keeps
# an update from blocking on a cosmetic identity change while still refusing a
# genuinely foreign remote.
CANONICAL_REMOTES = (
    "https://github.com/Ily024/XGPT.git",
    "https://github.com/ilya024as/XGPT.git",
)
CANONICAL_REMOTE = CANONICAL_REMOTES[0]
CANONICAL_BRANCH = "arena/2c1e7357-xgpt"
CANONICAL_API = "http://127.0.0.1:41813"

# The standalone capsule is a separate artifact from the Python runtime, so the
# engine reports its version honestly instead of a hard-coded "NOT_CHANGED".
CAPSULE_PACKAGE = "com.xgpt.os"
CAPSULE_MANIFEST = "android/app/src/main/AndroidManifest.xml"
_SOURCE_VERSION_CODE = re.compile(r'android:versionCode="(\d+)"')
_SOURCE_VERSION_NAME = re.compile(r'android:versionName="([^"]+)"')
_INSTALLED_VERSION_CODE = re.compile(r"versionCode=(\d+)")
_INSTALLED_VERSION_NAME = re.compile(r"versionName=(\S+)")

# Terminal stage statuses. ``COMPLETED``/``UP_TO_DATE``/``SKIPPED`` are success;
# ``BLOCKED``/``FAILED`` are terminal failures with an exact reason.
CHECKING = "CHECKING"
FETCHING = "FETCHING"
UPDATING = "UPDATING"
INSTALLING = "INSTALLING"
BUILDING = "BUILDING"
VERIFYING = "VERIFYING"
ACTIVATING = "ACTIVATING"
COMPLETED = "COMPLETED"
UP_TO_DATE = "UP_TO_DATE"
BLOCKED = "BLOCKED"
FAILED = "FAILED"
SKIPPED = "SKIPPED"

_SUCCESS_STAGES = {COMPLETED, UP_TO_DATE, SKIPPED}
_FAILURES = {BLOCKED, FAILED}

# Typed reasons.  Never collapse these into "check internet connection".
OK = "OK"
UP_TO_DATE_NO_COMMIT = "UP_TO_DATE_NO_COMMIT"
UP_TO_DATE_LOCAL_AHEAD = "UP_TO_DATE_LOCAL_AHEAD"
WRONG_REMOTE = "WRONG_REMOTE"
WRONG_BRANCH = "WRONG_BRANCH"
WRONG_UPSTREAM = "WRONG_UPSTREAM"
TOOL_MISSING = "TOOL_MISSING"
NOT_A_REPOSITORY = "NOT_A_REPOSITORY"
NETWORK_FAILURE = "NETWORK_FAILURE"
GIT_AUTH_FAILURE = "GIT_AUTH_FAILURE"
REMOTE_BRANCH_MISSING = "REMOTE_BRANCH_MISSING"
DIRTY_TREE = "DIRTY_TREE"
DIVERGED_HISTORY = "DIVERGED_HISTORY"
GIT_MERGE_FAILURE = "GIT_MERGE_FAILURE"
DEPENDENCY_FAILURE = "DEPENDENCY_FAILURE"
IMPORT_FAILURE = "IMPORT_FAILURE"
NODE_MISSING = "NODE_MISSING"
FRONTEND_BUILD_FAILURE = "FRONTEND_BUILD_FAILURE"
INVALID_DIST = "INVALID_DIST"
VERIFY_FAILURE = "VERIFY_FAILURE"
TEST_FAILURE = "TEST_FAILURE"
API_HEALTH_FAILURE = "API_HEALTH_FAILURE"
STALE_DASHBOARD = "STALE_DASHBOARD"
STALE_RUNTIME = "STALE_RUNTIME"
RESTART_REQUIRED = "RESTART_REQUIRED"
RESTART_FAILURE = "RESTART_FAILURE"
PERMISSION_FAILURE = "PERMISSION_FAILURE"

_REASON_TEXT: dict[str, str] = {
    OK: "all required stages passed",
    UP_TO_DATE_NO_COMMIT: "no new GitHub commit on the canonical branch",
    UP_TO_DATE_LOCAL_AHEAD: "local commits are ahead; nothing was pushed or discarded",
    WRONG_REMOTE: "origin does not point at the canonical repository",
    WRONG_BRANCH: "current branch is not the canonical branch",
    WRONG_UPSTREAM: "branch does not track origin/canonical branch",
    TOOL_MISSING: "a required tool (git/python/node/npm) is missing",
    NOT_A_REPOSITORY: "canonical path is not a Git checkout",
    NETWORK_FAILURE: "remote could not be reached (DNS/connect/timeout)",
    GIT_AUTH_FAILURE: "remote rejected authentication/authorization",
    REMOTE_BRANCH_MISSING: "the expected branch does not exist on the remote",
    DIRTY_TREE: "tracked local changes block a safe fast-forward",
    DIVERGED_HISTORY: "local and remote histories diverged; no automatic merge/rebase",
    GIT_MERGE_FAILURE: "fast-forward failed; working tree was not force-reset",
    DEPENDENCY_FAILURE: "Installer.py --install failed",
    IMPORT_FAILURE: "a critical Python import failed",
    NODE_MISSING: "node/npm missing while frontend rebuild was required",
    FRONTEND_BUILD_FAILURE: "frontend build command returned a non-zero exit code",
    INVALID_DIST: "dist/index.html or one of its referenced assets is missing/invalid",
    VERIFY_FAILURE: "launcher verify returned a non-zero exit code",
    TEST_FAILURE: "the updated test suite failed",
    API_HEALTH_FAILURE: "canonical API did not answer a healthy payload",
    STALE_DASHBOARD: "served dashboard HTML does not match the built dist index",
    STALE_RUNTIME: "runtime still serves code loaded before the update",
    RESTART_REQUIRED: "a restart is required to activate the new code",
    RESTART_FAILURE: "supported restart mechanism failed",
    PERMISSION_FAILURE: "filesystem/process permission denied",
}

_CREDENTIAL_URL = re.compile(r"https?://[^/\s@]+@", re.IGNORECASE)
_TOKEN_LIKE = re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{8,}|[A-Za-z0-9_-]{32,})\b")
_ASSET_REF = re.compile(r"(?:src|href)=[\"'](/(assets/[^\"']+))[\"']")


def _parse_iso(value: str) -> datetime | None:
    """Parse an ISO timestamp from Git or the health API; None when unusable."""

    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def redact(text: str) -> str:
    """Remove credentials/token-like material from anything we print."""
    if not text:
        return ""
    cleaned = _CREDENTIAL_URL.sub("https://***@", text)
    return _TOKEN_LIKE.sub("***REDACTED***", cleaned)


@dataclass
class _Result:
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass
class Stage:
    name: str
    status: str
    detail: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status in _SUCCESS_STAGES


@dataclass
class RuntimeSnapshot:
    running: bool = False
    pid: int | None = None
    version: str = "unknown"
    started_at: str = ""
    mode: str = "none"
    service_manager: str = "none"
    service_state: str = "stopped"
    dashboard_html: str = ""
    assets_ok: bool = False

    @property
    def identity(self) -> str:
        if not self.running:
            return "not running"
        return f"PID {self.pid} · version {self.version} · since {self.started_at or 'unknown'}"


@dataclass
class UpdateReport:
    repo_root: str
    branch: str = ""
    local_head: str = ""
    remote_head: str = ""
    ahead: int = 0
    behind: int = 0
    dirty_paths: list[str] = field(default_factory=list)
    untracked_count: int = 0
    changed_files: list[str] = field(default_factory=list)
    stages: list[Stage] = field(default_factory=list)
    results: dict[str, str] = field(default_factory=dict)
    final: str = FAILED
    reason: str = ""
    detail: str = ""
    elapsed: float = 0.0
    new_commit_applied: bool = False
    progress: int = 0

    @property
    def succeeded(self) -> bool:
        return self.final in {COMPLETED, UP_TO_DATE}

    @property
    def exit_code(self) -> int:
        return 0 if self.succeeded else 1

    def stage(self, name: str) -> Stage | None:
        return next((item for item in self.stages if item.name == name), None)


def _default_git(repo_root: Path, *args: str, timeout: float = 60.0) -> _Result:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return _Result(1, "", f"{error.__class__.__name__}: {error}")
    return _Result(proc.returncode, proc.stdout or "", proc.stderr or "")


def _default_run(
    command: list[str], *, cwd: Path, timeout: float, env: dict[str, str] | None = None
) -> _Result:
    try:
        proc = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return _Result(1, "", f"{error.__class__.__name__}: {error}")
    return _Result(proc.returncode, proc.stdout or "", proc.stderr or "")


def _default_http_get(url: str, timeout: float = 3.0) -> tuple[int, str]:
    try:
        with urlopen(Request(url, headers={"User-Agent": "XGPT-UpdateEngine/1"}), timeout=timeout) as response:
            status = getattr(response, "status", response.getcode())
            return int(status), response.read(2_000_000).decode("utf-8", errors="replace")
    except HTTPError as error:
        return int(error.code), ""
    except (URLError, OSError, TimeoutError, ValueError):
        return 0, ""


def _dist_index_path(repo_root: Path) -> Path:
    return repo_root / "Core" / "frontend" / "dist" / "index.html"


def _dist_assets(repo_root: Path) -> list[Path]:
    index = _dist_index_path(repo_root)
    if not index.is_file():
        return []
    try:
        text = index.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    assets: list[Path] = []
    for match in _ASSET_REF.finditer(text):
        candidate = (index.parent / match.group(2).lstrip("/")).resolve()
        if candidate.is_file() and candidate.stat().st_size > 0:
            assets.append(candidate)
    return assets


def _dist_valid(repo_root: Path) -> bool:
    index = _dist_index_path(repo_root)
    if not index.is_file() or index.stat().st_size == 0:
        return False
    refs = _ASSET_REF.findall(index.read_text(encoding="utf-8", errors="replace"))
    return bool(refs) and len(_dist_assets(repo_root)) >= len({ref[1] for ref in refs})


def _classify_git_error(text: str) -> str:
    low = redact(text).lower()
    if "couldn't find remote ref" in low or "could not find remote ref" in low:
        return REMOTE_BRANCH_MISSING
    if any(
        marker in low
        for marker in (
            "authentication failed",
            "could not read username",
            "permission denied (publickey)",
            "terminal prompts disabled",
            "403",
            "401",
        )
    ):
        return GIT_AUTH_FAILURE
    if any(
        marker in low
        for marker in (
            "could not resolve host",
            "unable to access",
            "failed to connect",
            "connection timed out",
            "timed out",
            "operation timed out",
            "network is unreachable",
            "ssl",
            "temporary failure in name resolution",
        )
    ):
        return NETWORK_FAILURE
    if "permission denied" in low or "read-only file system" in low:
        return PERMISSION_FAILURE
    return GIT_MERGE_FAILURE


def _default_capsule_probe(package: str) -> int | None:
    """Read the installed capsule versionCode (read-only, no Shizuku needed).

    ``dumpsys`` is not on the Termux PATH and ``pm dump`` is denied to an app
    uid, but ``pm list packages --show-versioncode`` returns the installed
    versionCode for the caller's own visible packages.
    """

    try:
        completed = subprocess.run(
            ["pm", "list", "packages", "--show-versioncode", package],
            capture_output=True,
            text=True,
            timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(rf"package:{re.escape(package)}\s+versionCode:(\d+)", completed.stdout)
    return int(match.group(1)) if match else None


class UpdateEngine:
    """Execute the canonical update state machine against one repository."""

    def __init__(
        self,
        repo_root: Path,
        *,
        remote: str | None = None,
        branch: str | None = None,
        api_url: str = CANONICAL_API,
        git_fn: Callable[..., _Result] | None = None,
        run_fn: Callable[..., _Result] | None = None,
        http_get: Callable[[str, float], tuple[int, str]] | None = None,
        runtime_probe: Callable[[], RuntimeSnapshot] | None = None,
        restart_fn: Callable[[RuntimeSnapshot], _Result] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        time_fn: Callable[[], float] | None = None,
        print_report: bool = False,
        prefetched: dict[str, Any] | None = None,
        capsule_probe: Callable[[], int | None] | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.core = self.repo_root / "Core"
        # The remote *name* and the expected remote *URL* are different values.
        self.remote_name = (os.getenv("XGPT_UPDATE_REMOTE_NAME", "") or "origin").strip()
        self.expected_remote = (remote or os.getenv("XGPT_UPDATE_REMOTE", "")).strip() or CANONICAL_REMOTE
        self.branch = (branch or os.getenv("XGPT_UPDATE_BRANCH", "")).strip() or CANONICAL_BRANCH
        self.api_url = api_url.rstrip("/")
        self._git = git_fn or _default_git
        self._run = run_fn or _default_run
        self._http_get = http_get or _default_http_get
        self._runtime_probe = runtime_probe
        self._restart_fn = restart_fn
        self._sleep = sleep_fn or time.sleep
        self._now = time_fn or time.monotonic
        self._print_report = print_report
        self._prefetched = dict(prefetched or {})
        self._capsule_probe = capsule_probe or (
            lambda: _default_capsule_probe(CAPSULE_PACKAGE)
        )
        self._venv_python = self.core / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
        self.report = UpdateReport(repo_root=str(self.repo_root), branch=self.branch)

    # -- helpers -----------------------------------------------------------

    def _stage(self, name: str, status: str, detail: str, started: float) -> None:
        self.report.stages.append(
            Stage(name=name, status=status, detail=redact(detail)[:600], seconds=round(self._now() - started, 3))
        )

    def _fail(self, code: str, detail: str, stage: str, started: float) -> int:
        self.report.final = FAILED
        self.report.reason = code
        self.report.detail = redact(detail)[:1200]
        self._stage(stage, FAILED, f"{code}: {self.report.detail}", started)
        return self._finish()

    def _block(self, code: str, detail: str, stage: str, started: float) -> int:
        self.report.final = BLOCKED
        self.report.reason = code
        self.report.detail = redact(detail)[:1200]
        self._stage(stage, BLOCKED, f"{code}: {self.report.detail}", started)
        return self._finish()

    def _finish(self) -> int:
        self.report.elapsed = round(self._now() - self._run_start, 3)
        done = sum(1 for item in self.report.stages if item.status in _SUCCESS_STAGES)
        # Progress is derived only from real completed stages out of the eight
        # required phases. A failed run therefore never reports 100%.
        self.report.progress = min(100, int(done * 100 / 8))
        self.report.results["apk"] = self._capsule_status()
        if self._print_report:
            print(self.render(), flush=True)
        return self.report.exit_code

    def _capsule_status(self) -> str:
        """Compare the installed capsule with ``android/`` source (read-only)."""

        try:
            text = (self.repo_root / CAPSULE_MANIFEST).read_text(encoding="utf-8")
        except OSError:
            return "UNKNOWN — android/AndroidManifest.xml unreadable"
        code_match = _SOURCE_VERSION_CODE.search(text)
        if code_match is None:
            return "UNKNOWN — android/AndroidManifest.xml has no versionCode"
        source_code = int(code_match.group(1))
        name_match = _SOURCE_VERSION_NAME.search(text)
        source_name = name_match.group(1) if name_match else "?"
        installed = self._capsule_probe()
        if installed is None:
            return (
                f"NOT_INSTALLED — source {source_code} ({source_name}); "
                "run `python3 Installer.py --install-app`"
            )
        if installed == source_code:
            return (
                f"CURRENT — installed versionCode {installed} matches android/ "
                f"source ({source_name})"
            )
        if installed < source_code:
            return (
                f"STALE — installed versionCode {installed} < source {source_code} "
                f"({source_name}); run `python3 Installer.py --install-app`"
            )
        return (
            f"AHEAD — installed versionCode {installed} > source {source_code} "
            f"({source_name})"
        )

    def _env_for_python(self) -> dict[str, str]:
        env = dict(os.environ)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{self.core}{(':' + existing) if existing else ''}"
        return env

    def _git_out(self, *args: str, timeout: float = 60.0) -> str:
        return self._git(self.repo_root, *args, timeout=timeout).stdout.strip()

    def _normalized_remote(self, value: str) -> str:
        """Reduce a remote URL to ``host/path`` for identity comparison.

        Handles HTTPS, credentials (``https://user:token@host/...``), the
        scp-style ``git@github.com:owner/repo`` form, a trailing ``.git`` and a
        trailing slash. Credentials never reach a log or a comparison message.
        """

        text = value.strip()
        if "://" in text:
            scheme, _, rest = text.partition("://")
            if "@" in rest:
                rest = rest.rsplit("@", 1)[1]
            text = rest
        elif "@" in text and ":" in text.split("@", 1)[1]:
            user_host, _, path = text.partition(":")
            text = f"{user_host.rsplit('@', 1)[-1]}/{path}"
        text = re.sub(r"\.git$", "", text.rstrip("/"), flags=re.IGNORECASE)
        return text.lower()

    def _expected_remotes(self) -> set[str]:
        """Every remote URL considered canonical for this installation.

        An explicit ``XGPT_UPDATE_REMOTE`` (single value or comma separated)
        replaces the built-in aliases; otherwise the known GitHub names are
        accepted so a repository rename cannot block updates.
        """

        configured = self.expected_remote
        if configured and configured != CANONICAL_REMOTE:
            return {
                self._normalized_remote(part)
                for part in configured.split(",")
                if part.strip()
            }
        return {self._normalized_remote(url) for url in CANONICAL_REMOTES}

    def _probe_runtime(self) -> RuntimeSnapshot:
        if self._runtime_probe is not None:
            return self._runtime_probe()
        snapshot = RuntimeSnapshot()
        status, body = self._http_get(f"{self.api_url}/api/v1/health", 3.0)
        payload: dict[str, Any] = {}
        if status == 200:
            try:
                candidate = json.loads(body)
                if isinstance(candidate, dict):
                    payload = candidate
            except (ValueError, UnicodeError):
                payload = {}
        if payload.get("service") == "xgpt-os" and payload.get("status") == "ok":
            snapshot.running = True
            snapshot.version = str(payload.get("version", "unknown"))
            snapshot.started_at = str(payload.get("started_at", ""))
            snapshot.mode = str(payload.get("mode", "unknown"))
            supervisor = payload.get("supervisor") or {}
            if isinstance(supervisor, dict):
                snapshot.service_manager = str(supervisor.get("manager", "none"))
                snapshot.service_state = str(supervisor.get("state", "stopped"))
            try:
                snapshot.pid = int(payload.get("pid"))
            except (TypeError, ValueError):
                snapshot.pid = None
        html_status, html_body = self._http_get(f"{self.api_url}/", 3.0)
        if html_status == 200:
            snapshot.dashboard_html = html_body
            index = _dist_index_path(self.repo_root)
            if index.is_file():
                try:
                    snapshot.assets_ok = html_body == index.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    snapshot.assets_ok = False
            for asset in _dist_assets(self.repo_root)[:2]:
                relative = "/" + str(asset.relative_to(self.repo_root / "Core" / "frontend" / "dist"))
                asset_status, _ = self._http_get(f"{self.api_url}{relative}", 3.0)
                snapshot.assets_ok = snapshot.assets_ok and asset_status == 200
        return snapshot

    def _stale_vs_head(self, before: RuntimeSnapshot) -> bool:
        """True when the live process started before the current HEAD commit.

        A version string such as ``0.3.0`` does not change on every commit, so
        comparing versions alone reports "already current" for a process that
        is still running pre-commit code. The real evidence is the process
        start time against the commit date.
        """

        if not before.running or not before.started_at:
            return False
        committed = _parse_iso(
            self._git_out("log", "-1", "--format=%cI", "HEAD", timeout=15)
        )
        started = _parse_iso(before.started_at)
        return bool(committed and started and started < committed)

    def _default_restart(self, _snapshot: RuntimeSnapshot) -> _Result:
        if not self._venv_python.is_file():
            return _Result(1, "", "venv python missing; cannot restart")
        command = [
            str(self._venv_python),
            "-m",
            "xgpt_os.launcher",
            "restart",
            "--daemon",
            "--no-browser",
            "--startup-timeout",
            "30",
        ]
        return self._run(command, cwd=self.core, timeout=90, env=self._env_for_python())

    # -- stages ------------------------------------------------------------

    def run(self) -> int:
        self._run_start = self._now()
        preflight_started = self._now()

        # Step 1 — preflight (read only).
        if not (self.repo_root / ".git").exists():
            return self._block(NOT_A_REPOSITORY, f"no .git at {self.repo_root}", CHECKING, preflight_started)
        git_version = self._git(self.repo_root, "--version", timeout=15)
        if git_version.returncode != 0 or shutil.which("git") is None:
            return self._fail(TOOL_MISSING, "git is not available", CHECKING, preflight_started)
        try:
            toplevel = self._git_out("rev-parse", "--show-toplevel", timeout=15)
        except OSError as error:
            return self._fail(NOT_A_REPOSITORY, str(error), CHECKING, preflight_started)
        if toplevel and Path(toplevel).resolve() != self.repo_root:
            return self._block(
                NOT_A_REPOSITORY,
                f"git toplevel {toplevel} != canonical {self.repo_root}",
                CHECKING,
                preflight_started,
            )

        actual_remote = self._git_out("remote", "get-url", self.remote_name, timeout=15)
        if not actual_remote:
            return self._block(
                WRONG_REMOTE, f"remote '{self.remote_name}' is not configured", CHECKING, preflight_started
            )
        expected = self._expected_remotes()
        if self._normalized_remote(actual_remote) not in expected:
            return self._block(
                WRONG_REMOTE,
                f"expected {self.expected_remote}, configured {actual_remote}",
                CHECKING,
                preflight_started,
            )
        if ":" in actual_remote and "@" in actual_remote:
            actual_remote = _CREDENTIAL_URL.sub("https://***@", actual_remote)

        current_branch = self._git_out("rev-parse", "--abbrev-ref", "HEAD", timeout=15)
        self.report.branch = current_branch or self.branch
        if current_branch and current_branch != "HEAD" and current_branch != self.branch:
            return self._block(
                WRONG_BRANCH,
                f"expected {self.branch}, on {current_branch}",
                CHECKING,
                preflight_started,
            )
        upstream = self._git_out("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", timeout=15)
        expected_upstream = f"{self.remote_name}/{self.branch}"
        if upstream and upstream != expected_upstream:
            return self._block(
                WRONG_UPSTREAM,
                f"expected {expected_upstream}, tracking {upstream}",
                CHECKING,
                preflight_started,
            )

        status = self._git(self.repo_root, "status", "--porcelain", "--untracked-files=no", timeout=30)
        if status.returncode != 0:
            return self._fail(NOT_A_REPOSITORY, status.stderr or status.stdout, CHECKING, preflight_started)
        self.report.dirty_paths = [
            line[3:].strip().strip('"').split(" -> ")[-1].strip('"')
            for line in status.stdout.splitlines()
            if len(line) >= 4 and line.strip()
        ]
        all_status = self._git_out("status", "--porcelain", timeout=30)
        self.report.untracked_count = sum(1 for line in all_status.splitlines() if line.startswith("??"))
        self.report.local_head = self._git_out("rev-parse", "HEAD", timeout=15)
        self._stage(
            CHECKING,
            COMPLETED,
            f"repo={self.repo_root} branch={self.report.branch} local_head={self.report.local_head[:12]} "
            f"dirty={len(self.report.dirty_paths)} untracked={self.report.untracked_count} "
            f"remote={self.remote_name} ({self.expected_remote})",
            preflight_started,
        )

        # Step 2 — remote discovery. An explicit update always fetches; the
        # dashboard auto-sync path may hand over a state it just fetched.
        fetch_started = self._now()
        if not self._prefetched:
            fetched = self._git(
                self.repo_root, "fetch", "--prune", self.remote_name, self.branch, timeout=120
            )
            if fetched.returncode != 0:
                return self._fail(
                    _classify_git_error(fetched.stderr + fetched.stdout),
                    fetched.stderr or fetched.stdout,
                    FETCHING,
                    fetch_started,
                )
        remote_ref = f"refs/remotes/{self.remote_name}/{self.branch}"
        self.report.remote_head = self._git_out("rev-parse", remote_ref, timeout=15)
        if not self.report.remote_head:
            return self._fail(REMOTE_BRANCH_MISSING, remote_ref, FETCHING, fetch_started)
        if self._prefetched:
            try:
                self.report.ahead = int(self._prefetched.get("ahead", 0))
                self.report.behind = int(self._prefetched.get("behind", 0))
            except (ValueError, TypeError):
                return self._fail(NOT_A_REPOSITORY, "invalid prefetched ahead/behind", FETCHING, fetch_started)
            self._stage(FETCHING, SKIPPED, "used state fetched by the dashboard auto-sync", fetch_started)
        else:
            counts = self._git(
                self.repo_root,
                "rev-list",
                "--left-right",
                "--count",
                f"HEAD...{self.remote_name}/{self.branch}",
                timeout=30,
            )
            if counts.returncode != 0:
                return self._fail(NOT_A_REPOSITORY, counts.stderr, FETCHING, fetch_started)
            try:
                self.report.ahead, self.report.behind = (int(value) for value in counts.stdout.split())
            except (ValueError, TypeError):
                return self._fail(NOT_A_REPOSITORY, f"unexpected rev-list output {counts.stdout!r}", FETCHING, fetch_started)
            self._stage(
                FETCHING,
                COMPLETED,
                f"remote_head={self.report.remote_head[:12]} ahead={self.report.ahead} behind={self.report.behind}",
                fetch_started,
            )

        # Step 3 — safe synchronization. A dirty tree is only a blocker when a
        # fast-forward would actually overwrite something. On an up-to-date
        # branch it is reported as information and no file is touched.
        sync_started = self._now()
        if self.report.behind and (self.report.dirty_paths or self._prefetched.get("dirty")):
            paths = ", ".join(self.report.dirty_paths[:20]) or "see git status --porcelain"
            return self._block(
                DIRTY_TREE,
                "refusing to overwrite user work; blocking paths: " + paths,
                UPDATING,
                sync_started,
            )
        if self.report.ahead and self.report.behind:
            history = self._git_out(
                "log",
                "--oneline",
                "--left-right",
                "--max-count=8",
                f"HEAD...{self.remote_name}/{self.branch}",
                timeout=30,
            )
            return self._block(
                DIVERGED_HISTORY,
                f"{self.report.ahead} local / {self.report.behind} remote commit(s); histories: "
                + history.replace("\n", " | "),
                UPDATING,
                sync_started,
            )
        if self.report.behind == 0:
            self.report.new_commit_applied = False
            reason = UP_TO_DATE_LOCAL_AHEAD if self.report.ahead else UP_TO_DATE_NO_COMMIT
            dirty_note = (
                f"; {len(self.report.dirty_paths)} tracked local change(s) preserved"
                if self.report.dirty_paths
                else ""
            )
            self.report.results["git"] = (
                f"UP_TO_DATE — no new GitHub commit ({self.report.ahead} local ahead){dirty_note}"
                if reason == UP_TO_DATE_NO_COMMIT
                else "UP_TO_DATE — local commits ahead; nothing pushed or discarded" + dirty_note
            )
            self._stage(UPDATING, UP_TO_DATE, self.report.results["git"], sync_started)
        else:
            merged = self._git(
                self.repo_root, "merge", "--ff-only", f"{self.remote_name}/{self.branch}", timeout=120
            )
            if merged.returncode != 0:
                return self._fail(GIT_MERGE_FAILURE, merged.stderr or merged.stdout, UPDATING, sync_started)
            new_head = self._git_out("rev-parse", "HEAD", timeout=15)
            if new_head != self.report.remote_head:
                return self._fail(
                    GIT_MERGE_FAILURE,
                    f"HEAD {new_head[:12]} does not match remote {self.report.remote_head[:12]}",
                    UPDATING,
                    sync_started,
                )
            self.report.new_commit_applied = True
            diff = self._git_out(
                "diff", "--name-only", self.report.local_head, new_head, timeout=30
            )
            self.report.changed_files = [line for line in diff.splitlines() if line.strip()]
            self.report.results["git"] = (
                f"FAST_FORWARD {self.report.local_head[:12]} -> {new_head[:12]} "
                f"({len(self.report.changed_files)} file(s) changed)"
            )
            self._stage(UPDATING, COMPLETED, self.report.results["git"], sync_started)

        # Step 4 — dependency/runtime repair.
        install_started = self._now()
        python = self._venv_python
        interpreter = python if python.is_file() else (shutil.which("python3") or sys_executable())
        if not interpreter:
            return self._fail(TOOL_MISSING, "no Python interpreter available", INSTALLING, install_started)
        imports_ok = self._imports_ok(interpreter)
        needs_install = self.report.new_commit_applied or not imports_ok
        if needs_install:
            installer = self.repo_root / "Installer.py"
            if not installer.is_file():
                return self._fail(DEPENDENCY_FAILURE, f"missing {installer}", INSTALLING, install_started)
            install = self._run(
                [interpreter, str(installer), "--install", "--yes", "--skip-frontend"],
                cwd=self.repo_root,
                timeout=900,
                env=self._env_for_python(),
            )
            if install.returncode != 0:
                return self._fail(
                    DEPENDENCY_FAILURE,
                    (install.stdout + "\n" + install.stderr)[-2500:],
                    INSTALLING,
                    install_started,
                )
        if python.is_file() and not self._imports_ok(str(python)):
            return self._fail(IMPORT_FAILURE, "import fastapi, uvicorn, httpx, dotenv, pydantic", INSTALLING, install_started)
        self.report.results["backend"] = (
            "INSTALLED — Installer --install --yes passed; imports verified"
            if needs_install
            else "HEALTHY — existing venv and imports verified (no reinstall needed)"
        )
        self._stage(INSTALLING, COMPLETED, self.report.results["backend"], install_started)

        # Step 5 — frontend update.
        build_started = self._now()
        frontend_changed = [
            path for path in self.report.changed_files
            if path == "Core/frontend" or path.startswith("Core/frontend/")
        ]
        valid_dist = _dist_valid(self.repo_root)
        index_hash_before = self._hash_index()
        if not frontend_changed and valid_dist:
            self.report.results["frontend"] = "UNCHANGED — prebuilt dist valid; no rebuild"
            self._stage(BUILDING, SKIPPED, self.report.results["frontend"], build_started)
        else:
            node, npm = shutil.which("node"), shutil.which("npm")
            if not node or not npm:
                return self._block(
                    NODE_MISSING,
                    f"frontend {'source changed' if frontend_changed else 'dist invalid'}; node={node} npm={npm}",
                    BUILDING,
                    build_started,
                )
            frontend_dir = self.core / "frontend"
            ci = self._run(
                [npm, "ci", "--no-audit", "--no-fund"], cwd=frontend_dir, timeout=600
            )
            if ci.returncode != 0:
                ci = self._run(
                    [npm, "install", "--no-audit", "--no-fund"], cwd=frontend_dir, timeout=600
                )
            if ci.returncode != 0:
                return self._fail(FRONTEND_BUILD_FAILURE, (ci.stdout + "\n" + ci.stderr)[-2500:], BUILDING, build_started)
            build = self._run([npm, "run", "build"], cwd=frontend_dir, timeout=600)
            if build.returncode != 0:
                return self._fail(
                    FRONTEND_BUILD_FAILURE,
                    (build.stdout + "\n" + build.stderr)[-2500:],
                    BUILDING,
                    build_started,
                )
            if not _dist_valid(self.repo_root):
                return self._fail(INVALID_DIST, "dist/index.html or referenced assets missing after build", BUILDING, build_started)
            self.report.results["frontend"] = (
                f"BUILT — npm ci + npm run build passed ({len(frontend_changed)} frontend file(s) changed); "
                f"index hash {index_hash_before[:8]} -> {self._hash_index()[:8]}"
            )
            self._stage(BUILDING, COMPLETED, self.report.results["frontend"], build_started)

        # Step 6 — backend/API verification.
        verify_started = self._now()
        if not python.is_file():
            return self._fail(VERIFY_FAILURE, "venv python missing before verification", VERIFYING, verify_started)
        verify = self._run(
            [str(python), "-m", "xgpt_os.launcher", "verify"],
            cwd=self.core,
            timeout=180,
            env=self._env_for_python(),
        )
        if verify.returncode != 0:
            return self._fail(VERIFY_FAILURE, (verify.stdout + "\n" + verify.stderr)[-2500:], VERIFYING, verify_started)
        run_tests = os.getenv("XGPT_UPDATE_RUN_TESTS", "").strip().lower() in {
            "1", "true", "yes", "on"
        } and os.getenv("XGPT_UPDATE_SKIP_TESTS", "").strip().lower() not in {
            "1", "true", "yes", "on"
        }
        if run_tests:
            tests = self._run(
                [str(python), "-m", "pytest", "-q", "-p", "no:warnings"],
                cwd=self.core,
                timeout=1800,
                env=self._env_for_python(),
            )
            if tests.returncode != 0:
                return self._fail(TEST_FAILURE, (tests.stdout + "\n" + tests.stderr)[-2500:], VERIFYING, verify_started)
        self.report.results["backend_verify"] = (
            "PASSED — launcher verify (+ full suite)" if run_tests
            else "PASSED — launcher verify; full suite is a separate QA gate"
        )
        self._stage(VERIFYING, COMPLETED, self.report.results["backend_verify"], verify_started)

        # Step 7 — runtime activation & HTTP evidence.
        activate_started = self._now()
        before = self._probe_runtime()
        index_text = ""
        index = _dist_index_path(self.repo_root)
        if index.is_file():
            try:
                index_text = index.read_text(encoding="utf-8", errors="replace")
            except OSError:
                index_text = ""
        needs_restart = self.report.new_commit_applied or (
            "BUILT" in self.report.results.get("frontend", "")
        ) or (before.running and before.dashboard_html != index_text) or self._stale_vs_head(before)

        if not before.running:
            self.report.results["runtime"] = "NOT_RUNNING — new code activates on next `Xgpt`"
            self.report.results["dashboard"] = "NOT_RUNNING — no live dashboard to verify"
            self._stage(ACTIVATING, SKIPPED, self.report.results["runtime"], activate_started)
            self.report.final = COMPLETED if self.report.new_commit_applied else UP_TO_DATE
            self.report.reason = (
                OK
                if self.report.new_commit_applied
                else (UP_TO_DATE_LOCAL_AHEAD if self.report.ahead else UP_TO_DATE_NO_COMMIT)
            )
            return self._finish()

        if not needs_restart:
            if before.version == "unknown":
                return self._fail(API_HEALTH_FAILURE, before.identity, ACTIVATING, activate_started)
            self.report.results["runtime"] = f"LIVE — {before.identity} (already current)"
        else:
            if os.getenv("XGPT_UPDATE_NO_RESTART", "").strip().lower() in {"1", "true", "yes", "on"}:
                return self._block(
                    RESTART_REQUIRED,
                    f"running runtime {before.identity} still holds code from before HEAD "
                    f"{self.report.local_head[:12]}; run `Xgpt restart`",
                    ACTIVATING,
                    activate_started,
                )
            restarted = self._restart_fn(before) if self._restart_fn else self._default_restart(before)
            if restarted.returncode != 0:
                return self._fail(RESTART_FAILURE, (restarted.stdout + "\n" + restarted.stderr)[-2000:], ACTIVATING, activate_started)
            after = self._probe_runtime()
            if not after.running or after.version == "unknown":
                return self._fail(API_HEALTH_FAILURE, f"after restart: {after.identity}", ACTIVATING, activate_started)
            if after.pid is not None and before.pid is not None and after.pid == before.pid:
                return self._fail(
                    STALE_RUNTIME,
                    f"PID unchanged ({after.pid}) after restart; Python still runs pre-update code",
                    ACTIVATING,
                    activate_started,
                )
            self.report.results["runtime"] = (
                f"RESTARTED — {before.identity} -> {after.identity}"
            )

        after = self._probe_runtime()
        if after.dashboard_html != index_text or not after.assets_ok:
            return self._fail(
                STALE_DASHBOARD,
                "served / does not match Core/frontend/dist/index.html or assets are not served",
                ACTIVATING,
                activate_started,
            )
        self.report.results["dashboard"] = (
            f"SERVED — HTTP 200 / matches dist index ({len(index_text)} bytes); assets 200; version {after.version}"
        )
        self._stage(ACTIVATING, COMPLETED, f"{self.report.results['runtime']}; {self.report.results['dashboard']}", activate_started)

        # Step 8 — final state.
        self.report.final = COMPLETED if self.report.new_commit_applied else UP_TO_DATE
        self.report.reason = (
            OK
            if self.report.new_commit_applied
            else (UP_TO_DATE_LOCAL_AHEAD if self.report.ahead else UP_TO_DATE_NO_COMMIT)
        )
        return self._finish()

    def _imports_ok(self, interpreter: str) -> bool:
        run = self._run(
            [interpreter, "-c", "import fastapi, uvicorn, httpx, dotenv, pydantic"],
            cwd=self.repo_root,
            timeout=60,
            env=self._env_for_python(),
        )
        return run.returncode == 0

    def _hash_index(self) -> str:
        import hashlib

        index = _dist_index_path(self.repo_root)
        try:
            return hashlib.sha256(index.read_bytes()).hexdigest()
        except OSError:
            return "missing"

    # -- reporting ---------------------------------------------------------

    def render(self) -> str:
        report = self.report
        lines: list[str] = []
        lines.append("=" * 68)
        lines.append("XGPT UPDATE ENGINE — " + report.final)
        lines.append("=" * 68)
        lines.append(f"Project path : {report.repo_root}")
        lines.append(f"Branch       : {report.branch}")
        lines.append(f"Local HEAD   : {report.local_head[:12] or 'unknown'}")
        lines.append(f"Remote HEAD  : {report.remote_head[:12] or 'unknown'}")
        lines.append(f"Ahead/behind : {report.ahead} / {report.behind}")
        lines.append(f"Dirty files  : {len(report.dirty_paths)} (untracked {report.untracked_count})")
        lines.append(f"Progress     : {report.progress}% (real completed stages)")
        lines.append(f"Elapsed      : {report.elapsed:.1f}s")
        lines.append("-" * 68)
        for stage in report.stages:
            lines.append(f"[{stage.status:<11}] {stage.name:<10} {stage.seconds:>6.1f}s  {stage.detail}")
        lines.append("-" * 68)
        for key, label in (
            ("git", "Git sync"),
            ("backend", "Backend install"),
            ("frontend", "Frontend build"),
            ("backend_verify", "Backend verify"),
            ("runtime", "Runtime activation"),
            ("dashboard", "Dashboard served"),
            ("apk", "APK status"),
        ):
            lines.append(f"{label:<19}: {report.results.get(key, 'NOT RUN')}")
        if report.reason:
            lines.append("-" * 68)
            lines.append(f"Reason       : {report.reason} — {_REASON_TEXT.get(report.reason, report.detail)}")
            if report.detail:
                lines.append(f"Detail       : {report.detail}")
        lines.append("=" * 68)
        return "\n".join(lines)


def run_update(
    repo_root: Path | None = None,
    **kwargs: Any,
) -> UpdateReport:
    """Convenience entry point used by ``Xgpt update`` / ``Xupdate``."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    engine = UpdateEngine(root, **kwargs)
    engine.run()
    return engine.report


def sys_executable() -> str:
    import sys

    return sys.executable
