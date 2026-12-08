"""Exercise the core pipeline without launching a desktop or game."""

from __future__ import annotations

import json
import os
import struct
import tempfile
import unittest
import zlib
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from openplaytest.config import BlackboxConfig, ReportConfig, RunnerConfig, SentinelConfig
from openplaytest.core.blackbox import DualSideBlackbox
from openplaytest.core.capture import (
    RingBufferRecorder,
    ScreenCapturer,
    compute_phash_from_grid,
    hamming_distance,
)
from openplaytest.core.input import DryRunInputDriver, parse_lumine2_action_text
from openplaytest.core.report import ReportGenerator
from openplaytest.core.runner import (
    LinuxXvfbWineRunner,
    LocalProcessRunner,
    WindowsVDDRunner,
    build_runner,
    to_wine_path,
)
from openplaytest.core.sentinels import SentinelEngine
from openplaytest.guardrail import scan_release_tree
from openplaytest.types import (
    AdapterLevel,
    Finding,
    FindingCategory,
    GameStateSnapshot,
    PatrolResult,
    Severity,
    UIElement,
)


class RunnerTests(unittest.TestCase):
    def test_wine_path_conversion(self) -> None:
        self.assertEqual(to_wine_path("/opt/Game Files/start.exe"), r"Z:\opt\Game Files\start.exe")
        with self.assertRaises(ValueError):
            to_wine_path("relative/start.exe")

    def test_xvfb_command_and_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            cwd = Path(directory).resolve()
            prefix = cwd / "wine-prefix"
            cfg = RunnerConfig(
                backend="linux_xvfb_wine",
                cwd=str(cwd),
                display=":82.1",
                resolution="1024x768",
                wine_prefix=str(prefix),
                env={"GAME_MODE": "test"},
            )
            runner = LinuxXvfbWineRunner(cfg)
            self.assertEqual(
                runner.build_xvfb_cmd(),
                ["Xvfb", ":82", "-screen", "0", "1024x768x24", "-nolisten", "tcp"],
            )
            cfg.resolution = "1024x768x16"
            self.assertEqual(runner.build_xvfb_cmd()[4], "1024x768x16")
            wine_path = to_wine_path(cwd.as_posix()) if cwd.as_posix().startswith("/") else str(cwd)
            self.assertEqual(
                runner._environment(),
                {
                    "DISPLAY": ":82.1",
                    "DXVK_HUD": "fps",
                    "GAME_MODE": "test",
                    "WINEDLLOVERRIDES": "dxgi,d3d11=n,b",
                    "WINEPATH": wine_path,
                    "WINEPREFIX": str(prefix),
                },
            )
            cfg.use_dxvk = False
            self.assertNotIn("DXVK_HUD", runner._environment())
            self.assertNotIn("WINEDLLOVERRIDES", runner._environment())

    def test_build_runner(self) -> None:
        for backend, expected in (
            ("local", LocalProcessRunner),
            ("windows_vdd", WindowsVDDRunner),
            ("linux_xvfb_wine", LinuxXvfbWineRunner),
        ):
            with self.subTest(backend=backend):
                runner = build_runner(RunnerConfig(backend=backend))
                self.assertIs(type(runner), expected)
        with self.assertRaisesRegex(ValueError, "Unknown display backend"):
            build_runner(RunnerConfig(backend="invalid"))


