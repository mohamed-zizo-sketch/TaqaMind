"""Operating system containment for a supervised local process tree."""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep

import psutil

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _kernel.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    _kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    _kernel.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPDWORD,
    )
    _JOB_BASIC_ACCOUNTING_INFORMATION = 1
    _CREATE_SUSPENDED = 0x00000004
    _PROCESS_TERMINATE_AND_SET_QUOTA = 0x0101
    _JOB_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_LIMIT_KILL_ON_CLOSE = 0x2000

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong),
            ("job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD),
            ("minimum_working_set", ctypes.c_size_t),
            ("maximum_working_set", ctypes.c_size_t),
            ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("basic", _BasicLimits),
            ("io_counters", ctypes.c_ulonglong * 6),
            ("process_memory", ctypes.c_size_t),
            ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t),
            ("peak_job_memory", ctypes.c_size_t),
        ]

    class _BasicAccounting(ctypes.Structure):
        _fields_ = [
            ("cpu_times", ctypes.c_longlong * 4),
            ("page_faults", wintypes.DWORD),
            ("total_processes", wintypes.DWORD),
            ("active_processes", wintypes.DWORD),
            ("terminated_processes", wintypes.DWORD),
        ]

    def _active_processes(job: int) -> int:
        stats = _BasicAccounting()
        if not _kernel.QueryInformationJobObject(
            job, _JOB_BASIC_ACCOUNTING_INFORMATION, ctypes.byref(stats), ctypes.sizeof(stats), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return stats.active_processes

    def _open_job() -> int:
        job = _kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimits()
        limits.basic.flags = _JOB_LIMIT_KILL_ON_CLOSE
        if not _kernel.SetInformationJobObject(
            job, _JOB_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            error = ctypes.get_last_error()
            _kernel.CloseHandle(job)
            raise ctypes.WinError(error)
        return job

    def _attach(job: int, pid: int) -> None:
        handle = _kernel.OpenProcess(_PROCESS_TERMINATE_AND_SET_QUOTA, False, pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not _kernel.AssignProcessToJobObject(job, handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _kernel.CloseHandle(handle)
        psutil.Process(pid).resume()


class ProcessTree:
    def __init__(self, process: subprocess.Popen, job: int | None) -> None:
        self.process = process
        self._job = job

    @classmethod
    @contextmanager
    def start(
        cls, command: Sequence[str], directory: Path, environment: dict[str, str]
    ) -> Iterator[ProcessTree]:
        windows = os.name == "nt"
        job = _open_job() if windows else None
        try:
            process = subprocess.Popen(
                list(command),
                cwd=directory,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=(subprocess.CREATE_NO_WINDOW | _CREATE_SUSPENDED) if windows else 0,
                start_new_session=not windows,
            )
            tree = cls(process, job)
            try:
                if job is not None:
                    _attach(job, process.pid)
                yield tree
            finally:
                try:
                    tree.terminate()
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=3)
                    if job is not None:
                        until = monotonic() + 3
                        while _active_processes(job):
                            if monotonic() >= until:
                                raise RuntimeError("Scientific job process cleanup did not finish")
                            sleep(0.02)
        finally:
            if job is not None:
                _kernel.CloseHandle(job)

    def terminate(self) -> None:
        if self._job is not None:
            if not _kernel.TerminateJobObject(self._job, 1):
                raise ctypes.WinError(ctypes.get_last_error())
            return
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
