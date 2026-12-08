"""Cover regression reports, starter projects, and replay without a game runtime."""

from __future__ import annotations

import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from openplaytest.ci_summary import load_patrol_result_json
from openplaytest.cli import main as cli_main
from openplaytest.config import ReportConfig, load_config
from openplaytest.core.diff import (
    DIFF_SUMMARY_MARKER,
    compare_run_dicts,
    evaluate_diff_gate,
    render_diff_markdown,
    write_diff_bundle,
)
from openplaytest.core.input import DryRunInputDriver
from openplaytest.core.replay import load_repro_actions, replay_repro_trace
from openplaytest.core.report import ReportGenerator
from openplaytest.scaffold import init_project, validate_config_file
from openplaytest.types import AdapterLevel, Finding, FindingCategory, PatrolResult, Severity

COLAB_DIR = Path(__file__).resolve().parents[1] / "deploy" / "colab"
CI_WORKFLOW = ".github/workflows/openplaytest.yml"


def _finding(fingerprint: str, severity: str, title: str, count: int = 1) -> dict:
    return {
        "fingerprint": fingerprint,
        "severity": severity,
        "category": "client_error",
        "source": "client",
        "title": title,
        "count": count,
    }


def _patrol(run_id: str, **overrides: object) -> dict:
    return {"run_id": run_id, "steps_passed": 3, "steps_total": 3, **overrides}


def _stress(run_id: str, clients_passed: int, *findings: dict) -> dict:
    return {
        "run_id": run_id,
        "project_name": "Stress fixture",
        "clients_passed": clients_passed,
        "clients_total": 3,
        "slots": [{"client_id": i, "ok": i <= clients_passed} for i in (1, 2, 3)],
        "aggregated_findings": list(findings),
    }


def _changed_runs() -> tuple[dict, dict]:
    return (
        _patrol(
            "baseline",
            findings=[_finding("old", "P2", "Old warning", 4), _finding("hud", "P1", "HUD blank", 2)],
            telemetry={"fps_avg": 60, "memory_peak_mb": 500},
        ),
        _patrol(
            "candidate",
            findings=[_finding("crash", "P0", "Launch crash"), _finding("hud", "P1", "HUD blank", 5)],
            telemetry={"fps_avg": 45, "memory_peak_mb": 400},
        ),
    )


class TempDirectoryTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def write_json(self, path: Path, data: dict) -> Path:
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def write_trace(self, path: Path, actions: list[dict]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(action) + "\n" for action in actions), encoding="utf-8")
        return path


