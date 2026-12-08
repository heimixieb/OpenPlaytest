"""Cross-platform regressions for the v0.2.1 hardening."""

from __future__ import annotations

import io
import json
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from uuid import uuid4

from openplaytest import cli, plugins
from openplaytest.brains.base import PatrolOrchestrator
from openplaytest.config import CaptureConfig, PlaytestConfig
from openplaytest.core import blackbox, capture
from openplaytest.core.blackbox import Watchdog, normalize_fingerprint
from openplaytest.core.capture import ScreenCapturer, build_capturer
from openplaytest.core.diff import compare_run_dicts, render_diff_markdown
from openplaytest.demos import buggy_demo
from openplaytest.scaffold import validate_config_file
from openplaytest.types import AdapterLevel, Finding, FindingCategory, PatrolResult, Severity


class ProjectPluginTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.project = self.root / "game"
        self.project.mkdir()
        self.module_name = f"_openplaytest_v021_project_plugin_{uuid4().hex}"
        (self.project / f"{self.module_name}.py").write_text(
            "from openplaytest.adapters.l0_blackbox import L0BlackboxAdapter\n"
            "from openplaytest.core.capture import ScreenCapturer\n\n"
            "def make_adapter(*, cfg, full_config, runner):\n"
            "    adapter = L0BlackboxAdapter(cfg.level)\n"
            "    adapter.runner = runner\n"
            "    adapter.full_config = full_config\n"
            "    return adapter\n\n"
            "def make_capturer(*, runner, target_pid):\n"
            "    capturer = ScreenCapturer(target_pid=target_pid)\n"
            "    capturer.runner = runner\n"
            "    return capturer\n\n"
            "NOT_CALLABLE = 42\n",
            encoding="utf-8",
        )
        import_path = patch.object(sys, "path", sys.path.copy())
        import_path.start()
        self.addCleanup(import_path.stop)
        self.addCleanup(sys.modules.pop, self.module_name, None)

    def test_resolve_plugin_adds_resolved_search_path_before_import(self):
        self.assertNotIn(str(self.project), sys.path)
        factory = plugins.resolve_plugin(
            f"{self.module_name}:make_adapter",
            search_paths=[self.project / ".." / "game"],
        )

        self.assertIs(factory, sys.modules[self.module_name].make_adapter)
        self.assertNotIn(str(self.project), sys.path)

    def test_orchestrator_loads_project_plugins_with_the_same_runner(self):
        config = PlaytestConfig.from_dict({
            "runner": {"cwd": str(self.project)},
            "adapter": {"plugin": f"{self.module_name}:make_adapter"},
            "capture": {"plugin": f"{self.module_name}:make_capturer"},
            "blackbox": {"relogin_deadlock_check": False},
            "report": {"output_dir": str(self.root / "runs")},
            "vlm_judge": {"enabled": False},
        })
        runner = Mock()
        runner.start.return_value = {"ok": True, "client_pid": 27}
        runner.is_alive.return_value = True
        brain = Mock()
        brain.name = "fixture"
        brain.run.return_value = []

        self.assertNotIn(str(self.project), sys.path)
        result = PatrolOrchestrator(config, runner=runner, brain=brain).run()

        self.assertTrue(result.ok)
        brain.run.assert_called_once()
        context = brain.run.call_args.args[0]
        self.assertIs(context.adapter.runner, runner)
        self.assertIs(context.adapter.full_config, config)
        self.assertIs(context.capturer.runner, runner)
        self.assertEqual(context.capturer.target_pid, 27)
        runner.stop.assert_called_once_with()

    def test_validation_defaults_to_syntax_and_can_import_project_plugins(self):
        path = self.root / "playtest.json"
        for attribute, expected_ok in (
            ("make_adapter", True),
            ("NOT_CALLABLE", False),
            ("missing_factory", False),
        ):
            with self.subTest(attribute=attribute):
                sys.modules.pop(self.module_name, None)
                path.write_text(
                    json.dumps({
                        "runner": {"cwd": self.project.name},
                        "adapter": {"plugin": f"{self.module_name}:{attribute}"},
                    }),
                    encoding="utf-8",
                )
                syntax_only = validate_config_file(path)
                self.assertTrue(syntax_only["ok"], syntax_only)
                self.assertIs(syntax_only["summary"]["plugins_checked"], False)
                self.assertNotIn(self.module_name, sys.modules)

                checked = validate_config_file(path, load_plugins=True)
                self.assertIs(checked["summary"]["plugins_checked"], True)
                self.assertEqual(checked["ok"], expected_ok, checked)
                if not expected_ok:
                    self.assertTrue(any("adapter.plugin:" in error for error in checked["errors"]))


