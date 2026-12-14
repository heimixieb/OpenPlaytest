"""Execute declarative patrol steps against a running game."""

from __future__ import annotations

import math
import operator
import re
from collections.abc import Iterator
from time import monotonic, sleep
from typing import Any

from openplaytest.brains.base import PatrolContext, begin_step, finish_step
from openplaytest.types import (
    ActionChunk30Hz,
    FindingCategory,
    GameStateSnapshot,
    Severity,
    StepResult,
    UIElement,
)

_ASSERTIONS = {"assert_scene", "assert_element_visible", "assert_no_errors"}
_SEVERITIES = (Severity.P0, Severity.P1, Severity.P2, Severity.INFO)
_MISSING = object()
_LAST_RESULT_TEMPLATE = re.compile(r"\$?\{last_result\.([^{}]+)\}")
_SYNC_OPS = {"signal", "wait_signal"}
_COMPARATORS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
    "contains": operator.contains,
}


def _find_element(
    elements: list[UIElement], target: str, *, role: str | None = None, require_enabled: bool = True
) -> UIElement | None:
    for element in elements:
        if not element.visible:
            continue
        if (
            (element.enabled or not require_enabled)
            and (role is None or element.role == role)
            and target in (element.id, element.name, element.text)
        ):
            return element
        match = _find_element(element.children, target, role=role, require_enabled=require_enabled)
        if match is not None:
            return match
    return None


def _poll(step: dict[str, Any], timeout: float = 5.0) -> Iterator[None]:
    if step.get("timeout_sec") is not None:
        timeout = float(step["timeout_sec"])
    interval = float(step.get("poll_interval_sec", 0.1))
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("timeout_sec must be finite and nonnegative")
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("poll_interval_sec must be finite and positive")
    deadline = monotonic() + timeout
    yield
    while (remaining := deadline - monotonic()) > 0:
        sleep(min(interval, remaining))
        yield


def _state_value(state: dict[str, Any], path: str) -> Any:
    value: Any = state
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, (list, tuple)) and part.isascii() and part.isdecimal():
            index = int(part)
            if index >= len(value):
                return _MISSING
            value = value[index]
        else:
            return _MISSING
    return value