class DiffTests(TempDirectoryTestCase):
    def test_single_run_findings_and_telemetry(self) -> None:
        diff = compare_run_dicts(*_changed_runs())
        self.assertEqual(diff.mode, "single")
        self.assertEqual((diff.baseline_run_id, diff.candidate_run_id), ("baseline", "candidate"))
        self.assertEqual(diff.baseline_severity_counts, {"P0": 0, "P1": 1, "P2": 1})
        self.assertEqual(diff.candidate_severity_counts, {"P0": 1, "P1": 1, "P2": 0})
        for status, findings, fingerprint, counts in (
            ("new", diff.new_findings, "crash", (0, 1, 1)),
            ("fixed", diff.fixed_findings, "old", (4, 0, -4)),
            ("persisting", diff.persisting_findings, "hud", (2, 5, 3)),
        ):
            with self.subTest(status=status):
                self.assertEqual(len(findings), 1)
                finding = findings[0]
                self.assertEqual((finding.status, finding.fingerprint), (status, fingerprint))
                self.assertEqual(
                    (finding.baseline_count, finding.candidate_count, finding.count_delta), counts
                )

        metrics = {delta.metric: delta for delta in diff.telemetry_deltas}
        for name, expected in (
            ("fps_avg", (60, 45, -15, -25, "FPS", "regressed")),
            ("memory_peak_mb", (500, 400, -100, -20, "MB", "improved")),
        ):
            with self.subTest(metric=name):
                delta = metrics[name]
                self.assertEqual(
                    (
                        delta.baseline,
                        delta.candidate,
                        delta.delta,
                        delta.pct_change,
                        delta.unit,
                        delta.direction,
                    ),
                    expected,
                )

    def test_stress_comparison_uses_aggregates_and_preserves_client_ids(self) -> None:
        baseline = _stress(
            "old-stress",
            3,
            {**_finding("rpc", "P1", "RPC dropped", 2), "meta": {"client_ids": [1]}},
            {**_finding("old", "P2", "Old warning"), "meta": {"client_ids": [3]}},
        )
        candidate = _stress(
            "new-stress",
            2,
            {**_finding("rpc", "P1", "RPC dropped", 4), "meta": {"client_ids": [1, 2]}},
            {**_finding("hud", "P1", "HUD blank", 2), "client_ids": [2, 3]},
        )
        candidate["slots"][2]["patrol_result"] = _patrol(
            "client-3", findings=[_finding("slot-only", "P0", "Slot-only record")]
        )
        diff = compare_run_dicts(baseline, candidate)
        self.assertEqual(diff.mode, "stress")
        self.assertEqual(diff.steps_baseline, {"passed": 3, "total": 3})
        self.assertEqual(diff.steps_candidate, {"passed": 2, "total": 3})
        self.assertEqual([(f.fingerprint, f.client_ids) for f in diff.new_findings], [("hud", ["2", "3"])])
        self.assertEqual([(f.fingerprint, f.client_ids) for f in diff.fixed_findings], [("old", ["3"])])
        self.assertEqual(
            [(f.fingerprint, f.count_delta, f.client_ids) for f in diff.persisting_findings],
            [("rpc", 2, ["1", "2"])],
        )
        clients = next(delta for delta in diff.telemetry_deltas if delta.metric == "clients_passed")
        self.assertEqual((clients.baseline, clients.candidate, clients.delta, clients.direction), (3, 2, -1, "regressed"))

    def test_gate_applies_threshold_and_can_be_disabled(self) -> None:
        baseline = _patrol("baseline")
        for severity, expected in (("P1", True), ("P0", False)):
            with self.subTest(severity=severity):
                candidate = _patrol("candidate", findings=[_finding("new", severity, "New bug")])
                diff = compare_run_dicts(baseline, candidate)
                passed, verdict = evaluate_diff_gate(diff, "P0")
                self.assertEqual(passed, expected)
                self.assertEqual((diff.passed, diff.verdict), (passed, verdict))
                self.assertIn("passed" if expected else "1 new P0 finding(s)", verdict)

        diff = compare_run_dicts(*_changed_runs())
        passed, verdict = evaluate_diff_gate(diff, "none")
        self.assertTrue(passed)
        self.assertIn("Diff gate disabled", verdict)
        with self.assertRaisesRegex(ValueError, "Invalid fail-on-new value"):
            evaluate_diff_gate(diff, "P9")

    def test_gate_fails_on_increased_failed_steps_or_clients(self) -> None:
        for unit, baseline, candidate in (
            ("steps", _patrol("baseline"), _patrol("candidate", steps_passed=2)),
            ("clients", _stress("baseline", 3), _stress("candidate", 2)),
        ):
            with self.subTest(unit=unit):
                diff = compare_run_dicts(baseline, candidate)
                self.assertEqual(diff.new_findings, [])
                passed, verdict = evaluate_diff_gate(diff, "P0")
                self.assertFalse(passed)
                self.assertIn(f"failed {unit} increased from 0 to 1", verdict)
                self.assertTrue(evaluate_diff_gate(diff, "none")[0])

    def test_markdown_summary(self) -> None:
        diff = compare_run_dicts(*_changed_runs())
        markdown = render_diff_markdown(diff)
        self.assertEqual(markdown.splitlines()[0], DIFF_SUMMARY_MARKER)
        for fragment in (
            "![Regression Detected](https://img.shields.io/badge/",
            "## Telemetry Delta",
            "| Metric | Baseline | Candidate | Delta | Change | Direction |",
            "| FPS avg | 60.00 FPS | 45.00 FPS | -15.00 FPS | -25.00% | regressed |",
            "## New Regressions",
            "| Severity | Category | Title | Source | Count | Clients |",
            r"| P0 | client\_error | Launch crash | client | 1 |  |",
            "## Fixed Findings",
            "1 fixed (P0: 0 · P1: 0 · P2: 1).",
        ):
            self.assertIn(fragment, markdown)
        _, heading, section = markdown.partition("\n## Gate verdict\n")
        self.assertTrue(heading)
        verdict = section.split("\n## ", 1)[0].strip()
        self.assertEqual(verdict, "Diff gate failed (--fail-on-new P0): 1 new P0 finding(s)")

    def test_bundle_contains_json_markdown_and_observatory_dashboard(self) -> None:
        diff = compare_run_dicts(*_changed_runs())
        output = self.root / "diff"
        paths = write_diff_bundle(diff, output)
        self.assertEqual(
            {key: Path(path) for key, path in paths.items()},
            {
                "json": output / "diff_result.json",
                "markdown": output / "diff_summary.md",
                "html": output / "diff_report.html",
            },
        )
        self.assertEqual(json.loads(Path(paths["json"]).read_text(encoding="utf-8")), diff.to_dict())
        self.assertEqual(Path(paths["markdown"]).read_text(encoding="utf-8"), render_diff_markdown(diff) + "\n")
        html = Path(paths["html"]).read_text(encoding="utf-8")
        for fragment in (
            'class="topbar"',
            'id="theme-toggle">Light Mode</button>',
            'id="copy-md-btn">Copy Markdown</button>',
            'class="status-pill fail">REGRESSION DETECTED',
            "Severity Breakdown",
            '<svg class="svg-chart"',
            'aria-label="Severity comparison across Baseline, Candidate, and New Regressions"',
            '<table class="delta-table">',
            "Telemetry &amp; Completion Deltas",
            "FPS avg",
            "Findings Diff Explorer",
        ):
            self.assertIn(fragment, html)
        for attribute, values in (
            ("data-status", ("all", "new", "fixed", "persisting")),
            ("data-sev", ("all", "P0", "P1", "P2")),
        ):
            for value in values:
                self.assertRegex(html, rf'<button\b[^>]*\b{attribute}="{value}"[^>]*>')

    def test_clean_bundle_shows_visible_zero_findings_state(self) -> None:
        diff = compare_run_dicts(_patrol("baseline"), _patrol("candidate"))
        paths = write_diff_bundle(diff, self.root)
        html = Path(paths["html"]).read_text(encoding="utf-8")
        self.assertTrue(diff.passed)
        self.assertIn('class="status-pill pass">NO REGRESSIONS', html)
        self.assertIn('<div class="empty-state" id="empty-state">', html)
        self.assertRegex(html, r'<h3 data-zh="[^"]+">Zero Findings Across Both Runs</h3>')
        self.assertIn('id="lang-toggle"', html)
        self.assertIn("openplaytest-lang", html)
        self.assertNotIn('<details class="finding"', html)


