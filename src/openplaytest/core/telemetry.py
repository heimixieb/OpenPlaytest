"""Standard-library process telemetry for local runners."""

from __future__ import annotations

import logging
import sys
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path


def get_process_tree_rss_mb(pid: int) -> float | None:
    """Return the sum of resident memory for a process and its descendants in MiB."""
    if pid <= 0:
        return None
    try:
        if sys.platform.startswith("linux"):
            return _linux_process_tree_rss_mb(pid)
        if sys.platform == "win32" and pid <= 0xFFFFFFFF:
            return _windows_process_tree_rss_mb(pid)
    except (OSError, ValueError, AttributeError):
        return None
    return None


def _process_tree(pid: int, parents: dict[int, int]) -> Iterator[int]:
    children: dict[int, list[int]] = defaultdict(list)
    for child, parent in parents.items():
        children[parent].append(child)
    pending = [pid]
    visited: set[int] = set()
    while pending:
        process = pending.pop()
        if process in visited:
            continue
        visited.add(process)
        yield process
        pending.extend(children[process])


def _linux_process_tree_rss_mb(pid: int) -> float | None:
    parents: dict[int, int] = {}
    rss_kib: dict[int, int] = {}
    unreadable = 0
    for directory in Path("/proc").iterdir():
        if not directory.name.isdecimal():
            continue
        process = int(directory.name)
        try:
            status = (directory / "status").read_text(encoding="utf-8", errors="replace")
        except (FileNotFoundError, ProcessLookupError):
            if process == pid:
                return None
            continue
        except OSError as exc:
            if process == pid:
                logging.getLogger(__name__).warning("Cannot read target PID %s RSS: %s", pid, exc)
                return None
            unreadable += 1
            continue
        for line in status.splitlines():
            if line.startswith("PPid:"):
                parents[process] = int(line.split()[1])
            elif line.startswith("VmRSS:"):
                rss_kib[process] = int(line.split()[1])
    if pid not in parents:
        return None
    if unreadable:
        logging.getLogger(__name__).warning(
            "Partial RSS visibility for PID %s: %s unreadable /proc entries may hide descendants",
            pid, unreadable,
        )
    return sum(rss_kib.get(process, 0) for process in _process_tree(pid, parents)) / 1024


def _windows_process_tree_rss_mb(pid: int) -> float | None:
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class MemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot_processes = kernel32.CreateToolhelp32Snapshot
    snapshot_processes.argtypes = (wintypes.DWORD, wintypes.DWORD)
    snapshot_processes.restype = wintypes.HANDLE
    first_process = kernel32.Process32FirstW
    next_process = kernel32.Process32NextW
    for enumerate_process in (first_process, next_process):
        enumerate_process.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        enumerate_process.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    open_process = kernel32.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    get_memory = kernel32.K32GetProcessMemoryInfo
    get_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD)
    get_memory.restype = wintypes.BOOL

    th32cs_snapprocess = 0x00000002
    error_no_more_files = 18
    snapshot = snapshot_processes(th32cs_snapprocess, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        return None
    parents: dict[int, int] = {}
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        if not first_process(snapshot, ctypes.byref(entry)):
            return None
        while True:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            if not next_process(snapshot, ctypes.byref(entry)):
                if ctypes.get_last_error() != error_no_more_files:
                    return None
                break
    finally:
        close_handle(snapshot)

    if pid not in parents:
        return None
    process_query_limited_information = 0x1000
    error_invalid_parameter = 87
    total = 0
    for process in _process_tree(pid, parents):
        handle = open_process(process_query_limited_information, False, process)
        if not handle:
            if process != pid and ctypes.get_last_error() == error_invalid_parameter:
                continue  # The descendant exited after the snapshot.
            return None
        try:
            counters = MemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if not get_memory(handle, ctypes.byref(counters), counters.cb):
                return None
            total += counters.WorkingSetSize
        finally:
            close_handle(handle)
    return total / (1024 * 1024)
