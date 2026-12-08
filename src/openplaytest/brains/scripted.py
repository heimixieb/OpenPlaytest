"""Execute declarative patrol steps against a running game."""

from __future__ import annotations

import math
from time import monotonic, sleep
from typing import Any

from openplaytest.brains.base import PatrolContext
from openplaytest.types import ActionChunk30Hz, GameStateSnapshot, Severity, StepResult, UIElement


def _find_element(elements: list[UIElement], target: str) -> UIElement | None:
    for element in elements:
        if not element.visible:
            continue
        if element.enabled and target in (element.id, element.name, element.text):
            return element
        match = _find_element(element.children, target)
        if match is not None:
            return match
    return None


class ScriptedPatrolBrain:
    name = "scripted"

    def run(self, context: PatrolContext) -> list[StepResult]:
        results = []
        for index, step in enumerate(context.config.brain.script_steps, start=1):
            op = str(step.get("op") or step.get("kind") or "")
            if op == "invoke_action":
                op = "invoke"
            label = step.get("label") or step.get("step_name")
            if not label and (op != "click_element" or any(k in step for k in ("target", "id", "text"))):
                label = step.get("name")
            if not label and op == "invoke" and step.get("action"):
                label = f"invoke:{step['action']}"
            step_name = str(label or op)
            started = monotonic()
            context.recorder.record_action(op, dict(step))
            try:
                outcome = self._execute(context, step, op, index, step_name)
            except Exception as exc:
                outcome = StepResult(step_name, False, 0.0, str(exc))
            outcome.elapsed_sec = monotonic() - started
            results.append(outcome)
        return results

    def _execute(
        self, context: PatrolContext, step: dict[str, Any], op: str, index: int, step_name: str
    ) -> StepResult:
        data: dict[str, Any] = {}
        ok = True
        detail = ""
        state: GameStateSnapshot | None = None
        save_label = None

        if op == "wait_ready":
            timeout = float(step.get("timeout_sec", context.config.runner.ready_timeout_sec))
            ok = context.adapter.connect(timeout_sec=timeout)
            detail = "" if ok else "Adapter did not become ready"
        elif op == "get_state":
            state = context.adapter.get_state()
            data = state.to_dict()
        elif op == "dump_ui":
            data = {"elements": [element.to_dict() for element in context.adapter.dump_ui()]}
        elif op == "click_element":
            data = self._click_element(context, step)
        elif op == "invoke":
            data = context.adapter.invoke_action(str(step["action"]), step.get("params", {}))
        elif op == "move_keys":
            self._move_keys(context, step)
        elif op == "wait":
            sleep(float(step.get("seconds", step.get("duration_sec", 1.0))))
        elif op == "snapshot":
            save_label = str(step.get("label") or f"snapshot_{index}")
        elif op == "restart_client_and_verify":
            result = context.verify_relogin()
            ok, detail, data = result.ok, result.detail, result.data
        elif op != "assert_no_p0":
            return StepResult(step_name, False, 0.0, f"Unknown scripted operation {op!r}")

        if data.get("ok") is False:
            ok = False
            detail = str(data.get("detail") or data.get("error") or detail)
        if state is None and (op != "wait_ready" or ok):
            state = context.adapter.get_state()
        frame, _ = context.capture_and_check(save_label=save_label, state=state)
        if op == "assert_no_p0":
            ok = all(finding.severity != Severity.P0 for finding in context.blackbox.findings())
            detail = "" if ok else "P0 finding detected"
        screenshot = (frame.meta.get("screenshot_path") if frame is not None else None) or (
            str(data["screenshot_path"]) if isinstance(data, dict) and data.get("screenshot_path") else None
        )
        if op == "snapshot" and screenshot is None:
            ok, detail = False, "No frame captured"
        return StepResult(step_name, ok, 0.0, detail, screenshot_path=screenshot, data=data)

    def _click_element(self, context: PatrolContext, step: dict[str, Any]) -> dict[str, Any]:
        target = step.get("target") or step.get("id") or step.get("name") or step.get("text")
        if not target:
            raise ValueError("click_element requires a target")
        element = _find_element(context.adapter.dump_ui(), str(target))
        if element is None:
            raise ValueError(f"No visible, enabled UI element matches {target!r}")
        if element.id:
            try:
                result = context.adapter.invoke_action("click", {"target_id": element.id})
            except NotImplementedError:
                result = {"ok": False, "detail": "Semantic clicks are unavailable"}
            if result.get("ok") or element.bounds is None:
                return result
        if element.bounds is None:
            raise ValueError(f"UI element {target!r} has no ID or bounds")
        x, y, width, height = element.bounds
        x, y = x + width // 2, y + height // 2
        context.recorder.record_action("click", {"x": x, "y": y, "target_id": element.id})
        context.input_driver.click(x, y)
        return {"ok": True, "x": x, "y": y}

    def _move_keys(self, context: PatrolContext, step: dict[str, Any]) -> None:
        keys = step["keys"]
        if isinstance(keys, str):
            keys = [keys]
        duration = float(step.get("duration_sec", step.get("seconds", 0.2)))
        if not math.isfinite(duration) or duration < 0:
            raise ValueError("move_keys duration must be finite and nonnegative")
        remaining_ms = round(duration * 1000)
        while remaining_ms > 0:
            step_ms = min(remaining_ms, 200)
            chunk = ActionChunk30Hz(key_chunks=[list(keys) for _ in range(6)], step_ms=step_ms)
            context.recorder.record_action("move_keys_tick", chunk.to_dict())
            context.input_driver.execute_chunk_30hz(chunk)
            context.capture_and_check(active_input=True, state=context.adapter.get_state())
            remaining_ms -= step_ms