class ScaffoldTests(TempDirectoryTestCase):
    def test_init_creates_engine_files_config_and_ci(self) -> None:
        unreal_source = "Plugins/OpenPlaytestAdapter/Source/OpenPlaytestAdapter"
        adapters = {
            "godot4": {"addons/openplaytest/openplaytest_adapter.gd", "addons/openplaytest/README.md"},
            "unity": {
                "Assets/Plugins/OpenPlaytest/OpenPlaytestAdapter.cs",
                "Assets/Plugins/OpenPlaytest/README.md",
            },
            "unreal5": {
                f"{unreal_source}/OpenPlaytestAdapter.Build.cs",
                f"{unreal_source}/OpenPlaytestAdapter.h",
                f"{unreal_source}/OpenPlaytestAdapter.cpp",
                "Plugins/OpenPlaytestAdapter/README.md",
            },
            "l0": set(),
        }
        for engine, adapter_files in adapters.items():
            with self.subTest(engine=engine):
                directory = self.root / engine
                result = init_project(engine, directory, project_name=f"Fixture {engine}", with_ci=True)
                expected = adapter_files | {"openplaytest.toml", CI_WORKFLOW}
                self.assertEqual(result["engine"], engine)
                self.assertEqual(result["project_name"], f"Fixture {engine}")
                self.assertCountEqual(map(Path, result["created"]), [directory / path for path in expected])
                self.assertEqual(result["skipped"], [])
                self.assertEqual(result["overwritten"], [])
                for relative in expected:
                    self.assertTrue((directory / relative).read_bytes(), relative)
                workflow = (directory / CI_WORKFLOW).read_text(encoding="utf-8")
                self.assertIn("run: openplaytest guardrail ./dist-release", workflow)

    @unittest.skipIf(sys.version_info < (3, 11), "TOML validation requires Python 3.11+")
    def test_generated_toml_configs_are_valid(self) -> None:
        for engine in ("godot4", "unity", "unreal5", "l0"):
            with self.subTest(engine=engine), patch.dict(os.environ, {}, clear=True):
                directory = self.root / engine
                init_project(engine, directory, project_name="Starter fixture")
                config_path = directory / "openplaytest.toml"
                result = validate_config_file(config_path)
                self.assertTrue(result["ok"], result["errors"])
                self.assertEqual(result["errors"], [])
                expected_warnings = ["runner.client_cmd is empty"]
                if engine != "l0":
                    expected_warnings.append(
                        "Set OPENPLAYTEST_ADAPTER_TOKEN before launching the L2 game and CLI"
                    )
                    self.assertEqual(load_config(config_path).adapter.token, "")
                    with patch.dict(os.environ, {"OPENPLAYTEST_ADAPTER_TOKEN": "fixture-token"}):
                        self.assertEqual(load_config(config_path).adapter.token, "fixture-token")
                self.assertEqual(result["warnings"], expected_warnings)
                self.assertEqual(
                    result["summary"],
                    {
                        "project_name": "Starter fixture",
                        "backend": "local",
                        "adapter_level": "L0" if engine == "l0" else "L2",
                        "brain": "scripted",
                        "vlm_enabled": False,
                        "plugins_checked": False,
                    },
                )

    def test_init_skips_existing_files_unless_forced(self) -> None:
        first = init_project("godot4", self.root, with_ci=True)
        originals = {Path(name): Path(name).read_bytes() for name in first["created"]}
        for path in originals:
            path.write_bytes(b"local edits\n")

        skipped = init_project("godot4", self.root, with_ci=True, force=False)
        self.assertCountEqual(map(Path, skipped["skipped"]), originals)
        self.assertEqual(skipped["created"], [])
        self.assertEqual(skipped["overwritten"], [])
        for path in originals:
            self.assertEqual(path.read_bytes(), b"local edits\n")

        forced = init_project("godot4", self.root, with_ci=True, force=True)
        self.assertCountEqual(map(Path, forced["overwritten"]), originals)
        self.assertEqual(forced["created"], [])
        self.assertEqual(forced["skipped"], [])
        for path, original in originals.items():
            self.assertEqual(path.read_bytes(), original)

    def test_init_rejects_unsupported_engine(self) -> None:
        directory = self.root / "invalid-engine"
        with self.assertRaisesRegex(ValueError, "Unsupported engine 'unknown'"):
            init_project("unknown", directory)
        self.assertFalse(directory.exists())

    def test_validator_rejects_invalid_settings_with_field_diagnostics(self) -> None:
        cases = (
            ("runner", {"backend": "unsupported"}, ("runner.backend must be local",)),
            ("runner", {"resolution": "0x720"}, ("runner.resolution must be WIDTHxHEIGHT",)),
            ("blackbox", {"client_error_patterns": ["("]}, ("client_error_patterns[0] has an invalid regular expression",)),
            ("adapter", {"port": 65536}, ("adapter.port must be an integer from 1 to 65535",)),
            (
                "vlm_judge",
                {"enabled": True, "base_url": "", "model": ""},
                (
                    "vlm_judge.base_url is required when the VLM judge is enabled",
                    "vlm_judge.model is required when the VLM judge is enabled",
                ),
            ),
            ("multi_client", {"clients": 0}, ("multi_client.clients must be an integer of at least 1",)),
        )
        for section, overrides, expected in cases:
            with self.subTest(section=section, overrides=overrides), patch.dict(os.environ, {}, clear=True):
                config = {
                    "runner": {"client_cmd": ["example-game"]},
                    "brain": {"script_steps": [{"op": "wait", "seconds": 0.1}]},
                }
                config.setdefault(section, {}).update(overrides)
                path = self.write_json(self.root / "invalid.json", config)
                result = validate_config_file(path)
                self.assertFalse(result["ok"])
                for message in expected:
                    self.assertIn(message, "\n".join(result["errors"]))

    def test_validator_warnings_do_not_fail_validation(self) -> None:
        for command, token, warning in (
            ([], "fixture-token", "runner.client_cmd is empty"),
            (["example-game"], "", "Set OPENPLAYTEST_ADAPTER_TOKEN before launching the L2 game and CLI"),
        ):
            with self.subTest(warning=warning), patch.dict(os.environ, {}, clear=True):
                config = {
                    "runner": {"client_cmd": command},
                    "adapter": {"level": "L2", "token": token},
                    "brain": {"script_steps": [{"op": "wait", "seconds": 0.1}]},
                }
                path = self.write_json(self.root / "warning.json", config)
                result = validate_config_file(path)
                self.assertTrue(result["ok"], result["errors"])
                self.assertEqual(result["errors"], [])
                self.assertEqual(result["warnings"], [warning])


