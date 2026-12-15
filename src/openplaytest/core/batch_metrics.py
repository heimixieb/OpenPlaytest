"""Measure batch checkpoint writes or inspect an existing batch's clip storage offline."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from openplaytest.core.batch import evidence, load_batch
from openplaytest.core.batch_store import SCHEMA, BatchStore
from openplaytest.core.path_safety import is_reparse_or_symlink, resolve_within_root
from openplaytest.core.report import _atomic_json


def _synthetic(rounds: int) -> dict:
    start = 1797290000.125
    rows = [
        dict(
            run_id=datetime.fromtimestamp(start + i, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
            round=i,
            status="PASS",
            steps=3,
            started_ts=start + i,
            p0=0,
            p1=2,
        )
        for i in range(1, rounds + 1)
    ]
    rows[-1].update(status="RUNNING", steps=2)
    del rows[-1]["p0"], rows[-1]["p1"]
    return dict(
        schema=SCHEMA,
        batch_id="a" * 32,
        project_name="Long patrol · evidence check",
        config_sha256="0" * 64,
        build_meta={"channel": "offline", "revision": "fixture-v1", "sha256.fixture": "1" * 64},
        formats=[],
        limit=rounds,
        seconds=None,
        elapsed_sec=rounds - 0.5,
        completed=rounds - 1,
        status="RUNNING",
        attempts=rows,
        started_ts=start,
    )


def _time_ms(operation: Callable[[], None]) -> float:
    start = perf_counter()
    operation()
    return (perf_counter() - start) * 1000


def measure_writes(directory: Path, rounds: int, samples: int) -> dict:
    """Compare steady-state writes. Record the initial page creation cost separately."""
    if rounds < 1 or samples < 1:
        raise ValueError("Rounds and samples must be positive")
    batch = _synthetic(rounds)
    with TemporaryDirectory(dir=directory) as tmp:
        full = Path(tmp) / "full.json"
        live = Path(tmp) / "live.json"
        store = BatchStore(live)

        def baseline():
            _atomic_json(full, batch)

        def checkpoint():
            store.checkpoint(batch)

        baseline()
        initial_ms = _time_ms(checkpoint)
        old, new = [], []
        for i in range(samples):
            # Alternate order to reduce warm-cache and background load bias.
            pair = [(old, baseline), (new, checkpoint)]
            if i % 2:
                pair.reverse()
            for times, write in pair:
                times.append(_time_ms(write))
        if load_batch(full) != batch or load_batch(live) != batch:
            raise ValueError("Checkpoint did not round-trip")
        pages = list(live.with_suffix(".history").glob("*.json"))
        result = {
            "rounds": rounds,
            "samples": samples,
            "full_bytes": full.stat().st_size,
            "checkpoint_bytes": live.stat().st_size,
            "history_pages": len(pages),
            "history_bytes": sum(p.stat().st_size for p in pages),
            "full_median_ms": round(median(old), 3),
            "checkpoint_median_ms": round(median(new), 3),
            "initial_checkpoint_ms": round(initial_ms, 3),
        }
        result["finish_ms"] = round(_time_ms(lambda: store.finish(batch)), 3)
        if live.read_bytes() != full.read_bytes():
            raise ValueError("Finalized snapshot differs from the full manifest")
        return result


def _clip_files(clip: Path) -> Iterator[Path]:
    # A killed encoder can leave a large staging directory inside the bundle.
    pending = [clip]
    while pending:
        for entry in pending.pop().iterdir():
            if is_reparse_or_symlink(entry):
                raise ValueError("Linked clip artifact")
            if entry.is_dir():
                pending.append(entry)
            elif entry.is_file():
                yield entry
            else:
                raise ValueError("Expected regular files in the clip directory")


def measure_clips(path: Path) -> dict:
    """Count files under each attempt's clips/ once, even for shared evidence."""
    batch = load_batch(path)
    sizes = dict(video=0, keyframes=0, replay_actions=0, manifests=0, other=0)
    kinds = {
        "replay.mp4": "video",
        "repro.jsonl": "replay_actions",
        "clip_manifest.json": "manifests",
    }
    clips = files = videos = interrupted_bytes = 0
    for row in batch["attempts"]:
        evidence(path, row, batch["build_meta"])
        root = resolve_within_root(Path(row["run_id"]) / "clips", path.parent, allow_missing=True)
        if not root.exists():
            continue
        for clip in root.iterdir():
            if is_reparse_or_symlink(clip):
                raise ValueError("Linked clip directory")
            if not clip.is_dir():
                continue
            clips += 1
            for file in _clip_files(clip):
                kind = "other"
                if file.parent == clip:
                    kind = kinds.get(file.name, "other")
                    if file.name.startswith("keyframe."):
                        kind = "keyframes"
                size = file.stat().st_size
                sizes[kind] += size
                files += 1
                videos += kind == "video"
                if row["status"] == "ABORTED":
                    interrupted_bytes += size
    elapsed = batch["elapsed_sec"]
    total = sum(sizes.values())
    rate = total * 3600 / elapsed if elapsed else None
    return {
        "status": batch["status"],
        "attempts": len(batch["attempts"]),
        "elapsed_sec": elapsed,
        "clip_directories": clips,
        "files": files,
        "videos": videos,
        "bytes_by_type": sizes,
        "total_bytes": total,
        "interrupted_bytes": interrupted_bytes,
        "bytes_per_active_hour": round(rate) if rate is not None and math.isfinite(rate) else None,
    }
