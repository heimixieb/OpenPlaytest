"""Crash boundaries and data integrity of large in-progress batches."""

import json
from unittest.mock import patch

import pytest

from openplaytest.cli import main
from openplaytest.core.batch import load_batch
from openplaytest.core.batch_store import _PAGE_SIZE, SCHEMA, BatchStore


def live(count):
    attempts = [
        dict(run_id=f"20261215T{i:012d}Z", round=i, status="PASS", steps=3, p0=0, p1=1)
        for i in range(1, count + 1)
    ]
    attempts[-1]["status"] = "RUNNING"
    return dict(
        schema=SCHEMA,
        batch_id="a" * 32,
        project_name="巡检",
        config_sha256="b" * 64,
        build_meta={},
        formats=[],
        limit=count + 1,
        seconds=None,
        elapsed_sec=1.5,
        completed=count - 1,
        status="RUNNING",
        attempts=attempts,
    )


def test_bound_live_checkpoints_and_finish_with_full_history(tmp_path):
    path = tmp_path / "batch-test.json"
    history = path.with_suffix(".history")
    store = BatchStore(path)
    small = live(_PAGE_SIZE)
    store.checkpoint(small)
    assert json.loads(path.read_text("utf8")) == small
    assert not history.exists()

    data = live(3 * _PAGE_SIZE + 1)
    store.checkpoint(data)
    committed = json.loads(path.read_text("utf8"))
    assert committed["history_count"] == 3 * _PAGE_SIZE
    assert committed["attempts"] == data["attempts"][-1:]
    assert len(list(history.glob("*.json"))) == 3
    assert load_batch(path) == data

    resumed = BatchStore(path)
    assert resumed.read() == data
    data["attempts"][-1]["steps"] += 1
    data["elapsed_sec"] += 12
    with patch("openplaytest.core.batch_store._atomic_text", side_effect=AssertionError("rewrote page")):
        resumed.checkpoint(data)
    assert load_batch(path) == data

    with patch("openplaytest.core.batch_store._atomic_json", side_effect=OSError("full")):
        with pytest.raises(OSError):
            resumed.finish(data)
    assert load_batch(path) == data
    resumed.finish(data)
    assert json.loads(path.read_text("utf8")) == data
    assert not history.exists()


def test_unpublished_page_never_advances_an_existing_checkpoint(tmp_path):
    path = tmp_path / "batch-test.json"
    store = BatchStore(path)
    previous = live(2 * _PAGE_SIZE)
    store.checkpoint(previous)
    updated = live(2 * _PAGE_SIZE + 1)
    with patch("openplaytest.core.batch_store._atomic_json", side_effect=OSError("full")):
        with pytest.raises(OSError):
            store.checkpoint(updated)
    assert len(list(path.with_suffix(".history").glob("*.json"))) == 2
    assert load_batch(path) == previous
    recovered = BatchStore(path)
    assert recovered.read() == previous
    recovered.checkpoint(updated)
    assert load_batch(path) == updated
    recovered.finish(updated)
    assert not path.with_suffix(".history").exists()


@pytest.mark.parametrize("damage", ["missing", "content", "digest", "length", "schema", "pass"])
def test_corrupt_history_cannot_be_summarized(tmp_path, damage):
    path = tmp_path / "batch-test.json"
    data = live(2 * _PAGE_SIZE + 1)
    BatchStore(path).checkpoint(data)
    header = json.loads(path.read_text("utf8"))
    directory = path.with_suffix(".history")
    head = directory / (header["history"] + ".json")
    oldest = directory / (json.loads(head.read_bytes())["previous"] + ".json")
    if damage == "missing":
        oldest.unlink()
    elif damage == "content":
        oldest.write_bytes(oldest.read_bytes() + b" ")
    elif damage == "digest":
        header["history"] = "../untrusted"
    elif damage == "length":
        header["history_count"] -= _PAGE_SIZE
    elif damage == "schema":
        header["schema"] = SCHEMA
    else:
        header["status"] = "PASS"
    path.write_text(json.dumps(header), encoding="utf8")
    with pytest.raises((ValueError, OSError)):
        load_batch(path)
    assert main(["summarize", str(tmp_path), "--fail-on", "none"]) == 2


def test_cleanup_leaves_unreferenced_files_and_skips_busy_pages(tmp_path, monkeypatch):
    path = tmp_path / "batch-test.json"
    writer = BatchStore(path)
    data = live(2 * _PAGE_SIZE + 1)
    writer.checkpoint(data)
    directory = path.with_suffix(".history")
    unrelated = directory / "other.json"
    unrelated.write_bytes(b"keep")
    head = json.loads(path.read_bytes())["history"]
    busy = directory / (json.loads((directory / f"{head}.json").read_bytes())["previous"] + ".json")
    original = type(path).unlink

    def unlink(file, *args, **kwargs):
        if file == busy:
            raise PermissionError("reader in progress")
        return original(file, *args, **kwargs)

    monkeypatch.setattr(type(path), "unlink", unlink)
    writer.finish(data)
    assert load_batch(path) == data
    assert set(directory.iterdir()) == {unrelated, busy}
    assert unrelated.read_bytes() == b"keep"


def test_concurrent_reader_can_switch_to_committed_manifest(tmp_path):
    path = tmp_path / "batch-test.json"
    writer = BatchStore(path)
    data = live(_PAGE_SIZE + 1)
    writer.checkpoint(data)
    reader = BatchStore(path)
    original = reader._read_pages

    def finish_then_read(header):
        writer.finish(data)
        return original(header)

    with patch.object(reader, "_read_pages", finish_then_read):
        assert reader.read() == data


def test_history_directory_link_rejected_before_writing(tmp_path):
    path = tmp_path / "batch-test.json"
    other = tmp_path / "other"
    other.mkdir()
    try:
        path.with_suffix(".history").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are unavailable")
    with pytest.raises(ValueError, match="Symlink"):
        BatchStore(path).checkpoint(live(_PAGE_SIZE + 1))
    assert not list(other.iterdir())
