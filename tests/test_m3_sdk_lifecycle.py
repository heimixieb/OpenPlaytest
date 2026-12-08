from __future__ import annotations

import builtins
import importlib.util
import json
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openplaytest.config import PlaytestConfig
from openplaytest.core.exporter import render_agent_brief, render_github_issue
from openplaytest.core.repro_verify import verify_reproduction
from openplaytest.core.triage import triage_findings, triage_run
from openplaytest.core.visual_diff import decode_png_rgb, encode_png_rgb
from openplaytest.scaffold import init_project, validate_config_file
from openplaytest.sdk import PlaytestSession
from openplaytest.types import (
    AdapterLevel,
    Finding,
    FindingCategory,
    FrameSample,
    GameStateSnapshot,
    Severity,
    StepResult,
    UIElement,
)

pytest_plugins = ("openplaytest.pytest_plugin",)


@pytest.fixture
def game(tmp_path):
    config = PlaytestConfig()
    config.report.output_dir = str(tmp_path / "runs")
    config.adapter.timeout_sec = 0.1
    runner = Mock()
    runner.start.return_value = {"ok": True}
    runner.is_alive.return_value = True
    runner.restart_client.return_value = {"ok": True}
    adapter = Mock(level=AdapterLevel.L2)
    adapter.connect.return_value = True
    adapter.get_state.return_value = GameStateSnapshot(
        ts=time(), scene="Home", active_panels=["Menu"], extra={"hp": 10, "target": None}
    )
    adapter.dump_ui.return_value = [UIElement("start", role="button")]
    adapter.invoke_action.return_value = {"ok": True}
    adapter.drain_errors.return_value = []
    input_driver = Mock()
    capturer = Mock()
    capturer.capture.side_effect = lambda **_: FrameSample(time(), 1, 1, "0")
    return config, dict(runner=runner, adapter=adapter, input_driver=input_driver, capturer=capturer)


def test_fluent_sdk_writes_reports(game, playtest_session):
    config, collaborators = game
    pixels = bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 8, 16, 32, 90, 45, 15, 1, 2, 3))
    png = encode_png_rgb(3, 2, pixels)
    collaborators["capturer"].capture.side_effect = lambda **_: FrameSample(
        time(), 3, 2, "0", image_bytes=png
    )
    session = playtest_session(config, **collaborators)
    with session as active:
        chain = (
            active.wait(0)
            .wait_for_scene("Home", timeout_sec=0)
            .wait_for_panel("Menu", timeout_sec=0)
            .wait_for_element("start", timeout_sec=0)
            .click("start", role="button", timeout_sec=0)
            .invoke("equip", {"slot": 1})
            .move_keys(["w"], seconds=0.01)
            .snapshot("home")
            .expect_scene("Home")
            .expect_panel("Menu")
            .expect_element("start")
            .expect_no_errors()
            .expect_state("extra.hp", gt=0)
            .expect_state("extra.target", eq=None)
            .verify_relogin()
        )
        assert chain is session

    result = session.result
    assert result.ok and result.status == "PASS"
    assert len(session.steps) == 15
    assert all(step.ok for step in session.steps)
    assert result.snapshots == {"home": "home.png"}
    output = Path(result.output_dir)
    assert decode_png_rgb((output / "home.png").read_bytes()) == (3, 2, pixels)
    assert (output / "report.html").is_file()
    assert (output / "PATROL_REPORT.md").is_file()
    report = json.loads((output / "patrol_result.json").read_text(encoding="utf-8"))
    assert report["steps_passed"] == 15
    assert Path(report["report_paths"]["html"]) == output / "report.html"
    adapter = collaborators["adapter"]
    adapter.invoke_action.assert_any_call("click", {"target_id": "start"})
    adapter.invoke_action.assert_any_call("equip", {"slot": 1})
    adapter.close.assert_called_once()
    collaborators["runner"].restart_client.assert_called_once()
    collaborators["runner"].stop.assert_called_once()
    collaborators["input_driver"].execute_chunk_30hz.assert_called_once()


