"""Windows Job Objects through ctypes (ADR-0015 §13). Imported and used on Windows only.

The child is created suspended, assigned to a job with ``KILL_ON_JOB_CLOSE`` (breakaway never
permitted), then resumed: a grandchild (``node.exe`` → ``codex.exe``) cannot start outside the
job. On timeout or cancellation the whole job is terminated; cleanup is verified by asking the
job for its process list.

NOTE: this module is exercised only by the Windows CI job and the host re-check. It is not
verified by the macOS/Linux test runs.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from ctypes import wintypes
from typing import Any

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS = 3
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001
TH32CS_SNAPTHREAD = 0x00000004
THREAD_SUSPEND_RESUME = 0x0002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
CREATE_SUSPENDED = 0x00000004
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
_MAX_IDS = 256


class JobError(OSError):
    pass


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]  # fmt: skip


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
        ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class JOBOBJECT_BASIC_PROCESS_ID_LIST(ctypes.Structure):
    _fields_ = [
        ("NumberOfAssignedProcesses", wintypes.DWORD),
        ("NumberOfProcessIdsInList", wintypes.DWORD),
        ("ProcessIdList", ctypes.c_size_t * _MAX_IDS),
    ]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", wintypes.LONG),
        ("tpDeltaPri", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
    ]


def _kernel32() -> Any:
    loader = getattr(ctypes, "WinDLL")  # noqa: B009 - absent from typeshed on POSIX
    k32 = loader("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]  # fmt: skip
    k32.QueryInformationJobObject.restype = wintypes.BOOL
    k32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
    ]  # fmt: skip
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.TerminateJobObject.restype = wintypes.BOOL
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.TerminateProcess.restype = wintypes.BOOL
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Thread32First.restype = wintypes.BOOL
    k32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(THREADENTRY32)]
    k32.Thread32Next.restype = wintypes.BOOL
    k32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(THREADENTRY32)]
    k32.OpenThread.restype = wintypes.HANDLE
    k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.ResumeThread.restype = wintypes.DWORD
    k32.ResumeThread.argtypes = [wintypes.HANDLE]
    return k32


def _error(what: str) -> JobError:
    code = int(getattr(ctypes, "get_last_error")())  # noqa: B009 - Windows-only API
    return JobError(code, f"{what} failed (Win32 error {code})")


class Job:
    """One Job Object holding one launched process tree."""

    def __init__(self) -> None:
        self._k32 = _kernel32()
        handle = self._k32.CreateJobObjectW(None, None)
        if not handle:
            raise _error("CreateJobObjectW")
        self.handle: int | None = handle
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        # KILL_ON_JOB_CLOSE only; no BREAKAWAY_OK / SILENT_BREAKAWAY_OK flags.
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self._k32.SetInformationJobObject(
            handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS, ctypes.byref(info),
            ctypes.sizeof(info),
        ):  # fmt: skip
            error = _error("SetInformationJobObject")
            self.close()
            raise error

    def assign(self, pid: int) -> None:
        process = self._k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not process:
            raise _error("OpenProcess")
        try:
            if not self._k32.AssignProcessToJobObject(self.handle, process):
                raise _error("AssignProcessToJobObject")
        finally:
            self._k32.CloseHandle(process)

    def kill_unassigned(self, pid: int) -> None:
        """Kill a suspended child that could not be assigned (it never ran)."""
        process = self._k32.OpenProcess(PROCESS_TERMINATE, False, pid)
        if process:
            self._k32.TerminateProcess(process, 1)
            self._k32.CloseHandle(process)

    def resume(self, pid: int) -> int:
        """Resume every thread of ``pid`` (a CREATE_SUSPENDED child has one). Returns the count."""
        snapshot = self._k32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
        if not snapshot or snapshot == INVALID_HANDLE_VALUE:
            raise _error("CreateToolhelp32Snapshot")
        resumed = 0
        try:
            entry = THREADENTRY32()
            entry.dwSize = ctypes.sizeof(THREADENTRY32)
            ok = self._k32.Thread32First(snapshot, ctypes.byref(entry))
            while ok:
                if entry.th32OwnerProcessID == pid:
                    thread = self._k32.OpenThread(THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                    if not thread:
                        raise _error("OpenThread")
                    try:
                        if self._k32.ResumeThread(thread) == 0xFFFFFFFF:
                            raise _error("ResumeThread")
                        resumed += 1
                    finally:
                        self._k32.CloseHandle(thread)
                ok = self._k32.Thread32Next(snapshot, ctypes.byref(entry))
        finally:
            self._k32.CloseHandle(snapshot)
        if resumed == 0:
            raise JobError(0, "no thread of the suspended child was found")
        return resumed

    def process_ids(self) -> list[int]:
        info = JOBOBJECT_BASIC_PROCESS_ID_LIST()
        if not self._k32.QueryInformationJobObject(
            self.handle, JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS, ctypes.byref(info),
            ctypes.sizeof(info), None,
        ):  # fmt: skip
            raise _error("QueryInformationJobObject")
        if info.NumberOfAssignedProcesses > info.NumberOfProcessIdsInList:
            # More processes than the buffer holds: report the count with placeholder ids.
            return [-1] * int(info.NumberOfAssignedProcesses)
        return [int(info.ProcessIdList[i]) for i in range(info.NumberOfProcessIdsInList)]

    def terminate(self, root_pid: int | None = None) -> None:
        """TerminateJobObject; fallback ``taskkill /T /F /PID`` (proven on the host, D-47)."""
        if self.handle is not None and self._k32.TerminateJobObject(self.handle, 1):
            return
        if root_pid is not None:
            taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32",
                                    "taskkill.exe")  # fmt: skip
            subprocess.run(  # noqa: S603 - fixed absolute system binary, numeric pid
                [taskkill, "/T", "/F", "/PID", str(int(root_pid))],
                capture_output=True, timeout=10, check=False,
                creationflags=CREATE_NO_WINDOW,
            )  # fmt: skip

    def wait_empty(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while True:
            try:
                if not self.process_ids():
                    return True
            except JobError:
                return False
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)

    def close(self) -> None:
        if self.handle is not None:
            self._k32.CloseHandle(self.handle)  # KILL_ON_JOB_CLOSE ends any survivor
            self.handle = None


def spawn_flags() -> int:
    return CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
