import errno
import json
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from openplaytest.core import llm_client, repro_verify, triage
from openplaytest.core.llm_client import LLMClientConfig, LLMResponse


def _finding(fingerprint="baseline", **overrides):
    return {
        "fingerprint": fingerprint,
        "category": "client_error",
        "title": "Client error",
        "severity": "P1",
        "sample_message": "Unable to load inventory",
        **overrides,
    }


def _patrol_result(tmp_path, findings, steps=()):
    path = tmp_path / "patrol_result.json"
    path.write_text(
        json.dumps({"run_id": "baseline", "findings": findings, "steps": list(steps)}),
        encoding="utf-8",
    )
    return path


def test_repro_selection_prefers_trace_then_severity():
    log = _finding("log", severity="P0")
    lower = _finding("lower", severity="P2", replay_path="repro.jsonl")
    higher = _finding("higher", repro_actions=[{"op": "wait", "seconds": 1}])
    run_data = {"findings": [log, lower, higher]}
    assert repro_verify.select_target_finding(run_data) is higher
    assert repro_verify.select_target_finding(run_data, "log") is log


def test_repro_steps_fall_back_to_patrol_script_steps(tmp_path):
    wait = {"op": "wait", "seconds": 1}
    run_data = {"steps": [{"name": "start_runner", "ok": True}, wait]}
    steps, source = repro_verify.build_repro_steps(_finding(), tmp_path, run_data)
    assert source == "patrol_result.json:steps"
    assert steps == [wait, {"op": "wait", "seconds": 0.2}]


@pytest.mark.parametrize(
    ("category", "title", "candidate_fingerprint", "candidate_message", "expected_check", "expected_status"),
    [
        ("save_deadlock", "Save stalled", "candidate", "", True, "STILL_REPRODUCING"),
        ("stuck", "Relogin deadlock", "candidate", "", True, "STILL_REPRODUCING"),
        (
            "client_error", "Client error", "candidate", "Failed to fetch profile", False,
            "VERIFIED_FIXED",
        ),
        ("client_error", "Client error", "baseline", "", False, "STILL_REPRODUCING"),
        (
            "client_error",
            "Client error",
            "candidate",
            "[12:00:00.123] Unable to load inventory",
            False,
            "STILL_REPRODUCING",
        ),
    ],
)
def test_repro_deadlock_probe_and_finding_matching(
    tmp_path, monkeypatch, category, title, candidate_fingerprint, candidate_message,
    expected_check, expected_status,
):
    baseline = _patrol_result(
        tmp_path,
        [_finding(category=category, title=title)],
        [{"op": "wait", "seconds": 1}],
    )
    config = SimpleNamespace(
        brain=SimpleNamespace(), blackbox=SimpleNamespace(relogin_deadlock_check=True)
    )
    monkeypatch.setattr(repro_verify, "load_config", lambda _: config)
    candidate = SimpleNamespace(
        **_finding(
            candidate_fingerprint, category=category, title=title, sample_message=candidate_message
        )
    )

    def orchestrator(cfg):
        assert cfg.blackbox.relogin_deadlock_check is expected_check
        return SimpleNamespace(
            run=lambda: SimpleNamespace(
                run_id="candidate", output_dir=tmp_path, steps=[], findings=[candidate]
            )
        )

    result = repro_verify.verify_reproduction(
        baseline, "unused.toml", orchestrator_factory=orchestrator
    )
    assert result.status == expected_status


@pytest.mark.parametrize(
    "failure",
    [
        ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"),
        URLError(OSError(errno.ENETUNREACH, "Network is unreachable")),
        HTTPError("http://localhost", 401, "Unauthorized", {}, None),
        HTTPError("http://localhost", 403, "Forbidden", {}, None),
    ],
)
def test_triage_endpoint_failure_stops_requests_and_preserves_report(tmp_path, monkeypatch, failure):
    baseline = _patrol_result(tmp_path, [_finding("first"), _finding("second")])
    original = baseline.read_bytes()
    report = tmp_path / "report.html"
    report.write_text("original report", encoding="utf-8")
    attempts = []

    def urlopen(request, *, timeout):
        attempts.append(request)
        raise failure

    monkeypatch.setattr(llm_client, "urlopen", urlopen)
    result = triage.triage_run(
        baseline, cfg=LLMClientConfig(max_retries=3), out_dir=tmp_path, update_report=True
    )
    assert len(attempts) == 1
    assert result["ok"] is False
    assert result["failed"] == 1
    assert result["skipped"] == 1
    assert len(result["items"]) == 1
    for name in ("BASE_URL", "MODEL", "API_KEY"):
        assert f"OPENPLAYTEST_TRIAGE_{name}" in result["error"]
    assert baseline.read_bytes() == original
    assert report.read_text(encoding="utf-8") == "original report"


def test_triage_update_report_writes_hypothesis_to_original_result(tmp_path, monkeypatch):
    baseline = _patrol_result(tmp_path, [_finding(meta={"existing": True})])
    hypothesis = {
        "suspected_root_cause": "Inventory storage is unavailable",
        "repro_summary": "Open the inventory view",
        "suggested_fix": "Check the inventory connection",
        "confidence": "medium",
    }
    monkeypatch.setattr(
        llm_client.OpenAICompatibleClient,
        "chat_json",
        lambda *args, **kwargs: (hypothesis, LLMResponse(content="", raw={})),
    )

    result = triage.triage_run(baseline, update_report=True)

    assert result["ok"] is True
    assert result["report_paths"]["patrol_result"] == str(baseline)
    meta = json.loads(baseline.read_text(encoding="utf-8"))["findings"][0]["meta"]
    assert meta["existing"] is True
    assert meta["triage"]["suspected_root_cause"] == hypothesis["suspected_root_cause"]
