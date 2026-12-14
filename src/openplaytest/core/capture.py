"""Screen sampling and rolling reproduction artifacts."""

from __future__ import annotations

import base64
import ctypes
import io
import json
import math
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from collections import Counter, deque
from collections.abc import Iterable
from ctypes import wintypes
from pathlib import Path, PureWindowsPath
from statistics import median
from typing import Any

from openplaytest.types import FrameSample

RGB = tuple[int, int, int]
_COSINES = tuple(
    tuple(math.cos(math.pi * (2 * position + 1) * freq / 16) for position in range(8))
    for freq in range(8)
)


def compute_phash_from_grid(grid: list[list[float]]) -> str:
    """Threshold an 8×8 DCT at the median of its AC coefficients."""
    if len(grid) != 8 or any(len(row) != 8 for row in grid):
        raise ValueError("pHash requires an 8x8 luminance grid")
    horizontal = [
        [sum(value * weight for value, weight in zip(row, basis, strict=True)) for basis in _COSINES]
        for row in grid
    ]
    coefficients = [
        sum(row[x] * weight for row, weight in zip(horizontal, basis, strict=True))
        for basis in _COSINES
        for x in range(8)
    ]
    threshold = median(coefficients[1:])
    value = 0
    for coefficient in coefficients:
        value = (value << 1) | (coefficient > threshold + 1e-9)
    return f"{value:016x}"


