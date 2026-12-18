"""Process helpers shared by the CLI runner and the deliverable Run button (Windows first, Q47)."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
from typing import Any

IS_WINDOWS = os.name == "nt"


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

        job = ProcessJob(); job.assign(proc.pid)   # right after spawning
        ...
        job.close()                                # call ended, was cancelled, or timed out

    If Sutra itself dies, Windows closes the job's handle, and that kills the tree too.
    """

    def __init__(self) -> None:
        self._handle = None
        self._pgid: int | None = None
        self.closed = False
        if IS_WINDOWS:
            self._handle = _win_create_kill_on_close_job()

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
            try:
                os.killpg(self._pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass

    def __del__(self) -> None:  # a forgotten job still kills its tree
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _JobObjectExtendedLimitInformation = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_TERMINATE = 0x0001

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

    def _win_create_kill_on_close_job():
        h = _k32.CreateJobObjectW(None, None)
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
