from __future__ import annotations

from collections import deque
from types import SimpleNamespace

import pytest

from openplaytest.brains.scripted import ScriptedPatrolBrain
from openplaytest.types import FindingCategory, Severity


class FakeState:
    def __init__(self, scene="Lobby", panels=()):
        self.scene = scene
        self.active_panels = panels

    def to_dict(self):
        return {
            "scene": self.scene,
            "extra": {"hp": 20, "player": {"gold": 12}, "tags": ["ready"], "optional": None},
            "position": [4, 8],
        }


class FakeElement:
    def __init__(
        self, role="button", *, element_id="btn_bag", name="BagButton", text="Bag",
        visible=True, enabled=True, children=(),
    ):
        self.id = element_id
        self.name = name
        self.text = text
        self.role = role
        self.visible = visible
        self.enabled = enabled
        self.children = list(children)
        self.bounds = None

    def to_dict(self):
        return {"id": self.id, "role": self.role, "visible": self.visible, "enabled": self.enabled}


class FakeContext:
    def __init__(self, steps, *, states=(), ui=(), action_results=(), findings=()):
        self.config = SimpleNamespace(brain=SimpleNamespace(script_steps=steps))
        self.adapter = self
        self.recorder = self
        self.blackbox = self
        self.states = deque(states or [FakeState()])
        self.ui = deque(ui or [[]])
        self.action_results = deque(action_results or [{"ok": True}])
        self.ui_calls = []
        self.drains = 0
        self.pending_findings = list(findings)
        self.saved_findings = []

    def get_state(self):
        return self.states.popleft() if len(self.states) > 1 else self.states[0]

    def dump_ui(self):
        elements = self.ui.popleft() if len(self.ui) > 1 else self.ui[0]
        self.ui_calls.append(("dump_ui", [element.to_dict() for element in elements]))
        return elements

    def invoke_action(self, action, params):
        self.ui_calls.append((action, params))
        result = self.action_results.popleft()
        if isinstance(result, Exception):
            raise result
        return result

    def capture_and_check(self, **kwargs):
        return None, []

    def record_action(self, op, params):
        pass

    def drain_logs(self):
        self.drains += 1
        self.saved_findings.extend(self.pending_findings)
        self.pending_findings.clear()

    def findings(self):
        return self.saved_findings

    def record_finding(self, severity, category, title, source, message, **kwargs):
        finding = SimpleNamespace(
            severity=severity, category=category, title=title, source=source, message=message
        )
        self.saved_findings.append(finding)
        return finding


def run_step(op, params, **context_options):
    context = FakeContext([{"op": op, "poll_interval_sec": 0.01, **params}], **context_options)
    return ScriptedPatrolBrain().run(context)[0]


@pytest.mark.parametrize("selector", [{"scene": "TownSquare"}, {"pattern": r"^Town\w+$"}])
def test_wait_for_scene(selector):
    result = run_step(
        "wait_for_scene",
        {**selector, "timeout_sec": 0.1},
        states=[FakeState("Loading"), FakeState("TownSquare")],
    )
    assert result.ok
    assert result.name == f"wait_for_scene:{next(iter(selector.values()))}"


def test_wait_for_scene_timeout_and_missing_selector():
    result = run_step("wait_for_scene", {"scene": "TownSquare", "timeout_sec": 0.01})
    assert not result.ok
    assert "TownSquare" in result.detail and "Lobby" in result.detail
    assert "scene or pattern" in run_step("wait_for_scene", {}).detail


@pytest.mark.parametrize(
    ("selector", "distractor"),
    [
        ({"id": "btn_bag"}, FakeElement(element_id="btn_bag_upgrade")),
        ({"name": "BagButton"}, FakeElement(element_id="btn_other", name="BagButtonUpgrade")),
        ({"text": "Bag"}, FakeElement(element_id="btn_other", text="Bag upgrade")),
    ],
)
def test_wait_for_element_matches_visible_element_among_distractors(selector, distractor):
    target = FakeElement(enabled=False)
    result = run_step("wait_for_element", selector, ui=[[distractor, target]])
    assert result.ok
    assert result.data["element"] == target.to_dict()

    result = run_step("wait_for_element", {**selector, "timeout_sec": 0}, ui=[[distractor]])
    assert not result.ok
    assert "element" not in result.data


