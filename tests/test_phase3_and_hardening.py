"""Offline regression coverage for phase 3 and release hardening."""

from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from openplaytest import __version__, cli
from openplaytest.brains.base import PatrolOrchestrator
from openplaytest.brains.mcp_server import PlaytestMCPServer
from openplaytest.ci_summary import (
    SUMMARY_MARKER,
    append_github_step_summary,
    evaluate_gate,
    render_pr_summary,
    resolve_result_json,
)
from openplaytest.config import PlaytestConfig, VLMConfig, load_config
from openplaytest.core.blackbox import DualSideBlackbox
from openplaytest.core.capture import RingBufferRecorder, ScreenCapturer
from openplaytest.core.input import DryRunInputDriver, X11InputDriver, build_input_driver
from openplaytest.core.multi_client import MultiClientOrchestrator, build_demo_stress_config
from openplaytest.core.vlm_judge import VLMVisualJudge
from openplaytest.guardrail import scan_release_tree
from openplaytest.types import (
    AdapterLevel,
    DisplayRunner,
    Finding,
    FindingCategory,
    FrameSample,
    GameAdapter,
    GameStateSnapshot,
    Severity,
)

_UNREAL5_DIR = Path(__file__).resolve().parents[1] / "src/openplaytest/adapters/unreal5"


def _preprocessor_lines(source: str) -> Iterator[tuple[str, bool]]:
    tokens = r'''("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|//[^\n]*|/\*[\s\S]*?\*/'''
    source = re.sub(tokens, lambda m: m[1] or "\n" * m[0].count("\n") or " ", source)
    source = re.sub(r"\\\n", " ", source)
    branches: list[tuple[bool, bool]] = []
    for line in source.splitlines():
        directive = re.match(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)", line)
        if directive is None:
            yield line, any(guard for guard, _ in branches)
            continue

        kind, condition = directive.groups()
        condition = re.sub(r"\s", "", condition)
        if kind in {"if", "ifdef", "ifndef"}:
            branches.append((kind == "if" and condition == "!UE_BUILD_SHIPPING", False))
        elif kind in {"elif", "else"}:
            assert branches and not branches[-1][1], line
            branches[-1] = (False, kind == "else")
        else:
            assert branches, line
            branches.pop()
    assert not branches, "Unclosed preprocessor conditional"


def _workflow_jobs(source: str) -> Iterator[tuple[list[str], list[list[str]]]]:
    """Read job permissions and step mappings from the workflow's block YAML."""
    stack: list[tuple[int, str]] = []
    permissions: list[str] = []
    steps: list[list[str]] = []
    for raw_line in source.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        indent = len(raw_line) - len(raw_line.lstrip(" "))
        item = line.startswith("- ")
        while stack and (
            indent < stack[-1][0]
            or (indent == stack[-1][0] and not (item and stack[-1][1] == "steps"))
        ):
            stack.pop()
        if item:
            if len(stack) == 3 and stack[0][1] == "jobs" and stack[2][1] == "steps":
                steps.append([])
            stack.append((indent, "-"))
            indent += 2
            line = line[2:].lstrip()

        field = re.fullmatch(r"([\w-]+):(?:\s+(.*))?", line)
        if field is None:
            continue
        key, value = field.groups()
        parents = [name for _, name in stack]
        if parents == ["jobs"]:
            permissions, steps = [], []
            yield permissions, steps
        if value is None:
            stack.append((indent, key))
        elif re.fullmatch(r"[|>](?:[1-9][+-]?|[+-][1-9]?|)", value.split()[0]):
            stack.append((indent, key))
        elif parents[:1] == ["jobs"]:
            scalar = re.fullmatch(r"""(?:"([^"]*)"|'([^']*)'|([^\s#]+))(?:\s+#.*)?""", value)
            if scalar is None:
                continue
            value = next(part for part in scalar.groups() if part is not None)
            if len(parents) == 3 and parents[2] == "permissions" and key == "id-token":
                permissions.append(value)
            if len(parents) == 4 and parents[2:] == ["steps", "-"] and key == "uses":
                steps[-1].append(value)


