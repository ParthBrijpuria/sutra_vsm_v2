"""The `sutra` command's startup check and the ~/.sutra files."""

from __future__ import annotations

import asyncio

from sutra import cli
from sutra.api import health
from sutra.api.home import ProjectEntry, ProjectRegistry, load_settings, save_settings
from sutra.core.api import HealthStatus
from sutra.core.settings import Settings


def test_missing_cli_is_reported(monkeypatch):
    monkeypatch.setattr(health.shutil, "which", lambda name: None)
    status = asyncio.run(health.check_claude_cli())
    assert not status.claude_cli_found and not status.logged_in and "not found" in status.detail


def test_logged_in_detection(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(health.Path, "home", lambda: tmp_path)
    assert not health._has_credentials()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / ".credentials.json").write_text("{}")
    assert health._has_credentials()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "other"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert health._has_credentials()


def test_main_refuses_to_start_without_cli(monkeypatch, capsys):
    async def missing():
        return HealthStatus(claude_cli_found=False, logged_in=False, detail="The Claude Code CLI was not found.")

    monkeypatch.setattr(cli, "check_claude_cli", missing)
    assert cli.main(["--no-browser"]) == 1
    assert "can't start" in capsys.readouterr().err


def test_settings_and_registry_files(tmp_path):
    assert load_settings(tmp_path) == Settings()
    s = Settings(max_depth=2)
    save_settings(s, tmp_path)
    assert load_settings(tmp_path).max_depth == 2
    reg = ProjectRegistry(tmp_path)
    reg.add(ProjectEntry(id="p-1", name="One", workspace="C:/w/one"))
    reg.add(ProjectEntry(id="p-2", name="Two", workspace="C:/w/two"))
    reg.remove("p-1")
    assert list(ProjectRegistry(tmp_path).entries) == ["p-2"]
    assert not list(tmp_path.glob("*.tmp"))


def test_build_services_wires_the_real_pieces(tmp_path):
    services = cli.build_services(tmp_path)
    from sutra.runner.claude import ClaudeCodeRunner

    assert isinstance(services.engine.runner, ClaudeCodeRunner)
    assert services.engine.runner.store is services.engine.hub
    ws = services.engine.workspace_factory(str(tmp_path / "w"), "p-1")
    assert type(ws).__name__ == "GitWorkspaceManager"
