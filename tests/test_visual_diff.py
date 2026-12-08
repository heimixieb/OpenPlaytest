"""Visual snapshot diff coverage with synthetic PNGs and saved runs."""

from __future__ import annotations

import json
import math
import struct
import zlib
from pathlib import Path
from unittest.mock import patch

import pytest

from openplaytest.core import visual_diff
from openplaytest.core.diff import compare_runs, write_diff_bundle
from openplaytest.core.visual_diff import (
    IgnoreRegion,
    _decode_png_rgb_pure,
    collect_run_snapshots,
    compare_png_files,
    decode_png_rgb,
    encode_png_rgb,
    parse_ignore_region,
)


def _make_png(
    width: int, height: int, color: int, scanlines: bytes, *, palette: bytes = b""
) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)
    compressed = zlib.compress(scanlines)
    return b"".join((
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", header),
        chunk(b"PLTE", palette) if palette else b"",
        chunk(b"IDAT", compressed[:3]),
        chunk(b"IDAT", compressed[3:]),
        chunk(b"IEND", b""),
    ))


def test_png_round_trip_without_pillow(monkeypatch: pytest.MonkeyPatch) -> None:
    rgb = bytes(range(18))
    encoded = encode_png_rgb(3, 2, rgb)
    assert _decode_png_rgb_pure(encoded) == (3, 2, rgb)
    monkeypatch.setattr(visual_diff, "_PIL_IMAGE", None)
    assert decode_png_rgb(encoded) == (3, 2, rgb)


def test_png_round_trip_with_pillow() -> None:
    if visual_diff._PIL_IMAGE is None:
        pytest.skip("Pillow is optional")
    rgb = bytes(range(18))
    encoded = encode_png_rgb(3, 2, rgb)
    with (
        patch.object(visual_diff._PIL_IMAGE, "open", wraps=visual_diff._PIL_IMAGE.open) as open_image,
        patch.object(visual_diff, "_decode_png_rgb_pure", wraps=_decode_png_rgb_pure) as fallback,
    ):
        decoded = decode_png_rgb(encoded)
    open_image.assert_called_once()
    fallback.assert_not_called()
    assert decoded == _decode_png_rgb_pure(encoded) == (3, 2, rgb)


@pytest.mark.parametrize(
    ("color", "pixels", "palette", "rgb"),
    [
        (0, bytes([3, 211]), b"", bytes([3, 3, 3, 211, 211, 211])),
        (2, bytes([12, 34, 56, 78, 90, 123]), b"", bytes([12, 34, 56, 78, 90, 123])),
        (3, bytes([1, 0]), bytes([12, 34, 56, 78, 90, 123]), bytes([78, 90, 123, 12, 34, 56])),
        (4, bytes([3, 255, 211, 0]), b"", bytes([3, 3, 3, 211, 211, 211])),
        (6, bytes([12, 34, 56, 0, 78, 90, 123, 5]), b"", bytes([12, 34, 56, 78, 90, 123])),
    ],
)
def test_png_color_types(
    monkeypatch: pytest.MonkeyPatch, color: int, pixels: bytes, palette: bytes, rgb: bytes
) -> None:
    png = _make_png(2, 1, color, b"\x00" + pixels, palette=palette)
    assert decode_png_rgb(png) == (2, 1, rgb)
    monkeypatch.setattr(visual_diff, "_PIL_IMAGE", None)
    assert decode_png_rgb(png) == (2, 1, rgb)


def test_png_scanline_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = bytes([
        1, 10, 20, 30, 30, 30, 30,
        2, 5, 250, 10, 251, 10, 5,
        3, 14, 18, 22, 2, 15, 47,
        4, 79, 10, 218, 90, 204, 31,
    ])
    rgb = bytes([
        10, 20, 30, 40, 50, 60,
        15, 14, 40, 35, 60, 65,
        21, 25, 42, 30, 57, 100,
        100, 35, 4, 190, 5, 73,
    ])
    png = _make_png(2, 4, 2, rows)
    assert decode_png_rgb(png) == (2, 4, rgb)
    monkeypatch.setattr(visual_diff, "_PIL_IMAGE", None)
    assert decode_png_rgb(png) == (2, 4, rgb)


