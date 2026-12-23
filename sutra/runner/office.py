"""Hidden Word, Excel and PowerPoint that an agent's script started and left open (Windows).

A script starts them through COM, so Windows is their parent: they aren't in the call's job and would stay open, with
the unit's file locked (real A2: the unit had to deliver its document under a second name). One is the unit's when all
of this is true: it was started for automation, it has no visible window, and it holds a file in the unit's folder.
The user's own Word fails the first two, another unit's the last.
"""

from __future__ import annotations

import os
from pathlib import Path

from sutra.runner.procs import IS_WINDOWS, _command_lines

PROGRAMS = ("winword.exe", "excel.exe", "powerpnt.exe")
KINDS = (".doc", ".docx", ".docm", ".dotx", ".rtf", ".xls", ".xlsx", ".xlsm", ".xlsb", ".csv", ".ppt", ".pptx", ".pptm")
MAX_FILES = 500
SKIP = {"node_modules", ".git", ".venv", "__pycache__"}


def left_open(folder: str | Path) -> list[int]:
    """The hidden Office processes that hold a document in `folder`."""
    if not IS_WINDOWS:
        return []
    held = _holders(_documents(folder))
    if not held:  # nearly always: no process list is read
        return []
    lines = dict(_command_lines())
    return [pid for pid in held if _automated(lines.get(pid, "")) and not _has_window(pid)]


def close_left_open(folder: str | Path) -> list[int]:
    """End them. Returns which."""
    closed = []
    for pid in left_open(folder):
        try:
            os.kill(pid, 9)
            closed.append(pid)
        except OSError:
            pass
    return closed


def _automated(line: str) -> bool:
    line = line.lower()
    return any(p in line for p in PROGRAMS) and "-embedding" in line


def _documents(folder: str | Path) -> list[str]:
    out: list[str] = []
    for at, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP]
        out += [os.path.join(at, f) for f in files if f.lower().endswith(KINDS) and not f.startswith("~$")]
        if len(out) >= MAX_FILES:
            break
    return out[:MAX_FILES]


if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _ERROR_MORE_DATA = 234

    class _Process(ctypes.Structure):  # RM_PROCESS_INFO
        _fields_ = [("pid", wintypes.DWORD), ("started", wintypes.FILETIME), ("app", wintypes.WCHAR * 256),
                    ("service", wintypes.WCHAR * 64), ("kind", ctypes.c_int), ("status", wintypes.DWORD),
                    ("session", wintypes.DWORD), ("restartable", wintypes.BOOL)]

    def _holders(files: list[str]) -> set[int]:
        """Who has one of the files open, by Windows' Restart Manager. Nothing is restarted."""
        if not files:
            return set()
        rm = ctypes.WinDLL("rstrtmgr")
        session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(session), 0, key):
            return set()
        try:
            names = (wintypes.LPCWSTR * len(files))(*files)
            if rm.RmRegisterResources(session, len(files), names, 0, None, 0, None):
                return set()
            size = 16
            for _ in range(4):  # the list may grow between two calls
                need, have, why = wintypes.UINT(), wintypes.UINT(size), wintypes.DWORD()
                found = (_Process * size)()
                code = rm.RmGetList(session, ctypes.byref(need), ctypes.byref(have), found, ctypes.byref(why))
                if code == 0:
                    return {p.pid for p in found[:have.value]}
                if code != _ERROR_MORE_DATA:
                    return set()
                size = need.value + 8
            return set()
        finally:
            rm.RmEndSession(session)

    def _has_window(pid: int) -> bool:
        user32, seen = ctypes.WinDLL("user32"), []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def look(hwnd, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and user32.IsWindowVisible(hwnd):
                seen.append(hwnd)
            return True

        user32.EnumWindows(look, 0)
        return bool(seen)
