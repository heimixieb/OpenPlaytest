import json
import os

from openplaytest.ci_summary import evaluate_gate, render_pr_summary
from openplaytest.core.trend import (
    collect_trend,
    export_quarantine,
    load_quarantine,
    render_trend_markdown,
)


def _run(root, folder, run_id, day, *, ok, steps, findings, status=None):
    directory = root / folder
    directory.mkdir()
    data = {
        "run_id": run_id,
        "started_ts": f"2026-01-{day:02d}T00:00:00Z",
        "ok": ok,
        "steps": steps,
        "steps_total": len(steps),
        "steps_passed": sum(step["ok"] for step in steps),
        "findings": findings,
        "telemetry": {"fps_avg": 60, "fps_min": 45, "memory_peak_mb": 120},
    }
    if status:
        data["status"] = status
    result = directory / "patrol_result.json"
    result.write_text(json.dumps(data), encoding="utf-8")
    # Give the newest and middle runs the two newest mtimes, in reverse order.
    mtime = 1_800_000_000 + {1: 1, 2: 3, 3: 2}[day]
    os.utime(result, (mtime, mtime))


def test_trend_aggregation_and_quarantine_round_trip(tmp_path):
    _run(tmp_path, "run-b", "id-a", 3, ok=True, steps=[{"name": "login", "ok": True}],
         findings=[{"severity": "P1", "fingerprint": "persistent"},
                   {"severity": "P2", "fingerprint": "new"}])
    _run(tmp_path, "run-c", "id-b", 1, ok=True, steps=[{"name": "login", "ok": True}],
         findings=[{"severity": "P1", "fingerprint": "persistent"},
                   {"severity": "P0", "fingerprint": "resolved"}])
    _run(tmp_path, "run-a", "id-c", 2, ok=False, status="INCONCLUSIVE",
         steps=[{"name": "login", "ok": False}, {"name": "stable", "ok": False}],
         findings=[{"severity": "P1", "fingerprint": "persistent"}])

    report = collect_trend(tmp_path)
    assert [point.run_id for point in report.points] == ["id-b", "id-c", "id-a"]
    assert report.status_counts == {"PASS": 2, "INCONCLUSIVE": 1}
    assert report.points[0].p0_count == 1
    assert report.points[-1].fps_avg == 60
    assert report.persisting_fingerprints == ["persistent"]
    assert report.new_in_latest == ["new"]
    assert report.resolved_since_first == ["resolved"]
    assert [(step.name, step.failures, step.passes) for step in report.flaky_steps] == [("login", 1, 2)]
    assert report.flaky_steps[0].recent_outcomes == [True, False, True]
    assert report.to_dict()["runs_analyzed"] == 3
    assert "login" in render_trend_markdown(report)
    path = export_quarantine(report, tmp_path / "output" / "quarantine.json")
    assert load_quarantine(path) == {"login"}
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1
    assert load_quarantine(export_quarantine(report, path, min_fail_rate=0.5)) == set()
    recent = collect_trend(tmp_path, last=2, flaky_threshold=0.6)
    assert [point.run_id for point in recent.points] == ["id-c", "id-a"]
    assert recent.flaky_steps == []
    assert collect_trend(tmp_path, last=0).runs_analyzed == 0


def test_quarantined_step_gate_and_summary():
    data = {"ok": False, "steps_total": 1, "steps_passed": 0,
            "steps": [{"name": "login", "ok": False}], "findings": []}
    assert not evaluate_gate(data)[0]
    passed, reason = evaluate_gate(data, quarantine_steps={"login"})
    assert passed and "login" in reason
    summary = render_pr_summary(data, quarantine_steps={"login"})
    assert "Quarantined Flaky Steps" in summary and "login" in summary
    assert not evaluate_gate(data, quarantine_steps={"other"})[0]
    assert "Quarantined Flaky Steps" not in render_pr_summary(data)


def test_quarantine_keeps_other_failures_and_findings():
    data = {"ok": False, "steps_total": 2, "steps_passed": 0,
            "steps": [{"name": "login", "ok": False}, {"name": "checkout", "ok": False}],
            "findings": []}
    assert not evaluate_gate(data, quarantine_steps={"login"})[0]
    data["steps_total"] = 1
    data["steps"] = data["steps"][:1]
    data["findings"] = [{"severity": "P0"}]
    assert not evaluate_gate(data, quarantine_steps={"login"})[0]
    data["findings"] = [{"severity": "P1"}]
    assert evaluate_gate(data, fail_on="P0", quarantine_steps={"login"})[0]
    assert not evaluate_gate(data, fail_on="P1", quarantine_steps={"login"})[0]
