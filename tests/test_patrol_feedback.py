"""Regressions from long GPU patrols. All sessions and artifacts are local and synthetic."""

from __future__ import annotations

import hashlib
import json
import random
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from openplaytest.adapters.l0_blackbox import L0BlackboxAdapter
from openplaytest.adapters.protocol import L2AdapterClient
from openplaytest.brains.base import PatrolOrchestrator
from openplaytest.cli import main
from openplaytest.config import BlackboxConfig, ConfigError, PlaytestConfig
from openplaytest.core.blackbox import DualSideBlackbox, _ContextIndex
from openplaytest.core.build_info import build_digest
from openplaytest.core.capture import make_synthetic_ppm_bytes
from openplaytest.core.diff import compare_run_dicts, render_diff_markdown
from openplaytest.core.exporter import render_agent_brief
from openplaytest.core.log_matcher import LogMatcher
from openplaytest.guardrail import scan_release_tree
from openplaytest.sdk import PlaytestSession
from openplaytest.types import FrameSample, GameStateSnapshot, LogEvent, Severity


def patrol(tmp_path, steps, **overrides):
    return PlaytestConfig.from_dict({
        "report": {"output_dir": str(tmp_path), "checkpoint_after_step": True},
        "blackbox": {"relogin_deadlock_check": False},
        "sentinels": {"enable_visual_glitch": False, "enable_stuck": False},
        "brain": {"script_steps": steps},
        "capture": {"backend": "synthetic"},
        **overrides,
    })


def test_trace_survives_split_polls_and_pairs_by_frame(tmp_path):
    client = tmp_path / "boot.log"
    cfg = BlackboxConfig(client_ignore_patterns=["STEP context"], max_sample_message_chars=180)
    box = DualSideBlackbox(cfg, client)
    try:
        trace = "Traceback (most recent call last):\n" + '  File "hook.py", line 4, in wrap\n' * 60
        client.write_text(trace, encoding="utf-8")
        assert box.poll_logs() == []
        worker = box.matcher.process
        bottom = '  File "menu.py", line 71, in show\nKeyError: missing'
        with client.open("a", encoding="utf-8") as stream:
            stream.write(bottom + "\nSTEP context Error: KeyError: missing\n")
        event, = box.poll_logs()
        assert box.matcher.process is worker
        assert box.ignored["client"] == 1
        adapter = LogEvent(event.ts + .2, "client", "ERROR", "KeyError: missing", stack=bottom)
        box.ingest_event(adapter)
        finding, = box.findings()
        assert finding.count == 1
        assert finding.meta["sources"] == ["client_log", "adapter"]
        assert finding.meta["paired_events"] == 1
        assert finding.sample_message.startswith("Traceback")
        assert finding.sample_message.endswith(bottom)
        assert len(finding.sample_message) <= 180
        assert "KeyError: missing" in finding.title
        box.ingest_event(adapter)
        assert finding.count == 2
        adapter.stack = bottom.replace("71", "72")
        box.ingest_event(adapter)
        assert len(box.findings()) == 2
    finally:
        box.close()
    assert worker.poll() is not None


def test_timestamped_trace_pairs_with_adapter_and_ignored_root_is_suppressed(tmp_path):
    path = tmp_path / "client.log"
    prefix = "[2026-12-12 14:30:00] [ERROR] "
    trace = ["Traceback (most recent call last):", '  File "foo.py", line 10, in check',
             "    return data[key]", "KeyError: required"]
    path.write_text("".join(prefix + line + "\n" for line in trace), encoding="utf-8")
    box = DualSideBlackbox(BlackboxConfig(client_ignore_patterns=["KeyError: optional"]), path)
    try:
        event, = box.poll_logs()
        box.ingest_event(LogEvent(event.ts, "adapter", "ERROR", trace[-1], stack="\n".join(trace)))
        finding, = box.findings()
        assert finding.count == 1 and finding.meta["paired_events"] == 1
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(trace[:-1]) + "\nKeyError: optional\n")
        assert box.poll_logs() == []
        assert box.ignored["client"] == 1
    finally:
        box.close()