class ReplayTests(TempDirectoryTestCase):
    def test_load_sorts_numeric_timestamps_and_resolves_direct_and_nested_traces(self) -> None:
        clip = self.root / "run" / "clips" / "bug"
        actions = [
            {"ts": 9, "type": "wait"},
            {"ts": 1.5, "type": "click"},
            {"ts": 1.5, "type": "move_mouse"},
            {"ts": 3, "type": "press_key"},
        ]
        trace = self.write_trace(clip / "repro.jsonl", actions)
        for target in (trace, clip, self.root / "run"):
            with self.subTest(target=target):
                loaded, resolved = load_repro_actions(target)
                self.assertEqual(resolved, trace)
                self.assertEqual(loaded, [actions[1], actions[2], actions[3], actions[0]])

    def test_load_reports_malformed_json_line(self) -> None:
        trace = self.root / "repro.jsonl"
        trace.write_text('{"type": "wait"}\n{broken\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"repro\.jsonl: line 2:"):
            load_repro_actions(trace)

    def test_replay_dispatches_actions_and_scales_and_caps_delays(self) -> None:
        trace = self.write_trace(
            self.root / "repro.jsonl",
            [
                {"ts": 10, "type": "press_key", "payload": {"key": "Return", "duration": 0.125}},
                {"ts": 11, "type": "move_keys", "payload": {"keys": ["W", "A"], "seconds": 0.25}},
                {"ts": 15, "type": "click", "payload": {"x": 3, "y": 5, "button": "RIGHT"}},
                {"ts": 15, "type": "move_mouse", "payload": {"dx": -2, "dy": 4}},
                {"ts": 15, "type": "wait", "payload": {"seconds": 1.5}},
                {"ts": 15, "type": "script_step", "payload": {"op": "wait", "seconds": 8}},
                {"ts": 16, "type": "invoke", "payload": {"action": "open_menu", "params": {"tab": 2}}},
            ],
        )
        sleeps: list[float] = []
        holds: list[float] = []
        driver = DryRunInputDriver(sleep_fn=holds.append)
        adapter = Mock(spec_set=["invoke_action"])
        result = replay_repro_trace(
            trace, input_driver=driver, adapter=adapter, speed=2, max_delay_sec=1, sleep_fn=sleeps.append
        )
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.source_path, str(trace))
        self.assertEqual((result.total_actions, result.executed, result.skipped), (7, 7, 0))
        self.assertEqual(
            result.events,
            [
                {"index": index, "type": action_type, "status": "executed"}
                for index, action_type in enumerate(
                    ("press_key", "move_keys", "click", "move_mouse", "wait", "script_step", "invoke")
                )
            ],
        )
        self.assertEqual(holds, [0.125, 0.25])
        self.assertEqual(sleeps, [0.5, 1, 0.75, 1, 0.5])
        self.assertEqual(
            driver.history,
            [
                {"type": "key_down", "key": "enter"},
                {"type": "key_up", "key": "enter"},
                {"type": "key_down", "key": "w"},
                {"type": "key_down", "key": "a"},
                {"type": "key_up", "key": "a"},
                {"type": "key_up", "key": "w"},
                {"type": "click", "x": 3, "y": 5, "button": "right"},
                {"type": "move_mouse", "dx": -2, "dy": 4},
            ],
        )
        adapter.invoke_action.assert_called_once_with("open_menu", {"tab": 2})

    def test_invoke_is_skipped_without_adapter(self) -> None:
        trace = self.write_trace(self.root / "repro.jsonl", [{"type": "invoke", "payload": {"action": "open"}}])
        result = replay_repro_trace(trace, input_driver=DryRunInputDriver(), sleep_fn=Mock())
        self.assertTrue(result.ok)
        self.assertEqual((result.executed, result.skipped), (0, 1))
        self.assertEqual(
            result.events,
            [{"index": 0, "type": "invoke", "status": "skipped", "note": "no adapter connected"}],
        )

    def test_dry_run_skips_sleeps_and_adapter_calls(self) -> None:
        trace = self.write_trace(
            self.root / "repro.jsonl",
            [
                {"ts": 0, "type": "press_key", "payload": {"key": "space", "duration": 5}},
                {"ts": 20, "type": "wait", "payload": {"seconds": 10}},
                {"ts": 30, "type": "invoke", "payload": {"action": "open"}},
            ],
        )
        sleep = Mock()
        driver = DryRunInputDriver(sleep_fn=sleep)
        adapter = Mock(spec_set=["invoke_action"])
        result = replay_repro_trace(trace, input_driver=driver, adapter=adapter, dry_run=True, sleep_fn=sleep)
        self.assertTrue(result.ok, result.errors)
        self.assertTrue(result.dry_run)
        self.assertEqual((result.executed, result.skipped), (3, 0))
        self.assertEqual(driver.history, [{"type": "key_down", "key": "space"}, {"type": "key_up", "key": "space"}])
        sleep.assert_not_called()
        adapter.invoke_action.assert_not_called()

    def test_replay_records_each_error_and_continues(self) -> None:
        trace = self.write_trace(
            self.root / "repro.jsonl",
            [
                {"type": "click", "payload": {"x": "bad"}},
                {"type": "invoke", "payload": {"action": "fail"}},
                {"type": "unknown"},
                {"type": "click", "payload": {"x": 8, "y": 9}},
            ],
        )
        driver = DryRunInputDriver()
        adapter = Mock(spec_set=["invoke_action"])
        adapter.invoke_action.side_effect = RuntimeError("adapter refused")
        result = replay_repro_trace(trace, input_driver=driver, adapter=adapter, sleep_fn=Mock())
        self.assertFalse(result.ok)
        self.assertEqual((result.total_actions, result.executed, result.skipped), (4, 1, 1))
        self.assertEqual([event["status"] for event in result.events], ["error", "error", "skipped", "executed"])
        self.assertEqual(result.errors, [result.events[0]["error"], result.events[1]["error"]])
        self.assertTrue(result.errors[0].startswith("Action 0 (click):"))
        self.assertEqual(result.errors[1], "Action 1 (invoke): adapter refused")
        self.assertEqual(driver.history, [{"type": "click", "x": 8, "y": 9, "button": "left"}])