class WindowCaptureTests(unittest.TestCase):
    def test_targeted_auto_capture_on_windows_defaults_to_window_only(self):
        for target in ({"target_pid": 27}, {"hwnd": 42}, {"window_title": "TownSquare"}):
            with (
                self.subTest(target=target),
                patch.object(capture.platform, "system", return_value="Windows"),
            ):
                capturer = ScreenCapturer(display=":fixture", **target)
                with patch.object(capturer, "_grab", return_value=None) as grab:
                    capturer.capture()

                grab.assert_called_once_with("win32_window")

    def test_capture_config_can_opt_in_to_desktop_fallback_in_order(self):
        default = CaptureConfig(target_pid=27)
        opted_in = PlaytestConfig.from_dict({
            "capture": {"target_pid": 27, "allow_desktop_fallback": True},
        }).capture
        self.assertIs(default.allow_desktop_fallback, False)
        for cfg, expected in (
            (default, [call("win32_window")]),
            (opted_in, [call("win32_window"), call("mss"), call("pillow")]),
        ):
            with (
                self.subTest(allow_desktop_fallback=cfg.allow_desktop_fallback),
                patch.object(capture.platform, "system", return_value="Windows"),
            ):
                capturer = build_capturer(cfg, display=":fixture")
                with patch.object(capturer, "_grab", return_value=None) as grab:
                    capturer.capture()

                self.assertEqual(grab.call_args_list, expected)

    def test_rebind_target_changes_pid_and_clears_cached_window(self):
        capturer = ScreenCapturer(target_pid=27, hwnd=42)

        capturer.rebind_target(28)

        self.assertEqual(capturer.target_pid, 28)
        self.assertIsNone(capturer.hwnd)

    def test_black_printwindow_buffer_uses_the_window_bounds_fallback(self):
        bounds = (-3, 10, -1, 11)

        def get_window_rect(_hwnd, rect):
            rect._obj.left, rect._obj.top, rect._obj.right, rect._obj.bottom = bounds
            return True

        user32 = Mock()
        user32.GetWindowRect.side_effect = get_window_rect
        user32.GetWindowDC.return_value = 10
        user32.PrintWindow.return_value = True
        gdi32 = Mock()
        gdi32.CreateCompatibleDC.return_value = 20
        gdi32.CreateCompatibleBitmap.return_value = 30
        gdi32.SelectObject.return_value = 40
        # Leave the zero-initialized pixel buffer untouched.
        gdi32.GetDIBits.return_value = 1
        windll = SimpleNamespace(user32=user32, gdi32=gdi32)
        fallback_frame = (2, 1, bytes((10, 20, 30)) * 2)

        with (
            patch.object(capture.platform, "system", return_value="Windows"),
            patch.object(capture.ctypes, "windll", windll, create=True),
            patch.object(
                capture, "_grab_window_bbox_fallback", return_value=fallback_frame
            ) as fallback,
        ):
            grabbed = capture._grab_win32_window(42)

        user32.PrintWindow.assert_called_once_with(42, 20, 2)
        fallback.assert_called_once_with(*bounds)
        self.assertEqual(grabbed, fallback_frame)


class ReloginTests(unittest.TestCase):
    def test_relogin_rebinds_before_connect_and_only_spends_remaining_timeout(self):
        runner = Mock()
        runner.restart_client.return_value = {"ok": True, "client_pid": 28}
        capturer = ScreenCapturer(target_pid=27, hwnd=42)
        adapter = Mock()
        adapter.reload_or_relogin.return_value = {"ok": True}
        adapter.get_state.return_value = SimpleNamespace(scene="town:ready")

        def connect(_timeout):
            self.assertEqual(capturer.target_pid, 28)
            self.assertIsNone(capturer.hwnd)
            return True

        adapter.connect.side_effect = connect
        clock = SimpleNamespace(monotonic=Mock(side_effect=[100.0, 104.0]), sleep=Mock())
        with patch.object(blackbox, "time", clock):
            ok, detail = Watchdog.verify_relogin(
                runner,
                adapter,
                timeout_sec=15.0,
                expected_scene_pattern="^town:",
                capturer=capturer,
            )

        self.assertTrue(ok, detail)
        runner.restart_client.assert_called_once_with()
        self.assertEqual(
            adapter.method_calls,
            [call.connect(11.0), call.reload_or_relogin(), call.get_state()],
        )
        clock.sleep.assert_not_called()

    def test_relogin_returns_on_reload_failure_before_polling_a_ready_scene(self):
        runner = Mock()
        runner.restart_client.return_value = {"ok": True}
        adapter = Mock()
        adapter.connect.return_value = True
        adapter.reload_or_relogin.return_value = {"ok": False, "error": "session rejected"}
        adapter.get_state.return_value = SimpleNamespace(scene="town:ready")
        clock = SimpleNamespace(monotonic=Mock(side_effect=[100.0, 100.0]), sleep=Mock())

        with patch.object(blackbox, "time", clock):
            ok, detail = Watchdog.verify_relogin(runner, adapter)

        self.assertFalse(ok)
        self.assertIn("session rejected", detail)
        adapter.reload_or_relogin.assert_called_once_with()
        adapter.get_state.assert_not_called()
        clock.sleep.assert_not_called()


