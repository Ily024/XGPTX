from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_ORIGIN
from xgpt_os.database import Database
from xgpt_os.device.shell import (
    ShellService,
    bind_mission,
    classify_command,
    unbind_mission,
)
from xgpt_os.providers.router import GatewayError, GatewayResult
from xgpt_os.schemas import RiskLevel

from xgpt_os.config import Settings
from xgpt_os.core.policy import ApprovalRequired, PolicyDenied

SHELL_ACTIONS = ("termux.shell.exec", "termux.shell.classify", "termux.shell.history")


def _pair(client: TestClient) -> dict[str, str]:
    paired = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": "test-pairing-code-92"},
    )
    assert paired.status_code == 200
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}


def _wait_status(
    client: TestClient, mission_id: str, statuses: set[str], timeout: float = 5.0
) -> dict[str, Any]:
    mission: dict[str, Any] = {}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
        if mission["status"] in statuses:
            break
        time.sleep(0.05)
    return mission


class FakeToolRouter:
    """Test double for ModelRouter that replays canned GatewayResults."""

    def __init__(self, results: list[GatewayResult]):
        self.results = list(results)
        self.requests: list[Any] = []

    async def run(self, request: Any, *, on_event: Any = None, on_delta: Any = None) -> GatewayResult:
        self.requests.append(request)
        if not self.results:
            raise AssertionError("FakeToolRouter ran out of canned results")
        result = self.results.pop(0)
        if on_delta is not None and result.text:
            await on_delta(result.text)
        return result

    def aggregate_state(self) -> str:
        return "AVAILABLE"


def _tool_call_result(name: str, args: dict[str, Any], text: str = "") -> GatewayResult:
    return GatewayResult(
        text=text,
        provider_id="fake",
        model_id="fake-model",
        route_key="fake",
        tool_calls=(
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args, ensure_ascii=False),
                },
            },
        ),
    )


# --------------------------------------------------------------- classification
def test_classify_command_levels() -> None:
    assert classify_command("ls -la").value == "LOW"
    assert classify_command("cat file.txt").value == "LOW"
    assert classify_command("git status").value == "LOW"
    assert classify_command("pwd").value == "LOW"
    assert classify_command("df -h").value == "LOW"
    assert classify_command("echo hello").value == "LOW"
    assert classify_command("ls | head").value == "LOW"
    assert classify_command("ls; ls").value == "LOW"
    assert classify_command("ls > out.txt").value == "MEDIUM"
    assert classify_command("mkdir d").value == "MEDIUM"
    assert classify_command('python -c "print(1)"').value == "MEDIUM"
    assert classify_command("make").value == "MEDIUM"
    assert classify_command("rm -rf x").value == "RESTRICTED"
    assert classify_command("sudo reboot").value == "RESTRICTED"
    assert classify_command("curl http://example.com").value == "RESTRICTED"
    assert classify_command("git push origin main").value == "RESTRICTED"
    assert classify_command("chmod +x x").value == "RESTRICTED"
    assert classify_command("").value == "MEDIUM"


def test_readonly_names_cannot_write_paths_or_spawn_helpers_via_options() -> None:
    """A read-only command name plus a path/exec option is never auto-run."""

    for command in (
        "sort in.txt --output=/tmp/escape",
        "sort -o /tmp/escape in.txt",
        "sort -o/tmp/escape in.txt",
        "sort -ro /tmp/escape in.txt",
        "sort --compress-program=sh in.txt",
        "wc --files0-from=/etc/passwd",
        "du --files0-from=/etc/passwd",
        "grep -f /etc/passwd in.txt",
        "rg --pre 'sh -c id' in.txt",
        "find . -fprint /tmp/escape",
        "find . -exec sh -c id ;",
        "file -C -m /tmp/magic",
        "date -s 2020-01-01",
        "date 2020-01-01",
        "hostname evil",
        "env",
        "git branch -D main",
        "git branch --delete main",
        "git stash pop",
        "git diff --output=/tmp/escape",
        "git diff --no-index /etc/passwd /tmp/escape",
    ):
        assert classify_command(command).value != "LOW", command


