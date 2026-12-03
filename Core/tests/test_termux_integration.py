from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os import launcher
from xgpt_os.device.termux import TermuxAPIAdapter

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
INSTALLER_PATH = REPOSITORY_ROOT / "Installer.py"


def load_installer_module() -> ModuleType:
    module = ModuleType("xgpt_installer_self_heal_test")
    module.__file__ = str(INSTALLER_PATH)
    source = INSTALLER_PATH.read_text(encoding="utf-8")
    exec(compile(source, str(INSTALLER_PATH), "exec"), module.__dict__)
    return module


def test_self_healing_posix_launcher_falls_back_when_configured_venv_missing(
    tmp_path: Path,
) -> None:
    """Reproduces the exact Termux bug (`.../Core/.venv/bin/python: not found`)
    and verifies the new self-healing launcher resolves an alternate checkout
    instead of crashing with `exec: not found`.
    """
    sh = shutil.which("sh")
    assert sh is not None

    installer = load_installer_module()

    # Fake a working checkout at ~/XGPT-checkout while the old launcher pointed to ~/XGPT
    fake_home = tmp_path / "home"
    old_repo = fake_home / "XGPT"
    moved_repo = fake_home / "XGPT-checkout"
    (moved_repo / "Core" / "xgpt_os").mkdir(parents=True)
    (moved_repo / "Installer.py").write_text("# stub\n", encoding="utf-8")

    # Put a fake working venv python in moved_repo
    venv_bin = moved_repo / "Core" / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    fake_py = venv_bin / "python"
    fake_py.write_text(
        '#!/bin/sh\nif [ "$1" = "-c" ]; then exit 0; fi\nprintf "SELF_HEALED:%s" "$*"\n',
        encoding="utf-8",
    )
    fake_py.chmod(0o755)

    script_text = installer._build_posix_launcher_script(
        command="Xgpt",
        marker="# XGPT user launcher (Xgpt) managed by Installer.py",
        python=old_repo / "Core" / ".venv" / "bin" / "python",  # DOES NOT EXIST!
        core=old_repo / "Core",
        repo_root=old_repo,
        launcher_arg="",
    )
    launcher_bin = tmp_path / "bin" / "Xgpt"
    launcher_bin.parent.mkdir(parents=True)
    launcher_bin.write_text(script_text, encoding="utf-8")
    launcher_bin.chmod(0o755)

    res = subprocess.run(
        [sh, str(launcher_bin), "dashboard", "--no-browser"],
        env={"HOME": str(fake_home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "SELF_HEALED:-m xgpt_os.launcher dashboard --no-browser" in res.stdout


def test_self_healing_launcher_auto_repairs_deleted_venv_on_the_fly(
    tmp_path: Path,
) -> None:
    """Simulates a user running `rm -rf Core/.venv` or upgrading Termux Python,
    then typing `Xgpt` — verifies Layer 4 auto-runs Installer.py --repair and succeeds!
    """
    sh = shutil.which("sh")
    assert sh is not None
    installer = load_installer_module()

    fake_home = tmp_path / "home"
    repo = fake_home / "XGPT"
    (repo / "Core" / "xgpt_os").mkdir(parents=True)

    # Stub Installer.py that recreates .venv/bin/python when called with --repair
    stub_installer = repo / "Installer.py"
    stub_installer.write_text(
        "import pathlib, sys\n"
        "assert '--repair' in sys.argv\n"
        "v = pathlib.Path(__file__).parent / 'Core' / '.venv' / 'bin'\n"
        "v.mkdir(parents=True, exist_ok=True)\n"
        "p = v / 'python'\n"
        "p.write_text('#!/bin/sh\\nif [ \"$1\" = \"-c\" ]; then exit 0; fi\\n"
        "printf \"REBUILT_OK:%s\" \"$*\"\\n')\n"
        "p.chmod(0o755)\n",
        encoding="utf-8",
    )

    script_text = installer._build_posix_launcher_script(
        command="Xgpt",
        marker="# XGPT user launcher (Xgpt) managed by Installer.py",
        python=repo / "Core" / ".venv" / "bin" / "python",  # Missing initially!
        core=repo / "Core",
        repo_root=repo,
        launcher_arg="",
    )
    launcher_bin = tmp_path / "usr" / "bin" / "Xgpt"
    launcher_bin.parent.mkdir(parents=True)
    launcher_bin.write_text(script_text, encoding="utf-8")
    launcher_bin.chmod(0o755)

    res = subprocess.run(
        [sh, str(launcher_bin), "status"],
        env={"HOME": str(fake_home), "PATH": "/usr/local/bin:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "REBUILT_OK:-m xgpt_os.launcher status" in res.stdout


def test_bootstrap_termux_rejects_unsafe_xgpt_home_pointing_to_home_dir(
    tmp_path: Path,
) -> None:
    """Reproduces the exact bug:
      `Preparing unified repository at /data/data/com.termux/files/home`
      `fatal: destination path '/data/data/com.termux/files/home' already exists`
    when XGPT_HOME=$HOME was set in Termux, and verifies resolve_safe_dest()
    refuses $HOME / `/` / `.` and safely routes to $HOME/XGPT instead!
    """
    bash = shutil.which("bash")
    assert bash is not None
    script = REPOSITORY_ROOT / "Core" / "scripts" / "bootstrap-termux.sh"

    fake_home = tmp_path / "termux_home"
    fake_home.mkdir(parents=True)

    # Extract resolve_safe_dest behavior by sourcing the function or running --help / dry check
    probe = (
        f"HOME={shlex.quote(str(fake_home))}; "
        "XGPT_HOME=\"$HOME\"; CUSTOM_DEST=''; SCRIPT_REPO_ROOT=''; "
        "warn() { printf 'WARN:%s\\n' \"$1\" >&2; }; "
        "eval \"$(sed -n '/^resolve_safe_dest()/,/^}/p' "
        f"{shlex.quote(str(script))})\"; "
        "printf 'DEST=%s\\n' \"$(resolve_safe_dest)\""
    )
    res = subprocess.run(
        [bash, "-c", probe],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "WARN:Ignoring unsafe XGPT_HOME=" in res.stderr
    assert f"DEST={fake_home}/XGPT" in res.stdout


def test_termux_runtime_deps_install_pydantic_v1_before_fastapi_and_opencode_script_works(
    tmp_path: Path,
) -> None:
    """Guarantees Termux Python 3.14 never triggers `pydantic-core` / `maturin` Rust build!"""
    installer = load_installer_module()
    deps: list[str] = installer.TERMUX_RUNTIME_DEPS
    pydantic_idx = next(i for i, d in enumerate(deps) if d.startswith("pydantic"))
    fastapi_idx = next(i for i, d in enumerate(deps) if d.startswith("fastapi"))
    assert pydantic_idx < fastapi_idx, "pydantic<2 MUST be installed before fastapi<0.115!"

    bash = shutil.which("bash")
    assert bash is not None
    oc_script = REPOSITORY_ROOT / "Core" / "scripts" / "install-opencode-termux.sh"
    assert oc_script.is_file()
    syntax = subprocess.run(
        [bash, "-n", str(oc_script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax.returncode == 0, syntax.stderr

    # The dry-run resolver normally asks the GitHub API for the latest .deb,
    # which made this unit test flaky under load. Stub only that resolver so
    # the real shell control flow is still executed and its output asserted.
    fake_bin = tmp_path / "stub-bin"
    fake_bin.mkdir()
    fake_python = fake_bin / "python3"
    preview = "https://example.invalid/opencode_2.99.0_aarch64.deb"
    fake_python.write_text(
        '#!/bin/sh\ncat >/dev/null\nprintf "%s\\n" '
        + repr(preview).replace("'", '"')
        + "\n",
        encoding="utf-8",
    )
    fake_python.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}{os.pathsep}{env.get('PATH', '')}"

    dry = subprocess.run(
        [bash, str(oc_script), "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "OpenCode V2" in dry.stdout
    assert preview in dry.stdout, "dry-run must exercise the resolver branch"


def test_termux_wifi_volume_and_tts_probes_validate_outputs(
    monkeypatch: Any, tmp_path: Path
) -> None:
    prefix = tmp_path / "termux"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True)

    wifi_cmd = bin_dir / "termux-wifi-connectioninfo"
    wifi_cmd.write_text(
        '#!/bin/sh\nprintf \'%s\' \'{"supplicant_state":"COMPLETED","ssid":"HomeNet",'
        '"ip":"192.168.1.42","link_speed_mbps":300,"rssi":-52}\'\n',
        encoding="utf-8",
    )
    wifi_cmd.chmod(0o700)

    vol_cmd = bin_dir / "termux-volume"
    vol_cmd.write_text(
        '#!/bin/sh\nprintf \'%s\' \'[{"stream":"music","volume":10,"max_volume":15}]\'\n',
        encoding="utf-8",
    )
    vol_cmd.chmod(0o700)

    tts_cmd = bin_dir / "termux-tts-engines"
    tts_cmd.write_text(
        "#!/bin/sh\n"
        'printf \'%s\' \'[{"name":"com.google.android.tts",'
        '"label":"Google TTS","default":true}]\'\n',
        encoding="utf-8",
    )
    tts_cmd.chmod(0o700)

    tel_cmd = bin_dir / "termux-telephony-deviceinfo"
    tel_cmd.write_text(
        '#!/bin/sh\nprintf \'%s\' \'{"device_id":"SECRET_IMEI_12345","phone_type":"GSM",'
        '"network_operator_name":"Irancell","network_type":"LTE","sim_state":"READY"}\'\n',
        encoding="utf-8",
    )
    tel_cmd.chmod(0o700)

    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setenv("PATH", str(bin_dir))

    adapter = TermuxAPIAdapter()
    wifi = adapter.probe_wifi()
    assert wifi.successful is True
    assert wifi.detail is not None
    assert wifi.detail["ssid"] == "HomeNet"
    assert wifi.detail["ip"] == "192.168.1.42"

    vol = adapter.probe_volume()
    assert vol.successful is True
    assert vol.detail == {"streams": [{"stream": "music", "volume": 10, "max_volume": 15}]}

    tts = adapter.probe_tts()
    assert tts.successful is True
    assert tts.detail is not None
    assert tts.detail["engine_count"] == 1

    tel = adapter.probe_telephony()
    assert tel.successful is True
    assert tel.detail is not None
    assert "SECRET_IMEI_12345" not in str(tel.detail)
    assert tel.detail["network_operator_name"] == "Irancell"


def test_opt_in_termux_actions_enforce_policy_and_single_use_approvals(
    app_factory: Any, monkeypatch: Any, tmp_path: Path
) -> None:
    prefix = tmp_path / "termux"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True)

    toast_bin = bin_dir / "termux-toast"
    toast_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    toast_bin.chmod(0o700)

    notify_bin = bin_dir / "termux-notification"
    notify_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    notify_bin.chmod(0o700)

    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setenv("PATH", str(bin_dir))

    app = app_factory(settings={"enable_termux_actions": True})
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert paired.status_code == 200
        csrf = client.cookies.get("xgpt_csrf")
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}

        listed = client.get("/api/v1/actions")
        assert listed.status_code == 200
        assert listed.json()["enabled"] is True
        action_ids = {item["id"] for item in listed.json()["actions"]}
        assert "termux.toast" in action_ids
        assert "termux.notification" in action_ids

        # LOW risk executes immediately for authenticated user
        toast_res = client.post(
            "/api/v1/actions/termux.toast/execute",
            headers=headers,
            json={"params": {"message": "سلام ترموکس", "short": True}},
        )
        assert toast_res.status_code == 200
        assert toast_res.json()["status"] == "executed"

        # MEDIUM risk requires explicit single-use approval
        params = {
            "title": "XGPT",
            "content": "تست اعلان",
            "notification_id": "test-1",
            "priority": "default",
        }
        pending = client.post(
            "/api/v1/actions/termux.notification/execute",
            headers=headers,
            json={"params": params},
        )
        assert pending.status_code == 200
        assert pending.json()["status"] == "approval_required"
        approval_id = pending.json()["approval_id"]

        approved = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=headers,
            json={"action_id": "termux.notification", "params": params},
        )
        assert approved.status_code == 200

        executed = client.post(
            "/api/v1/actions/termux.notification/execute",
            headers=headers,
            json={"params": params, "approval_id": approval_id},
        )
        assert executed.status_code == 200
        assert executed.json()["status"] == "executed"

        # Replaying the same approval_id is denied
        replay = client.post(
            "/api/v1/actions/termux.notification/execute",
            headers=headers,
            json={"params": params, "approval_id": approval_id},
        )
        assert replay.status_code == 403


def test_launcher_termux_shortcuts_and_provider_preset_commands(
    monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PREFIX", str(tmp_path / "usr"))
    assert launcher.main(["termux", "setup-all"]) == 0
    assert (tmp_path / ".shortcuts" / "XGPT-Dashboard.sh").is_file()
    assert (tmp_path / ".shortcuts" / "XGPT-Stop.sh").is_file()
    assert (tmp_path / ".termux" / "boot" / "start-xgpt.sh").is_file()
    assert (tmp_path / ".termux" / "termux.properties").is_file()
    assert (tmp_path / ".config" / "xgpt" / "runit-service" / "xgpt" / "run").is_file()
    assert "alias xg=" in (tmp_path / ".bashrc").read_text(encoding="utf-8")

    fake_core = tmp_path / "Core"
    fake_core.mkdir()
    monkeypatch.setattr(launcher, "CORE", fake_core)
    assert launcher.main(["provider", "ollama", "--model", "qwen2.5:1.5b"]) == 0
    env_content = (fake_core / ".env").read_text(encoding="utf-8")
    assert "qwen2.5:1.5b" in env_content


def test_launcher_verify_command_runs_cryptographic_and_smoke_proof(capsys: Any) -> None:
    assert launcher.main(["verify"]) == 0
    output = capsys.readouterr().out
    assert "XGPT OS — CRYPTOGRAPHIC & RUNTIME PROOF" in output
    assert "0.3.0" in output
    assert "PASSED (100%)" in output