class CaptureAndInputTests(unittest.TestCase):
    def test_phash_and_hamming_distance(self) -> None:
        flat_hash = compute_phash_from_grid([[100.0] * 8 for _ in range(8)])
        stripes = [[20.0, 20.0, 20.0, 20.0, 220.0, 220.0, 220.0, 220.0] for _ in range(8)]
        stripe_hash = compute_phash_from_grid(stripes)
        self.assertEqual(flat_hash, "8000000000000000")
        self.assertRegex(stripe_hash, r"^[0-9a-f]{16}$")
        self.assertGreater(hamming_distance(flat_hash, stripe_hash), 0)
        self.assertEqual(hamming_distance(stripe_hash, stripe_hash), 0)
        self.assertEqual(hamming_distance("0f", "10"), 5)
        with self.assertRaises(ValueError):
            compute_phash_from_grid([[0.0]])

    def test_synthetic_capture_and_clip_bundle(self) -> None:
        color = (40, 80, 120)
        frame = ScreenCapturer(width=8, height=8).capture(color, {"scene": "Town"})
        self.assertEqual((frame.width, frame.height, frame.image_format), (8, 8, "png"))
        self.assertEqual(frame.mean_rgb, color)
        self.assertEqual(frame.dominant_ratio, 1.0)
        self.assertEqual(frame.phash, "8000000000000000")
        self.assertEqual(frame.meta, {"scene": "Town", "capture_backend": "synthetic"})
        png = frame.image_bytes
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        chunks = []
        offset = 8
        while offset < len(png):
            length, kind = struct.unpack_from(">I4s", png, offset)
            end = offset + 8 + length
            self.assertLessEqual(end + 4, len(png))
            data = png[offset + 8 : end]
            (crc,) = struct.unpack_from(">I", png, end)
            self.assertEqual(crc, zlib.crc32(kind + data))
            chunks.append((kind, data))
            offset = end + 4
        self.assertEqual(chunks[0][0], b"IHDR")
        self.assertEqual(struct.unpack(">IIBBBBB", chunks[0][1]), (8, 8, 8, 2, 0, 0, 0))
        self.assertEqual(chunks[-1], (b"IEND", b""))
        compressed = b"".join(data for kind, data in chunks[1:-1] if kind == b"IDAT")
        stream = zlib.decompressobj()
        self.assertEqual(stream.decompress(compressed), (b"\x00" + bytes(color) * 8) * 8)
        self.assertTrue(stream.eof)
        self.assertEqual(stream.unused_data, b"")

        recorder = RingBufferRecorder(max_seconds=30)
        recorder.push_frame(replace(frame, ts=8.0, image_bytes=b"earlier frame"))
        recorder.push_frame(replace(frame, ts=10.0))
        recorder.record_action("outside", {}, ts=7.0)
        recorder.record_action("click", {"target": "Journal"}, ts=9.0)
        recorder.record_action("move", {"keys": ["w"]}, ts=11.0)
        with tempfile.TemporaryDirectory() as directory:
            paths = recorder.dump_clip_bundle(directory, "journal", 10.0, pre_sec=2, post_sec=1)
            clip = Path(directory) / "clips" / "journal"
            keyframe = clip / "keyframe.png"
            replay = clip / "repro.jsonl"
            manifest = clip / "clip_manifest.json"
            self.assertEqual(Path(paths["keyframe"]), keyframe)
            self.assertEqual(Path(paths["repro"]), replay)
            self.assertEqual(Path(paths["manifest"]), manifest)
            self.assertEqual(keyframe.read_bytes(), png)
            actions = [json.loads(line) for line in replay.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(
                actions,
                [
                    {"ts": 9.0, "type": "click", "payload": {"target": "Journal"}},
                    {"ts": 11.0, "type": "move", "payload": {"keys": ["w"]}},
                ],
            )
            self.assertEqual(
                json.loads(manifest.read_text(encoding="utf-8")),
                {
                    "label": "journal",
                    "trigger_ts": 10.0,
                    "start_ts": 8.0,
                    "end_ts": 11.0,
                    "frame_count": 2,
                    "action_count": 2,
                    "keyframe_ts": 10.0,
                    "keyframe": "keyframe.png",
                    "repro": "repro.jsonl",
                },
            )

    def test_lumine_json_and_structured_actions(self) -> None:
        chunks = [["w", "ctrl"], ["w"], [], ["escape"], [], ["space"]]
        for text in (
            '{"dx": 5, "dy": -3, "wheel": 1, '
            '"key_chunks": [["W", "Control"], ["W"], [], ["Esc"], [], ["Spacebar"]]}',
            "<mouse>5 -3 1</mouse>\n<keys>W, Control | W | | Esc | | Spacebar</keys>",
        ):
            with self.subTest(text=text):
                action = parse_lumine2_action_text(text)
                self.assertEqual((action.dx, action.dy, action.wheel, action.step_ms), (5, -3, 1, 200))
                self.assertEqual(action.key_chunks, chunks)

    def test_dry_run_emits_key_transitions_for_six_ticks(self) -> None:
        intervals: list[float] = []
        driver = DryRunInputDriver(sleep_fn=intervals.append)
        action = parse_lumine2_action_text(
            "<mouse>4 -2 1</mouse>\n<keys>w | w, shift | shift | | space | space</keys>"
        )
        driver.execute_chunk_30hz(action)
        self.assertEqual(intervals, [1 / 30] * 6)
        self.assertEqual(
            driver.history,
            [
                {"type": "move_mouse", "dx": 4, "dy": -2},
                {"type": "wheel", "delta": 1},
                {"type": "key_down", "key": "w"},
                {"type": "key_down", "key": "shift"},
                {"type": "key_up", "key": "w"},
                {"type": "key_up", "key": "shift"},
                {"type": "key_down", "key": "space"},
                {"type": "key_up", "key": "space"},
            ],
        )


class BlackboxTests(unittest.TestCase):
    def test_incremental_tail_and_cross_side_correlation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = Path(directory) / "client.log"
            server = Path(directory) / "server.log"
            cfg = BlackboxConfig(client_error_patterns=[r"\[ERROR\]"], correlation_window_sec=2)
            blackbox = DualSideBlackbox(cfg, client, server)

            def poll(timestamp: float) -> list[tuple[str, str]]:
                with patch("openplaytest.core.blackbox.time.time", return_value=timestamp):
                    return [(event.source, event.message) for event in blackbox.poll_logs()]

            server.write_text("old request\n", encoding="utf-8")
            self.assertEqual(poll(96.0), [])
            with server.open("a", encoding="utf-8") as stream:
                stream.write("request accepted\n")
            self.assertEqual(poll(98.0), [])
            client.write_text("[ERROR] entity 42 at 0xabc\n", encoding="utf-8")
            self.assertEqual(poll(100.0), [("client", "[ERROR] entity 42 at 0xabc")])
            with client.open("a", encoding="utf-8") as stream:
                stream.write("[ERROR] entity 99 at ")
            self.assertEqual(poll(100.0), [])
            with client.open("a", encoding="utf-8") as stream:
                stream.write("0xdef\n")
            self.assertEqual(poll(100.0), [("client", "[ERROR] entity 99 at 0xdef")])
            with server.open("a", encoding="utf-8") as stream:
                stream.write("[ERROR] rpc ignored\n")
            self.assertEqual(poll(102.0), [("server", "[ERROR] rpc ignored")])
            with server.open("a", encoding="utf-8") as stream:
                stream.write("late response\n")
            self.assertEqual(poll(103.0), [])
            self.assertEqual(poll(103.0), [])

            findings = {finding.category: finding for finding in blackbox.findings()}
            self.assertEqual(len(blackbox.findings()), 2)
            client_finding = findings[FindingCategory.CLIENT_ERROR]
            server_finding = findings[FindingCategory.SERVER_ERROR]
            self.assertEqual(client_finding.count, 2)
            self.assertEqual(client_finding.server_context, ["request accepted"])
            self.assertEqual(
                server_finding.client_context,
                ["[ERROR] entity 42 at 0xabc", "[ERROR] entity 99 at 0xdef"],
            )
            self.assertEqual(
                blackbox.recent_context("server", 100.0),
                ["request accepted", "[ERROR] rpc ignored"],
            )


class SentinelTests(unittest.TestCase):
    def test_stuck_requires_continuous_active_input(self) -> None:
        engine = SentinelEngine(SentinelConfig(stuck_seconds=2))
        frame = ScreenCapturer().capture((40, 80, 120))
        self.assertEqual(engine.observe(replace(frame, ts=10), active_input=True), [])
        self.assertEqual(engine.observe(replace(frame, ts=20), active_input=False), [])
        self.assertEqual(engine.observe(replace(frame, ts=21), active_input=True), [])
        self.assertEqual(engine.observe(replace(frame, ts=22), active_input=True), [])
        findings = engine.observe(replace(frame, ts=23), active_input=True)
        self.assertEqual(
            [(finding.category, finding.title) for finding in findings],
            [(FindingCategory.STUCK, "Stuck during active input")],
        )
        self.assertEqual(engine.observe(replace(frame, ts=24), active_input=True), [])

    def test_visual_glitch_detects_gray_magenta_and_missing_glyph(self) -> None:
        engine = SentinelEngine(SentinelConfig())
        capturer = ScreenCapturer()
        for color, title in (
            ((130, 130, 130), "Blank gray panel"),
            ((255, 0, 255), "Missing-texture magenta frame"),
        ):
            with self.subTest(color=color):
                findings = engine.observe(frame=capturer.capture(color))
                self.assertEqual(
                    [(finding.category, finding.title) for finding in findings],
                    [(FindingCategory.VISUAL_GLITCH, title)],
                )
        label = UIElement("missing", "label", text="□")
        state = GameStateSnapshot(ts=10, ui_tree=[UIElement("root", "panel", children=[label])])
        findings = engine.observe(state=state)
        self.assertEqual(
            [(finding.category, finding.title) for finding in findings],
            [(FindingCategory.VISUAL_GLITCH, "Missing UI glyph")],
        )

    def test_performance_regression_detects_low_fps_and_memory_growth(self) -> None:
        engine = SentinelEngine(SentinelConfig(min_fps=15, max_memory_growth_mb=100))
        self.assertEqual(engine.observe(state=GameStateSnapshot(ts=1, fps=60, memory_mb=150)), [])
        findings = engine.observe(state=GameStateSnapshot(ts=2, fps=9, memory_mb=370))
        self.assertCountEqual(
            [(finding.category, finding.title) for finding in findings],
            [
                (FindingCategory.PERF_REGRESSION, "Low FPS"),
                (FindingCategory.PERF_REGRESSION, "Memory growth"),
            ],
        )
        telemetry = engine.telemetry_summary()
        self.assertEqual(telemetry["fps_min"], 9)
        self.assertEqual(telemetry["memory_baseline_mb"], 150)
        self.assertEqual(telemetry["memory_peak_mb"], 370)


class ReportAndGuardrailTests(unittest.TestCase):
    def test_report_generates_three_formats_and_escapes_html(self) -> None:
        message = '<script>alert("journal")</script> & log'
        finding = Finding(
            fingerprint="journal",
            severity=Severity.P1,
            category=FindingCategory.CLIENT_ERROR,
            title="Journal failure",
            source="client",
            first_seen_ts=1,
            last_seen_ts=1,
            sample_message=message,
        )
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            result = PatrolResult(
                run_id="sample-run",
                ok=False,
                adapter_level=AdapterLevel.L2,
                brain_name="scripted",
                started_ts=1,
                finished_ts=2,
                output_dir=directory,
                findings=[finding],
            )
            paths = ReportGenerator(ReportConfig()).generate(result, out)
            self.assertEqual(
                {key: Path(path).name for key, path in paths.items()},
                {"json": "patrol_result.json", "markdown": "PATROL_REPORT.md", "html": "report.html"},
            )
            payload = json.loads((out / "patrol_result.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["run_id"], "sample-run")
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["status"], "FAIL")
            self.assertEqual(payload["findings"][0]["sample_message"], message)
            markdown = (out / "PATROL_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("# Patrol report", markdown)
            self.assertIn("Journal failure", markdown)
            html = (out / "report.html").read_text(encoding="utf-8")
            self.assertIn("Journal failure", html)
            self.assertIn("&lt;script&gt;alert(&quot;journal&quot;)&lt;/script&gt; &amp; log", html)
            self.assertNotIn(message, html)

    def test_release_guardrail_passes_clean_tree_and_reports_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "release.txt").write_text("Retail game build\n", encoding="utf-8")
            clean = scan_release_tree(root)
            self.assertTrue(clean.ok)
            self.assertEqual(clean.scanned_files, 1)
            self.assertEqual(clean.violations, [])

            (root / "hooks.txt").write_text(
                "import openplaytest_adapter\n#if OPENPLAYTEST_AGENT\n", encoding="utf-8"
            )
            leaked = scan_release_tree(root)
            self.assertFalse(leaked.ok)
            self.assertCountEqual(
                [(item.path, item.line, item.pattern) for item in leaked.violations],
                [
                    ("hooks.txt", 1, "openplaytest_adapter"),
                    ("hooks.txt", 2, "OPENPLAYTEST_AGENT"),
                ],
            )

    def test_release_guardrail_requires_text_unless_empty_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "game.bin").write_bytes(b"\x00\x01")
            for allow_empty in (False, True):
                with self.subTest(allow_empty=allow_empty):
                    report = scan_release_tree(root, allow_empty=allow_empty)
                    self.assertEqual(report.ok, allow_empty)
                    self.assertEqual(report.scanned_files, 0)
                    self.assertEqual(report.skipped_files, 1)
