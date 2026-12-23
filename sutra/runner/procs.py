"""Process helpers shared by the CLI runner and the deliverable Run button (Windows first, Q47)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import uuid
from typing import Any

IS_WINDOWS = os.name == "nt"
CALL_ENV = "SUTRA_CALL"  # set to the job's name for everything a call starts; how POSIX finds what left the group


def new_group_kwargs() -> dict[str, Any]:
    """Start a child in its own process group so its whole tree can be killed."""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


async def kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill a process and everything it started."""
    if proc.returncode is not None:
        return
    try:
        if IS_WINDOWS:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(proc.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, OSError):
        pass
    try:
        async with asyncio.timeout(10):
            await proc.wait()
    except TimeoutError:
        proc.kill()


# ------------------------------------------------------------------ job objects
class ProcessJob:
    """Everything a process starts dies with it: a Windows Job Object with KILL_ON_JOB_CLOSE (children
    join the job automatically), or the process group on POSIX.

    Used for every CLI call, so a unit's background `python server.py` can't outlive its turn. Kill
    only what is in the job; never processes found by name, port or pattern.

    The job has a name, so the sandbox hook, another process, can ask what belongs to it (`CallProcesses`).
    On POSIX a program can leave the group (the CLI starts shells in their own session), so a process started
    with `job.env` is also recognised by that variable, and its descendants with it.

        job = ProcessJob(); job.assign(proc.pid)   # right after spawning
        ...
        job.close()                                # call ended, was cancelled, or timed out

    If Sutra itself dies, Windows closes the job's handle, and that kills the tree too.
    """

    def __init__(self) -> None:
        self.name = f"sutra-{uuid.uuid4().hex}"
        self.env = {CALL_ENV: self.name}
        self._handle = None
        self._pgid: int | None = None
        self.closed = False
        if IS_WINDOWS:
            self._handle = _win_create_kill_on_close_job(self.name)

    def assign(self, pid: int) -> bool:
        """Put the process (and so everything it starts from now on) in the job."""
        if IS_WINDOWS:
            return self._handle is not None and _win_assign(self._handle, pid)
        try:
            pgid = os.getpgid(pid)
        except OSError:
            return False
        if pgid == os.getpgrp():  # not started in its own session: killing the group would kill Sutra too
            return False
        self._pgid = pgid
        return True

    def close(self) -> None:
        """Kill every process still in the job. Idempotent."""
        if self.closed:
            return
        self.closed = True
        if IS_WINDOWS:
            if self._handle is not None:
                _win_terminate_and_close(self._handle)
                self._handle = None
        elif self._pgid is not None:
            members = _posix_members(self.name)  # looked up first: a dead parent no longer leads to its children
            try:
                os.killpg(self._pgid, signal.SIGKILL)
            except OSError:
                pass
            for pid in members:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

    def __del__(self) -> None:  # a forgotten job still kills its tree
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


class CallProcesses:
    """What belongs to a running call, by its job's name. Asked from the sandbox hook."""

    def __init__(self, name: str) -> None:
        self.name = name

    def owns(self, pid: int, *, msys: bool = False) -> bool | None:
        """True if the process belongs to the call, False if it's someone else's, None if there is no such
        process. `msys`: the number comes from Git Bash, which counts processes its own way."""
        if msys and IS_WINDOWS:
            found = _msys_to_windows_pid(pid)
            if found is None:
                return None
            pid = found
        if IS_WINDOWS:
            return _win_owns(self.name, pid)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return None
        except OSError:
            return False
        return pid in _posix_members(self.name)

    def left_open(self, pid: int, folders: list[str]) -> bool:
        """Whether it's a hidden Word, Excel or PowerPoint that holds a document of the unit (`runner.office`)."""
        from sutra.runner import office

        return any(pid in office.left_open(f) for f in folders)

    def strangers(self, text: str) -> list[int]:
        """Processes that don't belong to the call but have `text` (a folder) in their command line."""
        want = _plain_path(text)
        return [pid for pid, line in _command_lines() if want in _plain_path(line) and self.owns(pid) is False]