@pytest.mark.parametrize("strict", [True, False])
def test_expect_state_failure_is_reported(game, strict):
    config, collaborators = game
    session = PlaytestSession(config, strict=strict, **collaborators)
    if strict:
        with pytest.raises(AssertionError, match="last value: 10"):
            with session:
                session.expect_state("extra.hp", gte=11)
                session.expect_state("extra.hp", lte=10)
    else:
        with session:
            assert session.expect_state("extra.hp", gte=11) is session
            session.expect_state("extra.hp", lte=10)

    assert not session.result.ok
    assert session.result.status == "FAIL"
    expected = [False] if strict else [False, True]
    assert [step.ok for step in session.steps] == expected
    assert [step.data["value"] for step in session.steps] == [10] * len(expected)
    output = Path(session.result.output_dir)
    report = json.loads((output / "patrol_result.json").read_text(encoding="utf-8"))
    assert [(step["name"], step["ok"], step["data"]["value"]) for step in report["steps"]] == [
        (step.name, step.ok, 10) for step in session.steps
    ]
    assert report["steps_total"] == len(expected)
    assert report["steps_passed"] == sum(expected)
    assert Path(session.result.report_paths["html"]).is_file()
    collaborators["adapter"].close.assert_called_once()
    collaborators["runner"].stop.assert_called_once()


def test_sdk_cleans_up_when_adapter_cannot_connect(game):
    config, collaborators = game
    config.adapter.timeout_sec = 0
    collaborators["adapter"].connect.return_value = False
    with pytest.raises(RuntimeError, match="connection timed out"):
        with PlaytestSession(config, **collaborators):
            pytest.fail("The body should be skipped after a failed connection")
    collaborators["adapter"].close.assert_called_once()
    collaborators["runner"].stop.assert_called_once()


def test_pytest_plugin_import_without_pytest(monkeypatch):
    original_import = builtins.__import__
    attempted = []

    def without_pytest(name, *args, **kwargs):
        if name == "pytest":
            attempted.append(name)
            raise ModuleNotFoundError("No module named 'pytest'", name=name)
        return original_import(name, *args, **kwargs)

    plugin_spec = importlib.util.find_spec("openplaytest.pytest_plugin")
    module = importlib.util.module_from_spec(plugin_spec)
    monkeypatch.setattr(builtins, "__import__", without_pytest)
    plugin_spec.loader.exec_module(module)
    parser = Mock()
    module.pytest_addoption(parser)
    assert attempted == ["pytest"]
    assert parser.addoption.call_args.args == ("--openplaytest-config",)


