"""Compare named screenshot snapshots and write RGB PNG heatmaps."""

from __future__ import annotations

import math
import re
import struct
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, TypeVar

try:
    from PIL import Image as _PIL_IMAGE
    from PIL import ImageChops as _PIL_CHOPS
    from PIL import ImageMath as _PIL_MATH
except ImportError:
    _PIL_IMAGE = _PIL_CHOPS = _PIL_MATH = None

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_HIGHLIGHT = (244, 63, 94)
_IGNORED_COLOR = (24, 34, 50)
_IGNORED_RGB = bytes(_IGNORED_COLOR)
_DIM_LUT = [value // 3 for value in range(256)]
_SQUARE_LUT = [value * value for value in range(256)]
_LabelValue = TypeVar("_LabelValue")


@dataclass
class IgnoreRegion:
    x: float
    y: float
    width: float
    height: float
    normalized: bool = False

    def to_pixel_box(self, img_w: int, img_h: int) -> tuple[int, int, int, int]:
        """Return clamped bounds with exclusive right and bottom edges."""
        scale_x = img_w if self.normalized else 1
        scale_y = img_h if self.normalized else 1
        x0 = min(img_w, max(0, math.floor(self.x * scale_x)))
        y0 = min(img_h, max(0, math.floor(self.y * scale_y)))
        x1 = min(img_w, max(x0, math.ceil((self.x + self.width) * scale_x)))
        y1 = min(img_h, max(y0, math.ceil((self.y + self.height) * scale_y)))
        return x0, y0, x1 if self.width > 0 else x0, y1 if self.height > 0 else y0


def parse_ignore_region(spec: str | dict | list | tuple) -> IgnoreRegion:
    """Parse a pixel or normalized rectangle."""
    normalized = None
    if isinstance(spec, str):
        raw_values = [value.strip() for value in spec.split(",")]
    elif isinstance(spec, dict):
        raw_values = [
            spec.get("x"),
            spec.get("y"),
            spec.get("width", spec.get("w")),
            spec.get("height", spec.get("h")),
        ]
        normalized = spec.get("normalized")
        if normalized is not None and not isinstance(normalized, bool):
            raise ValueError("Ignore region normalized must be a boolean")
    else:
        raw_values = list(spec)

    if len(raw_values) != 4:
        raise ValueError("Ignore region requires four values: x,y,width,height")
    try:
        values = [float(value) for value in raw_values]
    except (TypeError, ValueError) as exc:
        raise ValueError("Ignore region coordinates must be numbers") from exc
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Ignore region coordinates must be finite")
    if normalized is None:
        normalized = (
            isinstance(spec, str) and values == [0, 0, 1, 1]
        ) or (
            all(0 <= value <= 1 for value in values) and any(
                value < 1 and (
                    isinstance(raw, float)
                    or (isinstance(raw, str) and ("." in raw or "e" in raw.lower()))
                )
                for raw, value in zip(raw_values, values, strict=True)
            )
        )
    x, y, width, height = values
    return IgnoreRegion(x, y, width, height, normalized)


@dataclass
class VisualDiffEntry:
    label: str
    status: str
    baseline_path: str = ""
    candidate_path: str = ""
    heatmap_path: str = ""
    width: int = 0
    height: int = 0
    baseline_size: tuple[int, int] | None = None
    candidate_size: tuple[int, int] | None = None
    changed_pixels: int = 0
    total_pixels: int = 0
    changed_pct: float = 0.0
    rmse: float = 0.0
    ignored_pixels: int = 0
    max_diff_pct: float | None = None
    ssim: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


VisualDiffItem = VisualDiffEntry


def _paeth(left: int, above: int, upper_left: int) -> int:
    prediction = left + above - upper_left
    left_error = abs(prediction - left)
    above_error = abs(prediction - above)
    corner_error = abs(prediction - upper_left)
    if left_error <= above_error and left_error <= corner_error:
        return left
    if above_error <= corner_error:
        return above
    return upper_left


def _unfilter_row(row: bytearray, previous: bytearray, channels: int, kind: int) -> None:
    if kind == 0:
        return
    if kind not in (1, 2, 3, 4):
        raise ValueError(f"Unknown PNG scanline filter: {kind}")
    for index, value in enumerate(row):
        left = row[index - channels] if index >= channels else 0
        above = previous[index]
        if kind == 1:
            predictor = left
        elif kind == 2:
            predictor = above
        elif kind == 3:
            predictor = (left + above) // 2
        else:
            upper_left = previous[index - channels] if index >= channels else 0
            predictor = _paeth(left, above, upper_left)
        row[index] = (value + predictor) & 255


def _decode_png_rgb_pure(data: bytes) -> tuple[int, int, bytes]:
    """Decode an 8-bit, non-interlaced PNG with the standard library."""
    if not data.startswith(_PNG_SIGNATURE):
        raise ValueError("Invalid PNG signature")

    offset = len(_PNG_SIGNATURE)
    header = palette = b""
    compressed = bytearray()
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + length
        if end > len(data):
            raise ValueError("Truncated PNG chunk")
        payload = data[offset + 8:end - 4]
        if kind == b"IHDR":
            header = payload
        elif kind == b"PLTE":
            palette = payload
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            break
        offset = end
    else:
        raise ValueError("PNG is missing IEND")

    if len(header) != 13:
        raise ValueError("PNG is missing a valid IHDR")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", header
    )
    if not width or not height:
        raise ValueError("PNG dimensions must be positive")
    if depth != 8 or color not in _PNG_CHANNELS or compression or filtering or interlace:
        raise ValueError("Expected an 8-bit, non-interlaced PNG")
    if color == 3 and (not palette or len(palette) % 3 or len(palette) > 768):
        raise ValueError("Indexed PNG is missing a valid palette")

    channels = _PNG_CHANNELS[color]
    stride = width * channels
    expected_size = (stride + 1) * height
    inflater = zlib.decompressobj()
    raw = inflater.decompress(compressed, expected_size + 1)
    if len(raw) != expected_size or not inflater.eof:
        raise ValueError("Invalid PNG scanline data length")

    rgb = bytearray(width * height * 3)
    previous = bytearray(stride)
    for y in range(height):
        offset = y * (stride + 1)
        row = bytearray(raw[offset + 1:offset + 1 + stride])
        _unfilter_row(row, previous, channels, raw[offset])
        previous = row
        start = y * width * 3
        end = start + width * 3
        if color == 2:
            rgb[start:end] = row
        elif color == 6:
            for channel in range(3):
                rgb[start + channel:end:3] = row[channel::4]
        elif color == 3:
            for x, index in enumerate(row):
                entry = index * 3
                if entry >= len(palette):
                    raise ValueError("PNG palette index out of range")
                dest = start + x * 3
                rgb[dest:dest + 3] = palette[entry:entry + 3]
        else:
            gray = row[::channels]
            for channel in range(3):
                rgb[start + channel:end:3] = gray
    return width, height, bytes(rgb)