def test_wait_for_element_role_and_enabled():
    result = run_step(
        "wait_for_element",
        {"target": "btn_bag", "role": "button", "require_enabled": True, "timeout_sec": 0.1},
        ui=[[FakeElement("label")], [FakeElement(enabled=False)], [FakeElement()]],
    )
    assert result.ok
    assert result.name == "wait_for_element:btn_bag"
    assert result.data["element"]["role"] == "button"
    assert result.data["element"]["enabled"] is True


@pytest.mark.parametrize("hidden_ui", [[], [FakeElement(visible=False)]])
def test_wait_for_element_hidden(hidden_ui):
    result = run_step(
        "wait_for_element",
        {"target": "Bag", "state": "hidden", "timeout_sec": 0.1},
        ui=[[FakeElement()], hidden_ui],
    )
    assert result.ok
    assert "element" not in result.data


def test_wait_for_element_timeout():
    result = run_step(
        "wait_for_element",
        {"target": "Bag", "role": "button", "timeout_sec": 0.01},
        ui=[[FakeElement("label")]],
    )
    assert not result.ok
    assert "Bag" in result.detail and "button" in result.detail


@pytest.mark.parametrize("open_panel", [True, False])
def test_wait_for_panel(open_panel):
    panel = ("Inventory",)
    states = [FakeState(panels=()), FakeState(panels=panel)]
    result = run_step(
        "wait_for_panel",
        {"name": "Inventory", "open": open_panel, "timeout_sec": 0.1},
        states=states if open_panel else states[::-1],
    )
    assert result.ok
    assert result.name == "wait_for_panel:Inventory"


def test_wait_for_panel_timeout():
    result = run_step(
        "wait_for_panel",
        {"target": "Inventory", "timeout_sec": 0.01},
        states=[FakeState(panels=("Settings",))],
    )
    assert not result.ok
    assert "Inventory" in result.detail and "Settings" in result.detail


@pytest.mark.parametrize(
    ("path", "comparator", "expected", "value"),
    [
        ("extra.hp", "eq", 20, 20),
        ("extra.hp", "ne", 0, 20),
        ("extra.hp", "gt", 10, 20),
        ("extra.hp", "gte", 20, 20),
        ("extra.hp", "lt", 30, 20),
        ("extra.hp", "lte", 20, 20),
        ("extra.player.gold", "equals", 12, 12),
        ("position.0", "eq", 4, 4),
        ("extra.tags", "contains", "ready", ["ready"]),
        ("extra.optional", "exists", True, None),
        ("extra.missing", "exists", False, None),
        ("position.9", "exists", False, None),
    ],
)
def test_wait_for_state_comparators(path, comparator, expected, value):
    result = run_step("wait_for_state", {"path": path, comparator: expected, "timeout_sec": 0})
    assert result.ok
    assert result.name == f"wait_for_state:{path}"
    assert result.data == {"path": path, "value": value}


def test_wait_for_state_timeout():
    result = run_step("wait_for_state", {"path": "extra.hp", "gt": 25, "timeout_sec": 0.01})
    assert not result.ok
    assert result.data == {"path": "extra.hp", "value": 20}
    assert "extra.hp" in result.detail and "gt 25" in result.detail and "20" in result.detail


@pytest.mark.parametrize(
    ("params", "ok"),
    [({"scene": "Lobby"}, True), ({"pattern": "^Lob"}, True), ({"scene": "TownSquare"}, False)],
)
def test_assert_scene(params, ok):
    result = run_step("assert_scene", params)
    assert result.ok is ok
    assert result.name == f"assert_scene:{next(iter(params.values()))}"
    if not ok:
        assert "Lobby" in result.detail and "TownSquare" in result.detail


@pytest.mark.parametrize(
    ("visible", "ui", "ok"),
    [
        (True, [FakeElement()], True),
        (True, [], False),
        (False, [FakeElement(visible=False)], True),
        (False, [FakeElement()], False),
    ],
)
def test_assert_element_visible(visible, ui, ok):
    result = run_step("assert_element_visible", {"text": "Bag", "visible": visible}, ui=[ui])
    assert result.ok is ok
    if not ok:
        assert "Bag" in result.detail


