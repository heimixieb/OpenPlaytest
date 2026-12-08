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
    seq: int = 0
    round_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SyncCoordinator:
    def __init__(self) -> None:
        self.started_mono = time.monotonic()
        self._condition = threading.Condition()
        self._signals: dict[str, list[SyncEvent]] = {}
        self._history: list[SyncEvent] = []
        self._consumed: set[int] = set()

    def emit(
        self,
        name: str,
        payload: dict[str, Any] | None = None,
        *,
        sender: str = "",
        role: str = "",
        round_id: str = "",
    ) -> SyncEvent:
        with self._condition:
            event = SyncEvent(
                name=name,
                payload=deepcopy(payload) if payload is not None else {},
                sender=sender,
                role=role,
                ts=time.time(),
                elapsed_sec=time.monotonic() - self.started_mono,
                seq=len(self._history) + 1,
                round_id=round_id,
            )
            self._signals.setdefault(name, []).append(event)
            self._history.append(event)
            self._condition.notify_all()
            return deepcopy(event)

    def wait(
        self,
        name: str,
        timeout_sec: float = 30.0,
        *,
        after_seq: int = 0,
        round_id: str | None = None,
        consume: bool = False,
        count: int = 1,
    ) -> SyncEvent | None:
        events = self.wait_many(
            name, timeout_sec, after_seq=after_seq, round_id=round_id, consume=consume, count=count
        )
        return events[-1] if events is not None else None

    def wait_many(
        self,
        name: str,
        timeout_sec: float = 30.0,
        *,
        after_seq: int = 0,
        round_id: str | None = None,
        consume: bool = False,
        count: int = 1,
    ) -> list[SyncEvent] | None:
        """Return matches in sequence order. Consuming waits drain the oldest matches first."""
        if not math.isfinite(timeout_sec) or timeout_sec < 0:
            raise ValueError("timeout_sec must be finite and nonnegative")
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError("count must be an integer >= 1")

        def ready() -> list[SyncEvent] | None:
            matches = self._matching_events(name, after_seq, round_id)
            if len(matches) < count:
                return None
            return matches[:count] if consume else matches[-count:]

        with self._condition:
            matches = self._condition.wait_for(ready, timeout=timeout_sec)
            if matches is not None and consume:
                self._consumed.update(event.seq for event in matches)
            return deepcopy(matches)

    def received_count(
        self,
        name: str,
        *,
        after_seq: int = 0,
        round_id: str | None = None,
        include_consumed: bool = False,
    ) -> int:
        with self._condition:
            return len(self._matching_events(name, after_seq, round_id, include_consumed))

    def _matching_events(
        self, name: str, after_seq: int, round_id: str | None, include_consumed: bool = False
    ) -> list[SyncEvent]:
        return [
            event
            for event in self._signals.get(name, ())
            if event.seq > after_seq
            and (round_id is None or event.round_id == round_id)
            and (include_consumed or event.seq not in self._consumed)
        ]

    def get(self, name: str) -> SyncEvent | None:
        with self._condition:
            events = self._signals.get(name)
            return deepcopy(events[-1]) if events else None

    def events(self) -> list[dict[str, Any]]:
        with self._condition:
            return [event.to_dict() for event in self._history]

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
        events = self._signals.get(match[1])
        if not events:
            return _MISSING
        value: Any = events[-1].payload
        for part in match[2].split("."):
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
