"""Offline coverage for reproduction verification and finding triage."""

from __future__ import annotations

import json
from base64 import b64decode
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest import TestCase
from unittest.mock import Mock
from urllib.request import Request

from openplaytest.config import PlaytestConfig
from openplaytest.core.llm_client import LLMClientConfig, OpenAICompatibleClient
from openplaytest.core.repro_verify import (
    STATUS_INCONCLUSIVE,
    STATUS_STILL_REPRODUCING,
    STATUS_VERIFIED_FIXED,
    select_target_finding,
    verify_reproduction,
)
from openplaytest.core.triage import DISCLAIMER, triage_findings, triage_run
from openplaytest.types import StepResult

_TRIAGE_REPLY = {
    "suspected_root_cause": "The inventory cache may be stale.",
    "repro_summary": "Open inventory after reconnecting.",
    "suggested_fix": "Invalidate the cache on reconnect.",
    "confidence": "high",
    "is_hypothesis": False,
}


def _finding(**overrides: Any) -> dict[str, Any]:
    return {
        "fingerprint": "inventory-stale",
        "title": "Inventory did not refresh",
        "severity": "P1",
        "category": "client_error",
        "repro_actions": [{"type": "invoke_action", "payload": {"action": "open_inventory"}}],
        **overrides,
    }


def _write_baseline(path: Path, finding: dict[str, Any]) -> None:
    path.write_text(json.dumps({"run_id": "baseline", "findings": [finding]}), encoding="utf-8")


def _offline_client(*contents: str, max_calls: int = 0) -> tuple[OpenAICompatibleClient, Mock]:
    replies = iter(contents)

    def transport(request: Request, *, timeout: float) -> BytesIO:
        response = {
            "model": "offline-model",
            "choices": [{"message": {"content": next(replies)}}],
        }
        return BytesIO(json.dumps(response).encode("utf-8"))

    mock_transport = Mock(side_effect=transport)
    client = OpenAICompatibleClient(
        LLMClientConfig(max_calls=max_calls), transport=mock_transport
    )
    return client, mock_transport