def _plain_path(text: str) -> str:
    """Lower case with single forward slashes, so `C:\\\\a\\b` and `c:/a/b` compare equal."""
    return re.sub(r"[\\/]+", "/", text).lower()


def _output(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=20, check=True).stdout.decode(
        "utf-8", errors="replace")


def _command_lines() -> list[tuple[int, str]]:
    if IS_WINDOWS:
        rows = json.loads(_output(["powershell", "-NoProfile", "-Command",
                                   "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-CimInstance Win32_Process | "
                                   "Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"]))
        return [(r["ProcessId"], r["CommandLine"] or "") for r in rows]
    rows = (line.split(None, 1) for line in _output(["ps", "axww", "-o", "pid=,command="]).splitlines())
    return [(int(r[0]), r[1]) for r in rows if len(r) == 2]


def _posix_members(name: str) -> set[int]:
    """Processes started with the job's environment, and all their descendants and process groups."""
    show_env = ["-axEww"] if sys.platform == "darwin" else ["axeww"]
    try:
        rows = [line.split(None, 3) for line in _output(
            ["ps", *show_env, "-o", "pid=,ppid=,pgid=,command="]).splitlines()]
    except (OSError, subprocess.SubprocessError):
        return set()
    table = [(int(r[0]), int(r[1]), int(r[2]), r[3]) for r in rows if len(r) == 4]
    members = {pid for pid, _, _, text in table if f"{CALL_ENV}={name}" in text}
    while new := {pid for pid, ppid, pgid, _ in table if ppid in members or pgid in members} - members:
        members |= new
    return members - {os.getpid()}


def _msys_to_windows_pid(pid: int) -> int | None:
    ps = shutil.which("ps")
    if ps is None:
        return pid
    try:
        rows = _output([ps, "-p", str(pid)]).splitlines()[1:]
    except subprocess.CalledProcessError:
        return None  # no such process
    except (OSError, subprocess.SubprocessError):
        return pid
    fields = [f for f in (rows[0].split() if rows else []) if f.isdigit()]
    return int(fields[3]) if len(fields) > 3 else None  # PID PPID PGID WINPID


if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _JobObjectExtendedLimitInformation = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _JOB_OBJECT_QUERY = 0x0004
    _STILL_ACTIVE = 259
    _ERROR_INVALID_PARAMETER = 87  # OpenProcess: no such process

    class _BasicLimit(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                   "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BasicLimit), ("IoInfo", _IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.TerminateJobObject.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.OpenJobObjectW.restype = wintypes.HANDLE
    _k32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    _k32.IsProcessInJob.restype = wintypes.BOOL
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.GetExitCodeProcess.restype = wintypes.BOOL

    def _win_owns(name: str, pid: int) -> bool | None:
        ph = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not ph:
            return None if ctypes.get_last_error() == _ERROR_INVALID_PARAMETER else False
        job = _k32.OpenJobObjectW(_JOB_OBJECT_QUERY, False, f"Local\\{name}")
        try:
            code, inside = wintypes.DWORD(), wintypes.BOOL()
            if _k32.GetExitCodeProcess(ph, ctypes.byref(code)) and code.value != _STILL_ACTIVE:
                return None
            return bool(job and _k32.IsProcessInJob(ph, job, ctypes.byref(inside)) and inside.value)
        finally:
            _k32.CloseHandle(ph)
            if job:
                _k32.CloseHandle(job)

    def _win_create_kill_on_close_job(name: str):
        h = _k32.CreateJobObjectW(None, f"Local\\{name}")
        if not h:
            return None
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _k32.SetInformationJobObject(h, _JobObjectExtendedLimitInformation, ctypes.byref(info),
                                            ctypes.sizeof(info)):
            _k32.CloseHandle(h)
            return None
        return h

    def _win_assign(job, pid: int) -> bool:
        ph = _k32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
        if not ph:
            return False
        try:
            return bool(_k32.AssignProcessToJobObject(job, ph))
        finally:
            _k32.CloseHandle(ph)

    def _win_terminate_and_close(job) -> None:
        _k32.TerminateJobObject(job, 1)
        _k32.CloseHandle(job)