@pytest.mark.parametrize(
    ("threshold", "offenders"),
    [
        ("P0", []),
        ("P1", ["Major error"]),
        ("P2", ["Major error", "Minor error"]),
        ("INFO", ["Major error", "Minor error", "Info only"]),
    ],
)
def test_assert_no_errors_drains_logs_and_applies_threshold(threshold, offenders):
    findings = [
        SimpleNamespace(severity=Severity.P1, title="Major error"),
        SimpleNamespace(severity=Severity.P2, title="Minor error"),
        SimpleNamespace(severity=Severity.INFO, title="Info only"),
    ]
    context = FakeContext(
        [{"op": "assert_no_errors", "max_severity": threshold}], findings=findings
    )
    result = ScriptedPatrolBrain().run(context)[0]
    assert context.drains == 1
    assert result.ok is (not offenders)
    if offenders:
        assert str(len(offenders)) in result.detail
    for finding in findings:
        assert (finding.title in result.detail) is (finding.title in offenders)


@pytest.mark.parametrize(
    ("severity", "ok"), [(Severity.P1, True), (Severity.P0, False)]
)
def test_assert_no_errors_defaults_to_p0(severity, ok):
    result = run_step(
        "assert_no_errors", {}, findings=[SimpleNamespace(severity=severity, title="Inventory error")]
    )
    assert result.ok is ok
    assert ("Inventory error" in result.detail) is (not ok)


def test_record_finding_is_opt_in():
    context = FakeContext(
        [
            {"op": "assert_scene", "scene": "UnrecordedScene", "label": "unrecorded"},
            {"op": "assert_scene", "scene": "RecordedScene", "label": "recorded",
             "record_finding": True},
        ]
    )
    unrecorded, recorded = ScriptedPatrolBrain().run(context)
    assert not unrecorded.ok and not recorded.ok
    assert "UnrecordedScene" in unrecorded.detail
    assert "RecordedScene" in recorded.detail
    finding, = context.saved_findings
    assert finding.category == FindingCategory.ASSERTION_FAILED
    assert finding.title == recorded.name == "recorded"
    assert finding.message == recorded.detail


def test_retry_recovers_from_exception():
    result = run_step(
        "invoke",
        {"action": "open", "retries": 2, "retry_delay_sec": 0.01},
        action_results=[RuntimeError("Try again"), {"ok": True}],
    )
    assert result.ok
    assert result.data["attempts"] == 2


def test_retry_exhaustion_preserves_failure():
    result = run_step(
        "invoke",
        {"action": "open", "retries": 2, "retry_delay_sec": 0.01},
        action_results=[{"ok": False, "detail": "Still loading"}] * 3,
    )
    assert not result.ok
    assert result.data["attempts"] == 3
    assert result.detail == "Still loading"


def test_continue_on_error_keeps_patrol_successful():
    context = FakeContext(
        [
            {"op": "assert_scene", "scene": "Wrong", "continue_on_error": True},
            {"op": "assert_scene", "scene": "Lobby"},
        ]
    )
    results = ScriptedPatrolBrain().run(context)
    assert len(results) == 2
    assert all(result.ok for result in results)
    assert results[0].data["continued_on_error"] is True
    assert "Wrong" in results[0].data["error"]
    assert "Soft failure" in results[0].detail


def test_click_element_waits_until_element_is_actionable():
    step = {
        "op": "click_element",
        "target": "btn_bag",
        "timeout_sec": 0.1,
        "poll_interval_sec": 0.01,
    }
    disabled = FakeElement(enabled=False)
    enabled = FakeElement()
    context = FakeContext([step], ui=[[], [disabled], [enabled]])
    result = ScriptedPatrolBrain().run(context)[0]
    assert result.ok
    assert context.ui_calls == [
        ("dump_ui", []),
        ("dump_ui", [disabled.to_dict()]),
        ("dump_ui", [enabled.to_dict()]),
        ("click", {"target_id": "btn_bag"}),
    ]
