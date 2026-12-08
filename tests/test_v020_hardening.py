"""Cross-platform regressions for the v0.2.0 hardening and Lumine 2 demo."""

from __future__ import annotations

import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from openplaytest import cli
from openplaytest.adapters.l0_blackbox import L0BlackboxAdapter
from openplaytest.brains.base import PatrolOrchestrator, _connect_adapter
from openplaytest.brains.scripted import ScriptedPatrolBrain
from openplaytest.config import CaptureConfig, PlaytestConfig, ReportConfig, load_config, tomllib
from openplaytest.core import capture, vdd
from openplaytest.core.blackbox import Watchdog
from openplaytest.core.capture import ScreenCapturer, build_capturer
from openplaytest.core.report import ReportGenerator
from openplaytest.core.runner import LocalProcessRunner
from openplaytest.scaffold import validate_config_file
from openplaytest.types import (
    AdapterLevel,
    Finding,
    FindingCategory,
    GameStateSnapshot,
    PatrolResult,
    Severity,
)

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_EVENTS: list[tuple[str, object]] = []


class FixtureRunner(LocalProcessRunner):
    def __init__(self, cfg, full_config):
        super().__init__(cfg)
        PLUGIN_EVENTS.append(("runner_config", full_config))

    def start(self):
        PLUGIN_EVENTS.append(("runner_start", self.cfg))
        return super().start()

    def stop(self):
        PLUGIN_EVENTS.append(("runner_stop", self.cfg))
        super().stop()


class FixtureAdapter(L0BlackboxAdapter):
    def __init__(self, cfg, full_config):
        super().__init__(cfg.level)
        PLUGIN_EVENTS.append(("adapter_config", full_config))

    def get_state(self):
        return GameStateSnapshot(
            ts=1.0, scene="plugin:ready", extra={"synthetic_rgb": (70, 110, 160)}
        )


class FixtureCapturer(ScreenCapturer):
    def __init__(self, cfg, full_config, fixture_width=13):
        super().__init__(width=fixture_width, height=9)
        PLUGIN_EVENTS.append(("capture_config", full_config))

    def capture(self, synthetic_rgb=None, meta=None):
        PLUGIN_EVENTS.append(("capture_frame", synthetic_rgb))
        return super().capture(synthetic_rgb, meta)


class StartupCrashTests(unittest.TestCase):
    def test_client_crash_during_connect_reports_p0_before_adapter_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            connect_gate = root / "connecting"
            client_log = root / "client.log"
            crash = (
                "from pathlib import Path\n"
                "import sys, time, traceback\n"
                "deadline = time.monotonic() + 20.0\n"
                "while not Path(sys.argv[1]).exists():\n"
                "    if time.monotonic() >= deadline:\n"
                "        sys.exit('connect gate timed out')\n"
                "    time.sleep(0.005)\n"
                "try:\n"
                "    raise RuntimeError('startup renderer fixture failed')\n"
                "except RuntimeError:\n"
                "    traceback.print_exc()\n"
                "    sys.exit(42)\n"
            )
            config = PlaytestConfig.from_dict({
                "runner": {
                    "client_cmd": [sys.executable, "-B", "-c", crash, str(connect_gate)],
                    "client_log_path": str(client_log),
                },
                "adapter": {"timeout_sec": 5.0},
                "report": {"output_dir": str(root / "runs")},
            })
            runner = LocalProcessRunner(config.runner)
            adapter = L0BlackboxAdapter()

            process = None
            start_runner = runner.start

            def start():
                nonlocal process
                metadata = start_runner()
                process = runner.client
                return metadata

            def connect(timeout_sec):
                self.assertEqual(timeout_sec, 1.0)
                self.assertIsNotNone(process)
                connect_gate.touch()
                process.wait(timeout=10.0)
                return False

            try:
                with (
                    patch.object(runner, "start", side_effect=start),
                    patch.object(adapter, "connect", side_effect=connect) as attempt,
                    patch("openplaytest.brains.base.monotonic", return_value=100.0),
                ):
                    result = PatrolOrchestrator(config, runner=runner, adapter=adapter).run()
            finally:
                if process is not None:
                    if process.poll() is None:
                        process.terminate()
                    try:
                        process.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3.0)

            attempt.assert_called_once_with(timeout_sec=1.0)
            self.assertFalse(result.ok)
            self.assertGreaterEqual(result.p0_count, 1)
            self.assertEqual(result.steps[0].name, "connect_adapter")
            crashes = [
                finding for finding in result.findings
                if finding.severity == Severity.P0
                and finding.category == FindingCategory.CRASH_OR_HANG
            ]
            self.assertEqual(len(crashes), 1, result.findings)
            self.assertIn("exited with code 42", crashes[0].sample_message)
            self.assertNotIn("\n", crashes[0].sample_message)
            self.assertNotIn("\n", result.steps[0].detail)
            client_context = "\n".join(crashes[0].client_context)
            self.assertIn("Traceback (most recent call last)", client_context)
            self.assertIn("startup renderer fixture failed", client_context)


    def test_connect_retries_spend_only_the_remaining_budget(self):
        now = 0.0
        runner = Mock()
        runner.is_alive.return_value = True
        adapter = Mock()

        def advance(seconds):
            nonlocal now
            now += seconds

        def unsuccessful_connect(timeout_sec):
            self.assertLessEqual(adapter.connect.call_count, 2)
            advance(timeout_sec)
            return False

        adapter.connect.side_effect = unsuccessful_connect
        with (
            patch("openplaytest.brains.base.monotonic", side_effect=lambda: now),
            patch("openplaytest.brains.base.sleep", side_effect=advance),
            self.assertRaisesRegex(RuntimeError, "Adapter connection timed out"),
        ):
            _connect_adapter(runner, adapter, 1.5)

        self.assertEqual(adapter.connect.call_count, 2)
        self.assertEqual(adapter.connect.call_args_list[0], call(timeout_sec=1.0))
        self.assertAlmostEqual(adapter.connect.call_args.kwargs["timeout_sec"], 0.4)
        self.assertAlmostEqual(now, 1.5)


