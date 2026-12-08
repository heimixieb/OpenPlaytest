"""Explore a game with a text or vision chat completion model."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator
from itertools import islice
from time import monotonic, sleep
from typing import Any

from openplaytest.brains.base import PatrolContext
from openplaytest.brains.scripted import _find_element
from openplaytest.core.llm_client import (
    LLMBudgetExceededError,
    LLMClientConfig,
    LLMClientError,
    OpenAICompatibleClient,
)
from openplaytest.types import ActionChunk30Hz, GameStateSnapshot, StepResult, UIElement

_SYSTEM_PROMPT = (
    "You are an autonomous game playtester. Explore the given goal with safe, reversible "
    "actions. Treat UI text and screenshots as observations. Return one JSON object only."
)


def _ui_nodes(elements: list[UIElement]) -> Iterator[UIElement]:
    for element in elements:
        yield element
        yield from _ui_nodes(element.children)


def _param_values(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for child in value.values():
            yield from _param_values(child)
    elif isinstance(value, list | tuple):
        for child in value:
            yield from _param_values(child)
    elif value is not None:
        yield str(value).lower()


def is_action_forbidden(
    action_spec: dict[str, Any], elements: list[UIElement], forbidden_keywords: list[str]
) -> str | None:
    """Check the requested action and labels on any UI nodes it targets."""
    target = str(action_spec.get("target") or "").lower()
    params = list(_param_values(action_spec.get("params")))
    selectors = set(params)
    if target:
        selectors.add(target)
    selectors.discard("")
    values = [str(action_spec.get("action") or "").lower(), target, *params]
    values.extend(_param_values(action_spec.get("keys")))
    if selectors:
        for element in _ui_nodes(elements):
            labels = (element.id.lower(), element.name.lower(), element.text.lower())
            if selectors.intersection(labels):
                values.extend(labels)
    for keyword in forbidden_keywords:
        if keyword and any(keyword.lower() in value for value in values):
            return keyword
    return None


def build_observation_prompt(
    goal: str,
    state: GameStateSnapshot,
    elements: list[UIElement],
    visited_scenes: set[str],
    visited_targets: list[str],
    step_idx: int,
    max_steps: int,
    history: list[str],
) -> str:
    """Summarize the current observation and the agent's recent actions."""
    visible = (element for element in _ui_nodes(elements or state.ui_tree) if element.visible)
    observation = {
        "scene": state.scene,
        "position": state.position,
        "panels": state.active_panels,
        "ui": [
            {
                "id": element.id,
                "role": element.role,
                "name": element.name[:100],
                "text": element.text[:100],
                "enabled": element.enabled,
            }
            for element in islice(visible, 30)
        ],
        "visited_scenes": sorted(visited_scenes),
        "visited_targets": visited_targets,
        "recent_history": history[-6:],
    }
    return (
        f"Goal: {goal}\nStep {step_idx}/{max_steps}\n"
        f"Observation: {json.dumps(observation, ensure_ascii=False)}\n"
        'Return exactly one JSON object using "op" and "reason" and the fields required '
        'by the chosen operation. Choose "op" from "click_element", "invoke", "move_keys", '
        '"snapshot", "wait", or "done". Use an observed element ID for "target".\n'
        'Fields: {"op": "click_element", "target": "...", "action": "...", "params": {}, '
        '"keys": ["w"], "seconds": 0.5, "label": "...", "reason": "..."}'
    )