@pytest.mark.parametrize("adapter_first", [True, False])
def test_dense_trace_burst_pairs_by_count_in_either_order(adapter_first):
    box = DualSideBlackbox(BlackboxConfig(cross_source_window_sec=1.0))
    trace = 'Traceback (most recent call last):\n  File "menu.py", line 9, in show\nKeyError: '
    samples = [trace + key for key in ("red", "blue", "green")]
    batch = LogEvent(10.2, "client", "ERROR", samples[0], first_ts=10, count=877, samples=samples)
    try:
        if adapter_first:
            box.ingest_event(batch)
        for i in range(880):
            box._record_event(LogEvent(10 + i / 5000, "client", "ERROR", samples[0]))
        if not adapter_first:
            box.ingest_event(batch)
        finding, = box.findings()
        assert finding.count == 880
        assert finding.meta["samples"] == samples
        assert finding.meta["paired_events"] == 877
        # Long batches have no individual timestamps and cannot safely be paired.
        box.ingest_event(LogEvent(10.2, "client", "ERROR", samples[0], first_ts=5, count=100))
        assert finding.count == 980
        with pytest.raises(ValueError, match="samples"):
            LogEvent(1, "client", "ERROR", "bad", samples=["bad"] * 4)
    finally:
        box.close()


def test_group_paths_protect_fatal_and_keep_samples(tmp_path):
    cfg = BlackboxConfig(normalize_resource_paths=True, server_ignore_patterns=["noise"])
    server = tmp_path / "server.log"
    server.write_text("ERROR: noise\nFATAL: noise\n", encoding="utf-8")
    box = DualSideBlackbox(cfg, server_log_path=server)
    try:
        box.poll_logs()
        box.ingest_events([
            LogEvent(i, "client", "ERROR", f"texture missing path=building/{chr(97+i)}.png")
            for i in range(16)
        ])
        critical, resource = box.findings()
        assert critical.severity == Severity.P0
        assert resource.count == 16
        assert len(resource.meta["samples"]) == 3
        assert box.ignored["server"] == 1
    finally:
        box.close()


def test_index_matches_nearest_lines_even_with_ties_and_clock_skew():
    rng = random.Random(20261212)
    for _ in range(80):
        entries = [(rng.randrange(-5, 6), str(i)) for i in range(rng.randrange(1, 100))]
        split = rng.randrange(len(entries))
        index = _ContextIndex(entries[:split], entries[split:])
        for anchor in (None, 0, len(entries) - split - 1):
            for limit in (0, 1, 8, 100):
                ts = rng.choice([0, 1.5, 9])
                ranked = sorted(
                    (abs(t - ts), -i if anchor is None else abs(i - split - anchor), i)
                    for i, (t, _) in enumerate(entries) if abs(t - ts) <= 3
                )
                expected = [entries[i][1] for i in sorted(i for _, _, i in ranked[:limit])]
                assert index.select(ts, anchor, 3, limit) == expected


def test_worker_timeout_keeps_completed_lines_and_recovers():
    matcher = LogMatcher()
    try:
        assert matcher.match(["first"], ("first",)) == {0: 1}
        child = matcher.process
        assert matcher.match(["first", "a" * 100 + "!"], ("first", "(a+)+$"), timeout=.3) == {0: 1}
        assert matcher.incomplete_batches == 1
        assert child.poll() is not None
        assert matcher.match(["next"], ("next",)) == {0: 1}
        assert matcher.process is not child
    finally:
        matcher.close()


def test_checkpoint_survives_interruption_and_cannot_pass_diff(tmp_path):
    cfg = patrol(tmp_path, [{"op": "get_state"}, {"op": "get_state"}])
    adapter = L0BlackboxAdapter()
    adapter.get_state = Mock(side_effect=[GameStateSnapshot(1), KeyboardInterrupt])
    with pytest.raises(KeyboardInterrupt):
        PatrolOrchestrator(cfg, adapter=adapter, quiet=True).run()
    saved = json.loads(next(tmp_path.glob("*/patrol_result.json")).read_text(encoding="utf-8"))
    assert saved["partial"] and not saved["ok"] and saved["status"] == "INCONCLUSIVE"
    assert saved["steps_total"] == 1
    with pytest.raises(ValueError, match="partial"):
        compare_run_dicts(saved, saved)


def test_failed_atomic_replace_keeps_previous_checkpoint(tmp_path):
    from openplaytest.core.report import _atomic_json

    result = tmp_path / "patrol_result.json"
    _atomic_json(result, {"partial": True})
    with patch.object(Path, "replace", side_effect=OSError("interrupted")), pytest.raises(OSError):
        _atomic_json(result, {"partial": False})
    assert json.loads(result.read_text(encoding="utf-8")) == {"partial": True}
    assert not list(tmp_path.glob(".patrol-*"))


