"""Milestone 2-A contracts and AgentBrain safety regression coverage."""

from __future__ import annotations

import json
import math
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from openplaytest.brains.agent import AgentBrain, build_observation_prompt
from openplaytest.config import AgentConfig, BrainConfig, CaptureConfig, PlaytestConfig
from openplaytest.core.llm_client import LLMBudgetExceededError
from openplaytest.types import (
    AdapterLevel,
    Finding,
    FindingCategory,
    GameStateSnapshot,
    PatrolResult,
    RunStatus,
    Severity,
    StepResult,
    UIElement,
)


def make_context(**settings):
    config = PlaytestConfig()
    for name, value in settings.items():
        setattr(config.agent, name, value)
    state = GameStateSnapshot(ts=0, scene="Lobby")
    adapter = Mock()
    adapter.get_state.return_value = state
    adapter.dump_ui.return_value = []
    adapter.invoke_action.return_value = {"ok": True}
    return SimpleNamespace(
        config=config, adapter=adapter, recorder=Mock(), input_driver=Mock(),
        capture_and_check=Mock(return_value=(None, [])),
    )


def observation(prompt):
    line = next(line for line in prompt.splitlines() if line.startswith("Observation: "))
    return json.loads(line.removeprefix("Observation: "))


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class RunStatusContractTest(unittest.TestCase):
    def test_enum_and_backward_compatible_serialization(self):
        self.assertEqual(
            {status.value for status in RunStatus},
            {"PASS", "FAIL", "INCONCLUSIVE", "ABORTED"},
        )
        self.assertEqual(json.loads(json.dumps(RunStatus.ABORTED)), "ABORTED")
        step = StepResult("step", True, 0)
        self.assertFalse(step.soft_failed)
        self.assertFalse(step.to_dict()["soft_failed"])
        step.soft_failed = True
        self.assertTrue(step.to_dict()["soft_failed"])
        finding = Finding("fp", Severity.P1, FindingCategory.CLIENT_ERROR, "Error", "client", 0, 1)
        self.assertEqual(finding.to_dict()["lifecycle_state"], "detected")
        finding.lifecycle_state = "resolved"
        self.assertEqual(finding.to_dict()["lifecycle_state"], "resolved")
        result = PatrolResult("run", True, AdapterLevel.L2, "agent", 0, 1, "runs")
        self.assertEqual(result.to_dict()["status"], "PASS")
        self.assertTrue(result.to_dict()["ok"])
        for status in RunStatus:
            result.status = status.value
            self.assertEqual(result.to_dict()["status"], status.value)

    def test_privacy_and_new_config_defaults(self):
        config = AgentConfig()
        self.assertFalse(config.send_screenshot)
        self.assertEqual(config.max_action_seconds, 10.0)
        self.assertEqual(config.max_total_sec, 300.0)
        self.assertEqual(config.allowed_actions, [])
        config.allowed_actions.append("jump")
        self.assertEqual(AgentConfig().allowed_actions, [])
        self.assertEqual(BrainConfig().time_scale, 1.0)
        self.assertTrue(CaptureConfig().prefer_in_game_capture)
        parsed = PlaytestConfig.from_dict({"agent": {"allowed_actions": ["jump"]}})
        self.assertEqual(parsed.agent.allowed_actions, ["jump"])
        self.assertFalse(parsed.agent.send_screenshot)