class CoreWiringTest(unittest.TestCase):
    def test_x11_input_aliases(self) -> None:
        for backend in ("xdotool", "x11"):
            with self.subTest(backend=backend):
                self.assertIsInstance(build_input_driver(backend), X11InputDriver)

    def test_linux_xvfb_wine_context_uses_x11_input(self) -> None:
        config = PlaytestConfig.from_dict({"runner": {"backend": "linux_xvfb_wine"}})
        with tempfile.TemporaryDirectory() as tmp:
            context = PatrolOrchestrator(config)._build_context(
                Mock(spec=DisplayRunner), Mock(spec=GameAdapter), Path(tmp)
            )
        self.assertIsInstance(context.input_driver, X11InputDriver)

    def test_vlm_judge_config_and_environment_overrides(self) -> None:
        raw = {
            "enabled": True,
            "base_url": "http://127.0.0.1:8000/v1",
            "model": "file-vision",
            "api_key": "file-key",
            "timeout_sec": 2.5,
            "min_hamming_distance": 9,
        }
        expected = VLMConfig(**raw)
        self.assertEqual(PlaytestConfig.from_dict({"vlm_judge": raw}).vlm_judge, expected)
        overrides = {
            "OPENPLAYTEST_VLM_ENABLED": " OFF ",
            "OPENPLAYTEST_VLM_BASE_URL": "http://127.0.0.1:9000/v1",
            "OPENPLAYTEST_VLM_MODEL": "env-vision",
            "OPENPLAYTEST_VLM_API_KEY": "env-key",
        }
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, clear=True):
            if sys.version_info >= (3, 11):
                config_path = Path(tmp) / "playtest.toml"
                entries = [f"{key} = {json.dumps(value)}" for key, value in raw.items()]
                config_path.write_text("[vlm_judge]\n" + "\n".join(entries), encoding="utf-8")
            else:
                config_path = Path(tmp) / "playtest.json"
                config_path.write_text(json.dumps({"vlm_judge": raw}), encoding="utf-8")
            self.assertEqual(load_config(config_path).vlm_judge, expected)

            with patch.dict(os.environ, overrides):
                overridden = replace(
                    expected,
                    enabled=False,
                    base_url=overrides["OPENPLAYTEST_VLM_BASE_URL"],
                    model=overrides["OPENPLAYTEST_VLM_MODEL"],
                    api_key=overrides["OPENPLAYTEST_VLM_API_KEY"],
                )
                self.assertEqual(load_config(config_path).vlm_judge, overridden)
                os.environ["OPENPLAYTEST_VLM_ENABLED"] = " YeS "
                self.assertEqual(
                    load_config(config_path).vlm_judge, replace(overridden, enabled=True)
                )

    def test_patrol_records_injected_vlm_finding_with_video(self) -> None:
        runner = Mock(spec=DisplayRunner)
        runner.start.return_value = {"ok": True}
        adapter = Mock(spec=GameAdapter, level=AdapterLevel.L2)
        adapter.connect.return_value = True
        adapter.drain_errors.return_value = []
        adapter.get_state.return_value = GameStateSnapshot(ts=10.0, scene="Pause menu")
        frame = FrameSample(ts=10.0, width=1, height=1, phash="00")
        capturer = Mock(spec=ScreenCapturer)
        capturer.capture.return_value = frame
        finding = Finding(
            fingerprint="visual-glitch",
            severity=Severity.P1,
            category=FindingCategory.VISUAL_GLITCH,
            title="Blank menu",
            source="vlm_judge",
            first_seen_ts=10.0,
            last_seen_ts=10.0,
        )
        judge = Mock(spec=VLMVisualJudge)
        judge.judge_frame.return_value = [finding]

        with tempfile.TemporaryDirectory() as tmp:
            video_path = str(Path(tmp) / "replay.mp4")
            config = PlaytestConfig.from_dict(
                {
                    "blackbox": {"relogin_deadlock_check": False},
                    "sentinels": {"enable_visual_glitch": False},
                    "brain": {"script_steps": [{"op": "get_state"}]},
                    "report": {"output_dir": tmp},
                }
            )
            with patch.object(
                RingBufferRecorder, "dump_clip_bundle", return_value={"video": video_path}
            ) as dump_bundle:
                result = PatrolOrchestrator(
                    config, runner=runner, adapter=adapter, capturer=capturer, vlm_judge=judge
                ).run()

        judge.judge_frame.assert_called_once_with(frame, context_hint="Pause menu")
        dump_bundle.assert_called_once_with(Path(result.output_dir), label=finding.fingerprint)
        self.assertTrue(result.ok, result.steps)
        self.assertEqual(len(result.findings), 1)
        recorded = result.findings[0]
        self.assertEqual(recorded.title, finding.title)
        self.assertEqual(recorded.severity, Severity.P1)
        self.assertEqual(recorded.category, FindingCategory.VISUAL_GLITCH)
        self.assertEqual(recorded.source, "vlm_judge")
        self.assertEqual(recorded.meta["video"], video_path)


