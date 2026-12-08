"""Inspect Windows display devices and describe isolated display setup."""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
from ctypes import wintypes
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(slots=True)
class MonitorInfo:
    name: str
    width: int
    height: int
    x: int
    y: int
    primary: bool
    is_virtual: bool


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class _DisplayDevice(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


_QUERY_ERRORS = (AttributeError, OSError, ValueError, ctypes.ArgumentError)
_VIRTUAL_DEVICE_MARKERS = (
    "virtual display",
    "virtual monitor",
    "indirect display",
    "iddsample",
    "idd sample",
    "parsec",
    "spacedesk",
)


def _virtual_windows_devices() -> set[str]:
    names: set[str] = set()
    try:
        enum_devices = ctypes.windll.user32.EnumDisplayDevicesW
        enum_devices.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DisplayDevice), wintypes.DWORD,
        )
        enum_devices.restype = wintypes.BOOL
        index = 0
        while True:
            device = _DisplayDevice(cb=ctypes.sizeof(_DisplayDevice))
            if not enum_devices(None, index, ctypes.byref(device), 0):
                break
            description = f"{device.DeviceString} {device.DeviceID}".casefold()
            if any(marker in description for marker in _VIRTUAL_DEVICE_MARKERS):
                names.add(device.DeviceName)
            index += 1
    except _QUERY_ERRORS:
        return set()
    return names


def detect_windows_monitors() -> list[MonitorInfo]:
    """Return active Windows monitors after a successful enumeration."""
    if platform.system() != "Windows":
        return []

    virtual_devices = _virtual_windows_devices()
    monitors: list[MonitorInfo] = []
    try:
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
            wintypes.LPARAM,
        )
        get_monitor_info = user32.GetMonitorInfoW
        get_monitor_info.argtypes = (wintypes.HMONITOR, ctypes.POINTER(_MonitorInfoEx))
        get_monitor_info.restype = wintypes.BOOL
        enum_monitors = user32.EnumDisplayMonitors
        enum_monitors.argtypes = (
            wintypes.HDC, ctypes.POINTER(wintypes.RECT), callback_type, wintypes.LPARAM,
        )
        enum_monitors.restype = wintypes.BOOL

        @callback_type
        def collect(monitor: int, _dc: int, _rect: Any, _data: int) -> bool:
            try:
                info = _MonitorInfoEx(cbSize=ctypes.sizeof(_MonitorInfoEx))
                if not get_monitor_info(monitor, ctypes.byref(info)):
                    return False
                rect = info.rcMonitor
                monitors.append(
                    MonitorInfo(
                        name=info.szDevice,
                        width=rect.right - rect.left,
                        height=rect.bottom - rect.top,
                        x=rect.left,
                        y=rect.top,
                        primary=bool(info.dwFlags & 1),
                        is_virtual=info.szDevice in virtual_devices,
                    )
                )
            except _QUERY_ERRORS:
                return False
            return True

        return monitors if enum_monitors(None, None, collect, 0) else []
    except _QUERY_ERRORS:
        return []


def detect_windows_desktop() -> dict[str, Any]:
    """Identify the Windows desktop assigned to the calling thread."""
    if platform.system() != "Windows":
        return {"name": "", "is_interactive_default": None, "warning": ""}

    name = ""
    try:
        get_thread_id = ctypes.windll.kernel32.GetCurrentThreadId
        get_thread_id.argtypes = ()
        get_thread_id.restype = wintypes.DWORD
        user32 = ctypes.windll.user32
        get_desktop = user32.GetThreadDesktop
        get_desktop.argtypes = (wintypes.DWORD,)
        get_desktop.restype = wintypes.HANDLE
        get_info = user32.GetUserObjectInformationW
        get_info.argtypes = (
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        )
        get_info.restype = wintypes.BOOL

        desktop = get_desktop(get_thread_id())
        if desktop:
            uoi_name = 2
            needed = wintypes.DWORD()
            get_info(desktop, uoi_name, None, 0, ctypes.byref(needed))
            if needed.value:
                char_size = ctypes.sizeof(wintypes.WCHAR)
                buf = ctypes.create_unicode_buffer((needed.value + char_size - 1) // char_size)
                if get_info(desktop, uoi_name, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
                    name = buf.value
    except _QUERY_ERRORS:
        pass

    is_default = name.casefold() == "default"
    warning = (
        "Thread desktop is Default. Verify session interactivity with a live GUI check."
        if is_default
        else "Thread desktop is not Default or could not be identified. "
        "GUI client behavior depends on the live session."
    )
    return {"name": name or "(unknown)", "is_interactive_default": is_default, "warning": warning}


def check_vdd_readiness() -> dict[str, Any]:
    """Report display readiness. Virtual driver detection is heuristic."""
    system = platform.system()
    desktop = detect_windows_desktop()
    monitors = detect_windows_monitors() if system == "Windows" else []
    installed = False
    hints: list[str] = []
    if system == "Windows":
        if not desktop["is_interactive_default"]:
            hints.append(
                "Run GUI game tests from the interactive Windows Default desktop, "
                "outside isolated or service desktops."
            )
        active_virtual = any(monitor.is_virtual for monitor in monitors)
        installed = active_virtual or bool(_virtual_windows_devices())
        if not installed:
            hints.append("Install Virtual Display Driver and enable its adapter in Device Manager.")
        if not active_virtual:
            hints.append("Extend the desktop to the virtual monitor in Windows Display settings.")
        hints.append("Set runner.backend to windows_vdd and select the virtual monitor in-game.")
    elif system == "Linux":
        display = os.environ.get("DISPLAY", "").strip()
        missing = [tool for tool in ("Xvfb", "wine", "scrot", "ffmpeg") if shutil.which(tool) is None]
        if missing:
            hints.append(
                f"Optional Linux tools missing: {', '.join(missing)}. "
                "Install what you need for headless Xvfb/Wine/capture/video workflows."
            )
        if not display:
            hints.append(
                "DISPLAY is unset; set runner.backend to linux_xvfb_wine (e.g. runner.display = ':99') "
                "or run under Xvfb for GUI games."
            )
        else:
            hints.append(
                f"DISPLAY={display} is configured. Verify connectivity and session "
                "interactivity with a live X11 connection."
            )
    return {
        "os": system,
        "desktop": desktop,
        "monitors": [asdict(monitor) for monitor in monitors],
        "vdd_installed": installed,
        "hints": hints,
    }
