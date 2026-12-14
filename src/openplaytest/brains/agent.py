"""Explore a game with a text or vision chat completion model."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator
from time import monotonic, sleep
from typing import Any

from openplaytest.brains.base import PatrolContext, begin_step, finish_step
from openplaytest.brains.scripted import _find_element
from openplaytest.core.llm_client import (
    LLMBudgetExceededError,
    LLMClientConfig,
    LLMClientError,
    OpenAICompatibleClient,
)
from openplaytest.types import ActionChunk30Hz, GameStateSnapshot, RunStatus, StepResult, UIElement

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
    nodes: list[UIElement] = []
    active: list[UIElement] = []
    interactive = {"button", "input", "tab", "toggle", "checkbox", "slider"}
    panels = {panel.casefold() for panel in state.active_panels}

    def collect(branch: list[UIElement], in_active_panel: bool = False) -> None:
        for element in branch:
            if not element.visible:
                continue
            in_panel = in_active_panel or bool(
                panels.intersection((element.id.casefold(), element.name.casefold()))
            )
            nodes.append(element)
            if in_panel and element.role.casefold() in interactive:
                active.append(element)
            collect(element.children, in_panel)

    collect(elements or state.ui_tree)
    priority = active[:30]
    priority_ids = {id(e) for e in priority}
    ui_nodes = priority + [e for e in nodes if id(e) not in priority_ids][:30 - len(priority)]
    observation = {
        "scene": state.scene,
        "position": state.position,
        "panels": state.active_panels,
        "ui": [
            {
                "id": element.id,
                "role": element.role,
                "name": element.name[:100],
                "text": element.text[:120],
                "visible": element.visible,
                "enabled": element.enabled,
                "bounds": element.bounds,
            }
            for element in ui_nodes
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
        self._deadline = math.inf

    def _should_stop(self, context: PatrolContext) -> bool:
        cancel_event = getattr(context, "cancel_event", None)
        if cancel_event is not None and callable(getattr(cancel_event, "is_set", None)):
            if cancel_event.is_set() is True:
                context.run_status = RunStatus.ABORTED.value
                return True
        if monotonic() >= self._deadline:
            context.run_status = RunStatus.INCONCLUSIVE.value
            return True
        return False

    def _pause(self, context: PatrolContext, seconds: float) -> None:
        remaining = max(0.0, min(seconds, self._deadline - monotonic()))
        while remaining > 0 and not self._should_stop(context):
            # Poll cancellation during waits without requiring a specific event implementation.
            duration = min(remaining, max(0.0, self._deadline - monotonic()))
            cancel_event = getattr(context, "cancel_event", None)
            if (
                cancel_event is not None
                and callable(getattr(cancel_event, "is_set", None))
                and isinstance(cancel_event.is_set(), bool)
            ):
                duration = min(duration, 0.1)
            self._sleep_fn(duration)
            remaining = max(0.0, remaining - duration)

    def run(self, context: PatrolContext) -> list[StepResult]:
        cfg = context.config.agent
        self._deadline = monotonic() + max(0.0, cfg.max_total_sec)
        client = self._client
        client_config = None
        if client is None:
            client_config = LLMClientConfig(
                base_url=cfg.base_url,
                model=cfg.model,
                api_key=cfg.api_key,
                api_key_env=cfg.api_key_env,
                max_calls=cfg.max_llm_calls,
                timeout_sec=min(cfg.timeout_sec, max(0.001, cfg.max_total_sec)),
            )
            client = OpenAICompatibleClient(client_config)

        results: list[StepResult] = []

        def record(step: StepResult) -> None:
            results.append(step)
            finish_step(context, step)

        visited_scenes: set[str] = set()
        visited_targets: list[str] = []
        history: list[str] = []
        previous_target_action = ""
        repeat_warning = ""
        consecutive_errors = 0
        interval = 1.0 / max(cfg.hz, 0.05)
        for step_idx in range(1, cfg.max_steps + 1):
            if self._should_stop(context):
                break
            if step_idx > cfg.max_llm_calls:
                context.run_status = RunStatus.INCONCLUSIVE.value
                record(StepResult(f"agent_step_{step_idx}:budget_exhausted", True, 0.0, "LLM call budget exhausted", data={"stopped": "budget_exhausted"}, soft_failed=True))
                break
            started = monotonic()
            name = f"agent_step_{step_idx}"
            begin_step(context, name)
            state = context.adapter.get_state()
            if self._should_stop(context):
                break
            elements = context.adapter.dump_ui() or state.ui_tree
            if self._should_stop(context):
                break
            frame, _ = context.capture_and_check(state=state)
            if self._should_stop(context):
                break
            if state.scene:
                visited_scenes.add(state.scene)
            prompt = build_observation_prompt(
                cfg.goal, state, elements, visited_scenes, visited_targets, step_idx,
                cfg.max_steps, history,
            )
            if repeat_warning:
                prompt += f"\nWarning: repeated action/target {repeat_warning!r}; avoid looping."
            images = (
                [(frame.image_bytes, frame.image_format)]
                if cfg.send_screenshot and frame is not None and frame.image_bytes else None
            )
            if self._should_stop(context):
                break
            if step_idx > cfg.max_llm_calls:
                record(StepResult(
                    f"{name}:budget_exhausted", True, monotonic() - started,
                    "LLM call budget exhausted", data={"stopped": "budget_exhausted"},
                    soft_failed=True,
                ))
                context.run_status = RunStatus.INCONCLUSIVE.value
                break
            try:
                if client_config is not None:
                    client_config.timeout_sec = min(
                        cfg.timeout_sec, max(0.001, self._deadline - monotonic()),
                    )
                decision, _ = client.chat_json(
                    prompt, system_prompt=_SYSTEM_PROMPT, images=images, json_mode=True,
                )
            except LLMBudgetExceededError:
                record(
                    StepResult(
                        f"{name}:budget_exhausted", True, monotonic() - started,
                        "LLM call budget exhausted", data={"stopped": "budget_exhausted"},
                        soft_failed=True,
                    )
                )
                context.run_status = RunStatus.INCONCLUSIVE.value
                break
            except (LLMClientError, ValueError) as exc:
                consecutive_errors += 1
                category = type(exc).__name__
                local_detail = str(exc)[:200] or category
                record(StepResult(f"{name}:llm_error", False, monotonic() - started, local_detail, data={"diagnostic_error": True, "reason": "llm_unavailable", "error_type": category}))
                history.append(json.dumps({"error_type": category}))
                if consecutive_errors >= 3:
                    context.run_status = RunStatus.INCONCLUSIVE.value
                    break
            else:
                if self._should_stop(context):
                    break
                consecutive_errors = 0
                result = self._apply_decision(context, state, elements, decision, name, started)
                record(result)
                if self._should_stop(context):
                    break
                op = decision.get("op")
                if result.name == f"{name}:done":
                    status = (
                        RunStatus.FAIL if any(not step.ok for step in results) else RunStatus.PASS
                    )
                    if getattr(context, "run_status", None) != RunStatus.FAIL.value:
                        context.run_status = status.value
                    break
                if result.ok and op in {"click_element", "invoke"} and not result.data.get("blocked"):
                    target = str(decision.get("action") if op == "invoke" else decision.get("target"))
                    if target not in visited_targets:
                        visited_targets.append(target)
                    identity = f"{op}:{target}"
                    repeat_warning = identity if identity == previous_target_action else ""
                    previous_target_action = identity
                else:
                    previous_target_action = ""
                    repeat_warning = ""
                if result.data.get("diagnostic_error"):
                    history.append(json.dumps({"error_type": result.data.get("error_type", "ActionError")}))
                else:
                    history.append(f"{result.name}: {result.detail[:160]}")
            if step_idx < cfg.max_steps:
                remaining = interval - (monotonic() - started)
                if remaining > 0:
                    self._pause(context, remaining)
        else:
            if not self._should_stop(context):
                context.run_status = RunStatus.INCONCLUSIVE.value
        self._should_stop(context)
        return results

    def _apply_decision(
        self, context: PatrolContext, state: GameStateSnapshot, elements: list[UIElement],
        decision: dict[str, Any], name: str, started: float,
    ) -> StepResult:
        op = str(decision.get("op") or "")
        reason = str(decision.get("reason") or "")
        data = {"decision": decision, "reason": reason}
        # forbidden_keywords is an auxiliary defense, not a security sandbox.
        keyword = is_action_forbidden(decision, elements, context.config.agent.forbidden_keywords)
        if keyword is not None:
            data.update(blocked=True, keyword=keyword)
            return StepResult(
                f"{name}:blocked", True, monotonic() - started,
                detail=f"Blocked forbidden keyword {keyword!r}", data=data, soft_failed=True,
            )
        if op == "done":
            return StepResult(f"{name}:done", True, monotonic() - started, detail=reason, data=data)

        try:
            outcome = self._execute_action(context, state, elements, decision, op, name)
        except Exception as exc:
            return StepResult(
                f"{name}:{op}", False, monotonic() - started,
                detail=type(exc).__name__, data={**data, "diagnostic_error": True, "error_type": type(exc).__name__},
            )
        ok = outcome.get("ok") is not False
        detail = (
            str(outcome.get("detail") or outcome.get("error") or reason)
            if (not ok or outcome.get("blocked"))
            else reason
        )
        return StepResult(
            f"{name}:{op}", ok, monotonic() - started, detail=detail,
            screenshot_path=outcome.get("screenshot_path"), data={**outcome, **data},
            soft_failed=bool(outcome.get("blocked") or outcome.get("soft_failed")),
        )

    def _execute_action(
        self, context: PatrolContext, state: GameStateSnapshot, elements: list[UIElement],
        decision: dict[str, Any], op: str, name: str,
    ) -> dict[str, Any]:
        allowed_actions = context.config.agent.allowed_actions
        blocked_action = (
            op == "invoke" and decision.get("action") not in allowed_actions
        ) or (
            op == "click_element"
            and not {"click", "click_element"}.issubset(set(allowed_actions))
        )
        if allowed_actions and blocked_action:
            attempted = decision.get("action") if op == "invoke" else "click_element"
            return {
                "ok": False,
                "blocked": True,
                "guardrail": "allowed_actions",
                "soft_failed": True,
                "detail": f"Blocked {op} action {attempted!r}: not in allowed_actions",
            }
        if op == "click_element":
            target = decision.get("target")
            if not isinstance(target, str) or not target:
                raise ValueError("click_element requires a target")
            context.recorder.record_action(op, decision)
            outcome = self._click_element(
                context, elements, target,
                allow_physical_fallback=not allowed_actions or "click" in allowed_actions,
            )
            context.capture_and_check(state=context.adapter.get_state())
            return outcome
        if op == "invoke":
            action = decision.get("action")
            params = decision.get("params", {})
            if not isinstance(action, str) or not action or not isinstance(params, dict):
                raise ValueError("invoke requires an action string and a params object")
            context.recorder.record_action(op, decision)
            outcome = context.adapter.invoke_action(action, params)
            context.capture_and_check(state=context.adapter.get_state())
            return outcome
        if op == "snapshot":
            label = str(decision.get("label") or name)
            context.recorder.record_action(op, {**decision, "label": label})
            frame, _ = context.capture_and_check(save_label=label, state=state)
            if frame is None:
                return {"ok": False, "detail": "No frame captured"}
            return {"label": label, "screenshot_path": frame.meta.get("screenshot_path")}
        if op in {"move_keys", "wait"}:
            seconds = float(decision.get("seconds", 0.5))
            if math.isnan(seconds):
                raise ValueError(f"{op} seconds must not be NaN")
            seconds = max(0.0, min(seconds, context.config.agent.max_action_seconds))
            seconds = min(seconds, max(0.0, self._deadline - monotonic()))
            if op == "wait":
                context.recorder.record_action(op, {**decision, "seconds": seconds})
                self._pause(context, seconds)
            else:
                keys = decision.get("keys")
                if not isinstance(keys, list) or not keys or not all(
                    isinstance(key, str) and key for key in keys
                ):
                    raise ValueError("move_keys requires a nonempty list of key names")
                context.recorder.record_action(op, {**decision, "seconds": seconds})
                remaining_ticks = int(seconds * 30)
                while remaining_ticks > 0 and not self._should_stop(context):
                    time_left = self._deadline - monotonic()
                    ticks = min(remaining_ticks, 6, int(time_left * 30)) if math.isfinite(time_left) else min(remaining_ticks, 6)
                    if ticks <= 0:
                        break
                    context.input_driver.execute_chunk_30hz(
                        ActionChunk30Hz(key_chunks=[keys] * ticks, step_ms=ticks * 1000 // 30)
                    )
                    remaining_ticks -= ticks
                context.capture_and_check(active_input=True, state=context.adapter.get_state())
            return {"seconds": seconds}
        raise ValueError(f"Unknown agent operation {op!r}")

    @staticmethod
    def _click_element(
        context: PatrolContext, elements: list[UIElement], target: str,
        *, allow_physical_fallback: bool = True,
    ) -> dict[str, Any]:
        element = _find_element(elements, target)
        if element is None:
            raise ValueError(f"No visible, enabled UI element matches {target!r}")
        if element.id:
            try:
                outcome = context.adapter.invoke_action("click", {"target_id": element.id})
            except NotImplementedError:
                outcome = {"ok": False, "detail": "Semantic clicks are unavailable"}
            if outcome.get("ok") is not False or element.bounds is None:
                return outcome
            if not allow_physical_fallback:
                return outcome
        elif not allow_physical_fallback:
            return {"ok": False, "detail": "Physical click fallback is not allowed"}
        if element.bounds is None:
            raise ValueError(f"UI element {target!r} has no ID or bounds")
        x, y, width, height = element.bounds
        x, y = x + width // 2, y + height // 2
        context.recorder.record_action("click", {"x": x, "y": y, "target_id": element.id})
        context.input_driver.click(x, y)
        return {"ok": True, "x": x, "y": y}
