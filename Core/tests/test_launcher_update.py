from __future__ import annotations

import builtins
from pathlib import Path
from typing import Any

import pytest

from xgpt_os import launcher


class _GitResult:
    def __init__(self, stdout: str = "", stderr: str = "", returncode: int = 0) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class _NonInteractiveStdin:
    def isatty(self) -> bool:
        return False


def _git_fake(
    *,
    branch: str = "main",
    status: str = "",
    local_changes: str = "",
    counts: str = "0\t2\n",
    counts_sequence: list[str] | None = None,
    calls: list[tuple[tuple[str, ...], float]] | None = None,
    push_ok: bool = True,
    commit_ok: bool = True,
) -> Any:
    pending_changes = local_changes
    remaining_counts = list(counts_sequence) if counts_sequence is not None else None

    def fake_git(_repo_root: Path, *args: str, timeout: float = 60.0) -> _GitResult:
        nonlocal pending_changes
        command = tuple(args)
        if calls is not None:
            calls.append((command, timeout))
        if command == ("rev-parse", "--abbrev-ref", "HEAD"):
            return _GitResult(f"{branch}\n")
        if command == ("status", "--porcelain", "--untracked-files=no"):
            return _GitResult(status)
        if command == ("status", "--porcelain=v1", "--untracked-files=all"):
            return _GitResult(pending_changes)
        if command == ("add", "-A"):
            return _GitResult()
        if command[:2] == ("commit", "-m"):
            if not commit_ok:
                return _GitResult(stderr="commit hook failed", returncode=1)
            pending_changes = ""
            return _GitResult("[main abc1234] auto sync\n 1 file changed\n")
        if command[:2] == ("push", "origin"):
            assert command == ("push", "origin", f"HEAD:refs/heads/{branch}")
            if not push_ok:
                return _GitResult(stderr="permission denied", returncode=1)
            return _GitResult("Everything up-to-date\n")
        if command[:3] == ("fetch", "--prune", "origin"):
            assert command == ("fetch", "--prune", "origin", branch)
            return _GitResult()
        if command[:3] == ("rev-list", "--left-right", "--count"):
            assert command[3] == f"HEAD...origin/{branch}"
            if remaining_counts:
                return _GitResult(remaining_counts.pop(0))
            return _GitResult(counts)
        if command == ("rev-parse", "HEAD"):
            return _GitResult("a" * 40 + "\n")
        raise AssertionError(f"unexpected git command: {command!r}")

    return fake_git


def _update_spy(monkeypatch: Any, *, returncode: int = 0) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_update(**kwargs: Any) -> int:
        calls.append(kwargs)
        return returncode

    monkeypatch.setattr(launcher, "_update_dashboard", fake_update)
    return calls


