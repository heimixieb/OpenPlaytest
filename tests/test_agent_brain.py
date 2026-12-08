"""Offline coverage for the agent patrol and its configuration."""

from __future__ import annotations

import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from openplaytest.brains.agent import AgentBrain
from openplaytest.brains.base import PatrolContext
from openplaytest.config import AgentConfig, PlaytestConfig, TriageConfig, load_config
from openplaytest.core.llm_client import LLMClientError, OpenAICompatibleClient
from openplaytest.types import FrameSample, GameAdapter, GameStateSnapshot, InputDriver, UIElement


def make_context() -> Mock:
    context = Mock(spec=PatrolContext)
    context.config = PlaytestConfig()
    context.adapter = Mock(spec=GameAdapter)
    context.adapter.get_state.return_value = GameStateSnapshot(ts=0, scene="Lobby")
    context.adapter.dump_ui.return_value = []
    context.adapter.invoke_action.return_value = {"ok": True}
    context.input_driver = Mock(spec=InputDriver)
    context.recorder = Mock()
    context.capture_and_check.return_value = (None, [])
    return context


class AgentBrainTest(unittest.TestCase):
    def test_exploration_remembers_scenes_targets_and_reasons(self) -> None:
        context = make_context()
        context.adapter.get_state.side_effect = [
            GameStateSnapshot(ts=1, scene="Lobby"),
            GameStateSnapshot(ts=2, scene="Gallery"),
            GameStateSnapshot(ts=2, scene="Gallery"),
            GameStateSnapshot(ts=3, scene="Gallery"),
        ]
        context.adapter.dump_ui.side_effect = [
            [UIElement(id="open_gallery", role="button", name="Open gallery")],
            [],
            [],
        ]
        frame = FrameSample(
            ts=2, width=1, height=1, phash="", meta={"screenshot_path": "gallery.png"}
        )
        context.capture_and_check.side_effect = [
            (None, []),
            (None, []),
            (None, []),
            (frame, []),
            (None, []),
        ]
        client = Mock(spec=OpenAICompatibleClient)
        decisions = [
            {"op": "click_element", "target": "open_gallery", "reason": "Explore the next room"},
            {"op": "snapshot", "label": "gallery", "reason": "Document the gallery"},
            {"op": "done", "reason": "Finished exploring"},
        ]
        client.chat_json.side_effect = [(decision, None) for decision in decisions]
        sleep_fn = Mock()

        steps = AgentBrain(client=client, sleep_fn=sleep_fn).run(context)

        self.assertEqual(
            [step.name for step in steps],
            ["agent_step_1:click_element", "agent_step_2:snapshot", "agent_step_3:done"],
        )
        self.assertTrue(all(step.ok for step in steps))
        self.assertEqual([step.data["reason"] for step in steps], [d["reason"] for d in decisions])
        self.assertEqual(steps[1].screenshot_path, "gallery.png")
        context.adapter.invoke_action.assert_called_once_with("click", {"target_id": "open_gallery"})
        self.assertEqual(
            context.recorder.record_action.call_args_list,
            [call("click_element", decisions[0]), call("snapshot", decisions[1])],
        )
        self.assertEqual(sleep_fn.call_count, 2)
        for request in client.chat_json.call_args_list[1:]:
            prompt = request.args[0]
            self.assertIn('"visited_scenes": ["Gallery", "Lobby"]', prompt)
            self.assertIn('"visited_targets": ["open_gallery"]', prompt)
            self.assertIn("Explore the next room", prompt)

    def test_blocklist_covers_direct_fields_nested_params_and_ui_text(self) -> None:
        context = make_context()
        keywords = ("delete", "purchase", "充值", "注销")
        context.adapter.dump_ui.return_value = [
            UIElement(
                id="menu",
                role="panel",
                children=[
                    UIElement(id=f"button_{index}", role="button", text=f"Confirm {keyword}")
                    for index, keyword in enumerate(keywords)
                ],
            )
        ]
        decisions = []
        expected = []
        for index, keyword in enumerate(keywords):
            decisions.extend(
                [
                    {"op": "click_element", "target": f"confirm_{keyword.upper()}"},
                    {"op": "invoke", "action": f"confirm_{keyword.upper()}"},
                    {"op": "click_element", "target": f"button_{index}"},
                    {"op": "invoke", "action": "click", "params": {"target_id": f"button_{index}"}},
                ]
            )
            expected.extend([keyword] * 4)
        decisions.extend(
            [
                {"op": "invoke", "action": "confirm", "params": {"items": [{"name": "DELETE"}]}},
                {"op": "done", "reason": "No safe action left"},
            ]
        )
        expected.append("delete")
        client = Mock(spec=OpenAICompatibleClient)
        client.chat_json.side_effect = [(decision, None) for decision in decisions]

        steps = AgentBrain(client=client, sleep_fn=Mock()).run(context)

        self.assertTrue(all(step.ok for step in steps))
        self.assertEqual(steps[-1].name, f"agent_step_{len(decisions)}:done")
        self.assertEqual([step.data["keyword"] for step in steps[:-1]], expected)
        self.assertTrue(all(step.data["blocked"] for step in steps[:-1]))
        self.assertIn("Blocked forbidden keyword 'delete'", client.chat_json.call_args.args[0])
        context.adapter.invoke_action.assert_not_called()
        self.assertEqual(context.input_driver.mock_calls, [])
        context.recorder.record_action.assert_not_called()

    def test_allowed_actions_blocks_invoke_and_click_element(self) -> None:
        context = make_context()
        context.config.agent.allowed_actions = ["click"]
        context.adapter.dump_ui.return_value = [
            UIElement(id="open_gallery", role="button", bounds=(0, 0, 20, 20))
        ]
        client = Mock(spec=OpenAICompatibleClient)
        client.chat_json.side_effect = [
            ({"op": "invoke", "action": "open_gallery"}, None),
            ({"op": "click_element", "target": "open_gallery"}, None),
            ({"op": "done"}, None),
        ]

        invoke, click, done = AgentBrain(client=client, sleep_fn=Mock()).run(context)

        for step, op in ((invoke, "invoke"), (click, "click_element")):
            with self.subTest(op=op):
                self.assertEqual(step.data["decision"]["op"], op)
                self.assertFalse(step.ok)
                self.assertTrue(step.soft_failed)
                self.assertTrue(step.data["blocked"])
                self.assertEqual(step.data["guardrail"], "allowed_actions")
        self.assertEqual(done.name, "agent_step_3:done")
        context.adapter.invoke_action.assert_not_called()
        self.assertEqual(context.input_driver.mock_calls, [])
        context.recorder.record_action.assert_not_called()

    def test_llm_call_budget_stops_without_failing_patrol(self) -> None:
        context = make_context()
        context.config.agent.max_llm_calls = 1
        content = json.dumps({"op": "wait", "seconds": 0, "reason": "Observe the lobby"})
        response = {"choices": [{"message": {"content": content}}]}
        with patch(
            "openplaytest.core.llm_client.urlopen",
            return_value=io.BytesIO(json.dumps(response).encode("utf-8")),
        ) as transport:
            steps = AgentBrain(sleep_fn=Mock()).run(context)

        transport.assert_called_once()
        self.assertEqual(len(steps), 2)
        self.assertTrue(all(step.ok for step in steps))
        self.assertEqual(steps[-1].data, {"stopped": "budget_exhausted"})

    def test_three_consecutive_llm_errors_stop_exploration(self) -> None:
        context = make_context()
        client = Mock(spec=OpenAICompatibleClient)
        client.chat_json.side_effect = [
            LLMClientError("temporary endpoint failure"),
            ({"op": "wait", "seconds": 0}, None),
            ValueError("invalid JSON"),
            LLMClientError("endpoint failure"),
            ValueError("invalid JSON again"),
        ]

        steps = AgentBrain(client=client, sleep_fn=Mock()).run(context)

        self.assertEqual([step.ok for step in steps], [False, True, False, False, False])
        self.assertEqual(client.chat_json.call_count, 5)
        self.assertEqual(steps[-1].detail, "invalid JSON again")

    def test_screenshot_forwarding_respects_config(self) -> None:
        for enabled in (True, False):
            with self.subTest(send_screenshot=enabled):
                context = make_context()
                context.config.agent.send_screenshot = enabled
                frame = FrameSample(
                    ts=1, width=1, height=1, phash="", image_bytes=b"frame", image_format="jpeg"
                )
                context.capture_and_check.return_value = (frame, [])
                client = Mock(spec=OpenAICompatibleClient)
                client.chat_json.return_value = ({"op": "done"}, None)

                AgentBrain(client=client, sleep_fn=Mock()).run(context)

                client.chat_json.assert_called_once()
                self.assertEqual(
                    client.chat_json.call_args.kwargs["images"],
                    [(b"frame", "jpeg")] if enabled else None,
                )