def test_parse_ignore_region() -> None:
    assert parse_ignore_region("0,0,1,1").to_pixel_box(6, 4) == (0, 0, 6, 4)
    assert parse_ignore_region("0,0,2,2").to_pixel_box(6, 4) == (0, 0, 2, 2)
    assert parse_ignore_region("0,0,0.5,0.5").to_pixel_box(6, 4) == (0, 0, 3, 2)
    assert parse_ignore_region((0, 0, 0.5, 0.5)).normalized
    assert parse_ignore_region([-1, -1, 8, 3]).to_pixel_box(6, 4) == (0, 0, 6, 2)
    spec = {"x": 0, "y": 0, "width": 1, "height": 1, "normalized": True}
    assert parse_ignore_region(spec).to_pixel_box(6, 4) == (0, 0, 6, 4)


def _write_png(path: Path, width: int, height: int, rgb: bytes) -> Path:
    path.write_bytes(encode_png_rgb(width, height, rgb))
    return path


def test_compare_pixels_and_heatmap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(visual_diff, "_PIL_IMAGE", None)
    baseline = _write_png(tmp_path / "before.png", 2, 2, bytes([30, 30, 30]) * 4)
    candidate = _write_png(
        tmp_path / "after.png", 2, 2, bytes([255, 30, 30, 42, 30, 30] + [30] * 6),
    )
    identical = compare_png_files("scene", baseline, baseline, max_diff_pct=0)
    assert (identical.status, identical.changed_pixels, identical.rmse) == ("unchanged", 0, 0)

    heatmap = tmp_path / "visual_diffs" / "scene_diff.png"
    changed = compare_png_files("scene", baseline, candidate, heatmap_out=heatmap, max_diff_pct=25)
    assert changed.status == "changed"
    assert (changed.changed_pixels, changed.total_pixels, changed.changed_pct) == (1, 4, 25.0)
    assert changed.rmse == pytest.approx(math.sqrt((225**2 + 12**2) / 12))
    assert Path(changed.heatmap_path) == heatmap
    width, height, pixels = decode_png_rgb(heatmap.read_bytes())
    assert (width, height) == (2, 2)
    assert pixels[:3] == bytes([234, 59, 89])
    assert pixels[3:6] == bytes([14, 10, 10])

    regressed = compare_png_files("scene", baseline, candidate, max_diff_pct=1)
    assert regressed.status == "regressed"


@pytest.mark.parametrize("region", [IgnoreRegion(0, 0, 1, 1), IgnoreRegion(0, 0, 0.5, 0.5, True)])
def test_compare_ignores_hud(tmp_path: Path, region: IgnoreRegion) -> None:
    baseline = _write_png(tmp_path / "before.png", 2, 2, bytes(12))
    candidate = _write_png(tmp_path / "after.png", 2, 2, bytes([255, 0, 0]) + bytes(9))
    heatmap = tmp_path / "masked.png"
    item = compare_png_files(
        "scene", baseline, candidate, ignore_regions=[region, region], heatmap_out=heatmap
    )
    assert (item.status, item.ignored_pixels, item.changed_pct, item.rmse) == ("unchanged", 1, 0, 0)
    assert decode_png_rgb(heatmap.read_bytes())[2][:3] == bytes([24, 34, 50])

    fully_masked = compare_png_files(
        "scene", baseline, candidate, ignore_regions=[IgnoreRegion(0, 0, 2, 2)]
    )
    assert (fully_masked.ignored_pixels, fully_masked.changed_pct, fully_masked.rmse) == (4, 0, 0)


