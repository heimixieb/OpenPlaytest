"""Inspect Windows display devices and describe isolated display setup."""

from __future__ import annotations

import ctypes
import platform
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


def check_vdd_readiness() -> dict[str, Any]:
    """Report display readiness. Virtual driver detection is heuristic."""
    system = platform.system()
    monitors = detect_windows_monitors() if system == "Windows" else []
    installed = False
    hints: list[str] = []
    if system == "Windows":
        active_virtual = any(monitor.is_virtual for monitor in monitors)
        installed = active_virtual or bool(_virtual_windows_devices())
        if not installed:
            hints.append("Install Virtual Display Driver and enable its adapter in Device Manager.")
        if not active_virtual:
            hints.append("Extend the desktop to the virtual monitor in Windows Display settings.")
        hints.append("Set runner.backend to windows_vdd and select the virtual monitor in-game.")
    elif system == "Linux":
        hints.extend(
            [
                "Install Xvfb, Wine, and Vulkan drivers, then install DXVK in the Wine prefix.",
                "Set runner.backend to linux_xvfb_wine and configure runner.display (e.g. :99).",
            ]
        )
    return {
        "os": system,
        "monitors": [asdict(monitor) for monitor in monitors],
        "vdd_installed": installed,
        "hints": hints,
    }