def hamming_distance(h1: str, h2: str) -> int:
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def _downsample_rgb(
    width: int, height: int, data: bytes, max_width: int = 64, max_height: int = 36
) -> tuple[int, int, bytes]:
    if width <= max_width and height <= max_height:
        return width, height, data

    target_w = min(width, max(1, max_width))
    target_h = min(height, max(1, max_height))
    source = memoryview(data)
    columns = [x * width // target_w * 3 for x in range(target_w)]
    out = bytearray(target_w * target_h * 3)
    dest = 0
    for y in range(target_h):
        row = y * height // target_h * width * 3
        for column in columns:
            offset = row + column
            out[dest : dest + 3] = source[offset : offset + 3]
            dest += 3
    return target_w, target_h, bytes(out)


def _rgb_statistics(pixels: Iterable[RGB]) -> tuple[tuple[float, float, float], float]:
    counts = Counter(pixels)
    size = sum(counts.values())
    if not size:
        return (0.0, 0.0, 0.0), 0.0
    red = sum(color[0] * count for color, count in counts.items()) / size
    green = sum(color[1] * count for color, count in counts.items()) / size
    blue = sum(color[2] * count for color, count in counts.items()) / size
    return (red, green, blue), max(counts.values()) / size


def analyze_uniform_rgb(pixels: list[RGB]) -> tuple[tuple[float, float, float], float]:
    return _rgb_statistics(pixels)


def _ppm_header(width: int, height: int) -> bytes:
    if width <= 0 or height <= 0:
        raise ValueError("PPM dimensions must be positive")
    return f"P6\n{width} {height}\n255\n".encode("ascii")


def make_synthetic_ppm_bytes(width: int, height: int, rgb: RGB) -> bytes:
    return _ppm_header(width, height) + bytes(rgb) * (width * height)


def encode_rgb_to_png(width: int, height: int, rgb_bytes: bytes) -> bytes:
    if not (0 < width <= 0x7FFFFFFF and 0 < height <= 0x7FFFFFFF):
        raise ValueError("PNG dimensions must be between 1 and 2**31 - 1")
    stride = width * 3
    if len(rgb_bytes) != stride * height:
        raise ValueError("RGB data length does not match PNG dimensions")

    def chunk(kind: bytes, data: bytes) -> bytes:
        payload = kind + data
        return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload))

    scanlines = b"".join(
        b"\x00" + rgb_bytes[offset : offset + stride]
        for offset in range(0, len(rgb_bytes), stride)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(
        b"IDAT", zlib.compress(scanlines)
    ) + chunk(b"IEND", b"")



def _decode_capture_png(encoded: bytes) -> tuple[int, int, bytes]:
    """Decode non-interlaced 8-bit RGB/RGBA engine PNGs using the stdlib."""
    if not encoded.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Expected a PNG frame")
    offset = 8
    compressed = bytearray()
    width = height = channels = 0
    ended = False
    while offset < len(encoded):
        size = struct.unpack_from(">I", encoded, offset)[0]
        kind = encoded[offset + 4 : offset + 8]
        end = offset + 8 + size
        if end + 4 > len(encoded):
            raise ValueError("Truncated PNG chunk")
        payload = encoded[offset + 8 : end]
        crc = struct.unpack_from(">I", encoded, end)[0]
        if zlib.crc32(encoded[offset + 4 : end]) != crc:
            raise ValueError("Invalid PNG checksum")
        if kind == b"IHDR":
            if offset != 8 or size != 13:
                raise ValueError("Invalid PNG header")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            if (
                width <= 0 or height <= 0 or width * height > 16_777_216
                or depth != 8 or color not in (2, 6)
                or compression or filtering or interlace
            ):
                raise ValueError("Unsupported PNG layout")
            channels = 3 if color == 2 else 4
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            ended = size == 0
            break
        elif kind and not kind[0] & 32:
            raise ValueError("Unsupported critical PNG chunk")
        offset = end + 4
    if not ended or not channels:
        raise ValueError("Incomplete PNG frame")
    stride = width * channels
    expected = (stride + 1) * height
    decompressor = zlib.decompressobj()
    scanlines = decompressor.decompress(bytes(compressed), expected + 1)
    if len(scanlines) != expected or not decompressor.eof or decompressor.unused_data:
        raise ValueError("Invalid PNG pixel data")
    rgb = bytearray(width * height * 3)
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        filter_type = scanlines[start]
        if filter_type > 4:
            raise ValueError("Unsupported PNG filter")
        row = bytearray(scanlines[start + 1 : start + 1 + stride])
        if filter_type:
            for x in range(stride):
                left = row[x - channels] if x >= channels else 0
                above = previous[x]
                upper_left = previous[x - channels] if x >= channels else 0
                if filter_type == 1:
                    predictor = left
                elif filter_type == 2:
                    predictor = above
                elif filter_type == 3:
                    predictor = (left + above) // 2
                else:
                    estimate = left + above - upper_left
                    distances = (
                        abs(estimate - left), abs(estimate - above), abs(estimate - upper_left)
                    )
                    predictor = (left, above, upper_left)[distances.index(min(distances))]
                row[x] = (row[x] + predictor) & 255
        dest = y * width * 3
        for channel in range(3):
            rgb[dest + channel : dest + width * 3 : 3] = row[channel::channels]
        previous = row
    return width, height, bytes(rgb)


def _encode_capture_png(width: int, height: int, data: bytes) -> bytes:
    try:
        from PIL import Image

        with io.BytesIO() as buf, Image.frombytes("RGB", (width, height), data) as image:
            image.save(buf, format="PNG", compress_level=1)
            return buf.getvalue()
    except (ImportError, OSError):
        return encode_rgb_to_png(width, height, data)


def make_synthetic_png_bytes(
    width: int, height: int, rgb: RGB, accent_pattern: bool = False
) -> bytes:
    if width <= 0 or height <= 0:
        raise ValueError("PNG dimensions must be positive")
    rgb_ints = tuple(max(0, min(255, int(round(float(c))))) for c in rgb)
    pixel = bytes(rgb_ints)
    row = pixel * width
    if not accent_pattern:
        return encode_rgb_to_png(width, height, row * height)

    left, right = width // 4, width - width // 4
    top, bottom = height // 4, height - height // 4
    accent = bytes(channel ^ 0x80 for channel in rgb_ints)
    accent_row = pixel * left + accent * (right - left) + pixel * (width - right)
    return encode_rgb_to_png(
        width, height, row * top + accent_row * (bottom - top) + row * (height - bottom)
    )


def _luminance(red: int, green: int, blue: int) -> float:
    return 0.299 * red + 0.587 * green + 0.114 * blue


def _luminance_grid(width: int, height: int, data: bytes) -> list[list[float]]:
    grid: list[list[float]] = []
    for row in range(8):
        y0 = row * height // 8
        y1 = max(y0 + 1, (row + 1) * height // 8)
        luminances = []
        for col in range(8):
            x0 = col * width // 8
            x1 = max(x0 + 1, (col + 1) * width // 8)
            total = 0.0
            for y in range(y0, y1):
                start = (y * width + x0) * 3
                for offset in range(start, start + (x1 - x0) * 3, 3):
                    total += _luminance(data[offset], data[offset + 1], data[offset + 2])
            luminances.append(total / ((x1 - x0) * (y1 - y0)))
        grid.append(luminances)
    return grid


def _find_window_for_target(
    target_pid: int | None, hwnd: int | None, window_title: str
) -> int | None:
    if platform.system() != "Windows" or (
        hwnd is None and target_pid is None and not window_title
    ):
        return None

    best_hwnd = None
    best_area = 0
    title_query = window_title.casefold()
    try:
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
        user32.EnumWindows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = (wintypes.HWND,)
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
        )
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        user32.GetWindowRect.restype = wintypes.BOOL

        def matches_pid(window: int) -> bool:
            pid = wintypes.DWORD()
            return bool(user32.GetWindowThreadProcessId(window, ctypes.byref(pid))) and (
                pid.value == target_pid
            )

        if hwnd is not None:
            user32.IsWindow.argtypes = (wintypes.HWND,)
            user32.IsWindow.restype = wintypes.BOOL
            if user32.IsWindow(hwnd) and (target_pid is None or matches_pid(hwnd)):
                return hwnd
            return None

        @callback_type
        def collect(window: int, _data: int) -> bool:
            nonlocal best_hwnd, best_area
            if not user32.IsWindowVisible(window):
                return True

            matches = False
            if target_pid is not None:
                matches = matches_pid(window)
            elif title_query:
                length = user32.GetWindowTextLengthW(window)
                if length > 0:
                    title = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(window, title, len(title))
                    matches = title_query in title.value.casefold()
            if not matches:
                return True

            rect = wintypes.RECT()
            if user32.GetWindowRect(window, ctypes.byref(rect)):
                width, height = rect.right - rect.left, rect.bottom - rect.top
                if width > 0 and height > 0 and width * height > best_area:
                    best_hwnd, best_area = window, width * height
            return True

        return best_hwnd if user32.EnumWindows(collect, 0) else None
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        return None


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _grab_window_bbox_fallback(
    left: int, top: int, right: int, bottom: int
) -> tuple[int, int, bytes] | None:
    try:
        from PIL import ImageGrab

        with ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True) as image:
            with image.convert("RGB") as rgb:
                return rgb.width, rgb.height, rgb.tobytes()
    except Exception:
        return None


def _grab_win32_window(
    hwnd: int,
    *,
    allow_desktop_fallback: bool = True,
    capture_meta: dict[str, str] | None = None,
) -> tuple[int, int, bytes] | None:
    if platform.system() != "Windows":
        return None

    window_dc = mem_dc = bitmap = None
    try:
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.GetWindowDC.argtypes = (wintypes.HWND,)
        user32.GetWindowDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
        user32.ReleaseDC.restype = ctypes.c_int
        user32.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
        user32.PrintWindow.restype = wintypes.BOOL
        gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleBitmap.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int)
        gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.DeleteDC.argtypes = (wintypes.HDC,)
        gdi32.DeleteDC.restype = wintypes.BOOL
        gdi32.GetDIBits.argtypes = (
            wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
            ctypes.c_void_p, ctypes.POINTER(_BitmapInfoHeader), wintypes.UINT,
        )
        gdi32.GetDIBits.restype = ctypes.c_int

        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return None

        window_dc = user32.GetWindowDC(hwnd)
        if not window_dc:
            return None
        mem_dc = gdi32.CreateCompatibleDC(window_dc)
        if not mem_dc:
            return None
        bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
        if not bitmap:
            return None
        previous = gdi32.SelectObject(mem_dc, bitmap)
        if not previous:
            return None
        pw_renderfullcontent = 2
        if not user32.PrintWindow(hwnd, mem_dc, pw_renderfullcontent):
            if not user32.PrintWindow(hwnd, mem_dc, 0):
                return None

        # GetDIBits requires the bitmap to be deselected from the memory DC.
        if not gdi32.SelectObject(mem_dc, previous):
            return None
        info = _BitmapInfoHeader(
            biSize=ctypes.sizeof(_BitmapInfoHeader), biWidth=width, biHeight=-height,
            biPlanes=1, biBitCount=32,
        )
        bgra = (ctypes.c_ubyte * (width * height * 4))()
        if gdi32.GetDIBits(window_dc, bitmap, 0, height, bgra, ctypes.byref(info), 0) != height:
            return None

        pixels = memoryview(bgra).cast("B")
        rgb = bytearray(width * height * 3)
        rgb[0::3] = pixels[2::4]
        rgb[1::3] = pixels[1::4]
        rgb[2::3] = pixels[0::4]
        if allow_desktop_fallback and not any(rgb):
            fallback = _grab_window_bbox_fallback(rect.left, rect.top, rect.right, rect.bottom)
            if fallback is not None:
                fallback_width, fallback_height, data = fallback
                if (
                    fallback_width > 0
                    and fallback_height > 0
                    and len(data) == fallback_width * fallback_height * 3
                ):
                    if capture_meta is not None:
                        capture_meta["backend"] = "win32_desktop_fallback"
                    return fallback
        return width, height, bytes(rgb)
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError, OverflowError, MemoryError):
        return None
    finally:
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if window_dc:
            user32.ReleaseDC(hwnd, window_dc)


