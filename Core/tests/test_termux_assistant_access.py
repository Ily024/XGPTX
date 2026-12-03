"""The assistant must handle Termux device requests itself, safely.

Covers the three layers that make "tell me my battery in Persian, without
opening Termux" work end to end:
  1. risk classification of termux-* commands (auto vs approval),
  2. the model-facing tool schema guiding the model to real commands,
  3. the system prompt carrying the real on-device command inventory.
"""

from __future__ import annotations

from xgpt_os.core.missions import (
    SHELL_TOOLS,
    _system_message,
    installed_termux_commands,
)
from xgpt_os.device.shell import classify_command


def test_read_only_termux_queries_auto_run_but_state_changes_do_not() -> None:
    # Device questions the assistant may answer without an approval round-trip.
    assert classify_command("termux-battery-status").value == "LOW"
    assert classify_command("termux-wifi-connectioninfo").value == "LOW"
    assert classify_command("termux-telephony-cellinfo").value == "LOW"
    assert classify_command("termux-sensor -n 1").value == "LOW"
    assert classify_command("termux-battery-status | grep level").value == "LOW"

    # Device state changes and privacy reads stay behind user approval.
    assert classify_command("termux-toast hello").value == "MEDIUM"
    assert classify_command("termux-vibrate 500").value == "MEDIUM"
    assert classify_command("termux-notification -t x -c y").value == "MEDIUM"
    assert classify_command("termux-clipboard-get").value == "MEDIUM"
    assert classify_command("termux-location").value == "MEDIUM"
    assert classify_command("termux-contact-list").value == "MEDIUM"

    # Shell escape hatches still defeat auto-run even for a safe binary.
    assert classify_command("termux-battery-status > out.json").value == "MEDIUM"
    assert classify_command("termux-battery-status; rm -rf x").value == "RESTRICTED"


def test_shell_tool_schema_guides_the_model_to_installed_termux_commands() -> None:
    shell_tool = next(
        tool for tool in SHELL_TOOLS if tool["function"]["name"] == "termux.shell.exec"
    )
    description = shell_tool["function"]["description"]
    assert "termux-battery-status" in description
    assert "termux-toast" in description
    assert "command -v" in description
    # The example parameter teaches a device query, not just workspace files.
    assert "termux-battery-status" in shell_tool["function"]["parameters"][
        "properties"
    ]["command"]["description"]


def test_system_prompt_carries_the_real_termux_inventory(monkeypatch) -> None:
    import xgpt_os.core.missions as missions

    monkeypatch.setattr(
        missions,
        "installed_termux_commands",
        lambda ttl_seconds=300.0: ["termux-battery-status", "termux-toast"],
    )
    system = _system_message("fa", [], None)
    assert "termux-battery-status" in system
    assert "termux-toast" in system
    assert "termux.shell.exec" in system
    # Approval boundary is stated to the model in the same breath.
    assert "require user approval" in system

    # Non-Termux host: no promise of commands that do not exist.
    monkeypatch.setattr(
        missions, "installed_termux_commands", lambda ttl_seconds=300.0: []
    )
    assert "Termux:API commands installed" not in _system_message("fa", [], None)


def test_installed_termux_commands_detects_presence_and_caches(monkeypatch) -> None:
    import xgpt_os.core.missions as missions

    original_cache = missions._termux_inventory_cache
    monkeypatch.setattr(
        missions.shutil,
        "which",
        lambda name: f"/data/data/com.termux/files/usr/bin/{name}"
        if name == "termux-battery-status"
        else None,
    )
    try:
        missions._termux_inventory_cache = None
        assert installed_termux_commands() == ["termux-battery-status"]

        def _must_not_rescan(_name: str) -> str:
            raise AssertionError("inventory must come from the cache")

        monkeypatch.setattr(missions.shutil, "which", _must_not_rescan)
        assert installed_termux_commands() == ["termux-battery-status"]
    finally:
        missions._termux_inventory_cache = original_cache
