"""Read-only Linux display and GPU diagnostics. Never launch a game or initialize a prefix."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path


def _probe(name: str, *args: str) -> str:
    path = shutil.which(name)
    if not path:
        return ""
    try:
        result = subprocess.run(
            [path, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, timeout=4, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode:
        return ""
    return " ".join(result.stdout[:300].decode(errors="replace").split()) or "available"


def cloud_checks(*, colab: bool = False) -> Iterator[tuple[str, str, bool, bool]]:
    """Yield name, actionable detail, required, passed."""
    system = platform.system()
    yield "Host", system if system == "Linux" else f"Run this check on Linux (current system: {system})", True, system == "Linux"
    if system != "Linux":
        return
    display = os.environ.get("DISPLAY")
    connected = bool(display and _probe("xdpyinfo", "-display", display))
    yield "X display", (display or "unset") + (" reachable" if connected else " — check DISPLAY, Xvfb and xdpyinfo"), True, connected
    wine = _probe("wine", "--version")
    yield "Wine", wine or "wine --version failed", True, bool(wine)
    prefix = Path(os.environ.get("WINEPREFIX") or "~/.wine").expanduser()
    windows = prefix / "drive_c" / "windows"
    wow = (windows / "syswow64" / "ntdll.dll").is_file()
    yield "WoW64", "32-bit runtime found" if wow else "syswow64 not found in prefix", False, wow
    for name in ("openbox", "ffmpeg"):
        tool = shutil.which(name)
        yield name, tool or f"install {name} if needed", False, bool(tool)
    capture = shutil.which("scrot") or shutil.which("import")
    yield "Capture", capture or "check scrot, ImageMagick or Python capture backend", False, bool(capture)
    manifests = os.environ.get("VK_DRIVER_FILES") or os.environ.get("VK_ICD_FILENAMES")
    if manifests:
        files = [Path(p) for p in manifests.split(os.pathsep) if Path(p).is_file()]
    else:
        files = [p for root in ("/etc", "/usr/share", "/usr/local/share")
                 for p in (Path(root) / "vulkan/icd.d").glob("*.json") if p.is_file()]
    yield "Vulkan ICD", ", ".join(p.name for p in files[:8]) or "no driver manifest found", False, bool(files)
    vulkan = _probe("vulkaninfo", "--summary")
    yield "Vulkan", "vulkaninfo succeeded" if vulkan else "check vulkaninfo, driver and libvulkan", False, bool(vulkan)
    dxvk = all((windows / "system32" / dll).is_file() for dll in ("dxgi.dll", "d3d11.dll"))
    yield "DXVK", ("DLLs present, verify DXVK version in game logs" if dxvk else "check dxgi.dll and d3d11.dll in prefix"), False, dxvk
    if colab:
        gpu = _probe("nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader")
        yield "NVIDIA", gpu or "select a GPU runtime and verify nvidia-smi", True, bool(gpu)