class AgentConfigTest(unittest.TestCase):
    def test_parse_agent_and_triage_with_backward_compatible_defaults(self) -> None:
        defaults = PlaytestConfig.from_dict({})
        self.assertEqual(defaults.agent, AgentConfig())
        self.assertEqual(defaults.triage, TriageConfig())
        self.assertFalse(defaults.triage.enabled)

        agent = {
            "base_url": "http://agent.invalid/v1",
            "model": "agent-model",
            "api_key": "agent-key",
            "api_key_env": "AGENT_KEY",
            "goal": "Explore the lobby",
            "hz": 1.5,
            "max_steps": 12,
            "max_llm_calls": 8,
            "timeout_sec": 2.0,
            "send_screenshot": False,
            "forbidden_keywords": ["reset"],
        }
        triage = {
            "enabled": True,
            "base_url": "http://triage.invalid/v1",
            "model": "triage-model",
            "api_key": "triage-key",
            "api_key_env": "TRIAGE_KEY",
            "timeout_sec": 3.0,
            "max_calls": 4,
            "send_screenshot": True,
        }
        config = PlaytestConfig.from_dict({"agent": agent, "triage": triage})
        self.assertEqual(config.agent, AgentConfig(**agent))
        self.assertEqual(config.triage, TriageConfig(**triage))

    def test_config_env_overrides(self) -> None:
        overrides = {
            "OPENPLAYTEST_AGENT_BASE_URL": "http://agent-env.invalid/v1",
            "OPENPLAYTEST_AGENT_MODEL": "agent-env",
            "OPENPLAYTEST_AGENT_API_KEY": "agent-env-key",
            "OPENPLAYTEST_TRIAGE_BASE_URL": "http://triage-env.invalid/v1",
            "OPENPLAYTEST_TRIAGE_MODEL": "triage-env",
            "OPENPLAYTEST_TRIAGE_API_KEY": "triage-env-key",
        }
        with TemporaryDirectory() as directory, patch.dict(os.environ, overrides, clear=True):
            path = Path(directory) / "config.json"
            path.write_text("{}", encoding="utf-8")
            config = load_config(path)
            self.assertFalse(config.triage.enabled)
            for prefix, section in (("AGENT", config.agent), ("TRIAGE", config.triage)):
                for field in ("base_url", "model", "api_key"):
                    self.assertEqual(
                        getattr(section, field), overrides[f"OPENPLAYTEST_{prefix}_{field.upper()}"]
                    )

            for value in ("1", " TRUE ", "yes", "on"):
                with self.subTest(enabled=value):
                    os.environ["OPENPLAYTEST_TRIAGE_ENABLED"] = value
                    self.assertTrue(load_config(path).triage.enabled)

            path.write_text('{"triage": {"enabled": true}}', encoding="utf-8")
            for value in ("0", " FALSE ", "no", "off"):
                with self.subTest(enabled=value):
                    os.environ["OPENPLAYTEST_TRIAGE_ENABLED"] = value
                    self.assertFalse(load_config(path).triage.enabled)
