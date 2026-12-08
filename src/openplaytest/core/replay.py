"""Replay the actions recorded in a reproduction trace."""

from __future__ import annotations

import json
import math
import os
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from openplaytest.core.input import (
    DryRunInputDriver,
    _InputDriver,
    _key_name,
    _release_keys,
    build_input_driver,
)

_MAX_TRACE_BYTES = 16 * 1024 * 1024
_MAX_TRACE_LINE_BYTES = 64 * 1024
_MAX_TRACE_ACTIONS = 50_000
_MAX_RESULT_EVENTS = 1000
_MAX_RESULT_ERRORS = 100

_STEP_OPS = {"move_keys", "press_key", "click", "move_mouse", "wait", "invoke"}


@dataclass
class ReplayResult:
    source_path: str
    total_actions: int
    executed: int
    skipped: int
    errors: list[str]
    elapsed_sec: float
    dry_run: bool
    events: list[dict[str, Any]]
    omitted_events: int = 0
    omitted_errors: int = 0

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "ok": self.ok}


def resolve_repro_path(target: str | Path) -> Path:
    path = Path(target)
    if path.is_file():
        return path
    if path.is_dir():
        direct = path / "repro.jsonl"
        if direct.is_file():
            return direct
        newest = max(
            (candidate for candidate in path.rglob("repro.jsonl") if candidate.is_file()),
            key=lambda candidate: (candidate.stat().st_mtime_ns, candidate),
            default=None,
        )
        if newest is not None:
            return newest
    raise FileNotFoundError(f"No reproduction trace found at {path}")


def _numeric_timestamp(value: Any) -> bool:
    return (type(value) is int and value.bit_length() <= 1023) or (
        type(value) is float and math.isfinite(value)
    )


def load_repro_actions(target: str | Path) -> tuple[list[dict[str, Any]], Path]:
    path = resolve_repro_path(target)
    actions: list[dict[str, Any]] = []
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size > _MAX_TRACE_BYTES:
            raise ValueError(f"{path}: trace exceeds {_MAX_TRACE_BYTES} bytes")
        bytes_read = 0
        lines = iter(lambda: stream.readline(_MAX_TRACE_LINE_BYTES + 1), b"")
        for line_number, line in enumerate(lines, 1):
            bytes_read += len(line)
            if bytes_read > _MAX_TRACE_BYTES:
                raise ValueError(f"{path}: trace exceeds {_MAX_TRACE_BYTES} bytes")
            if len(line) > _MAX_TRACE_LINE_BYTES:
                raise ValueError(f"{path}: line {line_number} exceeds {_MAX_TRACE_LINE_BYTES} bytes")
            if not line.strip():
                continue
            try:
                action = json.loads(line.decode("utf-8"))
            except (ValueError, RecursionError) as exc:
                raise ValueError(f"{path}: line {line_number}: {exc}") from exc
            if not isinstance(action, dict):
                raise ValueError(f"{path}: line {line_number}: expected a JSON object")
            if len(actions) >= _MAX_TRACE_ACTIONS:
                raise ValueError(f"{path}: trace exceeds {_MAX_TRACE_ACTIONS} actions")
            actions.append(action)
    if all(_numeric_timestamp(action.get("ts")) for action in actions):
        actions.sort(key=lambda action: action["ts"])
    return actions, path


def _hold_builtin_keys(
    driver: _InputDriver, keys: list[str], seconds: float, *, dry_run: bool
) -> None:
    # Built-in drivers expose key_tap and chunk playback, which uses 30 Hz intervals.
    held = []
    try:
        for key in dict.fromkeys(_key_name(key) for key in keys):
            driver._emit("key_down", key=key)
            held.append(key)
        if not dry_run:
            driver._sleep(seconds)
    finally:
        _release_keys(held, lambda key: driver._emit("key_up", key=key))