def test_sdk_publishes_progress_and_evaluates_coverage(tmp_path):
    cfg = patrol(tmp_path, [], runner={"build_meta": {"version": "demo"}})
    cfg.brain.min_successful_actions = 1
    with PlaytestSession(cfg) as session:
        session.expect_scene("l0_blackbox")
        path = next(tmp_path.glob("*/patrol_result.json"))
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["partial"] and saved["steps_total"] == 1
        assert saved["build_meta"] == {"version": "demo"}
    result = json.loads(path.read_text(encoding="utf-8"))
    assert not result["partial"] and result["status"] == "INCONCLUSIVE"
    assert result["steps"][-1]["name"] == "action_coverage"


def test_storm_shares_real_frame_retains_counts_and_detects_gaps(tmp_path):
    cfg = patrol(tmp_path, [{"op": "get_state"}, {"op": "get_state"}])
    cfg.blackbox.max_dashcam_clips_per_run = 1
    adapter = L0BlackboxAdapter()
    now = time.time()
    adapter.drain_errors = Mock(side_effect=[
        [LogEvent(now, "client", "ERROR", f"bug_{i}", seq=i) for i in range(1, 51)],
        [LogEvent(now, "client", "ERROR", "lost", count=877, first_ts=now-5, seq=101)],
        [],
    ])
    capturer = Mock()
    capturer.capture.return_value = FrameSample(
        now, 128, 72, "0", image_bytes=make_synthetic_ppm_bytes(128, 72, (4, 5, 6)), image_format="ppm",
    )
    result = PatrolOrchestrator(cfg, adapter=adapter, capturer=capturer, quiet=True).run()
    assert result.status == "INCONCLUSIVE" and not result.ok
    assert result.telemetry["dropped_events"] == 50
    assert len(result.findings) == 51
    folder = Path(result.output_dir)
    clip, = (folder / "clips").iterdir()
    frame = clip / "keyframe.png"
    assert frame.read_bytes().startswith(b"\x89PNG")
    assert frame.stat().st_size < 1000
    assert sum(f.screenshot_path == str(frame) for f in result.findings) == 50
    lost = next(f for f in result.findings if f.sample_message == "lost")
    assert lost.count == 877 and lost.first_seen_ts == now - 5
    assert lost.meta["dashcam_skipped"] == "clip limit"
    assert lost.meta["step"] == "get_state"
    saved = json.loads((folder / "patrol_result.json").read_text(encoding="utf-8"))
    assert saved["partial"] is False and saved["findings_total"] == 927
    assert not list(folder.glob(".patrol-*"))


def test_disconnect_is_hard_even_with_retries_and_continue_on_error(tmp_path):
    cfg = patrol(tmp_path, [
        {"op": "wait_for_scene", "scene": "world", "timeout_sec": 90, "retries": 3,
         "continue_on_error": True},
        {"op": "invoke", "action": "must_not_run"},
    ])
    cfg.blackbox.fail_on_disconnect = True
    adapter = L0BlackboxAdapter()
    adapter.get_state = Mock(return_value=GameStateSnapshot(1, extra={"net_connected": False}))
    adapter.invoke_action = Mock()
    result = PatrolOrchestrator(cfg, adapter=adapter, quiet=True).run()
    assert result.status == "FAIL" and len(result.steps) == 1
    assert "net_connected=false" in result.steps[0].detail
    adapter.get_state.assert_called_once()
    adapter.invoke_action.assert_not_called()


def test_rpc_top_level_net_connected():
    client = L2AdapterClient()
    with patch.object(client, "_request", return_value={"net_connected": False, "extra": {"region": 3}}):
        assert client.get_state().extra == {"net_connected": False, "region": 3}
    with patch.object(client, "_request", return_value={"errors": [], "dropped_error_count": 42}):
        assert client.drain_errors() == []
        assert client.dropped_error_count == 42