@pytest.fixture(autouse=True)
def _no_real_side_effects(monkeypatch: Any) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("a real subprocess call is not allowed in these tests")

    def no_prompt(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the automatic dashboard sync must never prompt")

    monkeypatch.setattr(launcher.subprocess, "run", fail)
    monkeypatch.setattr(launcher.subprocess, "Popen", fail)
    monkeypatch.setattr(builtins, "input", no_prompt)


@pytest.fixture(autouse=True)
def _sync_opted_in_for_legacy_tests(monkeypatch: Any) -> None:
    """Existing sync tests exercise the explicit opt-in contract."""

    monkeypatch.setenv("XGPT_UPDATE_CHECK", "1")


@pytest.fixture
def git_repo(monkeypatch: Any, tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    core = tmp_path / "Core"
    core.mkdir()
    monkeypatch.setattr(launcher, "CORE", core)
    monkeypatch.setattr(
        launcher.shutil,
        "which",
        lambda name: "/fake/git" if name == "git" else None,
    )
    return tmp_path


def test_clean_behind_auto_updates_without_prompt(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(launcher, "_git", _git_fake(calls=git_calls))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    output, error = capsys.readouterr()
    assert len(update_calls) == 1
    state = update_calls[0]["prefetched_state"]
    assert state.branch == "main"
    assert state.behind == 2
    assert state.ahead == 0
    assert state.dirty is False
    assert "update available on 'main'" in output
    assert "2 new commit(s)" in output
    assert "Applying the automatic XGPT update" in output
    assert "Update XGPT now?" not in output
    assert error == ""
    fetches = [call for call in git_calls if call[0][:3] == ("fetch", "--prune", "origin")]
    assert len(fetches) == 1
    assert 0 < fetches[0][1] <= 15
    assert not any(command[0] == "reset" for command, _ in git_calls)


def test_clean_and_up_to_date_does_not_update(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(launcher, "_git", _git_fake(counts="0\t0\n"))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    output, error = capsys.readouterr()
    assert update_calls == []
    assert "update available" not in output
    assert error == ""


def test_direct_update_still_refuses_dirty_tree(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher, "_git", _git_fake(status=" M tracked.txt\n", calls=git_calls)
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    output, error = capsys.readouterr()
    assert output == ""
    assert "refusing to update" in error
    assert not any(command[0] == "fetch" for command, _ in git_calls)
    assert update_calls == []


def test_direct_update_refuses_ahead_branch(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(launcher, "_git", _git_fake(counts="1\t2\n"))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    _, error = capsys.readouterr()
    assert update_calls == []
    assert "Refusing automatic update" in error
    assert "1 local commit(s)" in error


def test_non_interactive_terminal_still_auto_updates_when_clean(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(launcher.sys, "stdin", _NonInteractiveStdin())
    monkeypatch.setattr(launcher, "_git", _git_fake())
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    output, error = capsys.readouterr()
    assert len(update_calls) == 1
    assert "Applying the automatic XGPT update" in output
    assert error == ""


def test_new_file_is_committed_pushed_then_remote_update_is_applied(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher,
        "_git",
        _git_fake(
            local_changes="?? Core/new_feature.py\n",
            counts_sequence=["1\t0\n", "0\t2\n"],
            calls=git_calls,
        ),
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    output, error = capsys.readouterr()
    commands = [command for command, _ in git_calls]
    assert ("status", "--porcelain=v1", "--untracked-files=all") in commands
    assert ("add", "-A") in commands
    assert any(command[:2] == ("commit", "-m") for command in commands)
    assert ("push", "origin", "HEAD:refs/heads/main") in commands
    assert error == ""
    assert "Found 1 local change(s)" in output
    assert "Local changes committed." in output
    assert "Pushing 1 local commit(s) to origin/main" in output
    assert "Push complete." in output
    assert len(update_calls) == 1
    assert update_calls[0]["prefetched_state"].behind == 2
    assert 0 < [timeout for command, timeout in git_calls if command[:2] == ("push", "origin")][0] <= 60


def test_ahead_only_is_pushed_without_redundant_update(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher, "_git", _git_fake(counts="3\t0\n", calls=git_calls)
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    output, _ = capsys.readouterr()
    commands = [command for command, _ in git_calls]
    assert ("push", "origin", "HEAD:refs/heads/main") in commands
    assert "Pushing 3 local commit(s)" in output
    assert update_calls == []


def test_protected_file_blocks_automatic_commit_and_push(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher,
        "_git",
        _git_fake(local_changes="?? .env\n", calls=git_calls),
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    _, error = capsys.readouterr()
    commands = [command for command, _ in git_calls]
    assert "protected path: .env" in error
    assert not any(command[0] in {"add", "commit", "push", "fetch"} for command in commands)
    assert update_calls == []


def test_large_file_blocks_automatic_commit_and_push(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    big = git_repo / "big.bin"
    big.write_bytes(b"x" * (launcher._MAX_AUTO_COMMIT_FILE_BYTES + 1))
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher,
        "_git",
        _git_fake(local_changes="?? big.bin\n", calls=git_calls),
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    _, error = capsys.readouterr()
    commands = [command for command, _ in git_calls]
    assert "protected path: big.bin (over 5 MB)" in error
    assert not any(command[0] in {"add", "commit", "push"} for command in commands)
    assert update_calls == []


def test_push_failure_never_blocks_the_dashboard(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(
        launcher, "_git", _git_fake(counts="1\t0\n", push_ok=False)
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    _, error = capsys.readouterr()
    assert "Automatic push failed" in error
    assert update_calls == []


def test_diverged_branch_refuses_automatic_push(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher, "_git", _git_fake(counts="1\t2\n", calls=git_calls)
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    _, error = capsys.readouterr()
    commands = [command for command, _ in git_calls]
    assert "diverged" in error
    assert not any(command[0] == "push" for command in commands)
    assert update_calls == []


def test_dashboard_git_sync_is_opt_in_by_default(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.delenv("XGPT_UPDATE_CHECK", raising=False)

    def fail_git(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("_git must not be called without an explicit opt-in")

    monkeypatch.setattr(launcher, "_git", fail_git)
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    output, error = capsys.readouterr()
    assert (output, error) == ("", "")
    assert update_calls == []


@pytest.mark.parametrize("disabled", ["0", "false", "no", "off", "", "garbage"])
def test_update_check_kill_switch_skips_all_git_operations(
    monkeypatch: Any, git_repo: Path, capsys: Any, disabled: str
) -> None:
    monkeypatch.setenv("XGPT_UPDATE_CHECK", disabled)

    def fail_git(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("_git must not be called when sync is disabled")

    monkeypatch.setattr(launcher, "_git", fail_git)
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    output, error = capsys.readouterr()
    assert (output, error) == ("", "")
    assert update_calls == []


def test_git_query_failure_never_blocks_the_dashboard(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(
        launcher,
        "_git",
        lambda *_args, **_kwargs: _GitResult(stderr="git error", returncode=1),
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    _, error = capsys.readouterr()
    assert "Could not inspect the Git checkout" in error
    assert update_calls == []


def test_explicit_check_only_uses_the_shared_state_helper(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher, "_git", _git_fake(counts="0\t2\n", calls=git_calls)
    )

    assert launcher._update_dashboard(check_only=True) == 0

    output, error = capsys.readouterr()
    assert "2 new commit(s) available on origin/main." in output
    assert error == ""
    fetches = [call for call in git_calls if call[0][0] == "fetch"]
    assert fetches and fetches[0][1] == 120


def test_explicit_update_still_refuses_dirty_before_fetching(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher, "_git", _git_fake(status=" M tracked.txt\n", calls=git_calls)
    )

    assert launcher._update_dashboard() == 1

    _, error = capsys.readouterr()
    assert "refusing to overwrite user work" in error
    # Fetching is read-only; the refusal happens before any tree mutation.
    assert not any(command[:2] == ("merge", "--ff-only") for command, _ in git_calls)


def test_only_default_dashboard_command_auto_syncs(
    monkeypatch: Any, git_repo: Path
) -> None:
    syncs: list[None] = []

    def fake_sync() -> None:
        syncs.append(None)

    monkeypatch.setattr(launcher, "_auto_sync_before_dashboard", fake_sync)
    monkeypatch.setattr(launcher, "_load_settings", lambda: object())
    monkeypatch.setattr(launcher, "_run_dashboard", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(launcher, "_cmd_status", lambda _settings: 0)
    update_calls = _update_spy(monkeypatch)

    assert launcher.main([]) == 0
    assert syncs == [None]

    assert launcher.main(["status"]) == 0
    assert launcher.main(["update"]) == 0
    assert syncs == [None]
    assert len(update_calls) == 1