def test_pytest_factory_uses_default_config(playtest_session, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    pytest.importorskip("tomllib")
    init_project("python", tmp_path, project_name="Fixture Game")
    assert playtest_session().config.project_name == "Fixture Game"


def test_init_python_writes_valid_config_and_opt_in_adapter(tmp_path, monkeypatch):
    pytest.importorskip("tomllib")
    monkeypatch.delenv("OPENPLAYTEST_ADAPTER_TOKEN", raising=False)
    project = tmp_path / "game"
    result = init_project("python", project, project_name="Python Game")
    config_path = project / "openplaytest.toml"
    template = project / "openplaytest_adapter.py"
    assert set(result["created"]) == {str(config_path), str(template)}
    validation = validate_config_file(config_path)
    assert validation["ok"], validation["errors"]
    config = PlaytestSession.from_config(config_path).config
    assert config.project_name == "Python Game"
    assert config.adapter.level is AdapterLevel.L2
    assert config.adapter.token == ""
    assert "OPENPLAYTEST_ADAPTER_TOKEN" in config_path.read_text(encoding="utf-8")
    assert "OPENPLAYTEST_ADAPTER_TOKEN" in template.read_text(encoding="utf-8")

    spec = importlib.util.spec_from_file_location("generated_playtest_adapter", template)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    server_factory = Mock()
    monkeypatch.setattr(module, "L2AdapterServer", server_factory)
    monkeypatch.delenv("OPENPLAYTEST_ADAPTER_ENABLED", raising=False)
    action = Mock(return_value={"ok": True})
    callbacks = (lambda: {"scene": "Home"}, lambda: [], action)
    with module.playtest_adapter(*callbacks):
        server_factory.assert_not_called()

    monkeypatch.setenv("OPENPLAYTEST_ADAPTER_ENABLED", "1")
    with pytest.raises(RuntimeError, match="TOKEN is required"):
        with module.playtest_adapter(*callbacks):
            pytest.fail("The adapter should require a token")
    token = "fixture-token"
    monkeypatch.setenv("OPENPLAYTEST_ADAPTER_TOKEN", token)
    with module.playtest_adapter(*callbacks):
        server_factory.return_value.start.assert_called_once()
        options = server_factory.call_args.kwargs
        assert options["require_token"] and options["token"] == token
        handlers = options["handlers"]
        assert handlers["get_state"]({}) == {"scene": "Home"}
        assert handlers["dump_ui"]({}) == {"elements": []}
        assert handlers["invoke_action"]({"action": "equip", "slot": 1}) == {"ok": True}
        action.assert_called_once_with("equip", {"slot": 1})
    server_factory.return_value.stop.assert_called_once()


@pytest.fixture
def finding():
    return Finding(
        "menu-error",
        Severity.P1,
        FindingCategory.CLIENT_ERROR,
        "Menu failed",
        "client",
        0.0,
        1.0,
        repro_actions=[{"op": "invoke", "action": "open_menu"}],
    )


@pytest.fixture
def triage_client():
    client = Mock(cfg=SimpleNamespace(model="test-triage"))
    client.chat_json.return_value = (
        {
            "suspected_root_cause": "Handler is missing",
            "repro_summary": "Open the menu",
            "suggested_fix": "Register the menu handler",
            "confidence": "medium",
        },
        SimpleNamespace(model="test-triage"),
    )
    return client


@pytest.mark.parametrize(
    ("candidate_findings", "startup_ok", "lifecycle"),
    [
        (False, True, "verified_fixed"),
        (True, True, "still_reproducing"),
        (False, False, "inconclusive"),
    ],
)
def test_finding_lifecycle_across_triage_export_and_repro(
    tmp_path, finding, triage_client, candidate_findings, startup_ok, lifecycle
):
    baseline = tmp_path / "patrol_result.json"
    finding_data = finding.to_dict()
    assert finding_data.pop("lifecycle_state") == "detected"
    run = {"run_id": "baseline", "findings": [finding_data]}
    baseline.write_text(json.dumps(run), encoding="utf-8")
    assert "**Lifecycle:** detected" in render_agent_brief(run, tmp_path)
    assert "| Lifecycle | detected |" in render_github_issue(run, tmp_path)

    assert triage_run(baseline, client=triage_client, update_report=True)["ok"]
    triaged = json.loads(baseline.read_text(encoding="utf-8"))
    assert triaged["findings"][0]["lifecycle_state"] == "triaged"
    assert "**Lifecycle:** triaged" in render_agent_brief(triaged, tmp_path)
    assert "| Lifecycle | triaged |" in render_github_issue(triaged, tmp_path)

    candidate = SimpleNamespace(
        run_id="candidate",
        output_dir=tmp_path / "candidate",
        ok=startup_ok,
        steps=(
            [StepResult("invoke", True, 0.1), StepResult("wait", True, 0.2)]
            if startup_ok
            else [StepResult("connect_adapter", False, 0.0)]
        ),
        findings=[finding] if candidate_findings else [],
    )
    orchestrator = Mock()
    orchestrator.run.return_value = candidate
    result = verify_reproduction(
        baseline,
        PlaytestConfig(),
        out_dir=tmp_path / "verify",
        orchestrator_factory=Mock(return_value=orchestrator),
    )
    orchestrator.run.assert_called_once()
    assert result.status == lifecycle.upper()
    assert result.lifecycle_state == lifecycle
    saved = json.loads(Path(result.report_paths["json"]).read_text(encoding="utf-8"))
    assert saved["lifecycle_state"] == lifecycle
    markdown = Path(result.report_paths["markdown"]).read_text(encoding="utf-8")
    assert f"- Lifecycle: {lifecycle}" in markdown


def test_failed_triage_leaves_lifecycle_unchanged(finding, triage_client):
    success_response = triage_client.chat_json.return_value
    triage_client.chat_json.return_value = ({}, SimpleNamespace(model="test-triage"))
    [result] = triage_findings([finding], client=triage_client)
    assert result.error
    assert finding.lifecycle_state == "detected"

    triage_client.chat_json.return_value = success_response
    [result] = triage_findings([finding], client=triage_client)
    assert not result.error
    assert finding.lifecycle_state == "triaged"