class PRSummaryTest(unittest.TestCase):
    def test_resolve_newest_nested_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                resolve_result_json(root)
            older = root / "z-old" / "patrol_result.json"
            newer = root / "a-new" / "nested" / "patrol_result.json"
            for path, modified in ((older, 1_700_000_000), (newer, 1_700_000_010)):
                path.parent.mkdir(parents=True)
                path.write_text("{}", encoding="utf-8")
                os.utime(path, (modified, modified))
            self.assertEqual(resolve_result_json(root), newer)
            self.assertEqual(resolve_result_json(older), older)

    def test_gate_thresholds(self) -> None:
        thresholds = ("none", "P0", "P1", "P2")
        for severity, expected in (
            (None, (True, True, True, True)),
            ("P0", (True, False, False, False)),
            ("P1", (True, True, False, False)),
            ("P2", (True, True, True, False)),
            ("INFO", (True, True, True, True)),
        ):
            findings = [] if severity is None else [{"severity": severity}]
            for threshold, passes in zip(thresholds, expected, strict=True):
                with self.subTest(severity=severity, threshold=threshold):
                    self.assertIs(evaluate_gate({"findings": findings}, threshold)[0], passes)

        for data, reason in (
            ({"steps_total": 2, "steps_passed": 1}, "1 failed step(s)"),
            ({"ok": False}, "patrol reported failure"),
            ({"p0_count": 1}, "1 P0 finding(s)"),
        ):
            with self.subTest(data=data):
                passed, verdict = evaluate_gate(data)
                self.assertFalse(passed)
                self.assertIn(reason, verdict)
                self.assertTrue(evaluate_gate(data, "none")[0])
        with self.assertRaisesRegex(ValueError, "Invalid fail-on value"):
            evaluate_gate({}, "P3")

    def test_render_pr_summary_escapes_findings_and_shows_telemetry(self) -> None:
        data = {
            "ok": False,
            "findings": [
                {
                    "severity": "P0",
                    "category": "client_error",
                    "title": "Bad | <script>prProbe()</script>\n[menu] `name`",
                    "source": "demo*client",
                    "count": 3,
                },
                {"severity": "P1"},
                {"severity": "P2"},
            ],
            "telemetry": {
                "fps_min": 12.5,
                "fps_avg": 30,
                "fps_max": 60,
                "memory_baseline_mb": 128,
                "memory_peak_mb": 192.25,
            },
        }
        markdown = render_pr_summary(data)
        self.assertTrue(markdown.startswith(SUMMARY_MARKER + "\n"))
        self.assertIn("![Failed](https://img.shields.io/badge/OpenPlaytest-Failed-red.svg)", markdown)
        self.assertIn("**P0:** 1 · **P1:** 1 · **P2:** 1", markdown)
        self.assertIn("(3 unique / 5 total)", markdown)
        self.assertIn("| Severity | Category | Title | Source | Count |", markdown)
        self.assertIn(
            r"| P0 | client\_error | Bad \| &lt;script&gt;prProbe()&lt;/script&gt; \[menu\] \`name\` | demo\*client | 3 |",
            markdown,
        )
        self.assertNotRegex(markdown, r"(?i)</?script\b")
        self.assertNotIn("| Bad |", markdown)
        self.assertNotIn("[menu]", markdown)
        for metric in (
            "**FPS min:** 12.50",
            "**FPS avg:** 30.00",
            "**FPS max:** 60.00",
            "**Memory baseline:** 128.00 MB",
            "**Memory peak:** 192.25 MB",
        ):
            with self.subTest(metric=metric):
                self.assertIn(metric, markdown)
        self.assertIn("## Gate verdict\n\nGate failed (--fail-on P0): 1 P0 finding(s)", markdown)

    def test_append_github_step_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "step-summary.md"
            path.write_text("Existing summary\n", encoding="utf-8")
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(path)}):
                self.assertEqual(append_github_step_summary("New summary"), path)
            self.assertEqual(path.read_text(encoding="utf-8"), "Existing summary\nNew summary\n")

    def test_summarize_cli_writes_pass_and_failure_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "patrol_result.json"
            source.write_text(
                json.dumps({"ok": True, "findings": [{"severity": "P1"}]}), encoding="utf-8"
            )
            with patch.dict(os.environ, {"GITHUB_OUTPUT": ""}), redirect_stdout(io.StringIO()):
                for threshold, exit_code, verdict in (
                    ("P0", 0, "Gate passed"),
                    ("P1", 1, "Gate failed"),
                ):
                    with self.subTest(threshold=threshold):
                        output = root / "reports" / f"{threshold}.md"
                        args = ["summarize", str(source), "--fail-on", threshold, "--out", str(output)]
                        self.assertEqual(cli.main(args), exit_code)
                        markdown = output.read_text(encoding="utf-8")
                        self.assertTrue(markdown.startswith(SUMMARY_MARKER))
                        self.assertIn(f"{verdict} (--fail-on {threshold})", markdown)