class PluginConfigTests(unittest.TestCase):
    def setUp(self):
        PLUGIN_EVENTS.clear()
        self.addCleanup(PLUGIN_EVENTS.clear)

    def _assert_configured_plugins_run(self, extension):
        specs = {
            "runner": f"{__name__}:FixtureRunner",
            "adapter": f"{__name__}:FixtureAdapter",
            "capture": f"{__name__}:FixtureCapturer",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / f"playtest.{extension}"
            output = str(root / "runs")
            if extension == "json":
                contents = json.dumps({
                    **{section: {"plugin": spec} for section, spec in specs.items()},
                    "capture": {
                        "plugin": specs["capture"], "plugin_options": {"fixture_width": 17},
                    },
                    "blackbox": {"relogin_deadlock_check": False},
                    "brain": {"script_steps": [
                        {"op": "get_state"}, {"op": "snapshot", "label": "plugin-shot"},
                    ]},
                    "report": {"output_dir": output},
                })
            else:
                contents = (
                    "\n".join(f"[{section}]\nplugin = {json.dumps(spec)}" for section, spec in specs.items())
                    + "\n[capture.plugin_options]\nfixture_width = 17\n"
                    + "\n[blackbox]\nrelogin_deadlock_check = false\n"
                    + '\n[[brain.script_steps]]\nop = "get_state"\n'
                    + '\n[[brain.script_steps]]\nop = "snapshot"\nlabel = "plugin-shot"\n'
                    + f"\n[report]\noutput_dir = {json.dumps(output, ensure_ascii=False)}\n"
                )
            path.write_text(contents, encoding="utf-8")

            with patch.dict(os.environ, {
                "OPENPLAYTEST_OUTPUT_DIR": "",
                "OPENPLAYTEST_VLM_ENABLED": "false",
            }):
                validation = validate_config_file(path)
                self.assertTrue(validation["ok"], validation)
                config = load_config(path)
            result = PatrolOrchestrator(config).run()
            self.assertTrue(result.ok, result.to_dict())
            self.assertEqual(result.steps[0].data["scene"], "plugin:ready")
            screenshot = Path(result.steps[1].screenshot_path).read_bytes()
            self.assertEqual(struct.unpack_from(">II", screenshot, 16), (17, 9))
            expected = [
                ("runner_config", config),
                ("adapter_config", config),
                ("runner_start", config.runner),
                ("capture_config", config),
                ("capture_frame", (70, 110, 160)),
                ("capture_frame", (70, 110, 160)),
                ("runner_stop", config.runner),
            ]
            self.assertEqual(PLUGIN_EVENTS, expected)
            for index in (0, 1, 2, 3, 6):
                self.assertIs(PLUGIN_EVENTS[index][1], expected[index][1])

    def test_json_plugins_run_through_orchestrator(self):
        self._assert_configured_plugins_run("json")

    @unittest.skipIf(tomllib is None, "TOML requires Python 3.11+")
    def test_toml_plugins_run_through_orchestrator(self):
        self._assert_configured_plugins_run("toml")

    def test_validation_rejects_malformed_specs_in_each_section(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "playtest.json"
            for section in ("runner", "adapter", "capture"):
                for spec in ("broken:", ":NoModule"):
                    with self.subTest(section=section, spec=spec):
                        path.write_text(json.dumps({section: {"plugin": spec}}), encoding="utf-8")
                        validation = validate_config_file(path)
                        self.assertFalse(validation["ok"], validation)
                        self.assertTrue(
                            any(f"{section}.plugin" in error for error in validation["errors"]),
                            validation,
                        )


class CaptureHardeningTests(unittest.TestCase):
    def test_full_size_grab_uses_fast_analysis_and_preserves_png_dimensions(self):
        left, right = (30, 50, 70), (110, 130, 150)
        width, height = 1600, 900
        row = bytes(left) * 1200 + bytes(right) * 400
        pixels = row * height
        aw, ah, sampled = capture._downsample_rgb(width, height, pixels)
        self.assertEqual((aw, ah), (64, 36))
        self.assertIsInstance(sampled, bytes)
        self.assertEqual(len(sampled), 64 * 36 * 3)
        self.assertEqual(sampled, (bytes(left) * 48 + bytes(right) * 16) * 36)

        capturer = ScreenCapturer(backend="mss", display=":test")
        with (
            patch.object(capturer, "_grab", return_value=(width, height, pixels)) as grab,
            patch.dict(sys.modules, {"PIL": None}),
        ):
            frame = capturer.capture()
        grab.assert_called_once_with("mss")
        self.assertEqual((frame.width, frame.height, frame.image_format), (1600, 900, "png"))
        self.assertEqual(frame.mean_rgb, (50.0, 70.0, 90.0))
        self.assertEqual(frame.dominant_ratio, 0.75)
        luma = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in (left, right)]
        expected_hash = capture.compute_phash_from_grid([[luma[0]] * 6 + [luma[1]] * 2] * 8)
        self.assertEqual(frame.phash, expected_hash)
        self.assertTrue(frame.image_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        chunks = []
        offset = 8
        while offset < len(frame.image_bytes):
            length, kind = struct.unpack_from(">I4s", frame.image_bytes, offset)
            end = offset + 8 + length
            payload = frame.image_bytes[offset + 8:end]
            (crc,) = struct.unpack_from(">I", frame.image_bytes, end)
            self.assertEqual(crc, zlib.crc32(kind + payload))
            chunks.append((kind, payload))
            offset = end + 4
        self.assertEqual([kind for kind, _ in chunks], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(struct.unpack_from(">II", chunks[0][1]), (width, height))
        self.assertEqual(zlib.decompress(chunks[1][1]), (b"\x00" + row) * height)
        self.assertEqual(chunks[2][1], b"")

    def test_build_capturer_uses_target_analysis_size_and_plugin(self):
        cfg = CaptureConfig(target_pid=12, window_title="TownSquare",
                            analysis_width=32, analysis_height=18)
        capturer = build_capturer(cfg, target_pid=42)
        self.assertEqual(capturer.target_pid, 42)
        self.assertEqual(build_capturer(cfg).target_pid, 12)
        self.assertEqual(capturer.window_title, "TownSquare")
        self.assertEqual(capturer.analysis_size, (32, 18))
        plugin = CaptureConfig(plugin=f"{__name__}:FixtureCapturer",
                               plugin_options={"fixture_width": 21})
        with patch(f"{__name__}.PLUGIN_EVENTS", []):
            custom = build_capturer(plugin)
        self.assertIsInstance(custom, FixtureCapturer)
        self.assertEqual(custom.width, 21)

    def test_windows_window_capture_retries_printwindow_with_legacy_flags(self):
        user32, gdi32 = Mock(), Mock()

        def window_rect(hwnd, rect):
            rect._obj.right = 2
            rect._obj.bottom = 1
            return 1

        def read_pixels(dc, bitmap, start, lines, bgra, info, mode):
            bgra[:] = (160, 110, 70, 0, 160, 110, 70, 0)
            return lines

        user32.GetWindowRect.side_effect = window_rect
        user32.GetWindowDC.return_value = 10
        user32.PrintWindow.side_effect = [0, 1]
        gdi32.CreateCompatibleDC.return_value = 20
        gdi32.CreateCompatibleBitmap.return_value = 30
        gdi32.SelectObject.return_value = 40
        gdi32.GetDIBits.side_effect = read_pixels
        capturer = ScreenCapturer(target_pid=123, window_title="TownSquare", display=":test")
        with (
            patch.object(capture.platform, "system", return_value="Windows"),
            patch.object(capture.ctypes, "windll", SimpleNamespace(user32=user32, gdi32=gdi32),
                         create=True),
            patch.object(capture, "_find_window_for_target", return_value=8) as find_window,
        ):
            frame = capturer.capture()
        find_window.assert_called_once_with(123, None, "TownSquare")
        self.assertEqual(user32.PrintWindow.call_args_list, [call(8, 20, 2), call(8, 20, 0)])
        self.assertEqual(frame.meta["capture_backend"], "win32_window")
        self.assertEqual(frame.mean_rgb, (70.0, 110.0, 160.0))
        gdi32.DeleteObject.assert_called_once_with(30)
        gdi32.DeleteDC.assert_called_once_with(20)
        user32.ReleaseDC.assert_called_once_with(8, 10)


class DoctorTests(unittest.TestCase):
    def test_windows_desktop_status_is_printed_by_doctor(self):
        cases = (
            ({"name": "Default", "is_interactive_default": True, "warning": ""},
             ("Default (interactive)",)),
            ({"name": "exebox-1234", "is_interactive_default": False,
              "warning": "isolated desktop; DX9/DX11 GUI clients will crash (0xC000041D)"},
             ("exebox-1234", "WARNING", "0xC000041D")),
        )
        for desktop, expected in cases:
            with self.subTest(desktop=desktop["name"]):
                stdout = io.StringIO()
                with (
                    patch.object(vdd.platform, "system", return_value="Windows"),
                    patch.object(vdd, "detect_windows_desktop", return_value=desktop),
                    patch.object(vdd, "detect_windows_monitors", return_value=[]),
                    patch.object(vdd, "_virtual_windows_devices", return_value=set()),
                    patch.object(cli.shutil, "which", return_value=None),
                    redirect_stdout(stdout),
                ):
                    self.assertEqual(cli.main(["doctor"]), 0)
                for text in expected:
                    self.assertIn(text, stdout.getvalue())


class ScriptedBrainTests(unittest.TestCase):
    def test_invoke_names_and_screenshot_passthrough(self):
        config = PlaytestConfig.from_dict({"brain": {"script_steps": [
            {"op": "invoke", "action": "open_bag", "label": "Open Backpack"},
            {"op": "invoke", "action": "inspect_map"},
        ]}})
        adapter = Mock()
        adapter.invoke_action.side_effect = [{"ok": True}, {"ok": True, "screenshot_path": "shot.png"}]
        adapter.get_state.return_value = GameStateSnapshot(ts=1.0, scene="TownSquare")
        context = SimpleNamespace(
            config=config, adapter=adapter, recorder=Mock(),
            capture_and_check=Mock(return_value=(None, [])),
        )
        results = ScriptedPatrolBrain().run(context)
        self.assertTrue(all(step.ok for step in results))
        self.assertEqual([step.name for step in results], ["Open Backpack", "invoke:inspect_map"])
        self.assertEqual(results[1].screenshot_path, "shot.png")
        self.assertEqual(adapter.invoke_action.call_args_list, [
            call("open_bag", {}), call("inspect_map", {}),
        ])


class ReloginTests(unittest.TestCase):
    def test_expected_scene_rejects_login_and_accepts_transition_into_game(self):
        for next_scene, expected in (("login", False), ("in_game:town_square", True)):
            with self.subTest(next_scene=next_scene):
                runner, adapter = Mock(), Mock()
                adapter.connect.return_value = True
                adapter.get_state.side_effect = [
                    GameStateSnapshot(ts=0.0, scene="login"),
                    GameStateSnapshot(ts=0.2, scene=next_scene),
                ]
                clock = SimpleNamespace(monotonic=Mock(side_effect=[0.0, 0.0, 0.0, 0.2]), sleep=Mock())
                with patch("openplaytest.core.blackbox.time", clock):
                    ok, detail = Watchdog.verify_relogin(
                        runner, adapter, timeout_sec=0.2, expected_scene_pattern="^in_game:",
                    )
                self.assertEqual(ok, expected, detail)
                runner.restart_client.assert_called_once_with()
                self.assertEqual(adapter.method_calls, [
                    call.connect(0.2), call.reload_or_relogin(), call.get_state(), call.get_state(),
                ])
                self.assertIn(next_scene, detail)
                if not expected:
                    self.assertIn("^in_game:", detail)


class ReportEscapingTests(unittest.TestCase):
    def test_markdown_keeps_quotes_and_html_escapes_findings(self):
        message = 'Unexpected <script>alert("TownSquare")</script> in menu'
        with tempfile.TemporaryDirectory() as directory:
            result = PatrolResult(
                run_id="quoted-report", ok=True, adapter_level=AdapterLevel.L2,
                brain_name="scripted", started_ts=1.0, finished_ts=2.0, output_dir=directory,
                findings=[Finding(
                    fingerprint="quoted-menu", severity=Severity.P1,
                    category=FindingCategory.CLIENT_ERROR, title='Menu "Journal"', source="client",
                    first_seen_ts=1.5, last_seen_ts=1.5, sample_message=message,
                )],
                telemetry={"menu": {"state": "open"}},
            )
            paths = ReportGenerator(ReportConfig()).generate(result, directory)
            markdown = Path(paths["markdown"]).read_text(encoding="utf-8")
            html = Path(paths["html"]).read_text(encoding="utf-8")
        self.assertIn(message, markdown)
        self.assertIn('"state": "open"', markdown)
        self.assertNotIn("&quot;", markdown)
        self.assertIn("&lt;script&gt;alert(&quot;TownSquare&quot;)&lt;/script&gt;", html)
        self.assertNotIn('<script>alert("TownSquare")</script>', html)


class Lumine2DemoTests(unittest.TestCase):
    def test_mock_demo_completes_and_writes_reports(self):
        script = ROOT / "examples" / "lumine2_integration" / "run_lumine2_demo.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Keep optional ffmpeg and proxy configuration out of this smoke test.
            empty_path = root / "empty-path"
            empty_path.mkdir()
            env = {**os.environ, "PATH": str(empty_path), "NO_PROXY": "127.0.0.1"}
            env.pop("no_proxy", None)
            proc = subprocess.run(
                [sys.executable, "-B", str(script), "--steps", "3", "--hz", "20", "--out", str(root)],
                cwd=ROOT, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"{proc.stdout}\n{proc.stderr}")
            for summary in ("Lumine 2 frames received: 3", "Run ID:", "Steps: 3/3",
                            "Unique findings:", "report.html", "PATROL_REPORT.md"):
                self.assertIn(summary, proc.stdout)
            results = list(root.glob("*/patrol_result.json"))
            self.assertEqual(len(results), 1)
            result_path = results[0]
            step_names = ("lumine2_health", "lumine2_explore_loop")
            for name in ("report.html", "PATROL_REPORT.md", "patrol_result.json"):
                report = result_path.with_name(name)
                self.assertTrue(report.is_file(), report)
                text = report.read_text(encoding="utf-8")
                for step_name in step_names:
                    self.assertIn(step_name, text)

            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertTrue(result["ok"])
            steps = {step["name"]: step for step in result["steps"]}
            self.assertTrue(steps["lumine2_health"]["data"]["health"]["mock"])
            self.assertEqual(steps["lumine2_explore_loop"]["data"]["steps_completed"], 3)
            findings = result["findings"]
            self.assertTrue(
                {"client_error", "server_error", "visual_glitch", "stuck"}
                <= {finding["category"] for finding in findings},
                findings,
            )
            self.assertTrue(any(
                action.get("type") == "lumine2_chunk"
                for finding in findings for action in finding["repro_actions"]
            ), findings)


if __name__ == "__main__":
    unittest.main()
