"""Workspace manager (Q35, Q60): folder layout, file ownership and git snapshots.

Layout:
    <workspace>/.sutra/          database, sessions, logs (off limits to agents; never snapshotted)
    <workspace>/units/root/...   one folder per unit, nested like the organisation tree
    <workspace>/output/          the final deliverable

Snapshots use git plumbing with Sutra's own index file (`.sutra/git-index`) and commit
onto a Sutra branch (`refs/heads/sutra/<project id>`). If the workspace is (inside) a repo
the user already has, their HEAD, index, branches and working tree are never touched:
Sutra's history lives on its own branch (Q60). If there is no repo, one is created with
the Sutra branch as HEAD. Snapshots cover only the workspace folder, minus `.sutra/`,
the agents' `scratch/` folders and heavy build folders.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Sequence
from pathlib import Path

STATE_DIR = ".sutra"
UNITS_DIR = "units"
OUTPUT_DIR = "output"
ROOT_SEGMENT = "root"
INTERFACES_DIR = "_interfaces"
EXCLUDES = (STATE_DIR, "scratch", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", "dist", "build",
            ".next")
GIT_ENV = {
    "GIT_AUTHOR_NAME": "Sutra", "GIT_AUTHOR_EMAIL": "sutra@localhost",
    "GIT_COMMITTER_NAME": "Sutra", "GIT_COMMITTER_EMAIL": "sutra@localhost",
    "GIT_TERMINAL_PROMPT": "0",
}


class GitError(RuntimeError):
    pass


def _safe_ref_part(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", text).strip(".-") or "project"


class GitWorkspaceManager:
    """Implements `WorkspaceManager` for one project's workspace folder."""

    def __init__(self, workspace: str | Path, project_id: str, *, git: str = "git") -> None:
        self.root = Path(workspace).resolve()
        self.project_id = project_id
        self.git = git
        self.branch = f"refs/heads/sutra/{_safe_ref_part(project_id)}"
        self._repo_top: Path | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ layout
    def unit_path(self, unit_id: str, ancestry: Sequence[str]) -> str:
        """Workspace-relative folder of a unit. `ancestry` runs from the root down to the parent.

        The root unit's folder is `units/root`; every other unit is nested under its parent
        by id, e.g. `units/root/u-be/u-api` (matches fixtures/events).
        """
        segments = [*ancestry, unit_id]
        segments[0] = ROOT_SEGMENT
        return "/".join([UNITS_DIR, *segments])

    @property
    def state_dir(self) -> Path:
        return self.root / STATE_DIR

    async def ensure_layout(self) -> None:
        for d in (STATE_DIR, UNITS_DIR, f"{UNITS_DIR}/{ROOT_SEGMENT}", OUTPUT_DIR):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        await self._ensure_repo()

    def ensure_unit_folder(self, rel_path: str) -> Path:
        p = (self.root / rel_path).resolve()
        if not p.is_relative_to(self.root) or p.is_relative_to(self.state_dir):
            raise ValueError(f"{rel_path} is not a unit folder inside the workspace")
        p.mkdir(parents=True, exist_ok=True)
        return p

    # ------------------------------------------------------------ git snapshots
    async def snapshot(self, label: str) -> str:
        """Commit the workspace (excluding .sutra/) on the Sutra branch; returns the commit id.

        If nothing changed since the last snapshot, the last commit id is returned.
        """
        async with self._lock:
            await self._ensure_repo()
            await self._stage_all()
            tree = (await self._git("write-tree")).strip()
            parent = await self.head()
            if parent:
                parent_tree = (await self._git("rev-parse", f"{parent}^{{tree}}")).strip()
                if parent_tree == tree:
                    return parent
            args = ["commit-tree", tree, "-m", label or "snapshot"]
            if parent:
                args += ["-p", parent]
            commit = (await self._git(*args)).strip()
            await self._git("update-ref", self.branch, commit, *([parent] if parent else []))
            return commit

    async def head(self) -> str | None:
        """Latest snapshot on the Sutra branch, or None."""
        try:
            return (await self._git("rev-parse", "--verify", "--quiet", self.branch)).strip() or None
        except GitError:
            return None

    async def history(self) -> list[tuple[str, str]]:
        """(commit, label) pairs, newest first."""
        if not await self.head():
            return []
        out = await self._git("log", "--format=%H%x00%s", self.branch)
        return [tuple(line.split("\x00", 1)) for line in out.splitlines() if line]  # type: ignore[misc]

    async def diff(self, from_commit: str, to_commit: str) -> str:
        """Unified diff between two snapshots, with paths relative to the workspace."""
        await self._ensure_repo()
        prefix = self._prefix()
        args = ["diff", "--no-color", "--no-ext-diff"]
        if prefix:
            args.append(f"--relative={prefix}")
        args += [from_commit, to_commit]
        if prefix:
            args += ["--", prefix]
        return await self._git(*args)

    async def rollback(self, to_commit: str) -> None:
        """Make the workspace match a snapshot. Takes a snapshot first, so a rollback can be undone.

        Files created after `to_commit` are deleted; changed and deleted files are restored.
        `.sutra/` is never touched.
        """
        before = await self.snapshot(f"before rollback to {to_commit[:12]}")
        async with self._lock:
            prefix = self._prefix()
            pathspec = [prefix] if prefix else ["."]
            added = await self._git("diff", "--name-only", "--diff-filter=A", "-z", to_commit, before, "--", *pathspec)
            top = await self._top()
            for rel in filter(None, added.split("\x00")):
                target = top / rel
                if target.is_file() and not target.resolve().is_relative_to(self.state_dir):
                    target.unlink()
            self._prune_empty_dirs()
            await self._git("checkout", to_commit, "--", *pathspec)

    # ------------------------------------------------------------ file ownership (for S2)
    def interface_path(self, parent_folder: str, interface_id: str, filename: str) -> str:
        """Where an interface is published: `<parent unit folder>/_interfaces/<id>/<file>`.

        Never inside the provider's own folder, so consumers don't learn a sibling's folder (ADR 0002).
        """
        return "/".join([parent_folder.replace("\\", "/").rstrip("/"), INTERFACES_DIR, interface_id, filename])

    def owner_of(
        self, rel_path: str, unit_paths: dict[str, str], interface_providers: dict[str, str] | None = None,
    ) -> str | None:
        """The unit that owns `rel_path`.

        - `<folder>/_interfaces/<id>/...` belongs to that interface's provider (from
          `interface_providers`, interface id → unit id); an unknown interface has no owner.
        - Otherwise the deepest unit folder holding the path wins.
        - Files outside every unit folder (for example `output/`) have no owner.

        `unit_paths` maps unit id → workspace-relative folder (from `unit_created` events).
        """
        target = Path(rel_path.replace("\\", "/")).as_posix().removeprefix("./")
        parts = target.split("/")
        if INTERFACES_DIR in parts:
            i = parts.index(INTERFACES_DIR)
            interface_id = parts[i + 1] if i + 1 < len(parts) else ""
            return (interface_providers or {}).get(interface_id)
        best: tuple[int, str] | None = None
        for unit_id, folder in unit_paths.items():
            f = folder.replace("\\", "/").rstrip("/")
            if target == f or target.startswith(f + "/"):
                depth = f.count("/")
                if best is None or depth > best[0]:
                    best = (depth, unit_id)
        return best[1] if best else None

    # ------------------------------------------------------------ internals
    def _prefix(self) -> str:
        assert self._repo_top is not None
        rel = self.root.relative_to(self._repo_top).as_posix()
        return "" if rel == "." else rel

    async def _top(self) -> Path:
        await self._ensure_repo()
        assert self._repo_top is not None
        return self._repo_top

    async def _ensure_repo(self) -> None:
        if self._repo_top is not None:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            top = (await self._git_raw("rev-parse", "--show-toplevel")).strip()
            self._repo_top = Path(top).resolve()
        except GitError:
            await self._git_raw("init", "--quiet")
            # A repo Sutra created: make its branch the checked-out one so the user sees the history.
            await self._git_raw("symbolic-ref", "HEAD", self.branch)
            self._repo_top = self.root
        self.state_dir.mkdir(parents=True, exist_ok=True)

    async def _stage_all(self) -> None:
        index = self.state_dir / "git-index"
        if index.exists():
            index.unlink()  # rebuild from the working tree each time: deletions are picked up
        prefix = self._prefix()
        base = f"{prefix}/" if prefix else ""
        excludes = [f":(exclude,glob){base}**/{name}/**" for name in EXCLUDES]
        excludes += [f":(exclude){base}{STATE_DIR}"]
        await self._git("add", "--all", "--", prefix or ".", *excludes)

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(GIT_ENV)
        env["GIT_INDEX_FILE"] = str(self.state_dir / "git-index")
        return env

    async def _git(self, *args: str) -> str:
        return await self._git_raw(*args, use_index=True)

    async def _git_raw(self, *args: str, use_index: bool = False) -> str:
        env = self._env() if use_index else {**os.environ, **GIT_ENV}
        proc = await asyncio.create_subprocess_exec(
            self.git, "-c", "core.autocrlf=false", "-c", "core.quotepath=off", *args,
            cwd=str(self._repo_top or self.root), env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate()
        if proc.returncode != 0:
            raise GitError(f"git {' '.join(args[:2])} failed: {err.decode('utf-8', 'replace').strip()}")
        return out.decode("utf-8", "replace")

    def _prune_empty_dirs(self) -> None:
        for dirpath, dirnames, filenames in os.walk(self.root, topdown=False):
            p = Path(dirpath)
            if p == self.root or p.is_relative_to(self.state_dir):
                continue
            if p.name in (UNITS_DIR, OUTPUT_DIR) and p.parent == self.root:
                continue
            if not dirnames and not filenames:
                try:
                    p.rmdir()
                except OSError:
                    pass


def load_unit_paths(events: Sequence[object]) -> dict[str, str]:
    """unit id → folder, from `unit_created` events (helper for `owner_of`)."""
    return {e.unit_id: e.path for e in events if getattr(e, "type", None) == "unit_created" and e.unit_id}  # type: ignore[attr-defined]


def load_interface_providers(events: Sequence[object]) -> dict[str, str]:
    """interface id → provider unit id, from `interface_registered` events (helper for `owner_of`)."""
    return {
        e.interface.id: e.interface.provider  # type: ignore[attr-defined]
        for e in events if getattr(e, "type", None) == "interface_registered"
    }


__all__ = ["GitWorkspaceManager", "GitError", "load_unit_paths", "load_interface_providers"]
