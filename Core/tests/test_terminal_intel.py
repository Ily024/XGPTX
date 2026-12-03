from __future__ import annotations

from pathlib import Path

import pytest

from xgpt_os.device.terminal_intel import MARKER_END, MARKER_START, PROFILES, TerminalIntelligence


@pytest.fixture
def fake_zsh(tmp_path: Path) -> Path:
    path = tmp_path / "bin" / "zsh"
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def verifying_zsh(tmp_path: Path) -> Path:
    path = tmp_path / "bin" / "verifying-zsh"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-n" ]; then exit 0; fi\n'
        'if [ "$1" = "-i" ]; then\n'
        "  printf '%s\\n' 'XGPT_PROMPT=$(/usr/bin/starship prompt --status=0)'\n"
        "  printf '%s\\n' 'XGPT_STARSHIP_PRECMD=1'\n"
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def test_audit_reads_real_home_and_reports_state(tmp_path: Path, fake_zsh: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".zshrc").write_text("export TEST=1\n", encoding="utf-8")
    terminal = TerminalIntelligence(tmp_path / "data", home=home, zsh_path=str(fake_zsh))

    audit = terminal.audit()

    assert audit["shell"]["name"] == "zsh"
    assert audit["state"] in {"AVAILABLE", "DEGRADED"}
    configs = {item["path"]: item for item in audit["configs"]}
    assert str(home / ".zshrc") in configs
    assert configs[str(home / ".zshrc")]["exists"] is True
    assert audit["profile"].get("active") is None


def test_apply_profile_writes_marked_block_and_backup(
    tmp_path: Path, fake_zsh: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    rc = home / ".zshrc"
    rc.write_text("export ORIGINAL=1\n", encoding="utf-8")
    terminal = TerminalIntelligence(tmp_path / "data", home=home, zsh_path=str(fake_zsh))

    result = terminal.apply_profile("cyber")

    assert result["ok"] is True and result["verified"] is True
    text = rc.read_text(encoding="utf-8")
    assert MARKER_START in text and MARKER_END in text
    assert "export ORIGINAL=1" in text
    assert result["backup"] and Path(result["backup"]).is_file()
    assert terminal.list_profiles()[0]["active"] is True
    assert terminal.audit()["profile"]["active"] == "cyber"


def test_apply_profile_is_idempotent(tmp_path: Path, fake_zsh: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    rc = home / ".zshrc"
    rc.write_text("export ORIGINAL=1\n", encoding="utf-8")
    terminal = TerminalIntelligence(tmp_path / "data", home=home, zsh_path=str(fake_zsh))

    terminal.apply_profile("minimal-pro")
    terminal.apply_profile("minimal-pro")

    text = rc.read_text(encoding="utf-8")
    assert text.count(MARKER_START) == 1
    assert text.count("minimal-pro.zsh") == 2


def test_rollback_restores_original_file(tmp_path: Path, fake_zsh: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    rc = home / ".zshrc"
    original = "export ORIGINAL=1\n"
    rc.write_text(original, encoding="utf-8")
    terminal = TerminalIntelligence(tmp_path / "data", home=home, zsh_path=str(fake_zsh))

    terminal.apply_profile("developer")
    assert rc.read_text(encoding="utf-8") != original
    terminal.rollback()

    assert rc.read_text(encoding="utf-8") == original
    assert terminal.list_profiles()[0]["active"] is False


def test_optimize_active_profile_guards_starship_and_keeps_rc_untouched(
    tmp_path: Path, fake_zsh: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    rc = home / ".zshrc"
    rc.write_text('eval "$(starship init zsh)"\nfastfetch --logo none\n', encoding="utf-8")
    terminal = TerminalIntelligence(tmp_path / "data", home=home, zsh_path=str(fake_zsh))
    terminal.apply_profile("pro-glass")
    rc_after_apply = rc.read_text(encoding="utf-8")
    profile_file = terminal.profiles_dir() / "pro-glass.zsh"
    # Simulate a profile generated before the Starship guard existed.
    profile_file.write_text("PROMPT='legacy'\n", encoding="utf-8")
    assert "prompt_starship_precmd" not in profile_file.read_text(encoding="utf-8")

    result = terminal.optimize_active_profile()

    assert result["ok"] is True and result["verified"] is True
    assert result["starship_guard"] is True
    assert "prompt_starship_precmd" in profile_file.read_text(encoding="utf-8")
    assert result["backup"] and Path(result["backup"]).is_file()
    assert result["rc_fastfetch_lines"] == [2]
    assert rc.read_text(encoding="utf-8") == rc_after_apply
    assert terminal._load_state()["optimization"]["verified"] is True


def test_optimize_active_profile_is_idempotent(tmp_path: Path, fake_zsh: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".zshrc").write_text("export TEST=1\n", encoding="utf-8")
    terminal = TerminalIntelligence(tmp_path / "data", home=home, zsh_path=str(fake_zsh))
    terminal.apply_profile("cyber")
    (terminal.profiles_dir() / "cyber.zsh").write_text(
        "PROMPT='legacy'\n", encoding="utf-8"
    )

    first = terminal.optimize_active_profile()
    second = terminal.optimize_active_profile()

    assert first["backup"]
    assert second["backup"] is None
    assert second["verified"] is True
    assert "prompt_starship_precmd" in (
        terminal.profiles_dir() / "cyber.zsh"
    ).read_text(encoding="utf-8")


def test_optimize_requires_an_active_profile(tmp_path: Path, fake_zsh: Path) -> None:
    terminal = TerminalIntelligence(tmp_path / "data", home=tmp_path, zsh_path=str(fake_zsh))
    with pytest.raises(ValueError):
        terminal.optimize_active_profile()


def test_verify_optimization_reports_real_starship_prompt(
    tmp_path: Path, verifying_zsh: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".zshrc").write_text(
        'eval "$(starship init zsh)"\nfastfetch --logo none\n', encoding="utf-8"
    )
    terminal = TerminalIntelligence(
        tmp_path / "data", home=home, zsh_path=str(verifying_zsh)
    )
    terminal.apply_profile("pro-glass")
    terminal.optimize_active_profile()

    result = terminal.verify_optimization()

    assert result["verified"] is True
    assert result["starship_guard"] is True
    assert result["starship_precmd"] is True
    assert result["prompt_is_starship"] is True
    assert result["rc_fastfetch_lines"] == [2]


def test_unknown_profile_is_rejected(tmp_path: Path, fake_zsh: Path) -> None:
    terminal = TerminalIntelligence(tmp_path / "data", home=tmp_path, zsh_path=str(fake_zsh))
    with pytest.raises(ValueError):
        terminal.preview("does-not-exist")
    with pytest.raises(ValueError):
        terminal.apply_profile("does-not-exist")


def test_all_profiles_preview_has_real_snippet(tmp_path: Path, fake_zsh: Path) -> None:
    terminal = TerminalIntelligence(tmp_path / "data", home=tmp_path, zsh_path=str(fake_zsh))
    for profile_id in PROFILES:
        preview = terminal.preview(profile_id)
        assert preview["id"] == profile_id
        assert "XGPT Terminal Intelligence" in preview["snippet"]
        assert preview["prompt_sample"]