def decode_png_rgb(data: bytes) -> tuple[int, int, bytes]:
    if _PIL_IMAGE is not None:
        with _PIL_IMAGE.open(BytesIO(data)) as image:
            rgb = image.convert("RGB")
            return rgb.width, rgb.height, rgb.tobytes()
    return _decode_png_rgb_pure(data)


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(payload, zlib.crc32(kind))
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", checksum)


def encode_png_rgb(width: int, height: int, rgb_bytes: bytes) -> bytes:
    stride = width * 3
    if width <= 0 or height <= 0 or len(rgb_bytes) != height * stride:
        raise ValueError("RGB data does not match the PNG dimensions")
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = b"".join(
        b"\0" + rgb_bytes[start:start + stride] for start in range(0, len(rgb_bytes), stride)
    )
    return b"".join((
        _PNG_SIGNATURE,
        _png_chunk(b"IHDR", header),
        _png_chunk(b"IDAT", zlib.compress(rows)),
        _png_chunk(b"IEND", b""),
    ))


def compare_png_files(
    label: str,
    baseline_path: Path | None,
    candidate_path: Path | None,
    *,
    heatmap_out: Path | None = None,
    ignore_regions: list[IgnoreRegion] | None = None,
    pixel_threshold: int = 12,
    max_diff_pct: float | None = None,
) -> VisualDiffItem:
    baseline_path = baseline_path if baseline_path is not None and baseline_path.is_file() else None
    candidate_path = (
        candidate_path if candidate_path is not None and candidate_path.is_file() else None
    )
    item = VisualDiffItem(
        label=label,
        status="unchanged",
        baseline_path=str(baseline_path) if baseline_path is not None else "",
        candidate_path=str(candidate_path) if candidate_path is not None else "",
        max_diff_pct=max_diff_pct,
    )
    if baseline_path is None:
        item.status = "added"
        return item
    if candidate_path is None:
        item.status = "removed"
        return item

    if _PIL_IMAGE is not None:
        with _PIL_IMAGE.open(baseline_path) as source:
            before_image = source.convert("RGB")
        with _PIL_IMAGE.open(candidate_path) as source:
            after_image = source.convert("RGB")
        item.baseline_size = before_image.size
        item.candidate_size = after_image.size
    else:
        width, height, before = _decode_png_rgb_pure(baseline_path.read_bytes())
        candidate_w, candidate_h, after = _decode_png_rgb_pure(candidate_path.read_bytes())
        item.baseline_size = (width, height)
        item.candidate_size = (candidate_w, candidate_h)
    if item.baseline_size != item.candidate_size:
        item.status = "size_mismatch"
        item.changed_pct = 100.0
        return item

    item.width, item.height = width, height = item.baseline_size
    item.total_pixels = width * height
    boxes = []
    for region in ignore_regions or []:
        x0, y0, x1, y1 = region.to_pixel_box(width, height)
        if x1 > x0 and y1 > y0:
            boxes.append((x0, y0, x1, y1))
    if _PIL_IMAGE is not None:
        squared_error, ignored, heatmap_image = _compare_pillow(
            item, before_image, after_image, boxes, pixel_threshold, heatmap_out is not None
        )
        if squared_error:
            before, after = before_image.tobytes(), after_image.tobytes()
    else:
        squared_error, ignored, heatmap = _compare_pixels(
            item, before, after, boxes, pixel_threshold, heatmap_out is not None
        )

    evaluated = item.total_pixels - item.ignored_pixels
    if evaluated:
        item.changed_pct = item.changed_pixels / evaluated * 100.0
        item.rmse = math.sqrt(squared_error / (evaluated * 3))
    item.ssim = _block_ssim(before, after, width, height, ignored) if squared_error else 1.0
    if item.changed_pixels:
        if max_diff_pct is not None and item.changed_pct > max_diff_pct:
            item.status = "regressed"
        else:
            item.status = "changed"
    if heatmap_out is not None:
        heatmap_out.parent.mkdir(parents=True, exist_ok=True)
        if _PIL_IMAGE is not None:
            heatmap_image.save(heatmap_out, format="PNG", compress_level=1)
        else:
            heatmap_out.write_bytes(encode_png_rgb(width, height, bytes(heatmap)))
        item.heatmap_path = str(heatmap_out)
    return item