class AgentSafetyTest(unittest.TestCase):
    def run_decisions(self, context, decisions, clock=None):
        client = Mock()
        client.chat_json.side_effect = [(decision, None) for decision in decisions]
        clock = clock or Clock()
        with patch("openplaytest.brains.agent.monotonic", clock):
            steps = AgentBrain(client=client, sleep_fn=clock.sleep).run(context)
        return steps, client

    def test_seconds_are_clamped_for_wait_and_movement(self):
        for op in ("wait", "move_keys"):
            for requested, expected in ((3600, 0.25), (-5, 0), (0, 0), (0.1, 0.1),
                                        (math.inf, 0.25), (-math.inf, 0)):
                with self.subTest(op=op, seconds=requested):
                    context = make_context(max_action_seconds=0.25)
                    clock = Clock()
                    brain = AgentBrain(sleep_fn=clock.sleep)
                    with patch("openplaytest.brains.agent.monotonic", clock):
                        result = brain._apply_decision(
                            context, context.adapter.get_state(), [],
                            {"op": op, "seconds": requested, "keys": ["w"]}, "step", 0,
                        )
                    self.assertTrue(result.ok)
                    self.assertEqual(result.data["seconds"], expected)
                    self.assertEqual(context.recorder.record_action.call_args.args[1]["seconds"], expected)
                    if op == "wait":
                        self.assertAlmostEqual(clock.now, expected)
                    else:
                        chunks = context.input_driver.execute_chunk_30hz.call_args_list
                        if expected == 0:
                            context.input_driver.execute_chunk_30hz.assert_not_called()
                        else:
                            self.assertTrue(chunks)
                            total_ms = sum(call.args[0].step_ms for call in chunks)
                            self.assertGreaterEqual(total_ms, expected * 1000 - 35)
                            self.assertLessEqual(total_ms, expected * 1000)

    def test_nan_seconds_are_rejected(self):
        for op in ("wait", "move_keys"):
            context = make_context()
            sleeper = Mock()
            result = AgentBrain(sleep_fn=sleeper)._apply_decision(
                context, context.adapter.get_state(), [],
                {"op": op, "seconds": math.nan, "keys": ["w"]}, "step", 0,
            )
            self.assertFalse(result.ok)
            sleeper.assert_not_called()
            context.input_driver.execute_chunk_30hz.assert_not_called()
            context.recorder.record_action.assert_not_called()

    def test_allowlist_rejects_unlisted_invoke_with_guardrail_detail(self):
        context = make_context(allowed_actions=["jump"])
        steps, client = self.run_decisions(context, [
            {"op": "invoke", "action": "teleport"}, {"op": "done"},
        ])
        self.assertTrue(steps[0].data["blocked"])
        self.assertEqual(steps[0].data["guardrail"], "allowed_actions")
        self.assertIn("teleport", steps[0].detail)
        self.assertIn("allowed_actions", steps[0].detail)
        self.assertIn("Blocked invoke", client.chat_json.call_args.args[0])
        context.adapter.invoke_action.assert_not_called()
        context.recorder.record_action.assert_not_called()

    def test_allowed_and_empty_allowlist_permit_invoke(self):
        for allowed in ([], ["jump"]):
            context = make_context(allowed_actions=allowed)
            self.run_decisions(context, [{"op": "invoke", "action": "jump"}, {"op": "done"}])
            context.adapter.invoke_action.assert_called_once_with("jump", {})

    def test_step_and_call_budgets_are_inconclusive(self):
        decision = {"op": "invoke", "action": "jump"}
        for limit in ("max_steps", "max_llm_calls"):
            for budget in (0, 1):
                with self.subTest(limit=limit, budget=budget):
                    settings = {"max_steps": 10, "max_llm_calls": 10, limit: budget}
                    context = make_context(**settings)
                    steps, client = self.run_decisions(context, [decision] * budget)
                    self.assertEqual(context.run_status, RunStatus.INCONCLUSIVE.value)
                    self.assertEqual(client.chat_json.call_count, budget)
                    self.assertEqual(context.adapter.invoke_action.call_count, budget)
                    if budget:
                        context.adapter.invoke_action.assert_called_once_with("jump", {})
                        self.assertTrue(steps[0].ok)
                        self.assertEqual(steps[0].data["decision"], decision)
                    if limit == "max_llm_calls":
                        self.assertEqual(len(steps), budget + 1)
                        self.assertEqual(steps[-1].data["stopped"], "budget_exhausted")
                        self.assertIs(steps[-1].soft_failed, True)
                    else:
                        # Step exhaustion ends at the last permitted action with no extra result.
                        self.assertEqual(len(steps), budget)
                        self.assertTrue(all("stopped" not in step.data for step in steps))

    def test_client_budget_exception_is_inconclusive(self):
        context = make_context()
        client = Mock()
        client.chat_json.side_effect = LLMBudgetExceededError("exhausted")
        steps = AgentBrain(client=client, sleep_fn=Mock()).run(context)
        self.assertEqual(context.run_status, "INCONCLUSIVE")
        self.assertEqual(steps[-1].data["stopped"], "budget_exhausted")
        self.assertTrue(steps[-1].soft_failed)

    def test_done_at_last_budgeted_step_completes(self):
        context = make_context(max_steps=1, max_llm_calls=1)
        _, client = self.run_decisions(context, [{"op": "done"}])
        self.assertEqual(context.run_status, "PASS")
        self.assertTrue(client.chat_json.call_args.kwargs["json_mode"])
        self.assertIsNone(client.chat_json.call_args.kwargs["images"])

    def test_elapsed_deadline_prevents_late_action_or_done(self):
        for decision in ({"op": "done"}, {"op": "invoke", "action": "jump"}):
            context = make_context(max_total_sec=1)
            clock = Clock()
            client = Mock()

            def reply(*args, _clock=clock, _decision=decision, **kwargs):
                _clock.now = 2
                return _decision, None

            client.chat_json.side_effect = reply
            with patch("openplaytest.brains.agent.monotonic", clock):
                AgentBrain(client=client, sleep_fn=clock.sleep).run(context)
            self.assertEqual(context.run_status, "INCONCLUSIVE")
            context.adapter.invoke_action.assert_not_called()

    def test_failed_action_followed_by_done_is_fail(self):
        context = make_context()
        context.adapter.invoke_action.return_value = {"ok": False, "detail": "RPC failed"}
        steps, _ = self.run_decisions(context, [
            {"op": "invoke", "action": "jump"}, {"op": "done"},
        ])
        self.assertFalse(steps[0].ok)
        self.assertEqual(context.run_status, "FAIL")

    def test_zero_total_budget_does_not_observe_or_call_llm(self):
        context = make_context(max_total_sec=0)
        _, client = self.run_decisions(context, [])
        self.assertEqual(context.run_status, "INCONCLUSIVE")
        context.adapter.get_state.assert_not_called()
        client.chat_json.assert_not_called()

    def test_wait_and_pacing_respect_remaining_total_budget(self):
        for decision in ({"op": "wait", "seconds": 3600}, {"op": "snapshot"}):
            context = make_context(max_total_sec=0.5, hz=0.1)
            clock = Clock()
            self.run_decisions(context, [decision], clock)
            self.assertEqual(context.run_status, "INCONCLUSIVE")
            self.assertLessEqual(clock.now, 0.5)

    def test_cancellation_before_run_and_after_llm_aborts(self):
        for initially_cancelled in (True, False):
            context = make_context()
            context.cancel_event = Event()
            if initially_cancelled:
                context.cancel_event.set()
            client = Mock()

            def reply(*args, _context=context, **kwargs):
                _context.cancel_event.set()
                return {"op": "invoke", "action": "jump"}, None

            client.chat_json.side_effect = reply
            AgentBrain(client=client, sleep_fn=Mock()).run(context)
            self.assertEqual(context.run_status, "ABORTED")
            self.assertEqual(client.chat_json.call_count, 0 if initially_cancelled else 1)
            context.adapter.invoke_action.assert_not_called()

    def test_cancellation_during_wait_is_cooperative(self):
        context = make_context()
        context.cancel_event = Event()
        client = Mock()
        client.chat_json.return_value = ({"op": "wait", "seconds": 10}, None)
        sleeper = Mock(side_effect=lambda seconds: context.cancel_event.set())
        AgentBrain(client=client, sleep_fn=sleeper).run(context)
        self.assertEqual(context.run_status, "ABORTED")
        sleeper.assert_called_once_with(0.1)

    def test_cancellation_between_movement_chunks(self):
        context = make_context()
        context.cancel_event = Event()
        context.input_driver.execute_chunk_30hz.side_effect = lambda chunk: context.cancel_event.set()
        self.run_decisions(context, [{"op": "move_keys", "keys": ["w"], "seconds": 10}])
        self.assertEqual(context.run_status, "ABORTED")
        context.input_driver.execute_chunk_30hz.assert_called_once()

    def test_invoke_memory_and_consecutive_loop_warning(self):
        context = make_context()
        decisions = [
            {"op": "invoke", "action": "jump"},
            {"op": "invoke", "action": "jump"},
            {"op": "wait", "seconds": 0},
            {"op": "done"},
        ]
        _, client = self.run_decisions(context, decisions)
        prompts = [request.args[0] for request in client.chat_json.call_args_list]
        self.assertEqual(observation(prompts[1])["visited_targets"], ["jump"])
        self.assertNotIn("Warning: repeated", prompts[1])
        self.assertIn("Warning: repeated action/target 'invoke:jump'", prompts[2])
        self.assertNotIn("Warning: repeated", prompts[3])

    def test_click_and_invoke_capture_fresh_state_before_done(self):
        for decision in ({"op": "click_element", "target": "open"},
                         {"op": "invoke", "action": "jump"}):
            context = make_context()
            before = GameStateSnapshot(ts=1)
            after = GameStateSnapshot(ts=2, scene="New room")
            context.adapter.get_state.side_effect = [before, after, after]
            context.adapter.dump_ui.return_value = [UIElement(id="open", role="button")]
            seen = []
            context.capture_and_check.side_effect = (
                lambda _seen=seen, **kwargs: (_seen.append(kwargs["state"]), [])
            )
            steps, client = self.run_decisions(context, [decision, {"op": "done"}])
            self.assertEqual(seen, [before, after, after])
            self.assertTrue(steps[0].ok)
            target = decision.get("target", decision.get("action"))
            self.assertIn(target, observation(client.chat_json.call_args.args[0])["visited_targets"])