def test_existing_append_log_is_skipped_but_rewritten_file_is_read(tmp_path):
    path = tmp_path / "game.log"
    path.write_text("FATAL: old\n", encoding="utf-8")
    box = DualSideBlackbox(BlackboxConfig(), path)
    try:
        box.mark_start()
        with path.open("a", encoding="utf-8") as stream:
            stream.write("ERROR: current\n")
        assert [e.message for e in box.poll_logs()] == ["ERROR: current"]
        box.mark_start()
        path.write_text("ERROR: replacement longer than previous file\n", encoding="utf-8")
        assert [e.message for e in box.poll_logs()] == ["ERROR: replacement longer than previous file"]
    finally:
        box.close()


def test_adapter_cumulative_drop_counter_is_not_summed_across_polls(tmp_path):
    cfg = patrol(tmp_path, [{"op": "get_state"}, {"op": "get_state"}])
    adapter = L0BlackboxAdapter()
    adapter.get_state = Mock(return_value=GameStateSnapshot(1, extra={"dropped_error_count": 42}))
    result = PatrolOrchestrator(cfg, adapter=adapter, quiet=True).run()
    assert result.status == "INCONCLUSIVE"
    assert result.telemetry["dropped_events"] == 42


def test_server_disconnect_can_stop_wait_without_client_crash(tmp_path):
    cfg = patrol(tmp_path, [{"op": "wait", "seconds": 90}])
    log = tmp_path / "server.log"
    log.write_text("session test-1 peer-closed\n", encoding="utf-8")
    cfg.runner.server_log_path = str(log)
    cfg.blackbox.fail_on_disconnect = True
    cfg.blackbox.server_disconnect_patterns = ["session test-1 peer-closed"]
    with patch("openplaytest.brains.scripted.sleep", side_effect=AssertionError("did not stop")):
        result = PatrolOrchestrator(cfg, quiet=True).run()
    assert result.status == "FAIL"
    assert "server disconnect marker" in result.steps[0].detail


def test_finish_reads_backlog_and_unterminated_root_cause(tmp_path):
    log = tmp_path / "client.log"
    log.write_text("normal\n" * 4095 + "Traceback (most recent call last):\n"
                   '  File "panel.py", line 8, in open\nKeyError: missing', encoding="utf-8")
    box = DualSideBlackbox(BlackboxConfig(), log)
    try:
        box.finish_logs()
        finding, = box.findings()
        assert finding.title.endswith("KeyError: missing")
        assert box.unread_bytes == 0
    finally:
        box.close()


def test_insufficient_action_coverage_is_not_clean_even_without_errors(tmp_path):
    cfg = patrol(tmp_path, [{"op": "invoke", "action": "probe", "continue_on_error": True}])
    cfg.brain.min_successful_actions = 1
    result = PatrolOrchestrator(cfg, quiet=True).run()
    assert not result.findings
    assert result.status == "INCONCLUSIVE"
    assert result.steps[-1].name == "action_coverage"
    assert result.telemetry["successful_actions"] == 0
    brief = render_agent_brief(result.to_dict(), tmp_path)
    assert "INCONCLUSIVE" in brief and "Check preconditions" in brief


def test_doctor_reports_missing_gpu_without_affecting_default_mode(capsys):
    with patch("openplaytest.core.cloud_doctor.cloud_checks", return_value=[
        ("NVIDIA", "driver unavailable", True, False),
    ]) as checks:
        assert main(["doctor", "--colab"]) == 1
        checks.assert_called_once_with(colab=True)
        assert "[MISSING] driver unavailable" in capsys.readouterr().out
        assert main(["doctor"]) == 0
        checks.assert_called_once()


def test_cleanup_details_step_links_and_compact_context(tmp_path):
    cfg = patrol(tmp_path, [{"op": "invoke", "action": "probe", "label": "menu", "continue_on_error": True}])
    cfg.brain.after_each_step = {"op": "invoke", "action": "dismiss"}
    adapter = L0BlackboxAdapter()
    adapter.invoke_action = Mock(side_effect=[
        {"ok": False, "detail": "probe failed", "clicked": [
            {"ok": True}, {"ok": False, "method": "open_map", "error": "missing node"},
        ]}, {"ok": True},
    ])
    adapter.drain_errors = Mock(side_effect=[[LogEvent(time.time(), "client", "ERROR", "broken")], []])
    result = PatrolOrchestrator(cfg, adapter=adapter, quiet=True).run()
    step, = result.steps
    assert step.soft_failed and "clicked open_map → missing node" in step.detail
    assert step.data["cleanup"]["ok"]
    assert adapter.invoke_action.call_args.args == ("dismiss", {})
    result.findings[0].client_context = ["same error"] * 25 + ["rare"]
    text = render_agent_brief(result.to_dict(), tmp_path, max_context_lines=2)
    assert "**Step:** menu" in text
    assert text.count("same error") == 1 and "repeated 24 more times" in text and "rare" in text


