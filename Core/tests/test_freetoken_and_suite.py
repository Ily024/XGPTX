from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
from fastapi.testclient import TestClient

from xgpt_os import launcher
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.termux import TermuxAPIAdapter
from xgpt_os.providers.freetoken_pool import (
    FreeTokenState,
    create_freetoken_app,
    detect_provider_from_key,
    sync_opencode_config,
    sync_xgpt_env_with_freetoken,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
OPENCODE_SCRIPT = REPOSITORY_ROOT / "Core" / "scripts" / "install-opencode-termux.sh"
TERMUX_BOOTSTRAP = REPOSITORY_ROOT / "Core" / "scripts" / "bootstrap-termux.sh"
INSTALLER_PATH = REPOSITORY_ROOT / "Installer.py"


def _load_installer() -> ModuleType:
    module = ModuleType("xgpt_installer_freetoken_test")
    module.__file__ = str(INSTALLER_PATH)
    source = INSTALLER_PATH.read_text(encoding="utf-8")
    exec(compile(source, str(INSTALLER_PATH), "exec"), module.__dict__)
    return module


def test_freetoken_key_prefix_detection() -> None:
    assert detect_provider_from_key("gsk_abcdef1234567890") == "groq"
    assert detect_provider_from_key("sk-or-v1-xyz") == "openrouter"
    assert detect_provider_from_key("nvapi-test-key") == "nvidia"
    assert detect_provider_from_key("AIzaSyTestKey") == "gemini"
    assert detect_provider_from_key("ghp_12345") == "github"
    assert detect_provider_from_key("unknown-token") is None


def test_freetoken_openai_and_anthropic_gateway_with_failover(tmp_path: Path) -> None:
    state_file = tmp_path / "freetoken.json"
    state = FreeTokenState.load(state_file)
    state.keys["groq"] = "gsk_unit_test_key"
    state.save(state_file)

    calls: list[str] = []

    async def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "groq.com" in url:
            # Simulate rate-limit on primary provider to verify automatic failover
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-ft-test",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Failover reply OK!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
            },
        )

    ft_app = create_freetoken_app(state, transport=httpx.MockTransport(mock_handler))
    headers = {"Authorization": f"Bearer {state.local_token}"}

    with TestClient(ft_app) as ft_client:
        health = ft_client.get("/health")
        assert health.status_code == 200
        assert health.json()["service"] == "freetoken"
        assert "groq" in health.json()["connected_providers"]

        unauth = ft_client.get("/v1/models")
        assert unauth.status_code == 401

        models = ft_client.get("/v1/models", headers=headers)
        assert models.status_code == 200
        ids = {m["id"] for m in models.json()["data"]}
        assert {"auto-smart", "auto-fast", "auto-code"}.issubset(ids)

        chat = ft_client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "auto-smart",
                "messages": [{"role": "user", "content": "Hello FreeToken"}],
            },
        )
        assert chat.status_code == 200, chat.text
        body = chat.json()
        assert body["choices"][0]["message"]["content"] == "Failover reply OK!"
        assert len(calls) >= 2  # Primary Groq 429 -> automatic failover!

        # Verify Anthropic `/v1/messages` compatibility for Claude Code / OpenCode
        anth = ft_client.post(
            "/v1/messages",
            headers={"x-api-key": state.local_token},
            json={
                "model": "auto-code",
                "system": "You are concise.",
                "messages": [{"role": "user", "content": "Write 1+1"}],
            },
        )
        assert anth.status_code == 200, anth.text
        anth_body = anth.json()
        assert anth_body["type"] == "message"
        assert anth_body["content"][0]["text"] == "Failover reply OK!"