def test_compare_size_mismatch_and_missing_images(tmp_path: Path) -> None:
    baseline = _write_png(tmp_path / "before.png", 2, 1, bytes(6))
    candidate = _write_png(tmp_path / "after.png", 1, 2, bytes(6))
    heatmap = tmp_path / "mismatch.png"
    mismatch = compare_png_files("scene", baseline, candidate, heatmap_out=heatmap)
    assert mismatch.status == "size_mismatch"
    assert mismatch.changed_pct == 100
    assert (mismatch.baseline_size, mismatch.candidate_size) == ((2, 1), (1, 2))
    assert not heatmap.exists()
    assert compare_png_files("scene", None, candidate).status == "added"
    assert compare_png_files("scene", baseline, tmp_path / "missing.png").status == "removed"


def test_collect_legacy_snapshots(tmp_path: Path) -> None:
    scene = _write_png(tmp_path / "scene.png", 1, 1, bytes(3))
    hud = _write_png(tmp_path / "hud.png", 1, 1, bytes(3))
    menu = _write_png(tmp_path / "menu.png", 1, 1, bytes(3))
    run = {
        "snapshots": {"scene": "scene.png", "menu": str(menu)},
        "steps": [
            {"name": "snapshot_scene", "screenshot_path": str(scene)},
            {"name": "snapshot_hud", "screenshot_path": "old/run/hud.png"},
            {"name": "scene", "screenshot_path": "unused.png"},
            {"name": "unrecorded"},
        ],
    }
    assert collect_run_snapshots(run, tmp_path) == {
        "scene": scene, "menu": menu, "snapshot_hud": hud,
    }
    assert collect_run_snapshots(
        {"steps": [{"name": "open menu", "screenshot_path": "menu.png"}]}, tmp_path
    ) == {"open menu": menu}


def _write_run(directory: Path, rgb: bytes, *, size: tuple[int, int] = (2, 2)) -> Path:
    directory.mkdir(exist_ok=True)
    _write_png(directory / "scene.png", *size, rgb)
    result = directory / "patrol_result.json"
    result.write_text(
        json.dumps({"run_id": directory.name, "ok": True, "snapshots": {"scene": "scene.png"}}),
        encoding="utf-8",
    )
    return result


def test_visual_gate_and_diff_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(visual_diff, "_PIL_IMAGE", None)
    before = _write_run(tmp_path / "baseline", bytes(12))
    after = _write_run(tmp_path / "candidate", bytes([255, 0, 0]) + bytes(9))

    diff = compare_runs(before, after, fail_on_new="NONE", max_visual_diff_pct=1.0)
    assert not diff.passed
    assert "1 visual snapshot(s) exceeded 1.00% diff limit" in diff.verdict
    assert diff.visual_diffs[0].heatmap_path == ""

    bundle_dir = tmp_path / "bundle"
    bundle = write_diff_bundle(diff, bundle_dir)
    result = json.loads(Path(bundle["json"]).read_text(encoding="utf-8"))
    assert result["max_visual_diff_pct"] == 1.0
    assert result["visual_diffs"][0]["status"] == "regressed"
    heatmap = bundle_dir / "visual_diffs" / "scene_diff.png"
    assert result["visual_diffs"][0]["heatmap_path"] == str(heatmap)
    assert decode_png_rgb(heatmap.read_bytes())[:2] == (2, 2)
    assert (bundle_dir / "diff_report.html").is_file()
    summary = (bundle_dir / "diff_summary.md").read_text(encoding="utf-8")
    assert "## Visual Snapshot Diff" in summary
    assert "| scene | regressed | 25.00%" in summary

    assert compare_runs(before, after, max_visual_diff_pct=25.0).passed
    masked = compare_runs(
        before,
        after,
        max_visual_diff_pct=0.0,
        ignore_regions=[IgnoreRegion(0, 0, 1, 1, normalized=False)],
        heatmap_dir=tmp_path / "immediate",
    )
    assert masked.passed
    assert masked.visual_diffs[0].ignored_pixels == 1
    assert (tmp_path / "immediate" / "scene_diff.png").is_file()

    resized = _write_run(tmp_path / "resized", bytes(12), size=(1, 4))
    mismatch = compare_runs(before, resized, fail_on_new="NONE", max_visual_diff_pct=100.0)
    assert not mismatch.passed
    assert "changed dimensions" in mismatch.verdict
