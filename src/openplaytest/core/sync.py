"""Coordinate named signals between concurrent playtest clients."""

from __future__ import annotations

import math
import re
import threading
import time
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any

_SIGNAL_TEMPLATE = re.compile(r"\{signals\.([^{}.]+)\.([^{}]+)\}")
_MISSING = object()


@dataclass
class SyncEvent:
    name: str
    payload: dict[str, Any]
    sender: str
    role: str
    ts: float
    elapsed_sec: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SyncCoordinator:
    def __init__(self) -> None:
        self.started_mono = time.monotonic()
        self._condition = threading.Condition()
        self._signals: dict[str, SyncEvent] = {}
        self._history: list[SyncEvent] = []

    def emit(
        self,
        name: str,
        payload: dict[str, Any] | None = None,
        *,
        sender: str = "",
        role: str = "",
    ) -> SyncEvent:
        with self._condition:
            event = SyncEvent(
                name=name,
                payload=deepcopy(payload) if payload is not None else {},
                sender=sender,
                role=role,
                ts=time.time(),
                elapsed_sec=time.monotonic() - self.started_mono,
            )
            self._signals[name] = event
            self._history.append(event)
            self._condition.notify_all()
            return deepcopy(event)

    def wait(self, name: str, timeout_sec: float = 30.0) -> SyncEvent | None:
        if not math.isfinite(timeout_sec) or timeout_sec < 0:
            raise ValueError("timeout_sec must be finite and nonnegative")
        with self._condition:
            if self._condition.wait_for(lambda: name in self._signals, timeout=timeout_sec):
                return deepcopy(self._signals[name])
            return None

    def get(self, name: str) -> SyncEvent | None:
        with self._condition:
            return deepcopy(self._signals.get(name))

    def events(self) -> list[dict[str, Any]]:
        with self._condition:
            return [event.to_dict() for event in sorted(self._history, key=lambda event: event.ts)]

    def resolve_templates(self, value: Any) -> Any:
        with self._condition:
            return self._resolve_templates(value)

    def _resolve_templates(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: self._resolve_templates(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._resolve_templates(item) for item in value]
        if not isinstance(value, str):
            return value

        whole = _SIGNAL_TEMPLATE.fullmatch(value)
        if whole is not None:
            resolved = self._payload_value(whole)
            return value if resolved is _MISSING else deepcopy(resolved)

        def substitute(match: re.Match[str]) -> str:
            resolved = self._payload_value(match)
            return match[0] if resolved is _MISSING else str(resolved)

        return _SIGNAL_TEMPLATE.sub(substitute, value)

    def _payload_value(self, match: re.Match[str]) -> Any:
        event = self._signals.get(match[1])
        if event is None:
            return _MISSING
        value: Any = event.payload
        for part in match[2].split("."):
            if not isinstance(value, dict) or part not in value:
                return _MISSING
            value = value[part]
        return value