def _compare_pillow(
    item: VisualDiffEntry,
    before: Any,
    after: Any,
    boxes: list[tuple[int, int, int, int]],
    pixel_threshold: int,
    make_heatmap: bool,
) -> tuple[int, bytes | None, Any]:
    difference = _PIL_CHOPS.difference(before, after)
    ignored = None
    if boxes:
        ignored = _PIL_IMAGE.new("L", before.size)
        for box in boxes:
            ignored.paste(255, box)
        item.ignored_pixels = ignored.histogram()[255]
        difference.paste((0, 0, 0), (0, 0), ignored)

    squared_error = sum(
        count * _SQUARE_LUT[value % 256]
        for value, count in enumerate(difference.histogram())
    )
    red, green, blue = difference.split()
    error = _PIL_CHOPS.lighter(_PIL_CHOPS.lighter(red, green), blue)
    changed = error.point([255 if value > pixel_threshold else 0 for value in range(256)])
    if ignored is not None and pixel_threshold < 0:
        changed.paste(0, (0, 0), ignored)
    item.changed_pixels = changed.histogram()[255]

    heatmap = None
    if make_heatmap:
        heatmap = after.point(_DIM_LUT * 3)
        if item.changed_pixels:
            # Integer image arithmetic preserves the fallback's exact blend.
            evaluate = getattr(_PIL_MATH, "unsafe_eval", None) or _PIL_MATH.eval
            highlight_image = _PIL_IMAGE.merge("RGB", [
                evaluate(
                    'convert((base * (255 - error) + highlight * (255 + error)) / 510, "L")',
                    base=band, error=error, highlight=highlight,
                )
                for band, highlight in zip(heatmap.split(), _HIGHLIGHT, strict=True)
            ])
            heatmap.paste(highlight_image, (0, 0), changed)
        if ignored is not None:
            heatmap.paste(_IGNORED_COLOR, (0, 0), ignored)
    return squared_error, ignored.tobytes() if ignored is not None else None, heatmap


