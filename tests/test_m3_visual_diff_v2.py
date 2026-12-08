"""Coverage for the Milestone 3-A visual comparison layers."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from openplaytest.core import visual_diff
from openplaytest.core.diff import compare_run_dicts, render_diff_markdown
from openplaytest.core.visual_diff import (
    IgnoreRegion,
    compare_png_files,
    compare_ui_trees,
    decode_png_rgb,
    encode_png_rgb,
    parse_ignore_region,
)


def _write_png(path: Path, width: int, height: int, rgb: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_png_rgb(width, height, rgb))
    return path


def test_pillow_and_pure_python_comparison_parity(tmp_path, monkeypatch):
    if visual_diff._PIL_IMAGE is None:
        pytest.skip("Pillow is optional")
    width, height = 1600, 900
    before_row = bytes((31, 45, 62)) * width
    after_row = bytes((240, 45, 58)) * 800 + bytes((31, 51, 62)) * 800
    before = _write_png(tmp_path / "before.png", width, height, before_row * height)
    after = _write_png(tmp_path / "after.png", width, height, after_row * height)
    regions = [IgnoreRegion(0, 0, 100, 300), IgnoreRegion(50, 100, 100, 150)]
    fast_heatmap = tmp_path / "fast.png"
    pure_heatmap = tmp_path / "pure.png"

    pillow_compare = Mock(wraps=visual_diff._compare_pillow)
    pure_compare = Mock(wraps=visual_diff._compare_pixels)
    monkeypatch.setattr(visual_diff, "_compare_pillow", pillow_compare)
    monkeypatch.setattr(visual_diff, "_compare_pixels", pure_compare)
    fast = compare_png_files(
        "scene", before, after, ignore_regions=regions, heatmap_out=fast_heatmap
    )
    pillow_compare.assert_called_once()
    pure_compare.assert_not_called()
    monkeypatch.setattr(visual_diff, "_PIL_IMAGE", None)
    pure = compare_png_files(
        "scene", before, after, ignore_regions=regions, heatmap_out=pure_heatmap
    )
    pillow_compare.assert_called_once()
    pure_compare.assert_called_once()

    assert fast.ignored_pixels == 37_500
    assert fast.changed_pixels == 682_500
    assert fast.to_dict() == {**pure.to_dict(), "heatmap_path": str(fast_heatmap)}
    assert decode_png_rgb(fast_heatmap.read_bytes()) == decode_png_rgb(pure_heatmap.read_bytes())


def test_ssim_and_gate(tmp_path):
    before = _write_png(tmp_path / "before.png", 16, 16, bytes(16 * 16 * 3))
    after = _write_png(
        tmp_path / "after.png", 16, 16, (bytes([255]) * 24 + bytes(24)) * 16
    )
    assert compare_png_files("scene", before, before).ssim == 1.0
    score = compare_png_files("scene", before, after).ssim
    assert score is not None and 0.0 <= score < 0.95
    assert compare_png_files(
        "scene", before, after, ignore_regions=[IgnoreRegion(0, 0, 8, 16)]
    ).ssim == 1.0

    before_run = {"snapshots": {"scene": str(before)}}
    after_run = {"snapshots": {"scene": str(after)}}
    paths = {"baseline_path": str(tmp_path), "candidate_path": str(tmp_path)}
    diff = compare_run_dicts(before_run, after_run, fail_on_new="NONE", min_ssim=0.95, **paths)
    assert not diff.passed
    assert "--min-ssim 0.95" in diff.verdict
    assert "SSIM below 0.95 for scene" in diff.verdict
    quarantined = compare_run_dicts(
        before_run, after_run, fail_on_new="NONE", min_ssim=0.95,
        max_visual_diff_pct=0, quarantine_steps={"scene"}, **paths,
    )
    assert quarantined.passed
    assert len(quarantined.visual_diffs) == 1


def test_ui_tree_structure_and_run_metadata():
    baseline = [
        {"id": "save", "role": "button", "text": "Save", "enabled": True, "bounds": [0, 0, 40, 20]},
        {"id": "cancel"},
        {"name": "title", "bounds": [0, 0, 40, 20]},
    ]
    candidate = [
        {"id": "save", "role": "link", "text": "Save as", "enabled": False, "bounds": [17, 0, 40, 20]},
        {"id": "help"},
        {"name": "title", "bounds": [16, 0, 40, 20]},
    ]
    changes = compare_ui_trees(baseline, candidate)
    assert set(changes["added"]) == {"help"}
    assert set(changes["removed"]) == {"cancel"}
    for key in ("text_changed", "role_changed", "enabled_regressed", "bounds_shifted"):
        assert set(changes[key]) == {"save"}

    diff = compare_run_dicts(
        {"snapshot_ui_trees": {"menu": baseline}, "steps": [{"name": "dialog", "ui_tree": []}]},
        {"snapshot_ui_trees": {"menu": candidate}, "steps": [{"name": "dialog", "ui_tree": candidate}]},
    )
    assert diff.ui_diffs[0]["label"] == "dialog"
    assert set(diff.ui_diffs[0]["added"]) == {"save", "help", "title"}
    assert diff.ui_diffs[1] == {"label": "menu", **changes}


def test_duplicate_step_screenshots(tmp_path):
    name = "invoke:probe_panel"
    runs = []
    for variant in ("before", "after"):
        steps = []
        for index in range(6):
            rgb = bytes((20 + index * 30, 40, 60))
            if variant == "after" and index == 3:
                rgb = bytes((250, 210, 170))
            image = _write_png(tmp_path / variant / f"{index}.png", 2, 2, rgb * 4)
            steps.append({"name": name, "screenshot_path": str(image)})
        runs.append({"snapshots": {name: steps[0]["screenshot_path"]}, "steps": steps})
    diff = compare_run_dicts(
        *runs, baseline_path=str(tmp_path / "before"), candidate_path=str(tmp_path / "after"),
    )
    assert [entry.label for entry in diff.visual_diffs] == [
        name, *(f"{name}#{index}" for index in range(2, 7)),
    ]
    assert [entry.changed_pixels for entry in diff.visual_diffs] == [0, 0, 0, 4, 0, 0]
    for index, entry in enumerate(diff.visual_diffs):
        assert Path(entry.baseline_path) == Path(runs[0]["steps"][index]["screenshot_path"]).resolve()
        assert Path(entry.candidate_path) == Path(runs[1]["steps"][index]["screenshot_path"]).resolve()
        if index == 3:
            assert entry.ssim < 1.0
        else:
            assert entry.ssim == 1.0


def test_full_image_ignore_string():
    region = parse_ignore_region("0,0,1,1")
    assert region == IgnoreRegion(0.0, 0.0, 1.0, 1.0, normalized=True)
    assert region.to_pixel_box(6, 4) == (0, 0, 6, 4)
    assert parse_ignore_region((0, 0, 1, 1)).to_pixel_box(6, 4) == (0, 0, 1, 1)


@pytest.mark.parametrize("gate", [{"max_visual_diff_pct": 0}, {"min_ssim": 0.95}])
def test_empty_visual_gate_warning_and_keyframes(tmp_path, gate):
    before = tmp_path / "before"
    after = tmp_path / "after"
    for directory in (before, after):
        _write_png(directory / "clips" / "finding-123" / "keyframe.png", 1, 1, bytes(3))
    paths = {"baseline_path": str(before), "candidate_path": str(after)}
    without_keyframes = compare_run_dicts({}, {}, **paths, **gate)
    assert without_keyframes.visual_diffs == []
    assert without_keyframes.warnings[0].startswith("Visual gate requested but 0 snapshot pairs")
    assert "> **Warning:** Visual gate requested" in render_diff_markdown(without_keyframes)

    with_keyframes = compare_run_dicts({}, {}, **paths, **gate, include_keyframes=True)
    assert with_keyframes.warnings == []
    assert [entry.label for entry in with_keyframes.visual_diffs] == ["clips/finding-123/keyframe"]
    assert with_keyframes.visual_diffs[0].ssim == 1.0