class TestReproVerification(TestCase):
    def setUp(self) -> None:
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        self.baseline = self.root / "patrol_result.json"
        self.cfg = PlaytestConfig()
        self.cfg.brain.kind = "mcp"
        self.cfg.blackbox.relogin_deadlock_check = True

    def test_selects_highest_severity_or_unique_prefix(self) -> None:
        low = _finding()
        high = _finding(fingerprint="inventory-crash", severity="P0")
        data = {"findings": [low, high]}
        self.assertEqual(select_target_finding(data), high)
        self.assertEqual(select_target_finding(data, "inventory-s"), low)
        with self.assertRaises(ValueError):
            select_target_finding(data, "inventory-")

    def test_candidate_verdicts(self) -> None:
        finding = _finding(source="client", sample_message="Inventory did not refresh")
        _write_baseline(self.baseline, finding)
        same = SimpleNamespace(**finding)
        new_fingerprint = SimpleNamespace(**{**finding, "fingerprint": "new-format"})
        startup_failure = StepResult("connect_adapter", False, 0.1)
        completed_steps = [StepResult("invoke", True, 0.1), StepResult("wait", True, 0.2)]
        for candidates, steps, ok, verdict in (
            ([same], completed_steps, True, STATUS_STILL_REPRODUCING),
            ([new_fingerprint], completed_steps, True, STATUS_STILL_REPRODUCING),
            ([], completed_steps, True, STATUS_VERIFIED_FIXED),
            ([], [startup_failure], False, STATUS_INCONCLUSIVE),
        ):
            with self.subTest(verdict=verdict, findings=candidates):
                patrol = SimpleNamespace(
                    findings=candidates, steps=steps, ok=ok, run_id="candidate", output_dir="run-dir"
                )
                orch = Mock(**{"run.return_value": patrol})
                factory = Mock(return_value=orch)
                result = verify_reproduction(
                    self.baseline, self.cfg, orchestrator_factory=factory
                )
                factory.assert_called_once()
                orch.run.assert_called_once()
                self.assertEqual(result.status, verdict)
                self.assertEqual(result.matched_fingerprints, [f.fingerprint for f in candidates])
                self.assertEqual(result.repro_source, "patrol_result.json:repro_actions")
                self.assertEqual(result.steps_replayed, 2 if ok else 0)
                if not ok:
                    self.assertIn("connect_adapter", result.detail)
                candidate_cfg = factory.call_args.args[0]
                self.assertEqual(candidate_cfg.brain.kind, "scripted")
                self.assertEqual(
                    candidate_cfg.brain.script_steps,
                    [
                        {"op": "invoke", "action": "open_inventory"},
                        {"op": "wait", "seconds": 0.2},
                    ],
                )
                self.assertFalse(candidate_cfg.blackbox.relogin_deadlock_check)
        self.assertEqual(self.cfg.brain.kind, "mcp")
        self.assertTrue(self.cfg.blackbox.relogin_deadlock_check)
        self.assertEqual(self.cfg.brain.script_steps, [])

    def test_aborted_candidate_without_steps_is_inconclusive(self) -> None:
        _write_baseline(self.baseline, _finding())
        patrol = SimpleNamespace(
            findings=[], steps=[], ok=False, aborted=True, run_id="candidate", output_dir="run-dir"
        )
        orch = Mock(**{"run.return_value": patrol})
        result = verify_reproduction(
            self.baseline, self.cfg, orchestrator_factory=Mock(return_value=orch)
        )
        orch.run.assert_called_once()
        self.assertEqual(result.status, STATUS_INCONCLUSIVE)
        self.assertEqual(result.steps_replayed, 0)

    def test_empty_repro_is_inconclusive_without_running_patrol(self) -> None:
        _write_baseline(self.baseline, _finding(repro_actions=[]))
        factory = Mock()
        result = verify_reproduction(self.baseline, self.cfg, orchestrator_factory=factory)
        self.assertEqual(result.status, STATUS_INCONCLUSIVE)
        self.assertEqual(result.steps_replayed, 0)
        self.assertIn("No replayable steps", result.detail)
        factory.assert_not_called()

    def test_real_trace_extraction_and_reports(self) -> None:
        trace = self.root / "repro.jsonl"
        events = [
            {"ts": 1, "type": "script_step", "payload": {"op": "move_keys", "keys": "w"}},
            {"ts": 2, "type": "move_keys_tick", "payload": {"keys": ["w"]}},
        ]
        trace.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        _write_baseline(self.baseline, _finding(replay_path=trace.name))
        patrol = SimpleNamespace(
            findings=[],
            steps=[StepResult("move_keys", True, 0.2), StepResult("wait", True, 0.2)],
            ok=True,
            run_id="candidate",
            output_dir="run-dir",
        )
        orch = Mock(**{"run.return_value": patrol})
        factory = Mock(return_value=orch)
        config_path = self.root / "config.json"
        config_path.write_text("{}", encoding="utf-8")
        out_dir = self.root / "reports"
        result = verify_reproduction(
            self.baseline, config_path, out_dir=out_dir, orchestrator_factory=factory
        )
        factory.assert_called_once()
        orch.run.assert_called_once()
        self.assertEqual(result.repro_source, str(trace))
        self.assertEqual(result.status, STATUS_VERIFIED_FIXED)
        self.assertEqual(result.steps_replayed, 2)
        cfg = factory.call_args.args[0]
        self.assertEqual(cfg.report.output_dir, str(out_dir))
        self.assertEqual(
            cfg.brain.script_steps,
            [
                {"op": "move_keys", "keys": ["w"], "seconds": 0.2},
                {"op": "wait", "seconds": 0.2},
            ],
        )
        json_report = json.loads((out_dir / "repro_verify.json").read_text(encoding="utf-8"))
        self.assertEqual(json_report, result.to_dict())
        markdown_report = (out_dir / "REPRO_VERIFY.md").read_text(encoding="utf-8")
        self.assertIn(STATUS_VERIFIED_FIXED, markdown_report)