class PromptPruningTest(unittest.TestCase):
    def test_active_panel_controls_precede_forty_hud_labels(self):
        controls = [UIElement(id=role, role=role) for role in (
            "button", "input", "tab", "toggle", "checkbox", "slider",
        )]
        hud = [UIElement(id=f"hud_{index}", role="label") for index in range(40)]
        panel = UIElement(id="dialog", role="panel", children=controls)
        state = GameStateSnapshot(ts=0, active_panels=["dialog"], ui_tree=[*hud, panel])
        prompt = build_observation_prompt("Explore", state, [], set(), [], 1, 10, [])
        ui = observation(prompt)["ui"]
        self.assertEqual(len(ui), 30)
        self.assertEqual([node["id"] for node in ui[:6]], [node.id for node in controls])
        self.assertEqual(len({node["id"] for node in ui}), 30)

    def test_active_controls_respect_cap_and_hidden_ancestors(self):
        controls = [UIElement(id=f"button_{index}", role="button") for index in range(40)]
        hidden = UIElement(id="hidden", role="panel", visible=False, children=[
            UIElement(id="secret", role="button"),
        ])
        panel = UIElement(id="panel_id", name="Dialog", role="panel", children=[hidden, *controls])
        state = GameStateSnapshot(ts=0, active_panels=["Dialog"])
        prompt = build_observation_prompt("Explore", state, [panel], set(), [], 1, 10, [])
        ids = [node["id"] for node in observation(prompt)["ui"]]
        self.assertEqual(ids, [f"button_{index}" for index in range(30)])


if __name__ == "__main__":
    unittest.main()
