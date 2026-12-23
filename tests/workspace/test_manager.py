import subprocess

import pytest

from sutra.core.protocols import WorkspaceManager
from sutra.workspace.manager import GitWorkspaceManager, load_unit_paths


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
async def mgr(tmp_path):
    m = GitWorkspaceManager(tmp_path / "ws", "p-1")
    await m.ensure_layout()
    return m


def test_is_a_workspace_manager(tmp_path):
    assert isinstance(GitWorkspaceManager(tmp_path, "p"), WorkspaceManager)


def test_unit_path_matches_fixtures(tmp_path):
    m = GitWorkspaceManager(tmp_path, "p")
    assert m.unit_path("u-root", []) == "units/root"
    assert m.unit_path("u-be", ["u-root"]) == "units/root/u-be"
    assert m.unit_path("u-api", ["u-root", "u-be"]) == "units/root/u-be/u-api"


async def test_layout(mgr):
    for d in (".sutra", "units/root", "output"):
        assert (mgr.root / d).is_dir()
    with pytest.raises(ValueError):
        mgr.ensure_unit_folder("../elsewhere")
    with pytest.raises(ValueError):
        mgr.ensure_unit_folder(".sutra/x")
    assert mgr.ensure_unit_folder("units/root/u-a").is_dir()


async def test_snapshot_diff_rollback_new_repo(mgr):
    root = mgr.root
    (root / "output" / "report.md").write_text("v1\n")
    (root / ".sutra" / "sutra.db").write_text("db")
    (root / "units" / "root" / "node_modules").mkdir()
    (root / "units" / "root" / "node_modules" / "big.js").write_text("x")
    (root / "units" / "root" / "scratch").mkdir()
    (root / "units" / "root" / "scratch" / "browser-profile").write_text("x")
    c1 = await mgr.snapshot("intake approved")
    assert await mgr.snapshot("no change") == c1  # unchanged tree → same commit

    files = git(root, "ls-tree", "-r", "--name-only", c1).splitlines()
    assert files == ["output/report.md"]  # .sutra, node_modules and scratch are excluded

    (root / "output" / "report.md").write_text("v2\n")
    (root / "output" / "extra.md").write_text("new\n")
    c2 = await mgr.snapshot("final")
    d = await mgr.diff(c1, c2)
    assert "-v1" in d and "+v2" in d and "extra.md" in d

    (root / "output" / "unsaved.md").write_text("work after the last snapshot\n")
    await mgr.rollback(c1)
    assert (root / "output" / "report.md").read_text() == "v1\n"
    assert not (root / "output" / "extra.md").exists()
    assert not (root / "output" / "unsaved.md").exists()
    assert (root / ".sutra" / "sutra.db").read_text() == "db"  # state untouched
    labels = [label for _, label in await mgr.history()]
    assert labels[0].startswith("before rollback") and labels[-1] == "intake approved"
    # The rollback is itself undoable: the unsaved file is in the safety snapshot.
    await mgr.rollback((await mgr.history())[0][0])
    assert (root / "output" / "unsaved.md").exists() and (root / "output" / "report.md").read_text() == "v2\n"
    # The repo Sutra created has its branch checked out.
    assert git(root, "symbolic-ref", "HEAD") == "refs/heads/sutra/p-1"


async def test_existing_user_repo_is_left_alone(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "-c", "user.name=u", "-c", "user.email=u@x", "commit", "-q", "--allow-empty", "-m", "user commit")
    (repo / "README.md").write_text("user file\n")
    git(repo, "add", "README.md")  # staged by the user, not committed
    ws = repo / "project"
    m = GitWorkspaceManager(ws, "p-1")
    await m.ensure_layout()
    (ws / "output" / "a.txt").write_text("a\n")
    c1 = await m.snapshot("one")
    (ws / "output" / "a.txt").write_text("b\n")
    c2 = await m.snapshot("two")

    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert git(repo, "log", "--format=%s", "main") == "user commit"
    assert git(repo, "diff", "--cached", "--name-only") == "README.md"  # user's index intact
    assert git(repo, "ls-tree", "-r", "--name-only", c1).splitlines() == ["project/output/a.txt"]
    d = await m.diff(c1, c2)
    assert "a/output/a.txt" in d and "-a" in d and "+b" in d
    await m.rollback(c1)
    assert (ws / "output" / "a.txt").read_text() == "a\n"
    assert (repo / "README.md").read_text() == "user file\n"
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_owner_of(tmp_path):
    m = GitWorkspaceManager(tmp_path, "p")
    paths = {"u-root": "units/root", "u-be": "units/root/u-be", "u-api": "units/root/u-be/u-api"}
    assert m.owner_of("units/root/u-be/u-api/main.py", paths) == "u-api"
    assert m.owner_of("units/root/u-be/api.json", paths) == "u-be"
    assert m.owner_of("units/root/notes.md", paths) == "u-root"
    assert m.owner_of("units/root/u-bee/x", paths) == "u-root"
    assert m.owner_of("output/report.md", paths) is None
    assert m.owner_of("units\\root\\u-be\\x.py", paths) == "u-be"


def test_load_unit_paths():
    from pathlib import Path

    from sutra.core.events import parse_event

    events = [parse_event(l) for l in (Path(__file__).resolve().parents[2] / "fixtures/events/split.jsonl").read_text(encoding="utf-8").splitlines()]
    paths = load_unit_paths(events)
    assert paths["u-root"] == "units/root" and paths["u-api"] == "units/root/u-be/u-api"


def test_interface_files_belong_to_the_provider(tmp_path):
    m = GitWorkspaceManager(tmp_path, "p")
    path = m.interface_path("units/root", "i-api", "api.json")
    assert path == "units/root/_interfaces/i-api/api.json"
    paths = {"u-root": "units/root", "u-be": "units/root/u-be", "u-fe": "units/root/u-fe"}
    providers = {"i-api": "u-be"}
    assert m.owner_of(path, paths, providers) == "u-be"
    assert m.owner_of("units/root/_interfaces/i-unknown/x.json", paths, providers) is None
    assert m.owner_of(".hidden/x", {"u-h": ".hidden"}) == "u-h"


def test_interface_paths_pass_the_sandbox(tmp_path):
    from sutra.workspace.sandbox import check_tool_call

    ws = str(tmp_path)
    p = "units/root/_interfaces/i-api/api.json"
    assert check_tool_call("Write", {"file_path": p}, ws) is None
    assert check_tool_call("Read", {"file_path": str(tmp_path / p)}, ws) is None
    assert check_tool_call("Bash", {"command": "cat ../_interfaces/i-api/api.json"}, ws, cwd=str(tmp_path / "units/root/u-fe")) is None


def test_load_interface_providers():
    from pathlib import Path

    from sutra.core.events import parse_event
    from sutra.workspace.manager import load_interface_providers

    events = [parse_event(l) for l in (Path(__file__).resolve().parents[2] / "fixtures/events/split.jsonl").read_text(encoding="utf-8").splitlines()]
    providers = load_interface_providers(events)
    assert providers and all(v.startswith("u-") for v in providers.values())
