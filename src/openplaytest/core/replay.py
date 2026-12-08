"""Replay the actions recorded in a reproduction trace."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from openplaytest.core.input import _InputDriver, _key_name, build_input_driver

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
    return type(value) in (int, float)


def load_repro_actions(target: str | Path) -> tuple[list[dict[str, Any]], Path]:
    path = resolve_repro_path(target)
    actions: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                action = json.loads(line)
            except ValueError as exc:
                raise ValueError(f"{path}: line {line_number}: {exc}") from exc
            if not isinstance(action, dict):
                raise ValueError(f"{path}: line {line_number}: expected a JSON object")
            actions.append(action)
    if all(_numeric_timestamp(action.get("ts")) for action in actions):
        actions.sort(key=lambda action: action["ts"])
    return actions, path


def _hold_builtin_keys(
    driver: _InputDriver, keys: list[str], seconds: float, dry_run: bool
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
        for key in reversed(held):
            driver._emit("key_up", key=key)


def replay_repro_trace(
    target: str | Path,
    *,
    input_driver: Any | None = None,
    adapter: Any | None = None,
    input_backend: str = "dry_run",
    display: str = ":99",
    speed: float = 1.0,
    max_delay_sec: float = 2.0,
    dry_run: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> ReplayResult:
    if not speed > 0:
        raise ValueError("speed must be positive")
    if not max_delay_sec >= 0:
        raise ValueError("max_delay_sec must be nonnegative")

    started = time.perf_counter()
    actions, source = load_repro_actions(target)
    if input_driver is None:
        input_driver = build_input_driver(
            backend="dry_run" if dry_run else input_backend, display=display
        )

    def dispatch(action_type: str, payload: dict[str, Any], event: dict[str, Any]) -> bool:
        if action_type in ("press_key", "key_press"):
            key = str(payload.get("key", ""))
            duration = float(payload.get("duration", 0.1))
            if isinstance(input_driver, _InputDriver) and not hasattr(input_driver, "press_key"):
                _hold_builtin_keys(input_driver, [key], duration, dry_run)
            else:
                input_driver.press_key(key, duration)
        elif action_type in ("hold_keys", "move_keys"):
            keys = [str(key) for key in payload.get("keys", [])]
            seconds = float(payload.get("seconds", payload.get("duration", 0.2)))
            if isinstance(input_driver, _InputDriver) and not hasattr(input_driver, "hold_keys"):
                _hold_builtin_keys(input_driver, keys, seconds, dry_run)
            else:
                input_driver.hold_keys(keys, seconds)
        elif action_type == "click":
            input_driver.click(
                int(payload.get("x", 0)), int(payload.get("y", 0)),
                str(payload.get("button", "left")),
            )
        elif action_type == "move_mouse":
            input_driver.move_mouse(
                int(payload.get("dx", payload.get("x", 0))),
                int(payload.get("dy", payload.get("y", 0))),
            )
        elif action_type == "wait":
            if not dry_run:
                sleep_fn(min(max_delay_sec, max(0.0, float(payload.get("seconds", 0.0)) / speed)))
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
        action_type = str(action.get("type", ""))
        event = {"index": index, "type": action_type}
        ts = action.get("ts")
        try:
            if not dry_run and _numeric_timestamp(ts) and _numeric_timestamp(previous_ts):
                delay = min(max_delay_sec, max(0.0, (ts - previous_ts) / speed))
                if delay > 0:
                    sleep_fn(delay)
            if dispatch(action_type, action.get("payload", {}), event):
                result.executed += 1
                event["status"] = "executed"
            else:
                result.skipped += 1
                event["status"] = "skipped"
        except Exception as exc:
            error = f"Action {index} ({action_type}): {exc}"
            result.errors.append(error)
            event.update(status="error", error=error)
        result.events.append(event)
        previous_ts = ts

    result.elapsed_sec = time.perf_counter() - started
    return result