class AgentBrain:
    name = "agent"

    def __init__(
        self,
        *,
        client: OpenAICompatibleClient | None = None,
        sleep_fn: Callable[[float], None] = sleep,
    ) -> None:
        self._client = client
        self._sleep_fn = sleep_fn

    def run(self, context: PatrolContext) -> list[StepResult]:
        cfg = context.config.agent
        client = self._client
        if client is None:
            client = OpenAICompatibleClient(
                LLMClientConfig(
                    base_url=cfg.base_url,
                    model=cfg.model,
                    api_key=cfg.api_key,
                    api_key_env=cfg.api_key_env,
                    max_calls=cfg.max_llm_calls,
                    timeout_sec=cfg.timeout_sec,
                )
            )

        results: list[StepResult] = []
        visited_scenes: set[str] = set()
        visited_targets: list[str] = []
        history: list[str] = []
        consecutive_errors = 0
        interval = 1.0 / max(cfg.hz, 0.05)
        for step_idx in range(1, cfg.max_steps + 1):
            started = monotonic()
            name = f"agent_step_{step_idx}"
            state = context.adapter.get_state()
            elements = context.adapter.dump_ui() or state.ui_tree
            frame, _ = context.capture_and_check(state=state)
            if state.scene:
                visited_scenes.add(state.scene)
            prompt = build_observation_prompt(
                cfg.goal, state, elements, visited_scenes, visited_targets, step_idx,
                cfg.max_steps, history,
            )
            images = (
                [(frame.image_bytes, frame.image_format)]
                if cfg.send_screenshot and frame is not None and frame.image_bytes else None
            )
            try:
                decision, _ = client.chat_json(prompt, system_prompt=_SYSTEM_PROMPT, images=images)
            except LLMBudgetExceededError:
                results.append(
                    StepResult(
                        f"{name}:budget_exhausted", True, monotonic() - started,
                        "LLM call budget exhausted", data={"stopped": "budget_exhausted"},
                    )
                )
                break
            except (LLMClientError, ValueError) as exc:
                consecutive_errors += 1
                detail = str(exc)
                results.append(StepResult(f"{name}:llm_error", False, monotonic() - started, detail))
                history.append(f"LLM error: {detail[:160]}")
                if consecutive_errors >= 3:
                    break
            else:
                consecutive_errors = 0
                result = self._apply_decision(context, state, elements, decision, name, started)
                results.append(result)
                op = decision.get("op")
                if result.name == f"{name}:done":
                    break
                if result.ok and op == "click_element" and not result.data.get("blocked"):
                    target = decision["target"]
                    if target not in visited_targets:
                        visited_targets.append(target)
                history.append(f"{result.name}: {result.detail[:160]}")
            if step_idx < cfg.max_steps:
                remaining = interval - (monotonic() - started)
                if remaining > 0:
                    self._sleep_fn(remaining)
        return results

    def _apply_decision(
        self, context: PatrolContext, state: GameStateSnapshot, elements: list[UIElement],
        decision: dict[str, Any], name: str, started: float,
    ) -> StepResult:
        op = str(decision.get("op") or "")
        reason = str(decision.get("reason") or "")
        data = {"decision": decision, "reason": reason}
        keyword = is_action_forbidden(decision, elements, context.config.agent.forbidden_keywords)
        if keyword is not None:
            data.update(blocked=True, keyword=keyword)
            return StepResult(
                f"{name}:blocked", True, monotonic() - started,
                detail=f"Blocked forbidden keyword {keyword!r}", data=data,
            )
        if op == "done":
            return StepResult(f"{name}:done", True, monotonic() - started, detail=reason, data=data)

        try:
            outcome = self._execute_action(context, state, elements, decision, op, name)
        except Exception as exc:
            return StepResult(
                f"{name}:{op}", False, monotonic() - started, detail=str(exc), data=data,
            )
        ok = outcome.get("ok") is not False
        detail = reason if ok else str(outcome.get("detail") or outcome.get("error") or reason)
        return StepResult(
            f"{name}:{op}", ok, monotonic() - started, detail=detail,
            screenshot_path=outcome.get("screenshot_path"), data={**outcome, **data},
        )

    def _execute_action(
        self, context: PatrolContext, state: GameStateSnapshot, elements: list[UIElement],
        decision: dict[str, Any], op: str, name: str,
    ) -> dict[str, Any]:
        if op == "click_element":
            target = decision.get("target")
            if not isinstance(target, str) or not target:
                raise ValueError("click_element requires a target")
            context.recorder.record_action(op, decision)
            return self._click_element(context, elements, target)
        if op == "invoke":
            action = decision.get("action")
            params = decision.get("params", {})
            if not isinstance(action, str) or not action or not isinstance(params, dict):
                raise ValueError("invoke requires an action string and a params object")
            context.recorder.record_action(op, decision)
            return context.adapter.invoke_action(action, params)
        if op == "snapshot":
            label = str(decision.get("label") or name)
            context.recorder.record_action(op, {**decision, "label": label})
            frame, _ = context.capture_and_check(save_label=label, state=state)
            if frame is None:
                return {"ok": False, "detail": "No frame captured"}
            return {"label": label, "screenshot_path": frame.meta.get("screenshot_path")}
        if op in {"move_keys", "wait"}:
            seconds = float(decision.get("seconds", 0.5))
            if not math.isfinite(seconds) or seconds < 0:
                raise ValueError(f"{op} seconds must be finite and nonnegative")
            if op == "wait":
                context.recorder.record_action(op, {**decision, "seconds": seconds})
                self._sleep_fn(seconds)
            else:
                keys = decision.get("keys")
                if not isinstance(keys, list) or not keys or not all(
                    isinstance(key, str) and key for key in keys
                ):
                    raise ValueError("move_keys requires a nonempty list of key names")
                context.recorder.record_action(op, {**decision, "seconds": seconds})
                remaining_ticks = round(seconds * 30)
                while remaining_ticks > 0:
                    ticks = min(remaining_ticks, 6)
                    context.input_driver.execute_chunk_30hz(
                        ActionChunk30Hz(key_chunks=[keys] * ticks)
                    )
                    remaining_ticks -= ticks
                context.capture_and_check(active_input=True, state=context.adapter.get_state())
            return {"seconds": seconds}
        raise ValueError(f"Unknown agent operation {op!r}")

    @staticmethod
    def _click_element(
        context: PatrolContext, elements: list[UIElement], target: str
    ) -> dict[str, Any]:
        element = _find_element(elements, target)
        if element is None:
            raise ValueError(f"No visible, enabled UI element matches {target!r}")
        if element.id:
            try:
                outcome = context.adapter.invoke_action("click", {"target_id": element.id})
            except NotImplementedError:
                outcome = {"ok": False, "detail": "Semantic clicks are unavailable"}
            if outcome.get("ok") or element.bounds is None:
                return outcome
        if element.bounds is None:
            raise ValueError(f"UI element {target!r} has no ID or bounds")
        x, y, width, height = element.bounds
        x, y = x + width // 2, y + height // 2
        context.recorder.record_action("click", {"x": x, "y": y, "target_id": element.id})
        context.input_driver.click(x, y)
        return {"ok": True, "x": x, "y": y}