class UnrealAdapterTest(unittest.TestCase):
    def test_adapter_files_and_shipping_guards(self) -> None:
        for filename in (
            "README.md", "OpenPlaytestAdapter.Build.cs", "OpenPlaytestAdapter.h",
            "OpenPlaytestAdapter.cpp",
        ):
            with self.subTest(filename=filename):
                self.assertTrue((_UNREAL5_DIR / filename).is_file())

        marker_groups = (
            r'#\s*include\s+"(?:Sockets|SocketSubsystem|SocketTypes|IPAddress)\.h"',
            r"\b(?:FOpenPlaytestAdapterRuntime|Runtime|FPeer|Peers|FSocket|ISocketSubsystem)\b",
            r"\b(?:Sockets|Listener|CreateSocket|DestroySocket|Bind|Listen|Accept|Recv|Send)\b",
            r'\b(?:PollPeer|ReadRequest|HandleRequest|EncodeReply|EAfterReply)\b|Method\.Equals',
        )
        for filename in ("OpenPlaytestAdapter.h", "OpenPlaytestAdapter.cpp"):
            source = (_UNREAL5_DIR / filename).read_text(encoding="utf-8")
            lines = list(_preprocessor_lines(source))
            patterns = marker_groups if filename.endswith(".cpp") else marker_groups[1:2]
            for pattern in patterns:
                matches = [(line, guarded) for line, guarded in lines if re.search(pattern, line)]
                with self.subTest(filename=filename, pattern=pattern):
                    self.assertTrue(matches)
                    self.assertEqual([line for line, guarded in matches if not guarded], [])

    def test_guardrail_flags_adapter_and_accepts_clean_release(self) -> None:
        report = scan_release_tree(_UNREAL5_DIR)
        self.assertIs(report.ok, False)
        self.assertTrue(
            {"UOpenPlaytestAdapterSubsystem", "OpenPlaytestAdapter.h", "19731"}
            <= {violation.pattern for violation in report.violations},
            report.violations,
        )
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "release.txt").write_text("TownSquare release build\n", encoding="utf-8")
            clean = scan_release_tree(tmp)
        self.assertIs(clean.ok, True)
        self.assertEqual(clean.scanned_files, 1)
        self.assertEqual(clean.violations, [])


