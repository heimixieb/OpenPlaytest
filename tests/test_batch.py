"""Public batch entry points, crash windows, evidence and budget accounting."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from openplaytest.cli import main
from openplaytest.core import batch
from openplaytest.core.batch_report import summarize_batch
from openplaytest.core.report import ReportGenerator


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENPLAYTEST_OUTPUT_DIR", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    config = tmp_path / "game.json"
    artifact = tmp_path / "asset"
    artifact.write_bytes(b"1")
    write(
        config,
        {
            "project_name": "Example <unsafe> & test",
            "brain": {"script_steps": [{"op": "get_state"}, {"op": "get_state"}]},
            "capture": {"backend": "synthetic"},
            "sentinels": {"enable_visual_glitch": False, "enable_stuck": False},
            "blackbox": {"relogin_deadlock_check": False},
            "runner": {"build_files": {"asset": str(artifact)}, "env": {"TOKEN": "secret123"}},
            "adapter": {"token": "secret456"},
            "report": {"output_dir": str(tmp_path)},
        },
    )
    return ["run", str(config), "--quiet"]


def manifest(root):
    (path,) = root.glob("batch-????????????????????????????????.json")
    return path


def interrupt(game, root):
    with patch.object(ReportGenerator, "checkpoint", side_effect=KeyboardInterrupt):
        assert main([*game, "--loop", "2"]) == 130
    return manifest(root)


def test_resume_interrupt_gate_lock_and_secrets(game, tmp_path):
    path = interrupt(game, tmp_path)
    first = read(path)["attempts"][0]
    assert first["status"] == "ABORTED"
    record = tmp_path / first["run_id"] / "patrol_result.json"
    assert read(record)["status"] == "ABORTED"
    assert main(["summarize", str(path), "--fail-on", "none"]) == 1
    resume = [*game, "--resume", str(path)]
    with batch.batch_lock(path):
        assert main(resume) == 1
    assert main(resume + ["--loop", "9"]) == 1
    assert main(resume + ["--set", "brain.min_successful_actions=1"]) == 1
    (tmp_path / "asset").write_bytes(b"2")
    assert main(resume) == 1
    (tmp_path / "asset").write_bytes(b"1")
    assert main(resume) == 0
    assert main(resume) == 1
    assert "secret" not in path.read_text(encoding="utf8")
    assert read(record)["status"] == "ABORTED"
    report = summarize_batch(path)
    assert report["passed"] and report["recovered"] == 1
    assert [a["round"] for a in report["attempts"]] == [1, 1, 2]
    assert main(["summarize", str(tmp_path)]) == 0
    assert "&lt;unsafe&gt;" in path.with_suffix(".html").read_text(encoding="utf8")


@pytest.mark.parametrize(
    "override,status",
    [
        ('brain.script_steps=[{"op":"assert_scene","scene":"missing"}]', "FAIL"),
        ("brain.min_successful_actions=99", "INCONCLUSIVE"),
    ],
)
def test_terminal_failure(game, tmp_path, override, status):
    args = [*game, "--set", override]
    assert main([*args, "--loop", "3"]) == 1
    path = manifest(tmp_path)
    assert read(path)["status"] == status
    assert main([*args, "--resume", str(path)]) == 1
    assert len(read(path)["attempts"]) == 1
    assert not summarize_batch(path, "none")["passed"]


def test_resume_commit_before_manifest_and_corrupt_result(game, tmp_path):
    assert main([*game, "--loop", "1"]) == 0
    path = manifest(tmp_path)
    data = read(path)
    data.update(status="RUNNING", completed=0)
    data["attempts"][0]["status"] = "RUNNING"
    write(path, data)
    assert main([*game, "--resume", str(path)]) == 0
    assert len(read(path)["attempts"]) == 1
    (result,) = tmp_path.glob("*/patrol_result.json")
    write(result, {"run_id": "unrelated"})
    assert main(["summarize", str(path)]) != 0


def test_report_write_failure_keeps_partial(game, tmp_path):
    with patch("openplaytest.core.report._html_report", side_effect=OSError("disk full")):
        assert main([*game, "--loop", "1"]) == 1
    path = manifest(tmp_path)
    assert not summarize_batch(path)["passed"]
    (checkpoint,) = tmp_path.glob("*/patrol_result.json")
    assert read(checkpoint)["partial"]
    assert main([*game, "--resume", str(path)]) == 0
    assert read(checkpoint)["partial"]


def test_budget_counts_active_time_only(game, tmp_path, monkeypatch):
    from types import SimpleNamespace

    now = [1.0]
    monkeypatch.setattr(
        batch,
        "time",
        SimpleNamespace(
            monotonic=lambda: now[0],
            time=lambda: now[0],
        ),
    )
    original = ReportGenerator.checkpoint

    def checkpoint(self, result):
        now[0] += 1
        original(self, result)
        if now[0] == 2:
            raise KeyboardInterrupt

    with patch.object(ReportGenerator, "checkpoint", checkpoint):
        assert main([*game, "--until-minutes", "0.05"]) == 130
        path = manifest(tmp_path)
        now[0] += 3600
        assert main([*game, "--resume", str(path)]) == 0
    assert read(path)["elapsed_sec"] == 3 and read(path)["completed"] == 1


def test_unclean_shutdown_in_second_round(game, tmp_path):
    # Exercise process death without running finally blocks or unlocking by hand.
    code = """
