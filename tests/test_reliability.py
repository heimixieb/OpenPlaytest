"""Regressions for incomplete evidence, isolation and cleanup."""

import json
from threading import Event
from unittest.mock import Mock, patch

import pytest

from openplaytest.adapters import L0BlackboxAdapter
from openplaytest.brains.base import PatrolOrchestrator
from openplaytest.ci_summary import evaluate_gate
from openplaytest.config import ConfigError, PlaytestConfig
from openplaytest.core.diff import compare_run_dicts
from openplaytest.core.multi_client import ClientSlotResult, MultiClientOrchestrator, RoleSpec
from openplaytest.core.sync import SyncCoordinator
from openplaytest.core.trend import QuarantineSteps, collect_trend
from openplaytest.core.triage import _rerender_patrol_report


@pytest.mark.parametrize("status", ["ABORTED", "INCONCLUSIVE"])
def test_diff_cannot_pass_interruption(status):
    for pair in (({"status": status}, {"ok": True}), ({"ok": True}, {"status": status})):
        assert not compare_run_dicts(*pair, fail_on_new="none").passed


@pytest.mark.parametrize(
    "extra",
    [
        {"partial": True},
        {"ok": False},
        {"p0_count": 1},
        {"steps": [{"name": "login", "ok": False}]},
        {"steps_total": 1, "steps_passed": 0},
    ],
)
def test_pass_claim_not_enough(extra):
    assert not evaluate_gate({"status": "PASS", **extra}, fail_on="none")[0]


def test_scoped_quarantine():
    rules = QuarantineSteps(["login"], {("A", "scripted", "login")})
    data = dict(status="FAIL", steps=[{"name": "login", "ok": False}], brain_name="scripted")
    assert not evaluate_gate(dict(data, project_name="B"), quarantine_steps=rules)[0]
    assert evaluate_gate(dict(data, project_name="A"), quarantine_steps=rules)[0]


@pytest.mark.parametrize(
    "raw",
    [
        {"brain": {"kind": "scriptd"}},
        {"blackbox": {"client_error_patterns": ["x"] * 65}},
        {"blackbox": {"server_error_patterns": ["x" * 1025]}},
        {"multi_client": {"roles": [{"agent": {"max_steps": "a"}}]}},
    ],
)
def test_invalid_settings(raw):
    with pytest.raises(ConfigError):
        PlaytestConfig.from_dict(raw)


def test_failed_cleanup_and_rerender(tmp_path):
    config = PlaytestConfig.from_dict(
        {
            "project_name": "suite A",
            "report": {"output_dir": str(tmp_path)},
            "blackbox": {"relogin_deadlock_check": False},
            "capture": {"backend": "synthetic"},
            "brain": {"script_steps": [{"op": "get_state"}]},
        }
    )
    runner = Mock()
    runner.start.return_value = {"ok": True, "build_meta": {"revision": "build-7"}}
    runner.stop.side_effect = RuntimeError("still running")
    result = PatrolOrchestrator(
        config, runner=runner, adapter=L0BlackboxAdapter(), quiet=True
    ).run()
    assert result.status == "INCONCLUSIVE" and not result.ok
    assert result.to_dict()["project_name"] == "suite A"
    with patch("openplaytest.core.report.ReportGenerator.generate") as generate:
        _rerender_patrol_report(result.to_dict(), tmp_path)
        rebuilt = generate.call_args.args[0]
        assert rebuilt.status == result.status and rebuilt.build_meta == result.build_meta
        assert rebuilt.steps == result.steps


def test_trend_excludes_checkpoint_before_limit(tmp_path):
    for name, partial in [("20260101", False), ("20260102", True)]:
        root = tmp_path / name
        root.mkdir()
        (root / "patrol_result.json").write_text(
            json.dumps(
                dict(
                    run_id=name,
                    partial=partial,
                    ok=not partial,
                    steps=[{"name": "login", "ok": not partial}],
                )
            ),
            encoding="utf8",
        )
    assert collect_trend(tmp_path, last=1).points[0].run_id == "20260101"
    assert not collect_trend(tmp_path).flaky_steps


def test_role_agent_override_is_isolated():
    cfg = PlaytestConfig()
    slot = ClientSlotResult(0, 19732, False, 0.0, 0, 0, 0, 0, 0, ".")
    role = RoleSpec(brain_kind="agent", agent={"goal": "observe"})
    with patch("openplaytest.brains.base.PatrolOrchestrator") as ctor:
        MultiClientOrchestrator(cfg)._run_slot_attempt(
            slot, role, "", "server.log", "room", None, SyncCoordinator(), Event()
        )
        assert ctor.called, slot.error
        assert ctor.call_args.args[0].agent.goal == "observe" != cfg.agent.goal


def test_runner_dies_after_connect(tmp_path):
    cfg = PlaytestConfig.from_dict(
        {
            "report": {"output_dir": str(tmp_path)},
            "capture": {"backend": "synthetic"},
            "brain": {"script_steps": [{"op": "get_state"}]},
        }
    )
    runner = Mock()
    runner.start.return_value = {"ok": True}
    runner.is_alive.side_effect = [True, False]
    runner.exit_codes.return_value = {"client": 23}
    result = PatrolOrchestrator(cfg, runner=runner, adapter=L0BlackboxAdapter(), quiet=True).run()
    assert result.status == "FAIL" and result.p0_count
    assert any(s.name == "runner_exit" and "23" in s.detail for s in result.steps)
    runner.restart_client.assert_not_called()


def test_snapshot_comparison_round_trip_omits_input_values():
    from openplaytest.types import AdapterLevel, PatrolResult

    patrol = PatrolResult("ui", True, AdapterLevel.L2, "scripted", 1, 2, ".")
    patrol.snapshot_ui_trees["menu"] = [
        {
            "id": "form",
            "role": "panel",
            "meta": {"token": "hidden"},
            "children": [
                {"id": "secret", "role": "input", "text": "hidden"},
                {"id": "send", "role": "button", "text": "Next"},
            ],
        }
    ]
    baseline = patrol.to_dict()
    assert "hidden" not in json.dumps(baseline)
    patrol.snapshot_ui_trees["menu"][0]["children"][1]["text"] = "Send"
    diff = compare_run_dicts(baseline, patrol.to_dict())
    assert "form/send" in diff.ui_diffs[0]["text_changed"]


def test_explicit_failed_candidate_cannot_pass_diff_without_new_findings():
    record = {"run_id": "broken", "status": "FAIL", "ok": False}
    assert not compare_run_dicts(record, record).passed