def _compare_pixels(
    item: VisualDiffEntry,
    before: bytes,
    after: bytes,
    boxes: list[tuple[int, int, int, int]],
    pixel_threshold: int,
    make_heatmap: bool,
) -> tuple[int, bytearray, bytearray | None]:
    ignored = bytearray(item.total_pixels)
    for x0, y0, x1, y1 in boxes:
        row_mask = b"\x01" * (x1 - x0)
        for y in range(y0, y1):
            start = y * item.width + x0
            ignored[start:start + len(row_mask)] = row_mask
    item.ignored_pixels = ignored.count(1)

    squared_error = 0
    heatmap = bytearray(len(after)) if make_heatmap else None
    for pixel, skip in enumerate(ignored):
        offset = pixel * 3
        if skip:
            if heatmap is not None:
                heatmap[offset:offset + 3] = _IGNORED_RGB
            continue
        red = abs(before[offset] - after[offset])
        green = abs(before[offset + 1] - after[offset + 1])
        blue = abs(before[offset + 2] - after[offset + 2])
        error = max(red, green, blue)
        changed = error > pixel_threshold
        item.changed_pixels += changed
        squared_error += red * red + green * green + blue * blue
        if heatmap is not None:
            for channel, highlight in enumerate(_HIGHLIGHT):
                dimmed = after[offset + channel] // 3
                if changed:
                    weight = 255 + error
                    dimmed = (dimmed * (510 - weight) + highlight * weight) // 510
                heatmap[offset + channel] = dimmed

    return squared_error, ignored, heatmap