def test_readonly_names_still_auto_run_with_benign_options() -> None:
    workspace = Path("/data/data/com.termux/files/home/xgpt-shell-test")
    for command in (
        "sort -u in.txt",
        "sort -k1,1 in.txt",
        "wc -l in.txt",
        "grep -n Mem /proc/meminfo",
        "find . -name '*.txt'",
        "tail -f app.log",
        "date +%Y",
        "hostname",
        "hostname -f",
        "git branch",
        "git branch -a",
        "git stash list",
        "git stash show",
        "ls | head",
    ):
        assert classify_command(command, workspace).value == "LOW", command


def test_system_status_queries_auto_run_but_private_paths_do_not(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "shell-workspace"
    workspace.mkdir()

    # The live assistant wrote this exact command for "how long has the
    # system been up and how many processes are running"; it is all
    # read-only status and must not need an approval round-trip.
    assert (
        classify_command(
            'uptime; echo "---"; ps -e | wc -l; echo "---"; cat /proc/uptime',
            workspace,
        ).value
        == "LOW"
    )
    assert classify_command("uptime", workspace).value == "LOW"
    assert classify_command("ps -e", workspace).value == "LOW"
    assert classify_command("free -m", workspace).value == "LOW"
    assert classify_command("cat /proc/meminfo | grep Mem", workspace).value == "LOW"
    assert classify_command("head -n 3 /proc/loadavg", workspace).value == "LOW"

    # Status files are allow-listed exactly; everything else outside the
    # workspace still needs a human.
    assert classify_command("cat /proc/self/environ", workspace).value == "MEDIUM"
    assert classify_command("cat /etc/passwd", workspace).value == "MEDIUM"
    assert classify_command("cat /proc/uptime /etc/passwd", workspace).value == "MEDIUM"
    # Shell escape hatches keep the whole line out of auto-run.
    assert classify_command("uptime > out.txt", workspace).value == "MEDIUM"
    assert classify_command("uptime; rm -rf x", workspace).value == "RESTRICTED"


def test_private_absolute_reads_are_not_auto_executed(tmp_path: Path) -> None:
    workspace = tmp_path / "shell-workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    credentials = home / "provider-credentials.json"
    credentials.write_text("secret", encoding="utf-8")

    assert classify_command("cat file.txt", workspace).value == "LOW"
    assert classify_command(f"cat {credentials}", workspace).value == "MEDIUM"
    assert classify_command("cat ~/.local/share/xgpt-os/provider-credentials.json", workspace).value == "MEDIUM"
    assert classify_command("cat ../provider-credentials.json", workspace).value == "MEDIUM"
    assert classify_command("find /data/data/com.termux/files/home -name '*.json'", workspace).value == "MEDIUM"
    assert classify_command(f"find {workspace} -name '*.txt'", workspace).value == "LOW"


# ------------------------------------------------------------- ShellService
def test_shell_service_runs_in_workspace_and_confines_cwd(tmp_path: Path) -> None:
    settings = Settings(environment="test", data_dir=tmp_path)
    shell = ShellService(Database(settings.database_path), settings)
    workspace = shell.workspace_path()

    result = shell.execute("pwd")
    assert result.exit_code == 0
    assert Path(result.stdout.strip()) == workspace.resolve()

    result = shell.execute("echo hello-shell")
    assert result.exit_code == 0
    assert result.stdout.strip() == "hello-shell"

    # cwd must stay inside the workspace
    with pytest.raises(ValueError):
        shell.execute("pwd", cwd="..")
    with pytest.raises(ValueError):
        shell.execute("pwd", cwd="/etc")

    sub = workspace / "sub"
    sub.mkdir()
    result = shell.execute("pwd", cwd="sub")
    assert result.exit_code == 0
    assert Path(result.stdout.strip()) == sub


def test_backgrounded_command_returns_instead_of_faking_a_timeout(tmp_path: Path) -> None:
    settings = Settings(environment="test", data_dir=tmp_path)
    shell = ShellService(Database(settings.database_path), settings)

    # The shell exits at once but `sleep` keeps the inherited pipes open. Waiting
    # for EOF would report a timeout (124) for a command that did start.
    result = shell.execute("sleep 3 &", timeout_ms=1_000)

    assert result.exit_code == 0
    assert result.backgrounded is True
    assert result.duration_ms < 1_000
    assert "timed out" not in result.stderr

    # A normal foreground command is never reported as backgrounded.
    plain = shell.execute("echo done")
    assert plain.exit_code == 0
    assert plain.backgrounded is False


def test_shell_service_times_out_long_commands(tmp_path: Path) -> None:
    settings = Settings(environment="test", data_dir=tmp_path)
    shell = ShellService(Database(settings.database_path), settings)
    result = shell.execute("sleep 5", timeout_ms=500)
    assert result.exit_code == 124
    assert "timed out" in result.stderr


def test_shell_service_cancel_stops_the_real_process(tmp_path: Path) -> None:
    settings = Settings(environment="test", data_dir=tmp_path)
    shell = ShellService(Database(settings.database_path), settings)
    holder: dict[str, Any] = {}

    def run() -> None:
        token = bind_mission("cancel-shell-test")
        try:
            holder["result"] = shell.execute("sleep 5", timeout_ms=30_000)
        finally:
            unbind_mission(token)

    thread = threading.Thread(target=run, name="cancel-shell-test", daemon=True)
    thread.start()
    time.sleep(0.2)
    assert shell.cancel_mission("cancel-shell-test") is True
    thread.join(timeout=3.0)
    assert not thread.is_alive()
    assert holder["result"].exit_code == 130
    assert "cancelled" in holder["result"].stderr


def test_shell_service_records_history(tmp_path: Path) -> None:
    settings = Settings(environment="test", data_dir=tmp_path)
    shell = ShellService(Database(settings.database_path), settings)
    result = shell.execute("echo logged-shell-command")
    shell.record("user", {"command": result.command}, result)
    history = shell.list_history(limit=10)
    assert any(
        item["command"] == "echo logged-shell-command" and item["actor"] == "user"
        for item in history
    )


def test_shell_safe_env_scrubs_provider_json_and_secret_keys(tmp_path: Path) -> None:
    import os

    settings = Settings(environment="test", data_dir=tmp_path)
    shell = ShellService(Database(settings.database_path), settings)
    os.environ["XGPT_PROVIDERS_JSON"] = '[{"id":"kilo","api_key":"gsk_FAKE123"}]'
    os.environ["OPENROUTER_API_KEY"] = "sk-or-secret"
    env = shell._safe_env(shell.workspace_path())
    assert "XGPT_PROVIDERS_JSON" not in env
    assert "OPENROUTER_API_KEY" not in env
    assert env.get("PWD")
    # The scrubbed secret must not leak through `env` either.
    result = shell.execute("env | grep -c XGPT_PROVIDERS_JSON || true")
    assert result.exit_code == 0
    assert result.stdout.strip() == "0"
    os.environ.pop("XGPT_PROVIDERS_JSON", None)
    os.environ.pop("OPENROUTER_API_KEY", None)


def test_shell_actions_registered_when_enabled(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    for action_id in SHELL_ACTIONS:
        assert action_id in gateway.actions, action_id
    assert app.state.shell_service is not None


def test_shell_actions_not_registered_when_disabled(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": False})
    assert not any(action.startswith("termux.shell.") for action in app.state.execution_gateway.actions)
    assert not app.state.settings.enable_shell_exec


def test_shell_exec_runs_readonly_commands_immediately(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    result = gateway.execute("termux.shell.exec", {"command": "echo hello-shell"}, actor="user")
    assert result["exit_code"] == 0
    assert "hello-shell" in result["stdout"]


def test_shell_exec_requires_approval_for_writes(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    with pytest.raises(ApprovalRequired):
        gateway.execute("termux.shell.exec", {"command": "ls > out.txt"}, actor="user")


def test_shell_approval_is_single_use(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    params = {"command": "ls > out.txt", "cwd": None, "timeout_ms": 8000}
    with pytest.raises(ApprovalRequired) as pending:
        gateway.execute("termux.shell.exec", {"command": "ls > out.txt"}, actor="user")
    assert gateway.approvals.approve(
        pending.value.approval_id, "termux.shell.exec", params, actor="user"
    )
    executed = gateway.execute(
        "termux.shell.exec", params, actor="user", approval_id=pending.value.approval_id
    )
    assert executed["exit_code"] == 0
    # Replaying the consumed approval must be denied.
    with pytest.raises(PolicyDenied):
        gateway.execute(
            "termux.shell.exec", params, actor="user", approval_id=pending.value.approval_id
        )


def test_shell_exec_denies_restricted_commands(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    with pytest.raises(PolicyDenied):
        gateway.execute("termux.shell.exec", {"command": "rm -rf x"}, actor="user")


def test_shell_classify_and_history_actions(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    classification = gateway.execute(
        "termux.shell.classify", {"command": "ls -la"}, actor="user"
    )
    assert classification["risk"] == RiskLevel.LOW.value
    history = gateway.execute("termux.shell.history", {}, actor="user")
    assert "items" in history


def test_system_status_reports_shell_exec_state(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    with TestClient(app) as client:
        headers = _pair(client)
        system = client.get("/api/v1/system", headers=headers).json()
        assert system["execution_gateway"]["shell_exec"]["enabled"] is True
        assert system["execution_gateway"]["shell_exec"]["workspace"]
        actions = {item["id"] for item in client.get("/api/v1/actions", headers=headers).json()["actions"]}
        assert set(SHELL_ACTIONS) <= actions


# ------------------------------------------------------------------- missions
def test_mission_executes_readonly_shell_tool_and_persists_tool_message(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    fake = FakeToolRouter(
        [
            _tool_call_result("termux.shell.exec", {"command": "echo hello-tool"}),
            GatewayResult(
                text="دستور اجرا شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    app.state.mission_manager.router = fake
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "یک دستور اجرا کن"}
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]
        mission = _wait_status(client, mission_id, {"completed", "failed"})
        assert mission["status"] == "completed", mission
        messages = client.get(f"/api/v1/missions/{mission_id}/messages", headers=headers).json()["messages"]
        assert "tool" in [message["role"] for message in messages]
        assert any(
            message["role"] == "tool" and "hello-tool" in message["content"]
            for message in messages
        )
        history = client.get("/api/v1/shell/history", headers=headers).json()["items"]
        assert any(
            item["command"] == "echo hello-tool" and item["actor"] == "model"
            for item in history
        )


def test_mission_waits_for_approval_on_write_command_and_continues(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    fake = FakeToolRouter(
        [
            _tool_call_result("termux.shell.exec", {"command": "ls > out.txt"}),
            GatewayResult(
                text="دستور اجرا شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    app.state.mission_manager.router = fake
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "یک فایل بساز"}
        )
        mission_id = created.json()["mission"]["id"]
        mission = _wait_status(
            client, mission_id, {"awaiting_review", "completed", "failed"}
        )
        assert mission["status"] == "awaiting_review", mission
        approved = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool", headers=headers
        )
        assert approved.status_code == 200, approved.text
        mission = _wait_status(client, mission_id, {"completed", "failed"})
        assert mission["status"] == "completed", mission
        messages = client.get(f"/api/v1/missions/{mission_id}/messages", headers=headers).json()["messages"]
        assert any(
            message["role"] == "tool" and "ls > out.txt" in message["content"]
            for message in messages
        )


def test_model_cannot_escape_workspace_through_a_readonly_option(
    app_factory: Any, tmp_path: Path
) -> None:
    """`sort --output=<outside>` must wait for approval, never auto-run."""

    escape = tmp_path / "escape.txt"
    app = app_factory(settings={"enable_shell_exec": True})
    app.state.mission_manager.router = FakeToolRouter(
        [
            _tool_call_result(
                "termux.shell.exec",
                {"command": f"sort /dev/null --output={escape}"},
            ),
            GatewayResult(
                text="done",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "یک دستور اجرا کن"}
        )
        mission_id = created.json()["mission"]["id"]
        mission = _wait_status(
            client, mission_id, {"awaiting_review", "completed", "failed"}
        )
        assert mission["status"] == "awaiting_review", mission
        # No approval given, so the workspace-confinement bypass must not run.
        assert not escape.exists()


def test_nonzero_shell_exit_cannot_complete_mission(app_factory: Any) -> None:
    """A real exit status of 7 must be mission failure, not a model prose success."""

    app = app_factory(settings={"enable_shell_exec": True})
    app.state.mission_manager.router = FakeToolRouter(
        [
            _tool_call_result(
                "termux.shell.exec",
                {"command": "python -c \"raise SystemExit(7)\""},
            ),
            GatewayResult(
                text="done",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "run a shell command"}
        )
        mission_id = created.json()["mission"]["id"]
        mission = _wait_status(
            client, mission_id, {"awaiting_review", "completed", "failed"}
        )
        assert mission["status"] == "awaiting_review", mission
        approved = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool", headers=headers
        )
        assert approved.status_code == 200, approved.text
        mission = _wait_status(client, mission_id, {"completed", "failed"})
        assert mission["status"] == "failed", mission
        assert "7" in str(mission["failure_reason"])
        events = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        ).json()["events"]
        assert any(event["event_type"] == "tool_execution_failed" for event in events)
        assert not any(event["event_type"] == "mission_completed" for event in events)


def test_provider_failure_after_successful_tool_uses_tool_evidence(
    app_factory: Any,
) -> None:
    """A failing final provider call must not discard a real executed result."""

    class FailsAfterTool:
        def __init__(self) -> None:
            self.calls = 0

        async def run(self, request: Any, *, on_event: Any = None, on_delta: Any = None) -> Any:
            self.calls += 1
            if self.calls == 1:
                return _tool_call_result(
                    "termux.shell.exec", {"command": "echo evidence-ok"}
                )
            raise GatewayError("provider unavailable", kind="exhausted")

        def aggregate_state(self) -> str:
            return "AVAILABLE"

    app = app_factory(settings={"enable_shell_exec": True})
    app.state.mission_manager.router = FailsAfterTool()
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "run a shell command"}
        )
        mission_id = created.json()["mission"]["id"]
        mission = _wait_status(client, mission_id, {"completed", "failed"})
        assert mission["status"] == "completed", (
            mission["status"],
            mission.get("failure_reason"),
        )
        contents = [
            item["content"]
            for item in app.state.database.list_messages(mission_id)
            if item["role"] == "assistant"
        ]
        assert any("evidence-ok" in item for item in contents)
        events = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        ).json()["events"]
        assert any(
            event["event_type"] == "mission_finalized_from_tool_evidence"
            for event in events
        )


def test_mission_cancel_terminates_running_shell(app_factory: Any) -> None:
    """Cancellation must stop the live process, not only change a database label."""

    app = app_factory(settings={"enable_shell_exec": True})
    app.state.mission_manager.router = FakeToolRouter(
        [
            _tool_call_result(
                "termux.shell.exec", {"command": "sleep 5", "timeout_ms": 30_000}
            ),
            GatewayResult(
                text="done",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "run a shell command"}
        )
        mission_id = created.json()["mission"]["id"]
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            events = client.get(
                f"/api/v1/missions/{mission_id}/event-history", headers=headers
            ).json()["events"]
            if any(event["event_type"] == "tool_call" for event in events):
                break
            time.sleep(0.05)
        else:
            raise AssertionError("tool_call event never appeared")
        # The tool_call event is emitted before the worker binds the process;
        # give the real subprocess a moment to register for cancellation.
        time.sleep(0.5)
        cancelled = client.post(
            f"/api/v1/missions/{mission_id}/cancel", headers=headers
        )
        assert cancelled.status_code == 200, cancelled.text
        mission = _wait_status(client, mission_id, {"cancelled", "failed"})
        assert mission["status"] == "cancelled", mission
        history = client.get("/api/v1/shell/history", headers=headers).json()["items"]
        assert any(
            item["command"] == "sleep 5" and item["exit_code"] == 130
            for item in history
        )
