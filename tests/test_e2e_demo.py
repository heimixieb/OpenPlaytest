"""Exercise the CLI against the built-in faulty game."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from openplaytest import cli


class DemoCLITests(unittest.TestCase):
    def test_demo_reports_the_builtin_client_server_and_sentinel_faults(self) -> None:
        root = Path(__file__).resolve().parents[1]
        source_paths = [str(root / "src")]
        if existing_path := os.environ.get("PYTHONPATH"):
            source_paths.append(existing_path)
        stdout = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join(source_paths)},
            ),
            redirect_stdout(stdout),
        ):
            tmp_dir = Path(directory)
            self.assertEqual(cli.main(["demo", "--out", str(tmp_dir)]), 0, stdout.getvalue())
            results = list(tmp_dir.glob("*/patrol_result.json"))
            self.assertEqual(len(results), 1, stdout.getvalue())
            (result_path,) = results
            self.assertTrue((result_path.parent / "report.html").is_file())
            self.assertTrue((result_path.parent / "PATROL_REPORT.md").is_file())

            result = json.loads(result_path.read_text(encoding="utf-8"))
            findings = result["findings"]
            for category, field, expected in (
                ("client_error", "sample_message", "journal_entries"),
                ("server_error", "sample_message", "rpc ignored"),
                ("visual_glitch", "title", "Blank gray panel"),
                ("stuck", "title", "Stuck during active input"),
                ("perf_regression", "title", "Low FPS"),
                ("perf_regression", "title", "Memory growth"),
            ):
                with self.subTest(category=category, expected=expected):
                    self.assertTrue(
                        any(
                            finding["category"] == category and expected in finding[field]
                            for finding in findings
                        ),
                        findings,
                    )

    def test_doctor_accepts_supported_python(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(cli.main(["doctor"]), 0)
        self.assertIn("Python", stdout.getvalue())

    def test_guardrail_accepts_clean_release(self) -> None:
        stdout = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(stdout):
            release = Path(directory)
            (release / "game.txt").write_text("TownSquare release\n", encoding="utf-8")
            self.assertEqual(cli.main(["guardrail", str(release)]), 0)
        self.assertEqual(
            json.loads(stdout.getvalue()),
            {
                "ok": True,
                "scanned_files": 1,
                "files_scanned": 1,
                "violations": [],
                "skipped_files": 0,
                "skipped_reasons": {},
                "truncated": False,
                "diagnostics": [],
            },
        )
