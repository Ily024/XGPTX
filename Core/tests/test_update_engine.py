"""Regression tests for the canonical XGPT update engine.

All external boundaries (git, subprocess, HTTP, restart) are faked. The real
XGPT repository, database, virtualenv and runtime are never touched.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from xgpt_os import update_engine as ue
from xgpt_os.update_engine import RuntimeSnapshot, UpdateEngine, _Result

OLD_HEAD = "a" * 40
NEW_HEAD = "b" * 40
BRANCH = "arena/2c1e7357-xgpt"
REMOTE = "https://github.com/Ily024/XGPT.git"
LEGACY_REMOTE = "https://github.com/ilya024as/XGPT.git"


def make_dist(repo_root: Path, *, asset: str = "index-abc.js", html: str | None = None) -> str:
    dist = repo_root / "Core" / "frontend" / "dist"
    (dist / "assets").mkdir(parents=True, exist_ok=True)
    text = html or (
        '<!doctype html><html><head>'
        f'<script type="module" src="/assets/{asset}"></script>'
        "</head><body><div id=\"root\"></div></body></html>"
    )
    (dist / "index.html").write_text(text, encoding="utf-8")
    (dist / "assets" / asset).write_text("console.log('build');", encoding="utf-8")
    return text


@dataclass
class FakeGit:
    repo_root: Path
    branch: str = BRANCH
    remote_url: str = REMOTE
    upstream: str | None = None
    dirty: list[str] = field(default_factory=list)
    untracked: int = 0
    local_head: str = OLD_HEAD
    remote_head: str = NEW_HEAD
    ahead: int = 0
    behind: int = 2
    changed_files: list[str] = field(default_factory=list)
    history: str = ">"
    fetch_error: str = ""
    merge_error: str = ""
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def __call__(self, _repo_root: Path, *args: str, timeout: float = 60.0) -> _Result:
        cmd = tuple(args)
        self.calls.append(cmd)
        if cmd == ("--version",):
            return _Result(0, "git version 2.50.0")
        if cmd == ("rev-parse", "--show-toplevel"):
            return _Result(0, str(self.repo_root) + "\n")
        if cmd == ("remote", "get-url", "origin"):
            return _Result(0, self.remote_url + "\n")
        if cmd == ("rev-parse", "--abbrev-ref", "HEAD"):
            return _Result(0, self.branch + "\n")
        if cmd == ("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"):
            value = self.upstream if self.upstream is not None else f"origin/{BRANCH}"
            return _Result(0, (value or "") + "\n")
        if cmd == ("status", "--porcelain", "--untracked-files=no"):
            return _Result(0, "".join(f" M {path}\n" for path in self.dirty))
        if cmd == ("status", "--porcelain"):
            return _Result(0, "".join(f"?? f{i}\n" for i in range(self.untracked)))
        if cmd == ("rev-parse", "HEAD"):
            return _Result(0, self.local_head + "\n")
        if cmd[:3] == ("fetch", "--prune", "origin"):
            if self.fetch_error:
                return _Result(128, "", self.fetch_error)
            return _Result(0, "From github.com\n")
        if cmd == ("rev-parse", f"refs/remotes/origin/{BRANCH}"):
            return _Result(0, self.remote_head + "\n")
        if cmd[:3] == ("rev-list", "--left-right", "--count"):
            return _Result(0, f"{self.ahead}\t{self.behind}\n")
        if cmd[:2] == ("merge", "--ff-only"):
            if self.merge_error:
                return _Result(1, "", self.merge_error)
            self.local_head = self.remote_head
            self.behind = 0
            return _Result(0, "Updating ... Fast-forward\n")
        if cmd[:2] == ("diff", "--name-only"):
            return _Result(0, "".join(f"{path}\n" for path in self.changed_files))
        if cmd[:3] == ("log", "--oneline", "--left-right"):
            return _Result(0, self.history + "\n")
        if cmd == ("log", "-1", "--format=%cI", "HEAD"):
            return _Result(0, "2026-12-02T12:00:00+00:00\n")
        raise AssertionError(f"unexpected git command: {cmd!r}")


@dataclass
class FakeRun:
    results: dict[str, _Result] = field(default_factory=dict)
    calls: list[list[str]] = field(default_factory=list)
    on_build: Callable[[], None] | None = None

    def __call__(
        self, command: list[str], *, cwd: Path, timeout: float, env: dict[str, str] | None = None
    ) -> _Result:
        as_strings = [str(part) for part in command]
        self.calls.append(as_strings)
        joined = " ".join(as_strings)
        if " run build" in joined or as_strings[-2:] == ["run", "build"]:
            if self.on_build:
                self.on_build()
        for key, result in self.results.items():
            if key in joined:
                return result
        return _Result(0, "ok")


def make_engine(
    monkeypatch: Any,
    tmp_path: Path,
    *,
    git: FakeGit | None = None,
    run: FakeRun | None = None,
    runtime: RuntimeSnapshot | None = None,
    restart: Callable[[RuntimeSnapshot], _Result] | None = None,
    served: list[str] | None = None,
) -> tuple[UpdateEngine, FakeGit, FakeRun, list[str]]:
    repo_root = tmp_path
    (repo_root / ".git").mkdir(exist_ok=True)
    (repo_root / "Installer.py").write_text("# installer\n", encoding="utf-8")
    python = repo_root / "Core" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o700)
    dist_html = make_dist(repo_root)

    fake_git = git or FakeGit(repo_root)
    fake_run = run or FakeRun()
    state = {"html": dist_html, "runtime": runtime or RuntimeSnapshot()}

    def http_get(url: str, timeout: float = 3.0) -> tuple[int, str]:
        if url.endswith("/api/v1/health"):
            snap = state["runtime"]
            if not snap.running:
                return 0, ""
            import json

            return 200, json.dumps(
                {
                    "service": "xgpt-os",
                    "status": "ok",
                    "version": snap.version,
                    "pid": snap.pid,
                    "started_at": snap.started_at,
                    "mode": snap.mode,
                    "supervisor": {"manager": snap.service_manager, "state": snap.service_state},
                }
            )
        if url.rstrip("/").endswith(":41813"):
            return 200, state["html"]
        if "/assets/" in url:
            return 200, "console.log();"
        return 404, ""

    def runtime_probe() -> RuntimeSnapshot:
        snap = state["runtime"]
        snap.dashboard_html = state["html"]
        snap.assets_ok = True
        return RuntimeSnapshot(**snap.__dict__)

    def restart_fn(snap: RuntimeSnapshot) -> _Result:
        if restart is not None:
            result = restart(snap)
        else:
            result = _Result(0, "restarted")
        if result.returncode == 0:
            new = RuntimeSnapshot(**snap.__dict__)
            new.pid = (snap.pid or 100) + 1
            new.started_at = "2026-12-02T12:00:00+00:00"
            state["runtime"] = new
            current = repo_root / "Core" / "frontend" / "dist" / "index.html"
            state["html"] = current.read_text(encoding="utf-8") if current.is_file() else dist_html
        return result

    monkeypatch.setenv("XGPT_UPDATE_SKIP_TESTS", "1")
    engine = UpdateEngine(
        repo_root,
        git_fn=fake_git,
        run_fn=fake_run,
        http_get=http_get,
        runtime_probe=runtime_probe,
        restart_fn=restart_fn,
        time_fn=lambda: 0.0,
        sleep_fn=lambda _seconds: None,
    )
    return engine, fake_git, fake_run, served if served is not None else []


def live_snapshot(pid: int = 18977, version: str = "0.3.0") -> RuntimeSnapshot:
    return RuntimeSnapshot(
        running=True,
        pid=pid,
        version=version,
        started_at="2026-12-01T00:00:00+00:00",
        mode="daemon",
        service_manager="none",
        service_state="stopped",
    )


# 1 — clean repository behind remote
def test_clean_behind_remote_completes_with_real_evidence(monkeypatch: Any, tmp_path: Path) -> None:
    engine, git, run, _ = make_engine(monkeypatch, tmp_path, runtime=live_snapshot())
    assert engine.run() == 0
    assert engine.report.final == "COMPLETED"
    assert engine.report.reason == ue.OK
    assert engine.report.new_commit_applied is True
    # Frontend was unchanged and therefore SKIPPED: 7 of 8 phases completed.
    assert engine.report.progress == 87
    assert "RESTARTED" in engine.report.results["runtime"]
    assert "SERVED" in engine.report.results["dashboard"]
    assert ("fetch", "--prune", "origin", BRANCH) in git.calls
    assert any(cmd[:2] == ("merge", "--ff-only") for cmd in git.calls)
    assert not any(cmd and cmd[0] in {"reset", "clean", "checkout", "rebase"} for cmd in git.calls)
    assert any("Installer.py" in " ".join(cmd) for cmd in run.calls)


# 2 — already up to date
def test_already_up_to_date_reports_no_new_commit(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, behind=0)
    engine, git, run, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 0
    assert engine.report.final == "UP_TO_DATE"
    assert engine.report.reason == ue.UP_TO_DATE_NO_COMMIT
    assert engine.report.new_commit_applied is False
    assert "no new GitHub commit" in engine.report.results["git"]
    assert not any(cmd[:2] == ("merge", "--ff-only") for cmd in git.calls)
    assert "UNCHANGED" in engine.report.results["frontend"]


# 3 — local uncommitted changes
def test_dirty_tree_blocks_before_overwriting_anything(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, dirty=["Core/xgpt_os/launcher.py", "Core/.env"], behind=2)
    engine, git, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.final == "BLOCKED"
    assert engine.report.reason == ue.DIRTY_TREE
    assert "Core/xgpt_os/launcher.py" in engine.report.detail
    assert not any(cmd[:2] == ("merge", "--ff-only") for cmd in git.calls)
    assert not any(cmd and cmd[0] in {"reset", "clean", "checkout"} for cmd in git.calls)


def test_dirty_tree_is_preserved_when_already_up_to_date(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, dirty=["Core/xgpt_os/launcher.py"], behind=0)
    engine, git, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 0
    assert engine.report.final == "UP_TO_DATE"
    assert "1 tracked local change(s) preserved" in engine.report.results["git"]
    assert not any(cmd[:2] == ("merge", "--ff-only") for cmd in git.calls)


# 4 — local commits ahead of remote
def test_local_commits_ahead_reports_without_pushing(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, ahead=2, behind=0)
    engine, git, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 0
    assert engine.report.final == "UP_TO_DATE"
    assert engine.report.reason == ue.UP_TO_DATE_LOCAL_AHEAD
    assert not any(cmd and cmd[0] == "push" for cmd in git.calls)
    assert engine.report.progress > 0


# 5 — diverged branch
def test_diverged_history_blocks_with_both_histories(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, ahead=1, behind=2, history="< abc local\n> def remote")
    engine, git, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.final == "BLOCKED"
    assert engine.report.reason == ue.DIVERGED_HISTORY
    assert "1 local / 2 remote" in engine.report.detail
    assert not any(cmd and cmd[0] in {"merge", "rebase", "reset"} for cmd in git.calls)


# 6 — wrong upstream
def test_wrong_upstream_blocks(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, upstream="origin/main")
    engine, git, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.WRONG_UPSTREAM
    assert not any(cmd and cmd[0] == "fetch" for cmd in git.calls)


# 7 — wrong remote URL
def test_wrong_remote_url_blocks(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, remote_url="https://github.com/attacker/mirror.git")
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.WRONG_REMOTE
    rendered = engine.render()
    assert "WRONG_REMOTE" in rendered
    assert REMOTE in rendered


# 8 — network failure
def test_network_failure_is_not_misreported(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, fetch_error="fatal: Could not resolve host: github.com")
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.NETWORK_FAILURE
    assert "check internet connection" not in engine.render().lower()


# 9 — missing remote branch
def test_missing_remote_branch_is_classified(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, fetch_error=f"fatal: couldn't find remote ref {BRANCH}")
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.REMOTE_BRANCH_MISSING


def test_auth_failure_is_classified(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, fetch_error="fatal: Authentication failed for 'https://github.com/Ily024/XGPT.git'")
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.GIT_AUTH_FAILURE


# 10 — Python dependency failure
def test_dependency_install_failure_fails(monkeypatch: Any, tmp_path: Path) -> None:
    run = FakeRun(results={"Installer.py": _Result(1, "", "pip: no matching distribution")})
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, run=run)
    assert engine.run() == 1
    assert engine.report.reason == ue.DEPENDENCY_FAILURE
    assert "no matching distribution" in engine.report.detail


def test_import_verification_failure_fails(monkeypatch: Any, tmp_path: Path) -> None:
    run = FakeRun(
        results={
            "import fastapi, uvicorn": _Result(1, "", "ModuleNotFoundError: fastapi"),
        }
    )
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, run=run)
    assert engine.run() == 1
    assert engine.report.reason == ue.IMPORT_FAILURE


# 11 — frontend source changed
def test_frontend_source_changed_triggers_strict_build(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, changed_files=["Core/frontend/src/App.tsx", "Core/xgpt_os/app.py"])
    changed = {"value": False}

    def mutate() -> None:
        changed["value"] = True
        make_dist(tmp_path, asset="index-new.js")

    run = FakeRun(on_build=mutate)
    engine, _, run, _ = make_engine(monkeypatch, tmp_path, git=git, run=run, runtime=live_snapshot())
    assert engine.run() == 0
    assert "BUILT" in engine.report.results["frontend"]
    assert any("npm ci" in " ".join(cmd) for cmd in run.calls)
    assert any("run build" in " ".join(cmd) for cmd in run.calls)
    assert changed["value"] is True
    assert "SERVED" in engine.report.results["dashboard"]


# 12 — frontend unchanged
def test_frontend_unchanged_does_not_rebuild(monkeypatch: Any, tmp_path: Path) -> None:
    engine, _, run, _ = make_engine(monkeypatch, tmp_path)
    assert engine.run() == 0
    assert engine.report.results["frontend"] == "UNCHANGED — prebuilt dist valid; no rebuild"
    assert not any("npm" in " ".join(cmd) for cmd in run.calls)


# 13 — frontend build failure
def test_frontend_build_failure_is_not_masked(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, changed_files=["Core/frontend/src/App.tsx"])
    run = FakeRun(results={"run build": _Result(1, "", "vite build failed")})
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git, run=run)
    assert engine.run() == 1
    assert engine.report.reason == ue.FRONTEND_BUILD_FAILURE
    assert "vite build failed" in engine.report.detail


def test_node_missing_blocks_when_frontend_must_rebuild(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(
        ue.shutil,
        "which",
        lambda name: "/usr/bin/git" if name == "git" else ("/usr/bin/python3" if name == "python3" else None),
    )
    git = FakeGit(tmp_path, changed_files=["Core/frontend/src/App.tsx"])
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.NODE_MISSING


# 14 — missing/stale dist
def test_stale_dist_triggers_rebuild_and_validates_output(monkeypatch: Any, tmp_path: Path) -> None:
    engine, _, run, _ = make_engine(monkeypatch, tmp_path)
    dist_index = tmp_path / "Core" / "frontend" / "dist" / "index.html"
    dist_index.write_text("stale", encoding="utf-8")

    def mutate() -> None:
        make_dist(tmp_path, asset="index-fresh.js")

    engine._run = FakeRun(on_build=mutate)
    run = engine._run
    assert engine.run() == 0
    assert any("run build" in " ".join(cmd) for cmd in run.calls)
    assert engine.report.results["frontend"].startswith("BUILT")


def test_invalid_dist_after_build_fails(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, changed_files=["Core/frontend/src/App.tsx"])

    def mutate() -> None:
        (tmp_path / "Core" / "frontend" / "dist" / "index.html").write_text("broken", encoding="utf-8")

    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git, run=FakeRun(on_build=mutate))
    assert engine.run() == 1
    assert engine.report.reason == ue.INVALID_DIST


# 15/16 — runtime serves old vs new build
def test_runtime_serving_old_build_is_reported_stale(monkeypatch: Any, tmp_path: Path) -> None:
    engine, _, _, _ = make_engine(
        monkeypatch,
        tmp_path,
        runtime=live_snapshot(),
        restart=lambda _snap: _Result(0, "ok"),
    )
    # restart_fn in the helper replaces html on success; force it to stay stale.
    engine._restart_fn = lambda _snap: _Result(0, "ok")
    original_probe = engine._runtime_probe
    calls = {"n": 0}

    def probe() -> RuntimeSnapshot:
        calls["n"] += 1
        snap = original_probe()
        if calls["n"] > 1:
            snap.pid = 18977 + 1
            snap.dashboard_html = "OLD BUILD"
        return snap

    engine._runtime_probe = probe
    assert engine.run() == 1
    assert engine.report.reason == ue.STALE_DASHBOARD


def test_runtime_started_before_head_commit_requires_restart(
    monkeypatch: Any, tmp_path: Path
) -> None:
    """A live process older than HEAD is stale even when the version matches."""

    engine, _, _, _ = make_engine(
        monkeypatch,
        tmp_path,
        git=FakeGit(tmp_path, ahead=0, behind=0, remote_head=OLD_HEAD, local_head=OLD_HEAD),
        runtime=live_snapshot(),
    )
    monkeypatch.setenv("XGPT_UPDATE_NO_RESTART", "1")
    assert engine.run() == 1
    assert engine.report.final == ue.BLOCKED
    assert engine.report.reason == ue.RESTART_REQUIRED
    assert "before HEAD" in engine.report.detail


def test_runtime_started_after_head_commit_needs_no_restart(
    monkeypatch: Any, tmp_path: Path
) -> None:
    snapshot = live_snapshot()
    snapshot.started_at = "2026-12-02T13:00:00+00:00"
    engine, _, _, _ = make_engine(
        monkeypatch,
        tmp_path,
        git=FakeGit(tmp_path, ahead=0, behind=0, remote_head=OLD_HEAD, local_head=OLD_HEAD),
        runtime=snapshot,
        restart=lambda _snap: _Result(1, "", "must not be called"),
    )
    assert engine.run() == 0
    assert engine.report.results["runtime"].startswith("LIVE")


def test_runtime_with_unchanged_pid_is_reported_stale(monkeypatch: Any, tmp_path: Path) -> None:
    original = RuntimeSnapshot

    def probe() -> RuntimeSnapshot:
        return original(
            running=True,
            pid=18977,
            version="0.3.0",
            started_at="2026-12-01T00:00:00+00:00",
            mode="daemon",
        )

    engine, _, _, _ = make_engine(monkeypatch, tmp_path, runtime=live_snapshot())
    engine._runtime_probe = probe
    engine._restart_fn = lambda _snap: _Result(0, "ok")
    assert engine.run() == 1
    assert engine.report.reason == ue.STALE_RUNTIME


def test_runtime_serving_new_build_completes(monkeypatch: Any, tmp_path: Path) -> None:
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, runtime=live_snapshot())
    assert engine.run() == 0
    assert engine.report.results["runtime"].startswith("RESTARTED")
    assert "version 0.3.0" in engine.report.results["dashboard"]


def test_runtime_not_running_skips_restart(monkeypatch: Any, tmp_path: Path) -> None:
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, runtime=RuntimeSnapshot())
    assert engine.run() == 0
    assert "NOT_RUNNING" in engine.report.results["runtime"]


# 17 — repair fallback without frontend
def test_repair_fallback_with_broken_imports_and_no_npm(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(
        ue.shutil,
        "which",
        lambda name: "/usr/bin/git" if name == "git" else ("/usr/bin/python3" if name == "python3" else None),
    )
    answers = iter([_Result(1, "", "no fastapi"), _Result(0, "ok"), _Result(0, "ok")])
    commands: list[list[str]] = []

    def run(command: list[str], *, cwd: Path, timeout: float, env: dict[str, str] | None = None) -> _Result:
        commands.append([str(part) for part in command])
        try:
            return next(answers)
        except StopIteration:
            return _Result(0, "ok")

    make_dist(tmp_path)
    venv_python = tmp_path / "Core" / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True, exist_ok=True)
    venv_python.write_text("#!/bin/sh\n", encoding="utf-8")
    venv_python.chmod(0o700)
    (tmp_path / ".git").mkdir(exist_ok=True)
    (tmp_path / "Installer.py").write_text("# installer\n", encoding="utf-8")
    git = FakeGit(tmp_path, behind=0)
    engine = UpdateEngine(
        tmp_path,
        git_fn=git,
        run_fn=run,
        runtime_probe=lambda: RuntimeSnapshot(),
        time_fn=lambda: 0.0,
    )
    assert engine.run() == 0
    assert engine.report.results["backend"].startswith("INSTALLED")
    assert engine.report.reason == ue.UP_TO_DATE_NO_COMMIT
    # The preflight import check failed, so a repair ran with --skip-frontend.
    assert any("Installer.py" in " ".join(cmd) and "--skip-frontend" in cmd for cmd in commands)
    assert not any("npm" in " ".join(cmd) for cmd in commands)


# 18 — no destructive operation on user data
def test_engine_source_has_no_destructive_git_commands() -> None:
    source = (Path(ue.__file__).with_name("update_engine.py")).read_text(encoding="utf-8")
    assert '"reset", "--hard"' not in source
    assert '"clean", "-fd"' not in source
    assert '"checkout"' not in source
    assert '"rebase"' not in source
    launcher = (Path(ue.__file__).with_name("launcher.py")).read_text(encoding="utf-8")
    assert '"reset", "--hard"' not in launcher
    assert '_git(repo_root, "reset"' not in launcher


def test_render_reports_all_separate_results(monkeypatch: Any, tmp_path: Path) -> None:
    engine, _, _, _ = make_engine(monkeypatch, tmp_path)
    engine.run()
    rendered = engine.render()
    for label in (
        "Git sync",
        "Backend install",
        "Frontend build",
        "Backend verify",
        "Runtime activation",
        "Dashboard served",
        "APK status",
    ):
        assert label in rendered
    assert "Progress" in rendered
    assert "Elapsed" in rendered


def test_wrong_branch_blocks(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(tmp_path, branch="main")
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.WRONG_BRANCH


def test_real_temporary_git_repository_fast_forwards(monkeypatch: Any, tmp_path: Path) -> None:
    """Real git fetch/merge against a temporary bare remote (no network)."""
    bare = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    work = tmp_path / "checkout"
    env = {
        "GIT_AUTHOR_NAME": "XGPT Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "XGPT Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }

    def git(*args: str, cwd: Path | None = None) -> None:
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)

    git("init", "--bare", "--initial-branch", BRANCH, str(bare))
    git("init", "--initial-branch", BRANCH, str(seed))
    git("remote", "add", "origin", str(bare), cwd=seed)
    make_dist(seed)
    (seed / "Installer.py").write_text("# installer\n", encoding="utf-8")
    (seed / "Core" / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (seed / "Core" / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")
    (seed / "Core" / ".venv" / "bin" / "python").chmod(0o700)
    git("add", "-A", cwd=seed)
    git("commit", "-m", "initial", cwd=seed)
    git("push", "origin", BRANCH, cwd=seed)

    git("clone", "--branch", BRANCH, str(bare), str(work))
    monkeypatch.setenv("XGPT_UPDATE_SKIP_TESTS", "1")

    (seed / "Core" / "frontend" / "src").mkdir(parents=True, exist_ok=True)
    (seed / "Core" / "frontend" / "src" / "App.tsx").write_text("export {};", encoding="utf-8")
    git("add", "-A", cwd=seed)
    git("commit", "-m", "frontend change", cwd=seed)
    git("push", "origin", BRANCH, cwd=seed)

    def mutate() -> None:
        make_dist(work, asset="index-real-git.js")

    run = FakeRun(on_build=mutate)
    engine = UpdateEngine(
        work,
        remote=str(bare),
        run_fn=run,
        runtime_probe=live_snapshot,
        time_fn=lambda: 0.0,
        print_report=False,
    )
    # The default restart needs a live runtime on the canonical port; this
    # integration test only proves Git discovery + fast-forward + build.
    engine._restart_fn = lambda _snap: _Result(1, "", "no live runtime in test")
    result = engine.run()
    assert engine.report.reason == ue.RESTART_FAILURE
    assert engine.report.behind == 1
    assert engine.report.new_commit_applied is True
    assert "Core/frontend/src/App.tsx" in engine.report.changed_files
    assert any("run build" in " ".join(cmd) for cmd in run.calls)
    assert subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True, check=True
    ).stdout.strip() == engine.report.remote_head
    assert result == 1


# 26-29 — remote identity is rename-tolerant but never credulous
def test_legacy_repository_name_is_accepted_after_the_github_rename(
    monkeypatch: Any, tmp_path: Path
) -> None:
    git = FakeGit(
        tmp_path,
        remote_url=LEGACY_REMOTE,
        ahead=0,
        behind=0,
        remote_head=OLD_HEAD,
        local_head=OLD_HEAD,
    )
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 0
    assert engine.report.reason == ue.UP_TO_DATE_NO_COMMIT


def test_scp_style_remote_is_recognised(monkeypatch: Any, tmp_path: Path) -> None:
    git = FakeGit(
        tmp_path,
        remote_url="git@github.com:Ily024/XGPT.git",
        ahead=0,
        behind=0,
        remote_head=OLD_HEAD,
        local_head=OLD_HEAD,
    )
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 0


def test_remote_credentials_are_accepted_and_never_rendered(
    monkeypatch: Any, tmp_path: Path
) -> None:
    git = FakeGit(
        tmp_path,
        remote_url="https://user:s3cr3t-token@github.com/Ily024/XGPT.git",
        ahead=0,
        behind=0,
        remote_head=OLD_HEAD,
        local_head=OLD_HEAD,
    )
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 0
    assert "s3cr3t-token" not in engine.render()


def test_explicit_remote_env_replaces_the_builtin_aliases(
    monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("XGPT_UPDATE_REMOTE", "https://example.invalid/fork.git")
    git = FakeGit(tmp_path, remote_url=REMOTE)
    engine, _, _, _ = make_engine(monkeypatch, tmp_path, git=git)
    assert engine.run() == 1
    assert engine.report.reason == ue.WRONG_REMOTE


# --------------------------------------------------------------------------
# Capsule (standalone Android app) status: the engine must not claim
# "NOT_CHANGED" while the installed APK is older than android/ source.
# --------------------------------------------------------------------------
def _capsule_engine(tmp_path: Any, installed: int | None) -> Any:
    manifest = tmp_path / "android/app/src/main/AndroidManifest.xml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        '<manifest android:versionCode="100" android:versionName="1.0.0" />',
        encoding="utf-8",
    )
    return ue.UpdateEngine(tmp_path, capsule_probe=lambda: installed)


def test_capsule_status_is_current_when_versions_match(tmp_path: Any) -> None:
    engine = _capsule_engine(tmp_path, 100)
    status = engine._capsule_status()
    assert status.startswith("CURRENT")
    assert "100" in status


def test_capsule_status_is_stale_when_installed_is_older(tmp_path: Any) -> None:
    engine = _capsule_engine(tmp_path, 1)
    status = engine._capsule_status()
    assert status.startswith("STALE")
    assert "versionCode 1" in status
    assert "Installer.py --install-app" in status


def test_capsule_status_reports_ahead_without_pretending(tmp_path: Any) -> None:
    engine = _capsule_engine(tmp_path, 101)
    assert engine._capsule_status().startswith("AHEAD")


def test_capsule_status_reports_not_installed(tmp_path: Any) -> None:
    engine = _capsule_engine(tmp_path, None)
    assert engine._capsule_status().startswith("NOT_INSTALLED")


def test_capsule_status_is_unknown_without_a_manifest(tmp_path: Any) -> None:
    engine = ue.UpdateEngine(tmp_path, capsule_probe=lambda: 100)
    assert engine._capsule_status().startswith("UNKNOWN")


def test_update_report_includes_the_capsule_status(tmp_path: Any) -> None:
    engine = _capsule_engine(tmp_path, 1)
    engine._run_start = 0.0  # normally set by run(); _finish() only needs it
    engine._finish()
    assert engine.report.results["apk"].startswith("STALE")