class ScreenCapturer:
    def __init__(
        self,
        width: int = 64,
        height: int = 64,
        backend: str = "auto",
        display: str | None = None,
        resolution: str | None = None,
        target_pid: int | None = None,
        hwnd: int | None = None,
        window_title: str = "",
        analysis_size: tuple[int, int] = (64, 36),
        allow_desktop_fallback: bool = False,
        adapter: Any = None,
        prefer_in_game_capture: bool = True,
    ) -> None:
        if resolution and "x" in resolution.lower():
            parts = resolution.lower().split("x", 1)
            if parts[0].isdigit() and parts[1].isdigit():
                width, height = int(parts[0]), int(parts[1])
        self.width = width
        self.height = height
        self.backend = backend.lower()
        self.display = display
        self.resolution = resolution or f"{self.width}x{self.height}"
        self.target_pid = target_pid
        self.hwnd = hwnd
        self.window_title = window_title
        self.analysis_size = analysis_size
        self.allow_desktop_fallback = allow_desktop_fallback
        self.adapter = adapter
        self.prefer_in_game_capture = prefer_in_game_capture

    def set_adapter(self, adapter: Any) -> None:
        self.adapter = adapter

    def rebind_target(self, target_pid: int | None = None, *, hwnd: int | None = None) -> None:
        self.target_pid = target_pid
        self.hwnd = hwnd

    def _grab(self, backend: str) -> tuple[int, int, bytes] | tuple[int, int, bytes, str] | None:
        try:
            if backend in {"win32_window", "printwindow"}:
                hwnd = _find_window_for_target(self.target_pid, self.hwnd, self.window_title)
                if hwnd is not None:
                    capture_meta = {"backend": "win32_window"}
                    grabbed = _grab_win32_window(
                        hwnd, allow_desktop_fallback=self.allow_desktop_fallback,
                        capture_meta=capture_meta,
                    )
                    if grabbed is not None:
                        return (*grabbed, capture_meta["backend"])
                return None
            if backend == "mss":
                import mss

                options = {"display": self.display} if self.display else {}
                with mss.mss(**options) as capturer:
                    screenshot = capturer.grab(capturer.monitors[1])
                    return screenshot.width, screenshot.height, screenshot.rgb
            if backend == "pillow":
                from PIL import ImageGrab

                with ImageGrab.grab(xdisplay=self.display) as image:
                    with image.convert("RGB") as rgb:
                        return rgb.width, rgb.height, rgb.tobytes()
            if backend == "scrot":
                from PIL import Image

                env = {**os.environ, "DISPLAY": self.display} if self.display else None
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "screen.png"
                    subprocess.run(
                        ["scrot", str(path)],
                        env=env,
                        check=True,
                        timeout=5,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    with Image.open(path) as image, image.convert("RGB") as rgb:
                        return rgb.width, rgb.height, rgb.tobytes()
        except Exception:
            # Optional libraries and display servers use different failure types.
            return None
        return None

    def capture(
        self, synthetic_rgb: RGB | None = None, meta: dict[str, Any] | None = None
    ) -> FrameSample:
        ts = time.time()
        frame_meta = dict(meta or {})
        synthetic = synthetic_rgb is not None or self.backend == "synthetic"
        frame_meta.pop("capture_failed", None)
        if not synthetic and self.prefer_in_game_capture and self.adapter is not None:
            try:
                if getattr(self.adapter, "supports", lambda _: False)("capture_frame"):
                    result = self.adapter.capture_frame(max_width=960)
                    if result is not None:
                        if result["format"] != "png":
                            raise ValueError("Expected PNG capture format")
                        encoded = base64.b64decode(result["data_b64"], validate=True)
                        width, height, data = _decode_capture_png(encoded)
                        if (width, height) != (result["width"], result["height"]):
                            raise ValueError("Capture dimensions do not match PNG")
                        aw, ah, sampled = _downsample_rgb(width, height, data, *self.analysis_size)
                        pixels = memoryview(sampled)
                        mean, dominant = _rgb_statistics(
                            zip(pixels[::3], pixels[1::3], pixels[2::3], strict=True)
                        )
                        frame_meta["capture_source"] = "rpc_capture_frame"
                        frame_meta["capture_backend"] = "rpc_capture_frame"
                        frame_meta["backend"] = "rpc_capture_frame"
                        return FrameSample(
                            ts=ts, width=width, height=height,
                            phash=compute_phash_from_grid(_luminance_grid(aw, ah, sampled)),
                            mean_rgb=mean, dominant_ratio=dominant,
                            image_bytes=encoded, image_format="png", meta=frame_meta,
                        )
            except Exception:
                # Optional RPC failures use the same OS capture fallback as before.
                pass
        backends = ("mss", "pillow") if self.backend == "auto" else (self.backend,)
        if (
            self.backend == "auto"
            and (self.hwnd is not None or self.target_pid is not None or self.window_title)
            and platform.system() == "Windows"
        ):
            backends = ("win32_window", "mss", "pillow") if self.allow_desktop_fallback else ("win32_window",)
        if not synthetic and (
            not sys.platform.startswith("linux") or self.display or os.environ.get("DISPLAY")
        ):
            for backend in backends:
                captured = self._grab(backend)
                if captured is not None:
                    width, height, data = captured[:3]
                    actual_backend = captured[3] if len(captured) == 4 else backend
                    aw, ah, sampled = _downsample_rgb(width, height, data, *self.analysis_size)
                    pixels = memoryview(sampled)
                    mean, dominant = _rgb_statistics(
                        zip(pixels[::3], pixels[1::3], pixels[2::3], strict=True)
                    )
                    frame_meta["capture_backend"] = actual_backend
                    frame_meta["backend"] = actual_backend
                    return FrameSample(
                        ts=ts,
                        width=width,
                        height=height,
                        phash=compute_phash_from_grid(_luminance_grid(aw, ah, sampled)),
                        mean_rgb=mean,
                        dominant_ratio=dominant,
                        image_bytes=_encode_capture_png(width, height, data),
                        image_format="png",
                        meta=frame_meta,
                    )
        if not synthetic:
            frame_meta.update(
                capture_failed=True, backend="capture_failed", capture_backend="capture_failed"
            )
            return FrameSample(
                ts=ts, width=0, height=0, phash="", mean_rgb=(0.0, 0.0, 0.0),
                dominant_ratio=0.0, image_bytes=b"", image_format="png", meta=frame_meta,
            )
        red, green, blue = color = synthetic_rgb if synthetic_rgb is not None else (0, 0, 0)
        frame_meta["capture_backend"] = "synthetic"
        width, height = self.width, self.height
        if width > 0 and height > 0 and width * height > 320 * 180:
            width, height = 320, 180
        return FrameSample(
            ts=ts,
            width=width,
            height=height,
            phash=compute_phash_from_grid([[_luminance(*color)] * 8 for _ in range(8)]),
            mean_rgb=(float(red), float(green), float(blue)),
            dominant_ratio=1.0,
            image_bytes=make_synthetic_png_bytes(width, height, color),
            image_format="png",
            meta=frame_meta,
        )


def build_capturer(
    cfg: Any = None,
    *,
    display: str | None = None,
    resolution: str | None = None,
    target_pid: int | None = None,
    full_config: Any = None,
    runner: Any = None,
) -> ScreenCapturer:
    if cfg is not None and getattr(cfg, "plugin", ""):
        from openplaytest.plugins import instantiate_plugin

        return instantiate_plugin(
            cfg.plugin,
            group="openplaytest.capturers",
            cfg=cfg,
            full_config=full_config,
            runner=runner,
            target_pid=target_pid,
            display=display,
            resolution=resolution,
        )
    return ScreenCapturer(
        backend=getattr(cfg, "backend", "auto"),
        display=display,
        resolution=resolution,
        target_pid=target_pid if target_pid is not None else getattr(cfg, "target_pid", None),
        window_title=getattr(cfg, "window_title", ""),
        analysis_size=(getattr(cfg, "analysis_width", 64), getattr(cfg, "analysis_height", 36)),
        allow_desktop_fallback=bool(getattr(cfg, "allow_desktop_fallback", False)),
    )


def _export_replay(frames: list[FrameSample], mp4_path: Path) -> bool:
    png_frames = [
        frame for frame in frames if frame.image_format.lower() == "png" and frame.image_bytes
    ]
    if len(png_frames) < 2:
        return False
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return False

    intervals = [
        current.ts - previous.ts
        for previous, current in zip(png_frames, png_frames[1:], strict=False)
        if current.ts > previous.ts
    ]
    fps = min(60.0, max(1.0, 1 / median(intervals))) if intervals else 10.0
    width = png_frames[0].width
    height = png_frames[0].height
    width += width % 2
    height += height % 2
    video_filter = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )
    try:
        with tempfile.TemporaryDirectory(dir=mp4_path.parent) as directory:
            staging = Path(directory)
            for index, frame in enumerate(png_frames):
                (staging / f"frame-{index:06d}.png").write_bytes(frame.image_bytes)
            output = staging / mp4_path.name
            subprocess.run(
                [
                    ffmpeg, "-nostdin", "-framerate", f"{fps:.3f}", "-start_number", "0",
                    "-i", str(staging / "frame-%06d.png"), "-vf", video_filter,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(output),
                ],
                check=True,
                timeout=5,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            output.replace(mp4_path)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


class RingBufferRecorder:
    def __init__(
        self,
        max_seconds: float = 30.0,
        *,
        max_frames: int = 300,
        max_actions: int = 10_000,
        max_total_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        if not math.isfinite(max_seconds) or max_seconds < 0:
            raise ValueError("max_seconds must be finite and nonnegative")
        if any(type(limit) is not int or limit < 0 for limit in (max_frames, max_actions, max_total_bytes)):
            raise ValueError("Recorder capacity limits must be nonnegative integers")
        self.max_frames = max_frames
        self.max_actions = max_actions
        self.max_total_bytes = max_total_bytes
        self._frame_sizes: deque[int] = deque()
        self._action_sizes: deque[int] = deque()
        self._total_bytes = 0
        self.max_seconds = max_seconds
        self.frames: deque[FrameSample] = deque()
        self.actions: deque[dict[str, Any]] = deque()
        self._latest_ts = float("-inf")

    def _drop_frame(self) -> None:
        self.frames.popleft()
        self._total_bytes -= self._frame_sizes.popleft()

    def _drop_action(self) -> None:
        self.actions.popleft()
        self._total_bytes -= self._action_sizes.popleft()

    def _enforce_capacity(self) -> None:
        while len(self.frames) > self.max_frames:
            self._drop_frame()
        while len(self.actions) > self.max_actions:
            self._drop_action()
        while self._total_bytes > self.max_total_bytes:
            if not self.actions or (self.frames and self.frames[0].ts <= self.actions[0]["ts"]):
                self._drop_frame()
            else:
                self._drop_action()

    def _advance(self, ts: float) -> float:
        if not math.isfinite(ts):
            raise ValueError("Recorder timestamps must be finite")
        self._latest_ts = max(self._latest_ts, ts)
        cutoff = self._latest_ts - self.max_seconds
        while self.frames and self.frames[0].ts < cutoff:
            self._drop_frame()
        while self.actions and self.actions[0]["ts"] < cutoff:
            self._drop_action()
        return cutoff

    def push_frame(self, frame: FrameSample) -> None:
        if frame.ts < self._advance(frame.ts) or not self.max_frames:
            return
        size = len(frame.image_bytes) + len(json.dumps(frame.meta, ensure_ascii=True, default=str))
        if size > self.max_total_bytes:
            return
        if self.frames and frame.ts < self.frames[-1].ts:
            index = next(i for i, current in enumerate(self.frames) if current.ts > frame.ts)
            self.frames.insert(index, frame)
            self._frame_sizes.insert(index, size)
        else:
            self.frames.append(frame)
            self._frame_sizes.append(size)
        self._total_bytes += size
        self._enforce_capacity()

    def record_action(
        self, action_type: str, payload: dict[str, Any], ts: float | None = None
    ) -> None:
        timestamp = time.time() if ts is None else ts
        if timestamp < self._advance(timestamp) or not self.max_actions:
            return
        encoded = json.dumps(
            {"ts": timestamp, "type": action_type, "payload": dict(payload)}, ensure_ascii=True
        )
        size = len(encoded)
        if size > self.max_total_bytes:
            return
        action = json.loads(encoded)
        if self.actions and timestamp < self.actions[-1]["ts"]:
            index = next(i for i, current in enumerate(self.actions) if current["ts"] > timestamp)
            self.actions.insert(index, action)
            self._action_sizes.insert(index, size)
        else:
            self.actions.append(action)
            self._action_sizes.append(size)
        self._total_bytes += size
        self._enforce_capacity()

    def recent_actions(self, limit: int = 30) -> list[dict[str, Any]]:
        return list(self.actions)[-limit:] if limit > 0 else []

    def recent_frames(self, window_sec: float = 10.0) -> list[FrameSample]:
        cutoff = self._latest_ts - window_sec
        return [frame for frame in self.frames if frame.ts >= cutoff]

    def dump_clip_bundle(
        self,
        out_dir: str | Path,
        label: str,
        trigger_ts: float | None = None,
        pre_sec: float = 20.0,
        post_sec: float = 10.0,
    ) -> dict[str, str]:
        windows_label = PureWindowsPath(label)
        if (
            not label
            or label in {".", ".."}
            or "/" in label
            or "\\" in label
            or windows_label.drive
        ):
            raise ValueError("Clip label must be a single directory name")
        directory = Path(out_dir) / "clips" / label
        directory.parent.mkdir(parents=True, exist_ok=True)
        try:
            directory.mkdir()
        except FileExistsError:
            directory = Path(tempfile.mkdtemp(prefix=f"{label}-", dir=directory.parent))
        if trigger_ts is None:
            trigger_ts = self._latest_ts if self.frames or self.actions else time.time()
        start, end = trigger_ts - pre_sec, trigger_ts + post_sec
        frames = [frame for frame in self.frames if start <= frame.ts <= end]
        actions = [action for action in self.actions if start <= action["ts"] <= end]
        keyframe = min(
            (frame for frame in frames if frame.image_bytes),
            key=lambda frame: abs(frame.ts - trigger_ts),
            default=None,
        )
        extension = keyframe.image_format.lower() if keyframe else "ppm"
        if extension not in {"bmp", "gif", "jpeg", "jpg", "png", "ppm", "webp"}:
            extension = "bin"
        image_bytes = keyframe.image_bytes if keyframe else make_synthetic_png_bytes(1, 1, (0, 0, 0))
        if keyframe is None:
            extension = "png"
        elif extension == "ppm" and keyframe.width > 0 and keyframe.height > 0:
            header = _ppm_header(keyframe.width, keyframe.height)
            if image_bytes.startswith(header) and len(image_bytes) == len(header) + 3 * keyframe.width * keyframe.height:
                image_bytes = _encode_capture_png(keyframe.width, keyframe.height, image_bytes[len(header):])
                extension = "png"
        keyframe_path = directory / f"keyframe.{extension}"
        keyframe_path.write_bytes(image_bytes)
        repro = directory / "repro.jsonl"
        with repro.open("w", encoding="utf-8") as stream:
            for action in actions:
                stream.write(json.dumps(action, ensure_ascii=False) + "\n")
        manifest = directory / "clip_manifest.json"
        manifest_data = {
            "label": label,
            "trigger_ts": trigger_ts,
            "start_ts": start,
            "end_ts": end,
            "frame_count": len(frames),
            "action_count": len(actions),
            "keyframe_ts": keyframe.ts if keyframe else None,
            "keyframe": keyframe_path.name,
            "repro": repro.name,
        }
        manifest.write_text(
            json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        bundle = {
            "dir": str(directory),
            "repro": str(repro),
            "manifest": str(manifest),
            "keyframe": str(keyframe_path),
        }
        mp4_path = directory / "replay.mp4"
        if _export_replay(frames, mp4_path):
            bundle["video"] = str(mp4_path)
        return bundle