class TestTriage(TestCase):
    def test_prioritizes_and_limits_evidence_under_call_budget(self) -> None:
        client, transport = _offline_client(json.dumps(_TRIAGE_REPLY), max_calls=1)
        findings = [
            _finding(fingerprint="info", severity="INFO"),
            _finding(fingerprint="minor", severity="P2"),
            _finding(
                fingerprint="crash",
                severity="P0",
                client_context=[f"client-{i}" for i in range(30)],
                server_context="\n".join(f"server-{i} " + "z" * 200 for i in range(30)),
                repro_actions=[{"type": "action", "index": i} for i in range(20)],
            ),
        ]
        results = triage_findings(findings, client=client)
        self.assertEqual([item.fingerprint for item in results], ["crash"])
        self.assertTrue(results[0].is_hypothesis)
        results[0].is_hypothesis = False
        self.assertIs(results[0].to_dict()["is_hypothesis"], True)
        self.assertEqual(results[0].model, "offline-model")
        transport.assert_called_once()
        request = transport.call_args.args[0]
        sent = json.loads(request.data)
        self.assertEqual(sent["response_format"], {"type": "json_object"})
        evidence = json.loads(sent["messages"][-1]["content"])
        self.assertEqual(
            evidence["client_context"].splitlines(), [f"client-{i}" for i in range(15, 30)]
        )
        self.assertEqual(evidence["server_context"], findings[2]["server_context"][-2000:])
        self.assertEqual(evidence["repro_actions"], findings[2]["repro_actions"][:12])

    def test_invalid_responses_preserve_items_and_continue(self) -> None:
        client, transport = _offline_client("invalid JSON", "{}", json.dumps(_TRIAGE_REPLY))
        fingerprints = ["bad-json", "missing-fields", "valid-reply"]
        findings = [_finding(fingerprint=fingerprint) for fingerprint in fingerprints]
        results = triage_findings(findings, client=client)
        self.assertEqual([item.fingerprint for item in results], fingerprints)
        self.assertEqual(transport.call_count, 3)
        self.assertTrue(all(item.is_hypothesis for item in results))
        by_fingerprint = {item.fingerprint: item for item in results}
        self.assertIn("JSON", by_fingerprint["bad-json"].error)
        self.assertIn("suspected_root_cause", by_fingerprint["missing-fields"].error)
        self.assertEqual(by_fingerprint["valid-reply"].error, "")
        self.assertEqual(
            by_fingerprint["valid-reply"].suspected_root_cause, _TRIAGE_REPLY["suspected_root_cause"]
        )

    def test_screenshots_stay_private_and_baseline_is_unchanged(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = root / "patrol_result.json"
            _write_baseline(baseline, _finding(meta={"existing": "value"}, screenshot_path="shot.png"))
            (root / "shot.png").write_bytes(b"image bytes")
            original = baseline.read_bytes()

            for settings in ({}, {"cfg": {"send_screenshot": False}}):
                for dest in (root / "triage", root):
                    with self.subTest(settings=settings, dest=dest):
                        self.assertEqual(baseline.read_bytes(), original)
                        client, transport = _offline_client(json.dumps(_TRIAGE_REPLY))
                        result = triage_run(
                            baseline, client=client, out_dir=dest, update_report=False, **settings
                        )
                        self.assertTrue(result["ok"])
                        transport.assert_called_once()
                        sent = json.loads(transport.call_args.args[0].data)
                        for message in sent["messages"]:
                            self.assertIsInstance(message["content"], str)
                        self.assertEqual(baseline.read_bytes(), original)

    def test_triage_run_writes_reports_and_enriches_patrol_copy(self) -> None:
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root = Path(temp_dir.name)
        baseline = root / "patrol_result.json"
        _write_baseline(baseline, _finding(meta={"existing": "value"}, screenshot_path="shot.png"))
        png_base64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
            "AAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg=="
        )
        (root / "shot.png").write_bytes(b64decode(png_base64))
        client, transport = _offline_client(json.dumps(_TRIAGE_REPLY))
        dest = root / "triage"
        result = triage_run(baseline, cfg={"send_screenshot": True}, client=client, out_dir=dest)
        json_report = json.loads((dest / "triage_result.json").read_text(encoding="utf-8"))
        markdown_report = (dest / "TRIAGE_REPORT.md").read_text(encoding="utf-8")
        patrol_copy = json.loads((dest / "patrol_result.json").read_text(encoding="utf-8"))
        self.assertEqual(result, json_report)
        self.assertEqual(result["disclaimer"], DISCLAIMER)
        self.assertIn(f"> **{DISCLAIMER}**", markdown_report)
        self.assertEqual(
            patrol_copy["findings"][0]["meta"], {"existing": "value", "triage": result["items"][0]}
        )
        sent = json.loads(transport.call_args.args[0].data)
        image = sent["messages"][-1]["content"][1]["image_url"]["url"]
        self.assertEqual(image, f"data:image/png;base64,{png_base64}")
