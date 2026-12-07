"""Screen sampling and rolling reproduction artifacts."""

from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from collections import Counter, deque
from collections.abc import Iterable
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


def make_synthetic_png_bytes(
    width: int, height: int, rgb: RGB, accent_pattern: bool = False
) -> bytes:
    if width <= 0 or height <= 0:
        raise ValueError("PNG dimensions must be positive")
    pixel = bytes(rgb)
    row = pixel * width
    if not accent_pattern:
        return encode_rgb_to_png(width, height, row * height)

    left, right = width // 4, width - width // 4
    top, bottom = height // 4, height - height // 4
    accent = bytes(channel ^ 0x80 for channel in rgb)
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


class ScreenCapturer:
    def __init__(
        self,
        width: int = 64,
        height: int = 64,
        backend: str = "auto",
        display: str | None = None,
        resolution: str | None = None,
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

    def _grab(self, backend: str) -> tuple[int, int, bytes] | None:
        try:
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
        backends = ("mss", "pillow") if self.backend == "auto" else (self.backend,)
        if synthetic_rgb is None and (
            not sys.platform.startswith("linux") or self.display or os.environ.get("DISPLAY")
        ):
            for backend in backends:
                captured = self._grab(backend)
                if captured is not None:
                    width, height, data = captured
                    pixels = memoryview(data)
                    mean, dominant = _rgb_statistics(
                        zip(pixels[::3], pixels[1::3], pixels[2::3], strict=True)
                    )
                    frame_meta.setdefault("capture_backend", backend)
                    return FrameSample(
                        ts=ts,
                        width=width,
                        height=height,
                        phash=compute_phash_from_grid(_luminance_grid(width, height, data)),
                        mean_rgb=mean,
                        dominant_ratio=dominant,
                        image_bytes=encode_rgb_to_png(width, height, data),
                        image_format="png",
                        meta=frame_meta,
                    )
        red, green, blue = color = synthetic_rgb if synthetic_rgb is not None else (0, 0, 0)
        frame_meta.setdefault("capture_backend", "synthetic")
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
    def __init__(self, max_seconds: float = 30.0) -> None:
        if max_seconds < 0:
            raise ValueError("max_seconds must be nonnegative")
        self.max_seconds = max_seconds
        self.frames: deque[FrameSample] = deque()
        self.actions: deque[dict[str, Any]] = deque()
        self._latest_ts = float("-inf")

    def _advance(self, ts: float) -> float:
        self._latest_ts = max(self._latest_ts, ts)
        cutoff = self._latest_ts - self.max_seconds
        while self.frames and self.frames[0].ts < cutoff:
            self.frames.popleft()
        while self.actions and self.actions[0]["ts"] < cutoff:
            self.actions.popleft()
        return cutoff

    def push_frame(self, frame: FrameSample) -> None:
        if frame.ts >= self._advance(frame.ts):
            self.frames.append(frame)
            if len(self.frames) > 1 and frame.ts < self.frames[-2].ts:
                ordered = sorted(self.frames, key=lambda item: item.ts)
                self.frames.clear()
                self.frames.extend(ordered)

    def record_action(
        self, action_type: str, payload: dict[str, Any], ts: float | None = None
    ) -> None:
        timestamp = time.time() if ts is None else ts
        if timestamp >= self._advance(timestamp):
            self.actions.append({"ts": timestamp, "type": action_type, "payload": dict(payload)})
            if len(self.actions) > 1 and timestamp < self.actions[-2]["ts"]:
                ordered = sorted(self.actions, key=lambda item: item["ts"])
                self.actions.clear()
                self.actions.extend(ordered)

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
        directory.mkdir(parents=True, exist_ok=True)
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
        keyframe_path = directory / f"keyframe.{extension}"
        keyframe_path.write_bytes(
            keyframe.image_bytes if keyframe else make_synthetic_ppm_bytes(1, 1, (0, 0, 0))
        )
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