class PatrolReportTests(TempDirectoryTestCase):
    def test_report_embeds_dashcam_video_and_artifact_link(self) -> None:
        clip = self.root / "clip one"
        finding = Finding(
            fingerprint="blank-hud",
            severity=Severity.P1,
            category=FindingCategory.VISUAL_GLITCH,
            title="Blank HUD",
            source="client",
            first_seen_ts=1,
            last_seen_ts=2,
            screenshot_path=str(clip / "frame.png"),
            meta={"video": str(clip / "replay.mp4")},
        )
        result = PatrolResult(
            run_id="video-fixture",
            ok=True,
            adapter_level=AdapterLevel.L0,
            brain_name="scripted",
            started_ts=0,
            finished_ts=3,
            output_dir=str(self.root),
            findings=[finding],
        )
        report = ReportGenerator(ReportConfig(generate_markdown=False, generate_json=False))
        paths = report.generate(result, self.root)
        html = Path(paths["html"]).read_text(encoding="utf-8")
        self.assertRegex(
            html,
            r'<video class="dashcam-video"[^>]*\bposter="clip%20one/frame\.png"[^>]*>'
            r'<source src="clip%20one/replay\.mp4" type="video/mp4"></video>',
        )
        self.assertRegex(
            html,
            r'<a class="artifact-link" href="clip%20one/replay\.mp4"[^>]*>'
            r'Dashcam Video \(replay\.mp4\)</a>',
        )


