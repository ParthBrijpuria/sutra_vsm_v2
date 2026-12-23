"""Packaging contracts (docs/packaging.md): /api/version, /api/setup, /api/update, the data folder, the port."""

from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient

from sutra import __version__, cli
from sutra.api import release
from sutra.api.home import copy_legacy_home, sutra_home
from sutra.api.release import UpdateChecker, is_newer, latest_release, setup_steps, upgrade_command
from sutra.core.api import HealthStatus
from sutra.resources import fake_scripts_dir, prompts_dir
from tests.api.test_api import env, make_app  # noqa: F401  (env is a fixture)


def rel(tag: str, *, prerelease: bool = False, draft: bool = False) -> dict:
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft,
            "html_url": f"https://github.com/o/r/releases/tag/{tag}"}


# ------------------------------------------------------------------ version

def test_version_matches_pyproject():
    assert __version__ == "0.2.0.dev0"


def test_cli_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"sutra-vsm {__version__}"


def test_api_version(env):  # noqa: F811
    tmp_path, home = env
    app, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        assert client.get("/api/version").json() == {"version": __version__}


# ------------------------------------------------------------------ setup

def test_api_setup_ready(env):  # noqa: F811
    tmp_path, home = env
    app, *_ = make_app(tmp_path, home)  # health = healthy()
    with TestClient(app) as client:
        body = client.get("/api/setup").json()
    assert body == {"claude_installed": True, "claude_version": "2.1.346", "logged_in": True, "ready": True, "steps": []}


@pytest.mark.parametrize("found,logged_in", [(False, False), (True, False)])
def test_api_setup_not_ready(env, found, logged_in):  # noqa: F811
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)

    async def health():
        return HealthStatus(claude_cli_found=found, claude_cli_version="2.1.0" if found else "", logged_in=logged_in)

    services.health = health
    with TestClient(app) as client:
        body = client.get("/api/setup").json()
    assert body["claude_installed"] is found and body["ready"] is False
    assert body["logged_in"] is (False if found else None)
    assert body["claude_version"] == ("2.1.0" if found else None)
    assert body["steps"] and any("claude" in s for s in body["steps"])
    assert any(s.startswith("Install") for s in body["steps"]) is (not found)


def test_setup_steps_per_os():
    assert "irm https://claude.ai/install.ps1" in setup_steps(False, None, "win32")[0]
    assert "curl -fsSL https://claude.ai/install.sh" in setup_steps(False, None, "darwin")[0]
    assert "PowerShell" in setup_steps(True, False, "win32")[0]
    assert setup_steps(True, True, "linux") == []


# ------------------------------------------------------------------ update

def test_versions_compare():
    assert is_newer("0.2.0", "0.1.0") and is_newer("0.1.1", "0.1.0") and is_newer("0.1.0", "0.1.0-rc.1")
    assert not is_newer("0.1.0", "0.1.0") and not is_newer("0.0.9", "0.1.0") and not is_newer("junk", "0.1.0")


def test_latest_release_skips_other_tags_prereleases_and_drafts():
    releases = [rel("v9.9.9"), rel("sutra-pro-v3.0.0"), rel("sutra-vsm-v0.3.0-rc.1"),
                rel("sutra-vsm-v0.4.0", prerelease=True), rel("sutra-vsm-v0.5.0", draft=True),
                rel("sutra-vsm-v0.2.0"), rel("sutra-vsm-v0.10.0"), rel("sutra-vsm-v0.9.1")]
    assert latest_release(releases) == ("0.10.0", "https://github.com/o/r/releases/tag/sutra-vsm-v0.10.0")
    assert latest_release([rel("v1.0.0")]) is None


def test_update_checker_newer_and_silent_failure():
    calls: list[str] = []

    def fetch(repo):
        calls.append(repo)
        if len(calls) > 1:
            raise OSError("offline")
        return [rel("sutra-vsm-v0.2.0")]

    checker = UpdateChecker(current="0.1.0", repo="o/r", fetch=fetch, enabled=True, platform="linux")
    assert checker.status() == {"current": "0.1.0", "latest": None, "newer": False, "release_url": None,
                                "upgrade_command": None}
    checker.check_now()
    status = checker.status()
    assert status["latest"] == "0.2.0" and status["newer"] is True
    assert status["release_url"] == "https://github.com/o/r/releases/tag/sutra-vsm-v0.2.0"
    assert status["upgrade_command"] == "curl -fsSL https://raw.githubusercontent.com/o/r/main/install.sh | SUTRA_VSM_REPO=o/r sh"
    checker.check_now()  # fails: keeps the last answer, raises nothing
    assert checker.status()["latest"] == "0.2.0" and calls == ["o/r", "o/r"]


def test_update_checker_not_newer_has_no_command():
    checker = UpdateChecker(current="0.2.0", repo="o/r", fetch=lambda r: [rel("sutra-vsm-v0.2.0")], enabled=True)
    checker.check_now()
    assert checker.status()["newer"] is False and checker.status()["upgrade_command"] is None