import os, sys
from pathlib import Path
from openplaytest.cli import main
from openplaytest.core.report import ReportGenerator
original = ReportGenerator.checkpoint
def stop(self, result):
    original(self, result)
    if len(list(Path(result.output_dir).parent.glob("*/patrol_result.json"))) == 2:
        os._exit(37)
ReportGenerator.checkpoint = stop
sys.exit(main(sys.argv[1:]))
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    cmd = [sys.executable, "-c", code, *game, "--loop", "3"]
    assert subprocess.run(cmd, env=env, timeout=30).returncode == 37
    path = manifest(tmp_path)
    prior = {p: p.read_bytes() for p in tmp_path.glob("*/patrol_result.json")}
    assert not summarize_batch(path)["passed"]
    assert main([*game, "--resume", str(path)]) == 0
    assert all(p.read_bytes() == old for p, old in prior.items())
    report = summarize_batch(path)
    assert [a["round"] for a in report["attempts"]] == [1, 2, 2, 3]
    assert report["recovered"] == 1 and report["passed"]


def test_process_death_after_first_paged_checkpoint(game, tmp_path):
    from openplaytest.core.batch_store import _PAGE_SIZE

    stop_at = _PAGE_SIZE + 1
    code = """
import os, sys
from openplaytest.cli import main
from openplaytest.core.batch_store import BatchStore
original = BatchStore.checkpoint
def stop(self, data):
    original(self, data)
    if len(data["attempts"]) == int(sys.argv[1]) and data["attempts"][-1]["steps"] == 1:
        os._exit(38)
BatchStore.checkpoint = stop
sys.exit(main(sys.argv[2:]))
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    cmd = [sys.executable, "-c", code, str(stop_at), *game, "--loop", str(stop_at)]
    assert subprocess.run(cmd, env=env, timeout=60).returncode == 38
    path = manifest(tmp_path)
    header = read(path)
    assert header["history_count"] == _PAGE_SIZE
    assert len(header["attempts"]) == 1 and header["attempts"][0]["steps"] == 1
    assert main(["summarize", str(tmp_path)]) == 1
    first = batch.load_batch(path)["attempts"][0]
    result = tmp_path / first["run_id"] / "patrol_result.json"
    previous = result.read_bytes()
    resume = [*game, "--resume", str(path)]
    page = path.with_suffix(".history") / (header["history"] + ".json")
    original = page.read_bytes()
    assert b"secret" not in original
    page.write_bytes(original + b" ")
    assert main(resume) == 1
    page.write_bytes(original)
    result.write_bytes(b"{}")
    assert main(resume) == 1
    result.write_bytes(previous)
    assert main(resume) == 0
    assert result.read_bytes() == previous
    assert not path.with_suffix(".history").exists()
    final = read(path)
    assert final["schema"] == batch.SCHEMA and final["completed"] == stop_at
    assert final["elapsed_sec"] == read(path.with_suffix(".summary.json"))["elapsed_sec"]
    assert len(final["attempts"]) == stop_at + 1
    assert [r["status"] for r in final["attempts"][-2:]] == ["ABORTED", "PASS"]
    assert summarize_batch(path)["recovered"] == 1


def test_measure_checkpoint_sizes_on_both_sides_of_rollover(tmp_path, capsys):
    from openplaytest.core.batch_store import _PAGE_SIZE

    args = ["measure", "writes", "--directory", str(tmp_path), "--samples", "1", "--rounds"]
    assert main([*args, str(_PAGE_SIZE), str(_PAGE_SIZE + 1)]) == 0
    small, large = json.loads(capsys.readouterr().out)["writes"]
    assert small["checkpoint_bytes"] == small["full_bytes"]
    assert large["history_pages"] == 1 and large["history_bytes"] > 0
    assert large["checkpoint_bytes"] < large["full_bytes"]
    assert main([*args, "0"]) == 1
    assert "positive" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_measure_clip_storage_includes_interrupted_attempts(game, tmp_path, capsys):
    path = interrupt(game, tmp_path)
    assert main([*game, "--resume", str(path)]) == 0
    snapshot = path.read_bytes()
    interrupted, first, _ = read(path)["attempts"]
    old = tmp_path / interrupted["run_id"] / "clips" / "old"
    current = tmp_path / first["run_id"] / "clips" / "shared"
    for folder in (old, current):
        folder.mkdir(parents=True)
        (folder / "keyframe.png").write_bytes(b"abc")
        (folder / "clip_manifest.json").write_bytes(b"{}")
        (folder / "repro.jsonl").write_bytes(b"")
    (current / "replay.mp4").write_bytes(b"1234")
    (old / "staging").mkdir()
    (old / "staging" / "replay.mp4").write_bytes(b"incomplete")
    other = tmp_path / "other" / "clips" / "unrelated"
    other.mkdir(parents=True)
    (other / "replay.mp4").write_bytes(b"ignore")
    capsys.readouterr()
    assert main(["measure", "clips", str(path)]) == 0
    usage = json.loads(capsys.readouterr().out)
    assert usage["files"] == 8
    assert usage["total_bytes"] == 24 and usage["interrupted_bytes"] == 15
    assert usage["bytes_by_type"]["other"] == 10
    assert usage["clip_directories"] == 2 and usage["videos"] == 1
    assert usage["bytes_by_type"]["keyframes"] == 6
    assert usage["bytes_per_active_hour"] == round(24 * 3600 / usage["elapsed_sec"])
    assert path.read_bytes() == snapshot


def test_measure_clips_rejects_linked_files(game, tmp_path, capsys):
    assert main([*game, "--loop", "1"]) == 0
    path = manifest(tmp_path)
    folder = tmp_path / read(path)["attempts"][0]["run_id"] / "clips" / "sample"
    folder.mkdir(parents=True)
    try:
        (folder / "keyframe.png").symlink_to(tmp_path / "asset")
    except OSError:
        pytest.skip("File symlinks are unavailable")
    capsys.readouterr()
    assert main(["measure", "clips", str(path)]) == 1
    result = capsys.readouterr()
    assert not result.out and "Linked clip artifact" in result.err


def test_overview_failure_is_resumable_without_game_replay(game, tmp_path):
    with patch("openplaytest.core.batch_report.render_html", side_effect=OSError("disk full")):
        assert main([*game, "--loop", "1"]) == 1
    path = manifest(tmp_path)
    assert not summarize_batch(path)["passed"]
    with patch.object(batch.PatrolOrchestrator, "run", side_effect=AssertionError("replayed")):
        assert main([*game, "--resume", str(path)]) == 0
    assert summarize_batch(path)["passed"]


def test_interrupted_findings_excluded_from_gate(game, tmp_path):
    path = interrupt(game, tmp_path)
    first = read(path)["attempts"][0]
    file = tmp_path / first["run_id"] / "patrol_result.json"
    data = read(file)
    data.update(
        p0_count=1,
        p1_count=0,
        findings_unique=1,
        findings_total=1,
        findings=[{"severity": "P0", "fingerprint": "old-crash", "count": 1}],
    )
    write(file, data)
    assert main([*game, "--resume", str(path)]) == 0
    report = summarize_batch(path)
    assert report["passed"] and report["historical_findings"][0]["fingerprint"] == "old-crash"
    assert report["counts"]["P0"] == 0


def test_batch_threshold_checks_earlier_rounds(game, tmp_path):
    config = Path(game[1])
    data = read(config)
    log = tmp_path / "client.log"
    log.write_text("ERROR: sample failure\n", encoding="utf8")
    data["runner"]["client_log_path"] = str(log)
    write(config, data)
    original = batch.PatrolOrchestrator.run

    def run(self):
        result = original(self)
        log.write_text("", encoding="utf8")
        return result

    with patch.object(batch.PatrolOrchestrator, "run", run):
        assert main([*game, "--loop", "2"]) == 0
    report = summarize_batch(manifest(tmp_path), "P1")
    assert report["attempts"][0]["p1"] > report["attempts"][1]["p1"] == 0
    assert not report["passed"]
    assert main(["summarize", str(tmp_path), "--fail-on", "P1"]) == 1