class CliAndColabTests(TempDirectoryTestCase):
    def run_cli(self, *args: str) -> tuple[int, str]:
        stdout = io.StringIO()
        with redirect_stdout(stdout), patch.dict(os.environ, {}, clear=True):
            code = cli_main(list(args))
        return code, stdout.getvalue()

    def test_cli_init_and_validate(self) -> None:
        project = self.root / "project"
        code, stdout = self.run_cli("init", "--engine", "l0", "--dir", str(project), "--with-ci")
        self.assertEqual(code, 0)
        self.assertIn("Next steps", stdout)
        config = project / "openplaytest.toml"
        self.assertTrue(config.is_file())
        self.assertTrue((project / CI_WORKFLOW).is_file())
        if sys.version_info < (3, 11):
            config = self.write_json(project / "openplaytest.json", {"project_name": "project"})

        code, stdout = self.run_cli("validate", str(config), "--json")
        self.assertEqual(code, 0)
        report = json.loads(stdout)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["summary"]["project_name"], "project")

        invalid = self.write_json(project / "invalid.json", {"runner": {"backend": "invalid"}})
        code, stdout = self.run_cli("validate", str(invalid), "--json")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(stdout)["ok"])

    def test_cli_diff_writes_bundle_and_uses_requested_gate(self) -> None:
        baseline = self.write_json(self.root / "before.json", _patrol("baseline"))
        candidate = self.write_json(
            self.root / "after.json", _patrol("candidate", findings=[_finding("hud", "P1", "HUD blank")])
        )
        output = self.root / "diff"
        args = ("diff", str(baseline), str(candidate), "--out", str(output), "--fail-on-new")
        code, stdout = self.run_cli(*args, "P1")
        self.assertEqual(code, 1)
        self.assertIn("1 new P1 finding(s)", stdout)
        report_path = output / "diff_result.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["fail_on_new"], "P1")
        self.assertFalse(report["passed"])
        self.assertEqual(report["new_findings"][0]["fingerprint"], "hud")
        self.assertTrue((output / "diff_summary.md").is_file())
        self.assertTrue((output / "diff_report.html").is_file())

        code, stdout = self.run_cli(*args, "P0")
        self.assertEqual(code, 0)
        self.assertIn("Diff gate passed", stdout)
        self.assertTrue(json.loads(report_path.read_text(encoding="utf-8"))["passed"])

    def test_cli_replay_dry_run_needs_no_adapter_or_display(self) -> None:
        trace = self.write_trace(
            self.root / "repro.jsonl",
            [
                {"ts": 0, "type": "wait", "payload": {"seconds": 30}},
                {"ts": 60, "type": "invoke", "payload": {"action": "open"}},
            ],
        )
        with patch("openplaytest.cli.L2AdapterClient") as adapter:
            code, stdout = self.run_cli(
                "replay", str(trace), "--dry-run", "--input-backend", "no-display", "--port", "19731"
            )
        self.assertEqual(code, 0)
        self.assertRegex(stdout, r"(?m)^Actions\s+2$")
        self.assertRegex(stdout, r"(?m)^Executed\s+2$")
        self.assertRegex(stdout, r"(?m)^Skipped\s+0$")
        self.assertRegex(stdout, r"(?m)^Errors\s+0$")
        adapter.assert_not_called()

    def test_ci_summary_rejects_empty_result_json(self) -> None:
        path = self.write_json(self.root / "patrol_result.json", {})
        with self.assertRaisesRegex(ValueError, "Result must include"):
            load_patrol_result_json(path)

    def test_colab_probe_only_writes_benchmark_json(self) -> None:
        harness = runpy.run_path(str(COLAB_DIR / "run_colab_playtest.py"))
        benchmark = self.root / "benchmark" / "probe.json"
        probe = subprocess.CompletedProcess(
            args=["nvidia-smi"], returncode=0, stdout="Fixture GPU, 4096 MiB, 555.1\n"
        )
        with (
            redirect_stdout(io.StringIO()),
            patch("subprocess.run", return_value=probe) as run,
            patch("shutil.which", side_effect={"ffmpeg": "/fixture/bin/ffmpeg"}.get),
            patch("platform.python_version", return_value="3.11.0"),
        ):
            code = harness["main"](["--probe-only", "--benchmark-json", str(benchmark)])

        self.assertEqual(code, 0)
        self.assertEqual(
            {path.relative_to(self.root).as_posix() for path in self.root.rglob("*") if path.is_file()},
            {"benchmark/probe.json"},
        )
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[0][0], "nvidia-smi")
        self.assertEqual(run.call_args_list[1].args[0][:2], ["git", "rev-parse"])
        report = json.loads(benchmark.read_text(encoding="utf-8"))
        self.assertIn("git_commit", report)
        self.assertEqual(report["gpu"], [{"name": "Fixture GPU", "memory_total": "4096 MiB", "driver_version": "555.1"}])
        self.assertEqual(
            report["tools"],
            {"xvfb-run": None, "wine": None, "ffmpeg": "/fixture/bin/ffmpeg", "xdotool": None, "scrot": None},
        )
        self.assertEqual(report["python_version"], "3.11.0")
        self.assertEqual(report["returncode"], 0)
        self.assertIsNone(report["config"])
        self.assertIsNone(report["patrol_summary"])

    def test_colab_notebook_has_nbformat_4_cells(self) -> None:
        notebook = json.loads((COLAB_DIR / "OpenPlaytest_Colab_GPU.ipynb").read_text(encoding="utf-8"))
        self.assertEqual(notebook["nbformat"], 4)
        self.assertIsInstance(notebook["nbformat_minor"], int)
        self.assertGreaterEqual(notebook["nbformat_minor"], 0)
        self.assertIsInstance(notebook["metadata"], dict)
        self.assertIsInstance(notebook["cells"], list)
        self.assertLessEqual({"markdown", "code"}, {cell["cell_type"] for cell in notebook["cells"]})
        cell_ids = set()
        for index, cell in enumerate(notebook["cells"]):
            with self.subTest(cell=index):
                self.assertIn(cell["cell_type"], {"markdown", "code", "raw"})
                self.assertIsInstance(cell["metadata"], dict)
                self.assertIsInstance(cell["source"], (str, list))
                if notebook["nbformat_minor"] >= 5:
                    self.assertRegex(cell["id"], r"\A[A-Za-z0-9_-]{1,64}\Z")
                    self.assertNotIn(cell["id"], cell_ids)
                    cell_ids.add(cell["id"])
                if isinstance(cell["source"], list):
                    self.assertTrue(all(isinstance(line, str) for line in cell["source"]))
                if cell["cell_type"] == "code":
                    self.assertIsInstance(cell["execution_count"], (int, type(None)))
                    self.assertIsInstance(cell["outputs"], list)


if __name__ == "__main__":
    unittest.main()