def test_update_check_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("SUTRA_VSM_NO_UPDATE_CHECK", "1")
    checker = UpdateChecker(fetch=lambda r: pytest.fail("must not fetch"))
    checker.check_now()
    checker.start()
    assert checker._thread is None and checker.status()["latest"] is None


def test_update_repo_from_env(monkeypatch):
    monkeypatch.delenv("SUTRA_VSM_UPDATE_REPO", raising=False)
    assert UpdateChecker(enabled=False).repo == "sankalpasawa/sutra"
    monkeypatch.setenv("SUTRA_VSM_UPDATE_REPO", "me/fork")
    assert UpdateChecker(enabled=False).repo == "me/fork"


def test_upgrade_command_per_os(monkeypatch):
    monkeypatch.delenv("SUTRA_VSM_INSTALL_BASE", raising=False)
    base = "https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm"
    assert upgrade_command("win32", "sankalpasawa/sutra") == f"irm {base}/install.ps1 | iex"
    assert upgrade_command("darwin", "sankalpasawa/sutra") == f"curl -fsSL {base}/install.sh | sh"
    assert upgrade_command("win32", "o/r") == ("$env:SUTRA_VSM_REPO='o/r'; "
                                              "irm https://raw.githubusercontent.com/o/r/main/install.ps1 | iex")


def test_api_update(env):  # noqa: F811
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:  # no checker: nothing known, nothing offered
        assert client.get("/api/update").json() == {"current": __version__, "latest": None, "newer": False,
                                                    "release_url": None, "upgrade_command": None}
    services.update = UpdateChecker(current="0.1.0", repo=release.DEFAULT_REPO, enabled=True, platform="win32",
                                    fetch=lambda r: [rel("sutra-vsm-v0.1.1")])
    services.update.check_now()
    from sutra.api.app import create_app

    with TestClient(create_app(services)) as client:
        body = client.get("/api/update").json()
    assert body["newer"] is True and body["latest"] == "0.1.1" and body["upgrade_command"].endswith("install.ps1 | iex")


# ------------------------------------------------------------------ data folder

def test_home_default_and_overrides(monkeypatch, tmp_path):
    monkeypatch.delenv("SUTRA_VSM_HOME", raising=False)
    monkeypatch.delenv("SUTRA_HOME", raising=False)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    assert sutra_home() == tmp_path / ".sutra-vsm"
    monkeypatch.setenv("SUTRA_HOME", str(tmp_path / "old-style"))
    assert sutra_home() == tmp_path / "old-style"
    monkeypatch.setenv("SUTRA_VSM_HOME", str(tmp_path / "chosen"))
    assert sutra_home() == tmp_path / "chosen"


def test_legacy_home_is_copied_once_and_left_alone(tmp_path):
    legacy, home = tmp_path / ".sutra", tmp_path / ".sutra-vsm"
    (legacy / "uploads").mkdir(parents=True)
    (legacy / "projects.json").write_text('{"projects": []}')
    (legacy / "uploads" / "a.txt").write_text("a")
    assert copy_legacy_home(home, legacy) is True
    assert (home / "projects.json").read_text() == '{"projects": []}' and (home / "uploads" / "a.txt").exists()
    assert (legacy / "projects.json").exists() and (legacy / "uploads" / "a.txt").exists()  # never moved
    (home / "projects.json").write_text("changed")
    assert copy_legacy_home(home, legacy) is False  # the new one exists: never copied again
    assert (home / "projects.json").read_text() == "changed"
    assert not (tmp_path / ".sutra-vsm.copying").exists()


def test_fresh_install_starts_empty(tmp_path):
    assert copy_legacy_home(tmp_path / ".sutra-vsm", tmp_path / "missing") is False
    assert not (tmp_path / ".sutra-vsm").exists()


# ------------------------------------------------------------------ port

def test_pick_port_skips_a_taken_one():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert not cli.port_is_free("127.0.0.1", port)
        picked = cli.pick_port("127.0.0.1", port, tries=20)
        assert picked != port and port < picked < port + 20


# ------------------------------------------------------------------ runtime data files

def test_runtime_data_dirs_exist():
    assert (prompts_dir() / "s5.md").is_file() and (prompts_dir() / "observer_ask.md").is_file()
    assert fake_scripts_dir().is_dir()


def test_ui_dir_prefers_the_checkouts_ui_dist(tmp_path):
    pkg = tmp_path / "sutra"
    static, dist = pkg / "api" / "static", tmp_path / "ui" / "dist"
    static.mkdir(parents=True)
    (static / "index.html").write_text("packaged")
    assert cli.find_ui_dir(pkg) == static  # an installed wheel: only the packaged copy
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("fresh")
    assert cli.find_ui_dir(pkg) == dist  # a checkout: ui/dist, even with a leftover static copy