def test_sync_opencode_and_xgpt_env_unified_bridge(monkeypatch: Any, tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_cfg = tmp_path / "xgpt_cfg"
    fake_core = tmp_path / "Core"
    fake_home.mkdir()
    fake_cfg.mkdir()
    fake_core.mkdir()

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XGPT_CONFIG_DIR", str(fake_cfg))

    state = FreeTokenState.load(fake_cfg / "freetoken.json")
    oc_file = sync_opencode_config(state)
    assert oc_file == fake_home / ".config" / "opencode" / "opencode.json"
    oc_data = json.loads(oc_file.read_text(encoding="utf-8"))
    assert oc_data["model"] == "freetoken/auto-smart"
    assert oc_data["providers"]["freetoken"]["settings"]["baseURL"] == state.base_url

    env_file = sync_xgpt_env_with_freetoken(fake_core, state)
    shared_env = fake_cfg / "shared.env"
    assert env_file.is_file()
    assert shared_env.is_file()
    for target in (env_file, shared_env):
        text = target.read_text(encoding="utf-8")
        assert f"FREETOKEN_API_KEY={state.local_token}" in text
        assert "freetoken-pool" in text


def test_installer_installs_freetoken_launcher(monkeypatch: Any, tmp_path: Path) -> None:
    installer = _load_installer()
    python = tmp_path / "venv_python"
    python.write_text("stub", encoding="utf-8")
    monkeypatch.setattr(installer, "_python_in_venv", lambda: python)

    ft_cmd = installer._install_user_command(
        tmp_path / "bin",
        command="freetoken",
        module_name="xgpt_os.providers.freetoken_pool",
    )
    assert "xgpt_os.providers.freetoken_pool" in ft_cmd.read_text(encoding="utf-8")


def test_shizuku_rish_and_ai_suite_probes(monkeypatch: Any, tmp_path: Path) -> None:
    adapter = TermuxAPIAdapter()

    # Outside Termux -> native companion message preserved
    monkeypatch.setattr(
        TermuxAPIAdapter, "termux_environment_detected", staticmethod(lambda: False)
    )
    res_outside = adapter.probe_shizuku_termux()
    assert res_outside.state == "DISCONNECTED"
    assert res_outside.failure_reason is not None
    assert "native companion" in res_outside.failure_reason

    # Inside Termux with active Shizuku rish shell (uid=2000)
    monkeypatch.setattr(TermuxAPIAdapter, "termux_environment_detected", staticmethod(lambda: True))
    fake_rish = tmp_path / "rish"
    fake_rish.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(adapter, "_resolve_termux_binary", lambda _b: (str(fake_rish), None))
    monkeypatch.setattr(
        adapter,
        "_run_fixed",
        lambda *_a, **_kw: (
            subprocess.CompletedProcess(
                args=["rish", "-c", "id"],
                returncode=0,
                stdout="uid=2000(shell) gid=2000(shell)\n",
                stderr="",
            ),
            None,
        ),
    )
    res_active = adapter.probe_shizuku_termux()
    assert res_active.state == "AVAILABLE"
    assert res_active.detail is not None
    assert res_active.detail["uid"] == 2000

    # AI Suite probe detects FreeToken / OpenCode
    monkeypatch.setenv("XGPT_CONFIG_DIR", str(tmp_path / "ft_cfg"))
    monkeypatch.setattr(
        "shutil.which",
        lambda name: f"/usr/local/bin/{name}" if name in {"opencode", "freetoken"} else None,
    )
    monkeypatch.setattr(
        "subprocess.run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            args=["opencode", "--version"], returncode=0, stdout="2.2.5\n", stderr=""
        ),
    )
    monkeypatch.setattr(
        "xgpt_os.providers.freetoken_pool.probe_freetoken_health",
        lambda *_a, **_kw: {"service": "freetoken", "status": "ok"},
    )
    suite_res = adapter.probe_ai_suite()
    assert suite_res.state == "AVAILABLE"
    assert suite_res.detail is not None
    assert suite_res.detail["opencode_version"] == "2.2.5"


def test_suite_status_and_preset_api_endpoints(
    client: Any, authenticated: Any, monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("XGPT_CONFIG_DIR", str(tmp_path / "cfg"))
    headers = authenticated()

    status_resp = client.get("/api/v1/suite/status", headers=headers)
    assert status_resp.status_code == 200, status_resp.text
    payload = status_resp.json()
    assert "opencode" in payload
    assert "freetoken" in payload
    assert "auto-smart" in payload["freetoken"]["virtual_models"]

    preset_resp = client.post(
        "/api/v1/models/preset",
        headers=headers,
        json={"preset": "freetoken", "model": "auto-smart"},
    )
    assert preset_resp.status_code == 200, preset_resp.text
    models = preset_resp.json()["models"]
    assert any(m["id"] == "freetoken-pool" for m in models)


def test_preview_e2b_host_allowed_only_in_dev_preview_mode(app_factory: Any) -> None:
    dev_app = app_factory(settings={"environment": "development", "allow_preview_origin": True})
    with TestClient(dev_app) as dev_client:
        ok = dev_client.get(
            "/api/v1/health",
            headers={"Host": "41813-sandbox123.e2b.app"},
        )
        assert ok.status_code == 200

    prod_app = app_factory(settings={"environment": "production", "allow_preview_origin": False})
    with TestClient(prod_app) as prod_client:
        blocked = prod_client.get(
            "/api/v1/health",
            headers={"Host": "41813-sandbox123.e2b.app"},
        )
        assert blocked.status_code in {400, 421}


def test_termux_scripts_have_valid_bash_syntax_and_opencode_dry_run() -> None:
    bash = shutil.which("bash")
    assert bash is not None
    for script in (OPENCODE_SCRIPT, TERMUX_BOOTSTRAP):
        syntax = subprocess.run(
            [bash, "-n", str(script)],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert syntax.returncode == 0, f"{script.name}: {syntax.stderr}"

    help_res = subprocess.run(
        [bash, str(OPENCODE_SCRIPT), "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert help_res.returncode == 0
    assert "--dry-run" in help_res.stdout


def test_launcher_exposes_tui_opencode_and_freetoken_commands(
    monkeypatch: Any, capsys: Any
) -> None:
    help_rc = 0
    try:
        launcher.main(["--help"])
    except SystemExit as exc:
        help_rc = int(exc.code or 0)
    assert help_rc == 0
    out = capsys.readouterr().out
    assert "tui" in out
    assert "opencode" in out
    assert "freetoken" in out


def test_capability_registry_includes_termux_ai_suite(app: Any) -> None:
    reg: CapabilityRegistry = app.state.capability_registry
    ids = {item["id"] for item in reg.list()}
    assert "termux.ai_suite" in ids