def replay_repro_trace(
    target: str | Path,
    *,
    input_driver: Any | None = None,
    adapter: Any | None = None,
    input_backend: str = "dry_run",
    display: str = ":99",
    speed: float = 1.0,
    max_delay_sec: float = 2.0,
    max_key_hold_sec: float = 5.0,
    dry_run: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> ReplayResult:
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("speed must be finite and positive")
    if not math.isfinite(max_delay_sec) or max_delay_sec < 0:
        raise ValueError("max_delay_sec must be finite and nonnegative")
    if not math.isfinite(max_key_hold_sec) or max_key_hold_sec < 0:
        raise ValueError("max_key_hold_sec must be finite and nonnegative")

    started = time.perf_counter()
    actions, source = load_repro_actions(target)
    if dry_run:
        if input_driver is None:
            input_driver = DryRunInputDriver()
        elif not issubclass(type(input_driver), DryRunInputDriver):
            input_driver = None
    elif input_driver is None:
        input_driver = build_input_driver(backend=input_backend, display=display)

    def key_duration(value: Any) -> float:
        seconds = float(value)
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Key hold duration must be finite and nonnegative")
        # A recording driver observes the source hold duration.
        hold_speed = 1.0 if isinstance(input_driver, DryRunInputDriver) else speed
        return min(max_key_hold_sec, seconds / hold_speed)

    def dispatch(action_type: str, payload: dict[str, Any], event: dict[str, Any]) -> bool:
        if action_type in ("press_key", "key_press"):
            key = payload.get("key", "")
            duration = key_duration(payload.get("duration", payload.get("seconds", 0.1)))
            if not isinstance(key, str) or not _key_name(key):
                raise ValueError("Expected a key")
            if input_driver is None:
                return True
            if dry_run or (
                isinstance(input_driver, _InputDriver) and not hasattr(input_driver, "press_key")
            ):
                _hold_builtin_keys(input_driver, [key], duration, dry_run=dry_run)
            else:
                input_driver.press_key(key, duration)
        elif action_type in ("hold_keys", "move_keys"):
            keys = payload.get("keys", [])
            if not isinstance(keys, list) or any(
                not isinstance(key, str) or not _key_name(key) for key in keys
            ):
                raise ValueError("Expected a list of keys")
            seconds = key_duration(payload.get("seconds", payload.get("duration", 0.2)))
            if input_driver is None:
                return True
            if dry_run or (
                isinstance(input_driver, _InputDriver) and not hasattr(input_driver, "hold_keys")
            ):
                _hold_builtin_keys(input_driver, keys, seconds, dry_run=dry_run)
            else:
                input_driver.hold_keys(keys, seconds)
        elif action_type == "click":
            x, y = int(payload.get("x", 0)), int(payload.get("y", 0))
            button = str(payload.get("button", "left"))
            if input_driver is not None:
                input_driver.click(x, y, button)
            elif button.lower() not in {"left", "middle", "right"}:
                raise ValueError(f"Unknown mouse button: {button}")
        elif action_type == "move_mouse":
            dx = int(payload.get("dx", payload.get("x", 0)))
            dy = int(payload.get("dy", payload.get("y", 0)))
            if input_driver is not None:
                input_driver.move_mouse(dx, dy)
        elif action_type == "wait":
            seconds = float(payload.get("seconds", 0.0))
            if not math.isfinite(seconds) or seconds < 0:
                raise ValueError("Wait duration must be finite and nonnegative")
            if not dry_run:
                sleep_fn(min(max_delay_sec, seconds / speed))
        elif action_type in ("invoke", "invoke_action"):
            if dry_run:
                return True
            if adapter is None:
                event["note"] = "no adapter connected"
                return False
            adapter.invoke_action(str(payload.get("action", "")), payload.get("params") or {})
        elif action_type in ("script_step", "step"):
            op = payload.get("op")
            return isinstance(op, str) and op in _STEP_OPS and dispatch(op, payload, event)
        else:
            return False
        return True

    result = ReplayResult(str(source), len(actions), 0, 0, [], 0.0, dry_run, [])
    previous_ts = None
    for index, action in enumerate(actions):
        raw_type = action.get("type", "")
        action_type = raw_type if isinstance(raw_type, str) else ""
        event = {"index": index, "type": action_type}
        ts = action.get("ts")
        try:
            if not isinstance(raw_type, str):
                raise ValueError("Expected an action type string")
            if not dry_run and _numeric_timestamp(ts) and _numeric_timestamp(previous_ts):
                delay = min(max_delay_sec, max(0.0, (ts - previous_ts) / speed))
                if delay > 0:
                    sleep_fn(delay)
            payload = action.get("payload", {})
            if not isinstance(payload, dict):
                raise ValueError("Expected an action payload object")
            if dispatch(action_type, payload, event):
                result.executed += 1
                event["status"] = "executed"
            else:
                result.skipped += 1
                event["status"] = "skipped"
        except Exception as exc:
            error = f"Action {index} ({action_type[:128]}): {exc}"
            error = error[:1024]
            if len(result.errors) < _MAX_RESULT_ERRORS:
                result.errors.append(error)
            else:
                result.omitted_errors += 1
            event.update(status="error", error=error)
        if len(result.events) < _MAX_RESULT_EVENTS:
            event["type"] = action_type[:128]
            result.events.append(event)
        else:
            result.omitted_events += 1
        previous_ts = ts

    result.elapsed_sec = time.perf_counter() - started
    return result