def _block_ssim(
    before: bytes, after: bytes, width: int, height: int, ignored: bytes | bytearray | None
) -> float:
    """Average grayscale SSIM over 8×8 blocks on a bounded sampling grid."""
    scale = max(1.0, max(width, height) / 256)
    sample_w, sample_h = max(1, round(width / scale)), max(1, round(height / scale))
    columns = [(2 * x + 1) * width // (2 * sample_w) for x in range(sample_w)]
    rows = [(2 * y + 1) * height // (2 * sample_h) * width for y in range(sample_h)]
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    score, samples = 0.0, 0
    for top in range(0, sample_h, 8):
        for left in range(0, sample_w, 8):
            count = sum_a = sum_b = square_a = square_b = product = 0
            for row in rows[top:top + 8]:
                for col in columns[left:left + 8]:
                    pixel = row + col
                    if ignored is not None and ignored[pixel]:
                        continue
                    i = pixel * 3
                    a = (77 * before[i] + 150 * before[i + 1] + 29 * before[i + 2] + 128) >> 8
                    b = (77 * after[i] + 150 * after[i + 1] + 29 * after[i + 2] + 128) >> 8
                    count += 1
                    sum_a += a
                    sum_b += b
                    square_a += a * a
                    square_b += b * b
                    product += a * b
            if count:
                c1_scaled, c2_scaled = c1 * count * count, c2 * count * count
                means = (2 * sum_a * sum_b + c1_scaled) / (sum_a**2 + sum_b**2 + c1_scaled)
                structure = (2 * (count * product - sum_a * sum_b) + c2_scaled) / (
                    count * (square_a + square_b) - sum_a**2 - sum_b**2 + c2_scaled
                )
                score += count * means * structure
                samples += count
    return min(1.0, max(0.0, score / samples)) if samples else 1.0


def _snapshot_path(value: str, run_dir: Path, *, legacy: bool = False) -> Path:
    path = Path(value)
    resolved = (run_dir / path).resolve()
    if legacy and not path.is_absolute() and path.parent != Path(".") and not resolved.is_file():
        # Older steps could store paths prefixed by their output directory.
        relocated = (run_dir / path.name).resolve()
        if relocated.is_file():
            return relocated
    return resolved


def _label_entries(
    entries: list[tuple[str, _LabelValue]], reserved: Iterable[str] = ()
) -> Iterator[tuple[str, _LabelValue]]:
    """Keep the first label and suffix repeats, preserving explicit labels."""
    reserved = set(reserved) | {label for label, _ in entries}
    used = set()
    next_suffix = {}
    for label, value in entries:
        unique = label
        if unique in used:
            suffix = next_suffix.get(label, 2)
            while f"{label}#{suffix}" in used or f"{label}#{suffix}" in reserved:
                suffix += 1
            unique = f"{label}#{suffix}"
            next_suffix[label] = suffix + 1
        used.add(unique)
        yield unique, value


def _step_label(step: dict[str, Any]) -> str:
    return str(step.get("label") or step.get("step_label") or step.get("name") or "")


def collect_run_snapshots(
    run_dict: dict[str, Any], run_dir: Path, *, include_keyframes: bool = False
) -> dict[str, Path]:
    explicit = {
        label: _snapshot_path(value, run_dir)
        for label, value in (run_dict.get("snapshots") or {}).items()
        if value
    }
    labels_by_path: dict[Path, list[str]] = {}
    for label, path in explicit.items():
        labels_by_path.setdefault(path, []).append(label)
    mirrored = set()
    entries = []
    for step in run_dict.get("steps") or []:
        label = _step_label(step)
        value = step.get("screenshot_path")
        if not label or not value:
            continue
        path = _snapshot_path(value, run_dir, legacy=True)
        # The explicit index and a legacy step can describe the same capture.
        if aliases := labels_by_path.pop(path, None):
            mirrored.update(aliases)
            entries.extend((alias, path) for alias in aliases)
        elif label in explicit and not path.is_file():
            continue
        else:
            entries.append((label, path))
    unmatched = [(label, path) for label, path in explicit.items() if label not in mirrored]
    snapshots = dict(_label_entries(unmatched + entries))
    if include_keyframes and not any(path.is_file() for path in snapshots.values()):
        for path in sorted(run_dir.glob("clips/*/keyframe.png")):
            if path.is_file():
                snapshots[f"clips/{path.parent.name}/keyframe"] = path.resolve()
    return snapshots


def collect_run_ui_trees(run: dict[str, Any]) -> dict[str, list[dict]]:
    explicit = {
        label: tree for label, tree in (run.get("snapshot_ui_trees") or {}).items()
        if isinstance(tree, list)
    }
    entries = []
    for step in run.get("steps") or []:
        label = _step_label(step)
        if label and (step.get("screenshot_path") or isinstance(step.get("ui_tree"), list)):
            entries.append((label, step.get("ui_tree")))
    trees = {
        label: tree for label, tree in _label_entries(entries, explicit)
        if isinstance(tree, list)
    }
    return trees | explicit


def _node_bounds(node: dict) -> tuple[float, ...] | None:
    bounds = node.get("bounds")
    if isinstance(bounds, dict):
        keys = ("x", "y", "width", "height") if "x" in bounds else (
            "left", "top", "right", "bottom"
        )
        bounds = [bounds.get(key) for key in keys]
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4 and all(
        isinstance(value, (int, float)) for value in bounds
    ):
        return tuple(bounds)
    return None


def compare_ui_trees(baseline_tree: list[dict], candidate_tree: list[dict]) -> dict[str, Any]:
    """Compare UI nodes by ID, with name and role/index fallbacks."""
    def index(tree: list[dict]) -> dict[str, dict]:
        entries = []
        for idx, node in enumerate(tree):
            node_id = node.get("id")
            if node_id is None or node_id == "":
                node_id = node.get("name") or f"{node.get('role') or 'node'}#{idx}"
            entries.append((str(node_id), node))
        return dict(_label_entries(entries))

    before, after = index(baseline_tree), index(candidate_tree)
    changes: dict[str, Any] = {
        "added": {key: after[key] for key in sorted(after.keys() - before.keys())},
        "removed": {key: before[key] for key in sorted(before.keys() - after.keys())},
        "text_changed": {},
        "role_changed": {},
        "enabled_regressed": {},
        "bounds_shifted": {},
    }
    for key in sorted(before.keys() & after.keys()):
        old, new = before[key], after[key]
        for field in ("text", "role"):
            if old.get(field) != new.get(field):
                changes[f"{field}_changed"][key] = {
                    "baseline": old.get(field), "candidate": new.get(field)
                }
        if old.get("enabled") is True and new.get("enabled") is False:
            changes["enabled_regressed"][key] = {"baseline": True, "candidate": False}
        old_bounds, new_bounds = _node_bounds(old), _node_bounds(new)
        if old_bounds is not None and new_bounds is not None and any(
            abs(a - b) > 16 for a, b in zip(old_bounds, new_bounds, strict=True)
        ):
            changes["bounds_shifted"][key] = {
                "baseline": old["bounds"], "candidate": new["bounds"]
            }
    return changes


def _heatmap_paths(labels: list[str], directory: Path) -> dict[str, Path]:
    paths = {}
    used = set()
    for label in labels:
        stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", label).strip("_")[:120] or "snapshot"
        name = f"{stem}_diff.png"
        suffix = 2
        while name.casefold() in used:
            name = f"{stem}_{suffix}_diff.png"
            suffix += 1
        used.add(name.casefold())
        paths[label] = directory / name
    return paths


def compare_run_snapshots(
    baseline: dict[str, Any],
    baseline_dir: Path,
    candidate: dict[str, Any],
    candidate_dir: Path,
    *,
    heatmap_dir: Path | None = None,
    ignore_regions: list[IgnoreRegion] | None = None,
    max_diff_pct: float | None = None,
    pixel_threshold: int = 12,
    include_keyframes: bool = False,
) -> list[VisualDiffItem]:
    before = collect_run_snapshots(baseline, baseline_dir, include_keyframes=include_keyframes)
    after = collect_run_snapshots(candidate, candidate_dir, include_keyframes=include_keyframes)
    labels = sorted(before.keys() | after.keys())
    heatmaps = _heatmap_paths(labels, heatmap_dir) if heatmap_dir is not None else {}
    return [
        compare_png_files(
            label,
            before.get(label),
            after.get(label),
            heatmap_out=heatmaps.get(label),
            ignore_regions=ignore_regions,
            pixel_threshold=pixel_threshold,
            max_diff_pct=max_diff_pct,
        )
        for label in labels
    ]