class ReportingTests(unittest.TestCase):
    def test_startup_crash_keeps_both_log_tails_in_context(self):
        runner = Mock()
        runner.start.side_effect = RuntimeError("client launch failed\nwhile initializing")
        runner.is_alive.return_value = False
        client_tail = ["Client booting", "Client renderer error"]
        server_tail = ["Server listening", "Server session aborted"]
        runner.crash_diagnostics.return_value = {
            "exit_codes": {"client": 42},
            "summary": "Client startup failed\nbefore connecting",
            "client_log_tail": "\n".join(client_tail),
            "server_log_tail": "\n".join(server_tail),
        }
        with tempfile.TemporaryDirectory() as directory:
            config = PlaytestConfig.from_dict({
                "report": {"output_dir": directory},
                "vlm_judge": {"enabled": False},
            })
            result = PatrolOrchestrator(config, runner=runner).run()

        self.assertFalse(result.ok)
        self.assertEqual(result.p0_count, 1)
        (finding,) = result.findings
        (step,) = result.steps
        self.assertEqual(step.name, "start_runner")
        self.assertEqual(finding.category, FindingCategory.CRASH_OR_HANG)
        self.assertEqual(finding.sample_message, step.detail)
        self.assertNotIn("\n", step.detail)
        self.assertIn("exited with code 42", step.detail)
        self.assertNotIn(client_tail[-1], step.detail)
        self.assertNotIn(server_tail[-1], step.detail)
        self.assertEqual(finding.client_context, client_tail)
        self.assertEqual(finding.server_context, server_tail)

    def test_fingerprints_normalize_uuid_and_long_hex_session_ids(self):
        category = FindingCategory.CLIENT_ERROR
        expected = normalize_fingerprint("client", category, "session <uuid> token <hex> failed")
        for session_id, token in (
            ("550e8400-e29b-41d4-a716-446655440000", "0123456789abcdef"),
            ("ABCDEF12-3456-4789-ABCD-0123456789AB", "FEDCBA9876543210FEDCBA9876543210"),
        ):
            with self.subTest(session_id=session_id, token=token):
                actual = normalize_fingerprint(
                    "client", category, f"session {session_id} token {token} failed"
                )
                self.assertEqual(actual, expected)
                self.assertNotEqual(
                    normalize_fingerprint(
                        "client", category, f"session {session_id} token {token} expired"
                    ),
                    actual,
                )

    def test_cli_summary_distinguishes_pass_with_p1_findings_from_clean_pass(self):
        result = PatrolResult(
            run_id="fixture",
            ok=True,
            adapter_level=AdapterLevel.L0,
            brain_name="fixture",
            started_ts=0.0,
            finished_ts=1.0,
            output_dir="",
        )
        for count, expected in ((0, "passed"), (2, "passed (no P0; 2 P1 findings)")):
            with self.subTest(count=count):
                result.findings = [
                    Finding(
                        fingerprint=f"fixture-{index}",
                        severity=Severity.P1,
                        category=FindingCategory.CLIENT_ERROR,
                        title="Fixture error",
                        source="client",
                        first_seen_ts=0.0,
                        last_seen_ts=0.0,
                    )
                    for index in range(count)
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    cli._print_summary(result)

                (status,) = (
                    line for line in output.getvalue().splitlines() if line.startswith("Status ")
                )
                self.assertEqual(status.split(maxsplit=1)[1], expected)

    def test_markdown_diff_uses_unescaped_inline_code_for_report_paths(self):
        baseline = r"C:\playtest_runs\baseline_run\result.json"
        candidate = "/tmp/playtest_runs/candidate_run/result.json"
        diff = compare_run_dicts({}, {}, baseline_path=baseline, candidate_path=candidate)

        markdown = render_diff_markdown(diff)

        for label, path in (("Baseline", baseline), ("Candidate", candidate)):
            with self.subTest(label=label):
                (line,) = (
                    line for line in markdown.splitlines() if line.startswith(f"- **{label}:**")
                )
                self.assertIn(f"`{path}`", line)


class BundledDemoTests(unittest.TestCase):
    def test_legacy_demo_shim_exports_and_invokes_the_bundled_entry_point(self):
        legacy_demo = import_module("examples.demo_game.buggy_demo")
        self.assertIs(legacy_demo.TownSquare, buggy_demo.TownSquare)
        self.assertIs(legacy_demo.main, buggy_demo.main)

        with (
            patch.object(buggy_demo, "main", return_value=7) as main,
            self.assertRaises(SystemExit) as exit_context,
        ):
            runpy.run_path(legacy_demo.__file__, run_name="__main__")

        main.assert_called_once_with()
        self.assertEqual(exit_context.exception.code, 7)