class StressAndCLITest(unittest.TestCase):
    def test_two_live_demo_clients_aggregate_findings_and_write_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Keep optional video encoding out of the loopback integration test.
            with patch("openplaytest.core.capture._export_replay", return_value=False):
                result = MultiClientOrchestrator(*build_demo_stress_config(tmp, clients=2)).run()
            self.assertEqual(result.clients_total, 2)
            self.assertEqual(result.clients_passed, 2, [slot.error for slot in result.slots])
            self.assertEqual(len({slot.port for slot in result.slots}), 2)
            self.assertTrue(
                any(
                    finding.meta.get("client_ids") == [0, 1]
                    for finding in result.aggregated_findings
                ),
                result.aggregated_findings,
            )

            output = Path(result.output_dir)
            json_report = json.loads((output / "stress_result.json").read_text(encoding="utf-8"))
            self.assertEqual(json_report["clients_passed"], 2)
            self.assertEqual(
                [slot["port"] for slot in json_report["slots"]], [slot.port for slot in result.slots]
            )
            markdown = (output / "STRESS_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("2/2 clients passed", markdown)
            self.assertIn("## Aggregated findings", markdown)
            html_path = output / "stress_report.html"
            self.assertTrue(html_path.is_file())
            self.assertEqual(result.report_paths.get("html"), str(html_path))
            html = html_path.read_text(encoding="utf-8")
            self.assertIn("Multi-Client Stress", html)
            self.assertIn("Client Slots Matrix", html)
            self.assertIn("data-client-filter=\"0\"", html)
            self.assertIn("Open Report", html)

            # Verify ci_summary prefers top-level stress_result.json over nested client patrol JSONs.
            from openplaytest.ci_summary import load_patrol_result_json

            resolved = resolve_result_json(tmp)
            self.assertEqual(resolved.name, "stress_result.json")
            summary_data, _ = load_patrol_result_json(tmp)
            pr_md = render_pr_summary(summary_data, fail_on="none")
            self.assertTrue(pr_md.startswith(SUMMARY_MARKER))
            self.assertIn("Multi-Client Stress", pr_md)
            self.assertIn("2/2", pr_md)

    def test_stress_html_empty_state_and_ci_gate_on_failed_client(self) -> None:
        from openplaytest.core.multi_client import ClientSlotResult, StressResult
        from openplaytest.core.stress_report import render_stress_html

        with tempfile.TemporaryDirectory() as tmp_dir:
            out = Path(tmp_dir)
            empty_result = StressResult(
                run_id="empty-stress-1",
                project_name='Clean<img src=x onerror="stressProbe()">',
                ok=True,
                clients_total=2,
                clients_passed=2,
                started_ts=10.0,
                finished_ts=11.2,
                output_dir=str(out),
                slots=[
                    ClientSlotResult(0, 19731, True, 0.9, 0, 0, 0, 3, 3, str(out / "client-0")),
                    ClientSlotResult(1, 19732, True, 1.1, 0, 0, 0, 3, 3, str(out / "client-1")),
                ],
                aggregated_findings=[],
                report_paths={},
            )
            html = render_stress_html(empty_result, out, "# Clean")
            self.assertIn("Zero Aggregated Findings", html)
            self.assertIn("Clean&lt;img src=x onerror=&quot;stressProbe()&quot;&gt;", html)
            self.assertNotRegex(html, r"(?i)<img\b[^>]*\bstressProbe\(")

            failed_payload = {
                "run_id": "stress-fail",
                "project_name": "Sandbox",
                "ok": False,
                "clients_total": 2,
                "clients_passed": 1,
                "elapsed_sec": 2.5,
                "slots": [
                    {"client_id": 0, "port": 19731, "ok": True, "steps_passed": 3, "steps_total": 3, "findings_count": 0, "elapsed_sec": 1.0},
                    {"client_id": 1, "port": 19732, "ok": False, "steps_passed": 1, "steps_total": 3, "findings_count": 1, "elapsed_sec": 2.5},
                ],
                "aggregated_findings": [],
                "p0_count": 0,
                "p1_count": 0,
            }
            passed, verdict = evaluate_gate(failed_payload, fail_on="P0")
            self.assertFalse(passed)
            self.assertIn("1 failed client(s)", verdict)

    def test_engine_sample_files(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        for sample in (
            "godot4_sample/project.godot",
            "godot4_sample/scenes/main.tscn",
            "godot4_sample/scripts/main.gd",
            "unity_sample/OpenPlaytestSampleScene.cs",
        ):
            with self.subTest(sample=sample):
                self.assertTrue((repo_root / "examples" / sample).is_file())

    def test_release_publish_step_has_job_level_oidc_permission(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        workflow = (repo_root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        publish_action = re.compile(r"pypa/gh-action-pypi-publish@[^\s@]+")
        publishers = [
            permissions
            for permissions, steps in list(_workflow_jobs(workflow))
            for uses in steps
            if any(publish_action.fullmatch(action) for action in uses)
        ]
        self.assertTrue(publishers, "Expected a PyPI publish action step")
        for permissions in publishers:
            self.assertEqual(permissions, ["write"])

    def test_version_exits_cleanly(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit) as exit_context:
            cli.main(["--version"])
        self.assertEqual(exit_context.exception.code, 0)
        self.assertEqual(stdout.getvalue().strip(), f"openplaytest {__version__}")

    def test_mcp_wires_blackbox_input_and_capture(self) -> None:
        with (
            patch.object(cli.L2AdapterClient, "connect", autospec=True, return_value=True) as connect,
            patch.object(PlaytestMCPServer, "serve_stdio", autospec=True) as serve_stdio,
            patch.object(cli, "_mcp", wraps=cli._mcp) as mcp,
        ):
            self.assertEqual(cli.main(["mcp"]), 0)

        mcp.assert_called_once()
        connect.assert_called_once()
        serve_stdio.assert_called_once()
        server = serve_stdio.call_args.args[0]
        self.assertIs(server.adapter, connect.call_args.args[0])
        self.assertIsInstance(server.blackbox, DualSideBlackbox)
        self.assertIsInstance(server.input_driver, DryRunInputDriver)
        self.assertIsInstance(server.capturer, ScreenCapturer)


if __name__ == "__main__":
    unittest.main()