def _resolve_last_result(value: Any, last_data: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {key: _resolve_last_result(item, last_data) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_last_result(item, last_data) for item in value]
    if not isinstance(value, str):
        return value

    whole = _LAST_RESULT_TEMPLATE.fullmatch(value)
    if whole is not None:
        resolved = _state_value(last_data, whole[1])
        if resolved is _MISSING:
            if "|" in whole[1]:
                return whole[1].split("|", 1)[1]
            raise ValueError(f"Unresolved template reference last_result.{whole[1]}")
        return resolved

    def substitute(match: re.Match[str]) -> str:
        resolved = _state_value(last_data, match[1])
        if resolved is _MISSING:
            if "|" in match[1]:
                return match[1].split("|", 1)[1]
            raise ValueError(f"Unresolved template reference last_result.{match[1]}")
        return str(resolved)

    return _LAST_RESULT_TEMPLATE.sub(substitute, value)


def _observed_state(context: PatrolContext) -> GameStateSnapshot:
    state = context.adapter.get_state()
    if isinstance(context, PatrolContext):
        context.check_connection(state)
    return state


def _check_wait_connection(context: PatrolContext) -> None:
    if isinstance(context, PatrolContext) and context.config.blackbox.fail_on_disconnect:
        _observed_state(context)


def _failure_detail(data: dict[str, Any], fallback: str) -> str:
    """Keep the plugin summary, then identify the first failed child operation."""
    detail = str(data.get("detail") or data.get("error") or fallback)
    for key, children in data.items():
        for child in children if isinstance(children, list) else (children,):
            if not isinstance(child, dict):
                continue
            if child.get("ok") is not False and not child.get("still_active"):
                continue
            target = child.get("method") or child.get("action") or child.get("name") or ""
            error = child.get("error") or child.get("detail") or child.get("message")
            reason = error or ("still active" if child.get("still_active") else "failed")
            summary = " ".join(f"{key} {target} → {reason}".split())[:320]
            return f"{detail} · {summary}" if detail else summary
    return detail


def _cleanup(context: PatrolContext, cleanup: dict[str, Any], outcome: StepResult) -> None:
    try:
        action = cleanup["action"]
        context.recorder.record_action("invoke", {**cleanup, "cleanup": True})
        result = context.adapter.invoke_action(action, cleanup.get("params", {}))
        if result.get("ok") is False:
            raise RuntimeError(_failure_detail(result, "failed"))
        outcome.data["cleanup"] = {"ok": True, "action": action}
    except Exception as exc:
        error = str(exc)[:320]
        outcome.data["cleanup"] = {"ok": False, "error": error}
        outcome.detail = (outcome.detail + f" · Cleanup failed: {error}").lstrip(" ·")
        outcome.ok = False


class ScriptedPatrolBrain:
    name = "scripted"

    def run(self, context: PatrolContext) -> list[StepResult]:
        results = []
        last_data: dict[str, Any] = {}
        last_signal_seq: dict[str, int] = {}
        for index, original in enumerate(context.config.brain.script_steps, start=1):
            if isinstance(context, PatrolContext) and context.cancel_event is not None and context.cancel_event.is_set():
                break
            started = monotonic()
            step_name = str(original.get("op") or original.get("kind") or "")
            step = original
            try:
                coordinator = getattr(context, "sync_coordinator", None)
                if coordinator is not None:
                    resolved = coordinator.resolve_templates(original)
                    step = dict(resolved)
                    for field_name in ("op", "kind", "action", "on_fail", "retries", "timeout_sec", "retry_delay_sec", "continue_on_error"):
                        if field_name in original:
                            step[field_name] = original[field_name]
                from_last_data = step.get("from_last_data", {})
                try:
                    step = _resolve_last_result(step, last_data)
                except ValueError as exc:
                    raise ValueError(f"step {index}: {exc}") from exc
                for control in ("op", "kind", "action", "on_fail", "retries", "timeout_sec", "retry_delay_sec", "continue_on_error"):
                    if control in original:
                        step[control] = original[control]
                op = str(step.get("op") or step.get("kind") or "")
                if op == "invoke_action":
                    op = "invoke"
                step_name = self._step_name(step, op)
                begin_step(context, step_name)
                if op == "signal" and coordinator is not None:
                    payload = step.get("payload", {})
                    if not isinstance(payload, dict):
                        raise ValueError("signal payload must be a dictionary")
                    payload = dict(payload)
                    for key, path in from_last_data.items():
                        template = path if "{" in path else f"{{last_result.{path}}}"
                        try:
                            payload[key] = _resolve_last_result(template, last_data)
                        except ValueError as exc:
                            raise ValueError(f"step {index}: {exc}") from exc
                    step["payload"] = payload
                if op == "wait_signal" and step.get("after_seq") == "auto":
                    signal = step.get("name") or step.get("signal")
                    if isinstance(signal, str):
                        step["after_seq"] = last_signal_seq.get(signal, 0)
                context.recorder.record_action(op, dict(step))
                outcome = self._run_step(context, step, op, index, step_name)
                if outcome.ok and op in _SYNC_OPS:
                    signal = outcome.data["signal"]
                    last_signal_seq[signal] = max(last_signal_seq.get(signal, 0), outcome.data["seq"])
            except Exception as exc:
                outcome = StepResult(step_name, False, 0.0, f"step {index}: {exc}")
            disconnected = getattr(context, "disconnected", False) is True
            cleanup = step.get("teardown", getattr(context.config.brain, "after_each_step", None))
            if disconnected:
                outcome.ok = False
                outcome.data["disconnected"] = True
                outcome.data.pop("diagnostic_error", None)
            elif isinstance(cleanup, dict) and cleanup:
                _cleanup(context, cleanup, outcome)
            if not outcome.ok and not disconnected and step.get("continue_on_error", False):
                outcome.data.update(continued_on_error=True, error=outcome.detail, soft_failed=True)
                meta = getattr(outcome, "meta", outcome.data)
                meta["soft_failed"] = True
                if hasattr(outcome, "soft_failed"):
                    outcome.soft_failed = True
                outcome.ok = True
                outcome.detail = f"Soft failure: {outcome.detail}"
            outcome.elapsed_sec = monotonic() - started
            results.append(outcome)
            last_data = outcome.data
            finish_step(context, outcome)
            if disconnected:
                break
        return results

    @staticmethod
    def _step_name(step: dict[str, Any], op: str) -> str:
        label = step.get("label") or step.get("step_name")
        target_keys = ("target", "id", "text")
        if op == "wait_for_panel":
            target_keys = ("panel", "target")
        target_ops = {"click_element", "wait_for_element", "assert_element_visible", "wait_for_panel"}
        name_is_target = op in target_ops and not any(key in step for key in target_keys)
        if not label and not name_is_target and op not in _SYNC_OPS:
            label = step.get("name")
        suffix = None
        if op == "invoke":
            suffix = step.get("action") or None
        elif op in {"wait_for_scene", "assert_scene"}:
            suffix = step.get("scene")
            if suffix is None:
                suffix = step.get("pattern")
        elif op in {"wait_for_element", "assert_element_visible"}:
            suffix = step.get("target") or step.get("id") or step.get("name") or step.get("text")
        elif op == "wait_for_panel":
            suffix = step.get("panel") or step.get("target") or step.get("name")
        elif op == "wait_for_state":
            suffix = step.get("path")
        elif op in _SYNC_OPS:
            suffix = step.get("name") or step.get("signal")
        return str(label or (f"{op}:{suffix}" if suffix is not None else op))

    def _run_step(
        self, context: PatrolContext, step: dict[str, Any], op: str, index: int, step_name: str
    ) -> StepResult:
        retries = int(step.get("retries", 0))
        if retries < 0:
            raise ValueError("retries must be nonnegative")
        for attempt in range(1, retries + 2):
            try:
                outcome = self._execute(context, step, op, index, step_name)
            except Exception as exc:
                outcome = StepResult(step_name, False, 0.0, str(exc))
            if getattr(context, "disconnected", False) is True:
                break
            if outcome.ok or attempt > retries or outcome.data.get("action_succeeded"):
                break
            sleep(float(step.get("retry_delay_sec", 0.2)))

        if retries:
            outcome.data["attempts"] = attempt
        if not outcome.ok and op in _ASSERTIONS and step.get("record_finding", False):
            recorder = getattr(context.blackbox, "record_finding", None)
            if callable(recorder):
                recorder(
                    Severity.P1,
                    FindingCategory.ASSERTION_FAILED,
                    step_name,
                    "scripted",
                    outcome.detail or f"Assertion failed: {step_name}",
                    screenshot_path=outcome.screenshot_path,
                )
        return outcome

    def _execute(
        self, context: PatrolContext, step: dict[str, Any], op: str, index: int, step_name: str
    ) -> StepResult:
        data: dict[str, Any] = {}
        ok = True
        detail = ""
        state: GameStateSnapshot | None = None
        save_label = None

        if op in _SYNC_OPS:
            coordinator = getattr(context, "sync_coordinator", None)
            if coordinator is None:
                return StepResult(step_name, False, 0.0, "No SyncCoordinator attached to context")
            name = step.get("name") or step.get("signal")
            if not isinstance(name, str) or not name:
                return StepResult(step_name, False, 0.0, f"{op} requires a signal name")
            role = getattr(context, "role_name", "")
            round_value = step.get("round_id")
            round_id = None if round_value is None else str(round_value)
            if op == "signal":
                event = coordinator.emit(
                    name,
                    step.get("payload", {}),
                    sender=getattr(context, "client_label", ""),
                    role=role,
                    round_id=round_id or "",
                )
            else:
                timeout = float(step.get("timeout_sec", 30.0))
                after_seq = int(step.get("after_seq", 0))
                count = step.get("count", 1)
                consume = step.get("consume", False)
                if not isinstance(consume, bool):
                    raise ValueError("consume must be a boolean")
                event = coordinator.wait(
                    name,
                    timeout_sec=timeout,
                    after_seq=after_seq,
                    round_id=round_id,
                    consume=consume,
                    count=count,
                )
                if event is None:
                    received = coordinator.received_count(name, after_seq=after_seq, round_id=round_id)
                    detail = (
                        f"Timed out waiting for signal {name!r} after {timeout:.2f}s "
                        f"(round_id={round_id!r}, received/expected={received}/{count}, role={role!r})"
                    )
                    return StepResult(step_name, False, 0.0, detail)
            data = {
                "signal": name,
                "payload": event.payload,
                "sender": event.sender,
                "role": event.role,
                "round_id": event.round_id,
                "seq": event.seq,
            }
            return StepResult(step_name, True, 0.0, data=data)
        if op == "wait_ready":
            timeout = step.get("timeout_sec")
            if timeout is None:
                timeout = context.config.runner.ready_timeout_sec
            ok = context.adapter.connect(timeout_sec=float(timeout))
            detail = "" if ok else "Adapter did not become ready"
        elif op == "get_state":
            state = _observed_state(context)
            data = state.to_dict()
        elif op == "dump_ui":
            data = {"elements": [element.to_dict() for element in context.adapter.dump_ui()]}
        elif op == "click_element":
            data = self._click_element(context, step)
        elif op in {"wait_for_scene", "assert_scene"}:
            ok, detail, state = self._check_scene(context, step, wait=op == "wait_for_scene")
        elif op in {"wait_for_element", "assert_element_visible"}:
            ok, detail, data = self._check_element(context, step, wait=op == "wait_for_element")
        elif op == "wait_for_panel":
            ok, detail, state = self._wait_for_panel(context, step)
        elif op == "wait_for_state":
            ok, detail, state, data = self._wait_for_state(context, step)
        elif op == "invoke":
            data = context.adapter.invoke_action(str(step["action"]), step.get("params", {}))
            data["action_succeeded"] = data.get("ok") is not False
        elif op == "move_keys":
            self._move_keys(context, step)
            data["action_succeeded"] = True
        elif op == "wait":
            seconds = float(step.get("seconds", step.get("duration_sec", 1.0)))
            if isinstance(context, PatrolContext) and context.config.blackbox.fail_on_disconnect:
                for _ in _poll({"timeout_sec": seconds, "poll_interval_sec": 0.5}):
                    _check_wait_connection(context)
            else:
                sleep(seconds)
        elif op == "snapshot":
            save_label = str(step.get("label") or f"snapshot_{index}")
        elif op == "restart_client_and_verify":
            result = context.verify_relogin()
            ok, detail, data = result.ok, result.detail, result.data
            data["action_succeeded"] = result.ok
        elif op not in {"assert_no_p0", "assert_no_errors"}:
            return StepResult(step_name, False, 0.0, f"Unknown scripted operation {op!r}")

        if data.get("ok") is False:
            ok = False
            detail = _failure_detail(data, detail)
        action_succeeded = data.get("action_succeeded") or (
            op in {"click_element", "invoke", "move_keys", "restart_client_and_verify"} and ok
        )
        if action_succeeded:
            data["action_succeeded"] = True
        try:
            if state is None and (op != "wait_ready" or ok):
                state = _observed_state(context)
            frame, _ = context.capture_and_check(save_label=save_label, state=state)
        except Exception as exc:
            if getattr(context, "disconnected", False) is True:
                return StepResult(step_name, False, 0.0, str(exc), data=data)
            if action_succeeded:
                return StepResult(step_name, False, 0.0, f"Post-action observation failed: {type(exc).__name__}", data={**data, "action_succeeded": True, "diagnostic_error": True})
            raise
        if op == "assert_no_p0":
            ok = all(finding.severity != Severity.P0 for finding in context.blackbox.findings())
            detail = "" if ok else "P0 finding detected"
        elif op == "assert_no_errors":
            ok, detail = self._assert_no_errors(context, step)
        screenshot = (frame.meta.get("screenshot_path") if frame is not None else None) or (
            str(data["screenshot_path"])
            if isinstance(data, dict) and data.get("screenshot_path")
            else None
        )
        if op == "snapshot" and screenshot is None:
            ok, detail = False, "No frame captured"
        return StepResult(step_name, ok, 0.0, detail, screenshot_path=screenshot, data=data)

    @staticmethod
    def _check_scene(
        context: PatrolContext, step: dict[str, Any], *, wait: bool
    ) -> tuple[bool, str, GameStateSnapshot]:
        scene, pattern = step.get("scene"), step.get("pattern")
        if scene is None and pattern is None:
            raise ValueError("A scene or pattern is required")
        regex = re.compile(pattern) if pattern is not None else None
        for _ in _poll(step) if wait else (None,):
            state = _observed_state(context)
            if (scene is not None and state.scene == scene) or (
                regex is not None and regex.search(state.scene) is not None
            ):
                return True, "", state
        expected = []
        if scene is not None:
            expected.append(repr(scene))
        if pattern is not None:
            expected.append(f"pattern {pattern!r}")
        prefix = "Timed out waiting for scene" if wait else "Expected scene"
        return False, f"{prefix} {' or '.join(expected)}; last observed {state.scene!r}", state

    @staticmethod
    def _check_element(
        context: PatrolContext, step: dict[str, Any], *, wait: bool
    ) -> tuple[bool, str, dict[str, Any]]:
        target = step.get("target") or step.get("id") or step.get("name") or step.get("text")
        if not target:
            raise ValueError("A UI element target is required")
        if wait:
            desired = step.get("state", "visible")
        else:
            desired = "visible" if step.get("visible", True) else "hidden"
        if desired not in {"visible", "hidden"}:
            raise ValueError("Element state must be 'visible' or 'hidden'")
        role = step.get("role")
        visible = desired == "visible"
        require_enabled = visible and step.get("require_enabled", False)
        for _ in _poll(step) if wait else (None,):
            _check_wait_connection(context)
            element = _find_element(
                context.adapter.dump_ui(), str(target), role=role, require_enabled=require_enabled
            )
            if (element is not None) == visible:
                return True, "", {"element": element.to_dict()} if element is not None else {}
        prefix = "Timed out waiting for" if wait else "Expected"
        role_detail = f" with role {role!r}" if role is not None else ""
        enabled_detail = " and enabled" if require_enabled else ""
        detail = f"{prefix} element {target!r}{role_detail} to be {desired}{enabled_detail}"
        return False, detail, {}

    @staticmethod
    def _wait_for_panel(
        context: PatrolContext, step: dict[str, Any]
    ) -> tuple[bool, str, GameStateSnapshot]:
        panel = step.get("panel") or step.get("target") or step.get("name")
        if not panel:
            raise ValueError("wait_for_panel requires a panel")
        open_panel = bool(step.get("open", True))
        for _ in _poll(step):
            state = _observed_state(context)
            if (panel in state.active_panels) == open_panel:
                return True, "", state
        desired = "open" if open_panel else "closed"
        detail = f"Timed out waiting for panel {panel!r} to be {desired}; "
        return False, f"{detail}last active panels: {state.active_panels!r}", state

    @staticmethod
    def _wait_for_state(
        context: PatrolContext, step: dict[str, Any]
    ) -> tuple[bool, str, GameStateSnapshot, dict[str, Any]]:
        path = step.get("path")
        if not isinstance(path, str) or not path:
            raise ValueError("wait_for_state requires a state path")
        keys = [key for key in (*_COMPARATORS, "exists", "equals") if key in step]
        if len(keys) != 1:
            raise ValueError("wait_for_state requires exactly one comparator")
        key = keys[0]
        expected = step[key]
        compare = _COMPARATORS.get("eq" if key == "equals" else key)
        if key == "exists" and not isinstance(expected, bool):
            raise ValueError("The exists comparator requires a boolean")
        for _ in _poll(step):
            state = _observed_state(context)
            actual = _state_value(state.to_dict(), path)
            data = {"path": path, "value": None if actual is _MISSING else actual}
            if compare is None:
                matches = (actual is not _MISSING) == expected
            else:
                try:
                    matches = actual is not _MISSING and compare(actual, expected)
                except TypeError:
                    matches = False
            if matches:
                return True, "", state, data
        observed = "<missing>" if actual is _MISSING else repr(actual)
        detail = f"Timed out waiting for {path!r} {key} {expected!r}; last value: {observed}"
        return False, detail, state, data

    @staticmethod
    def _assert_no_errors(context: PatrolContext, step: dict[str, Any]) -> tuple[bool, str]:
        max_severity = step.get("max_severity", "P0").strip().upper()
        threshold = Severity[max_severity]
        context.drain_logs()
        severities = _SEVERITIES[: _SEVERITIES.index(threshold) + 1]
        titles = [
            finding.title for finding in context.blackbox.findings() if finding.severity in severities
        ]
        if titles:
            detail = f"{len(titles)} finding(s) at {max_severity} or higher: {', '.join(titles)}"
            return False, detail
        return True, ""

    def _click_element(self, context: PatrolContext, step: dict[str, Any]) -> dict[str, Any]:
        target = step.get("target") or step.get("id") or step.get("name") or step.get("text")
        if not target:
            raise ValueError("click_element requires a target")
        timeout = step.get("timeout_sec")
        auto_wait = timeout is not None and float(timeout) > 0
        role = step.get("role")
        for _ in _poll(step) if auto_wait else (None,):
            _check_wait_connection(context)
            element = _find_element(context.adapter.dump_ui(), str(target), role=role)
            if element is not None:
                break
        if element is None:
            detail = f"No visible, enabled UI element matches {target!r}"
            if role is not None:
                detail += f" with role {role!r}"
            raise ValueError(f"Timed out: {detail}" if auto_wait else detail)
        if element.id:
            try:
                result = context.adapter.invoke_action("click", {"target_id": element.id})
            except NotImplementedError:
                result = {"ok": False, "detail": "Semantic clicks are unavailable"}
            if not isinstance(result, dict):
                result = {"ok": result is not False}
            if result.get("ok") is not False or element.bounds is None:
                return {**result, "action_succeeded": result.get("ok") is not False}
        if element.bounds is None:
            raise ValueError(f"UI element {target!r} has no ID or bounds")
        x, y, width, height = element.bounds
        x, y = x + width // 2, y + height // 2
        context.recorder.record_action("click", {"x": x, "y": y, "target_id": element.id})
        context.input_driver.click(x, y)
        return {"ok": True, "x": x, "y": y, "action_succeeded": True}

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