def test_build_mismatch_fails_before_launch_and_surfaces_in_diff(tmp_path):
    tree = tmp_path / "client"
    tree.mkdir()
    target = tree / "patch.py"
    target.write_bytes(b"current")
    cfg = patrol(tmp_path, [{"op": "get_state"}], runner={
        "cwd": str(tmp_path), "build_meta": {"commit": "abc", "api_token": "private"},
        "build_files": {"scripts": "client", "patch": "client/patch.py"},
        "expected_sha256": {"scripts": build_digest(tree)},
    })
    baseline = PatrolOrchestrator(cfg, quiet=True).run()
    assert baseline.ok and baseline.build_meta["sha256.patch"] == hashlib.sha256(b"current").hexdigest()
    assert "api_token" not in baseline.build_meta
    target.write_bytes(b"stale")
    runner = Mock()
    result = PatrolOrchestrator(cfg, runner=runner, quiet=True).run()
    runner.start.assert_not_called()
    assert not result.ok and "Build mismatch" in result.steps[0].detail
    diff = compare_run_dicts(baseline.to_dict(), result.to_dict())
    text = render_diff_markdown(diff)
    assert baseline.build_meta["sha256.scripts"] in text
    assert result.build_meta["sha256.scripts"] in text


def test_cli_loop_and_exports(tmp_path, monkeypatch):
    config = tmp_path / "test.json"
    config.write_text(json.dumps({"brain": {"script_steps": [{"op": "get_state"}]}}), encoding="utf-8")
    monkeypatch.setenv("OPENPLAYTEST_OUTPUT_DIR", str(tmp_path / "unused"))
    assert main([
        "run", str(config), "--quiet", "--output-dir", str(tmp_path), "--loop", "2",
        "--set", "capture.backend=synthetic", "--set", "runner.plugin_options.client_root=/content/1112",
        "--set", "report.checkpoint_after_step=true", "--env", "DISPLAY=:99", "--skip-relogin",
        "--export", "agent-brief,github-issue",
    ]) == 0
    saved = list(tmp_path.glob("*/patrol_result.json"))
    assert len(saved) == 2 and not (tmp_path / "unused").exists()
    for path in saved:
        assert json.loads(path.read_text(encoding="utf-8"))["steps_total"] == 1
        assert (path.parent / "agent_brief.md").is_file() and (path.parent / "github_issue.md").is_file()
    assert main(["run", str(config), "--set", "blackbox.typo=true"]) == 1
    assert main(["run", str(config), "--loop", "0"]) == 1


def test_strict_guardrail_and_bounded_binary_fallback(tmp_path):
    script = tmp_path / "client.py"
    script.write_bytes(b"\xff\x81opaque")
    assert not scan_release_tree(tmp_path).ok
    report = scan_release_tree(tmp_path, binary_fallback=True)
    assert report.ok and report.binary_scanned_files == 1 and not report.skipped_files
    script.write_bytes(b"\x00" * 65534 + b"OpEnPlAyTeSt_AgEnT" + "19731".encode("utf-16-le"))
    report = scan_release_tree(tmp_path, binary_fallback=True)
    assert not report.ok and {v.pattern for v in report.violations} == {"OPENPLAYTEST_AGENT", "19731"}
    assert scan_release_tree(tmp_path, binary_fallback=True, max_findings=1).truncated


@pytest.mark.parametrize("raw", [
    {"blackbox": {"client_ignore_patterns": ["["]}},
    {"blackbox": {"max_dashcam_clips_per_run": -1}},
    {"blackbox": {"server_ignore_patterns": [""]}},
    {"brain": {"after_each_step": {"op": "wait"}}},
    {"runner": {"expected_sha256": {"oops": "0" * 64}}},
    {"report": {"generate_json": False, "checkpoint_after_step": True}},
])
def test_configuration_rejects_unsafe_or_ambiguous_settings(raw):
    with pytest.raises(ConfigError):
        PlaytestConfig.from_dict(raw)
