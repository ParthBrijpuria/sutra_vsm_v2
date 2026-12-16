"""Workspace sandbox rules for the PreToolUse hook (Q22).

`check_tool_call` returns a reason string when a tool call must be blocked, else None.
File tools are checked exactly. Shell commands get a best-effort heuristic (accepted in
Q22): absolute paths outside the workspace, `..` that climbs out, home-directory
shortcuts, and anything touching `.sutra/` (Sutra's own state, off limits to agents).
"""

from __future__ import annotations

import os
import re
from typing import Any

FILE_TOOLS_PATH_KEYS: dict[str, tuple[str, ...]] = {
    "Read": ("file_path",),
    "Write": ("file_path",),
    "Edit": ("file_path",),
    "MultiEdit": ("file_path",),
    "NotebookEdit": ("notebook_path",),
    "NotebookRead": ("notebook_path",),
    "Glob": ("path",),
    "Grep": ("path",),
    "LS": ("path",),
}
SHELL_TOOLS = ("Bash", "PowerShell")
HOOK_MATCHER = "|".join([*FILE_TOOLS_PATH_KEYS, *SHELL_TOOLS])

STATE_DIR = ".sutra"


def _norm(p: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def is_inside(path: str, root: str, *, cwd: str | None = None) -> bool:
    """True if `path` (relative to cwd, default root) resolves inside `root`."""
    base = cwd or root
    full = path if os.path.isabs(path) else os.path.join(base, path)
    r = _norm(root)
    f = _norm(full)
    return f == r or f.startswith(r.rstrip("\\/") + os.sep)


def is_state_path(path: str, root: str, *, cwd: str | None = None) -> bool:
    base = cwd or root
    full = path if os.path.isabs(path) else os.path.join(base, path)
    return is_inside(full, os.path.join(root, STATE_DIR))


def check_path(path: str, root: str, *, cwd: str | None = None) -> str | None:
    if not path:
        return None
    if not is_inside(path, root, cwd=cwd):
        return f"{path} is outside the workspace"
    if is_state_path(path, root, cwd=cwd):
        return f"{path} is inside .sutra/, which is reserved for Sutra"
    return None


# Absolute paths in a command: C:\x, C:/x, \\server\share, /c/x (Git Bash), /etc/x.
_WIN_ABS = re.compile(r"(?<![\w/\\])([A-Za-z]:[\\/][^\s\"'|;&<>`]*)")
_UNC = re.compile(r"(?<![\w])(\\\\[^\s\"'|;&<>`]+)")
_POSIX_ABS = re.compile(r"(?:(?<=\s)|(?<=^)|(?<=[\"'=]))(/[A-Za-z0-9._~-][^\s\"'|;&<>`]*)")
_HOME = re.compile(r"(?:(?<=\s)|^|(?<=[\"'=]))~(?:[\\/]|\s|$)|\$HOME\b|\$env:USERPROFILE\b|%USERPROFILE%|%APPDATA%|\$env:APPDATA\b", re.I)
_PARENT = re.compile(r"(?:^|[\s\"'=])((?:[^\s\"'|;&<>`]*[\\/])?\.\.(?:[\\/][^\s\"'|;&<>`]*)?)")
# Device-like paths that are harmless.
_POSIX_ALLOWED = ("/dev/null", "/dev/stdout", "/dev/stderr", "/tmp")


def _git_bash_to_windows(p: str) -> str | None:
    m = re.match(r"^/([A-Za-z])(/.*)?$", p)
    if m and os.name == "nt":
        return f"{m.group(1).upper()}:{(m.group(2) or '/')}"
    return None


def check_command(command: str, root: str, *, cwd: str | None = None) -> str | None:
    """Best-effort check of a shell command string (Q22)."""
    if not command:
        return None
    if re.search(r"(?:^|[\s\"'\\/])\.sutra(?:[\\/\s\"']|$)", command):
        return "the command touches .sutra/, which is reserved for Sutra"
    if _HOME.search(command):
        return "the command refers to the home directory, outside the workspace"
    for m in _WIN_ABS.finditer(command):
        reason = check_path(m.group(1), root, cwd=cwd)
        if reason:
            return reason
    for m in _UNC.finditer(command):
        return f"{m.group(1)} is a network path outside the workspace"
    for m in _POSIX_ABS.finditer(command):
        p = m.group(1)
        if any(p == a or p.startswith(a + "/") for a in _POSIX_ALLOWED):
            continue
        if "//" in p[:3] or p.startswith("/?"):
            continue
        win = _git_bash_to_windows(p)
        if win is not None:
            reason = check_path(win, root, cwd=cwd)
            if reason:
                return reason
            continue
        if os.name == "nt":
            # e.g. `dir /s`, `findstr /i`: cmd-style switches, not paths.
            if len(p) <= 3 or p.count("/") == 1:
                continue
        reason = check_path(p, root, cwd=cwd)
        if reason:
            return reason
    for m in _PARENT.finditer(command):
        reason = check_path(m.group(1), root, cwd=cwd)
        if reason:
            return reason
    return None


def check_tool_call(tool_name: str, tool_input: dict[str, Any] | None, root: str, *, cwd: str | None = None) -> str | None:
    """Reason to block this tool call, or None to let it through."""
    tool_input = tool_input or {}
    keys = FILE_TOOLS_PATH_KEYS.get(tool_name)
    if keys:
        for k in keys:
            v = tool_input.get(k)
            if isinstance(v, str):
                reason = check_path(v, root, cwd=cwd)
                if reason:
                    return reason
        return None
    if tool_name in SHELL_TOOLS:
        return check_command(str(tool_input.get("command") or ""), root, cwd=cwd)
    return None


__all__ = ["HOOK_MATCHER", "check_tool_call", "check_command", "check_path", "is_inside"]
