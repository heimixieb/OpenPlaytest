"""Coordinate named signals between concurrent playtest clients."""

from __future__ import annotations

import math
import re
import threading
import time
from bisect import bisect_right
from collections import deque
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
    def __init__(self, max_history: int = 4096, max_per_signal: int = 256) -> None:
        if any(isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
               for limit in (max_history, max_per_signal)):
            raise ValueError("history limits must be positive integers")
        self.max_history = max_history
        self.max_per_signal = max_per_signal
        self.started_mono = time.monotonic()
        self._condition = threading.Condition()
        self._signals: dict[str, list[SyncEvent]] = {}
        self._history: deque[SyncEvent] = deque()
        self._consumed: set[int] = set()
        self._seq = 0
        self._local = threading.local()

    def emit(
        self,
        name: str,
        payload: dict[str, Any] | None = None,
        *,
        sender: str = "",
        role: str = "",
        round_id: str = "",
    ) -> SyncEvent:
        payload_snapshot = deepcopy(payload) if payload is not None else {}
        with self._condition:
            self._seq += 1
            event = SyncEvent(
                name=name,
                payload=payload_snapshot,
                sender=sender,
                role=role,
                ts=time.time(),
                elapsed_sec=time.monotonic() - self.started_mono,
                seq=self._seq,
                round_id=round_id,
            )
            signal = self._signals.setdefault(name, [])
            signal.append(event)
            if len(signal) > self.max_per_signal:
                expired = signal.pop(0)
                self._consumed.discard(expired.seq)
            self._history.append(event)
            while len(self._history) > self.max_history:
                expired = self._history.popleft()
                retained = self._signals.get(expired.name)
                if retained and retained[0].seq == expired.seq:
                    retained.pop(0)
                    if not retained:
                        del self._signals[expired.name]
                self._consumed.discard(expired.seq)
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
        if matches is not None:
            snapshots = getattr(self._local, "matched", None)
            if snapshots is None:
                snapshots = {}
                self._local.matched = snapshots
            snapshots[name] = matches[-1]
            # Keep thread-local matched snapshots bounded as well.
            while len(snapshots) > self.max_history:
                del snapshots[next(iter(snapshots))]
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
        events = self._signals.get(name, [])
        start = bisect_right(events, after_seq, key=lambda event: event.seq)
        return [
            event
            for event in events[start:]
            if (round_id is None or event.round_id == round_id)
            and (include_consumed or event.seq not in self._consumed)
        ]

    def get(
        self, name: str, *, round_id: str | None = None, seq: int | None = None
    ) -> SyncEvent | None:
        with self._condition:
            event = next((event for event in reversed(self._signals.get(name, ()))
                          if (round_id is None or event.round_id == round_id)
                          and (seq is None or event.seq == seq)), None)
        return deepcopy(event)

    def events(self) -> list[dict[str, Any]]:
        with self._condition:
            events = list(self._history)
        return [event.to_dict() for event in events]

    def resolve_templates(
        self,
        value: Any,
        event: SyncEvent | None = None,
        *,
        matched_event: SyncEvent | None = None,
        round_id: str | None = None,
        seq: int | None = None,
    ) -> Any:
        """Resolve from an explicit event, selected round/sequence, or this thread's wait."""
        selected = matched_event if matched_event is not None else event
        names: set[str] = set()

        def collect(item: Any) -> None:
            if isinstance(item, dict):
                for child in item.values():
                    collect(child)
            elif isinstance(item, list):
                for child in item:
                    collect(child)
            elif isinstance(item, str):
                names.update(match[1] for match in _SIGNAL_TEMPLATE.finditer(item))

        collect(value)
        snapshots: dict[str, SyncEvent] = {}
        pinned = getattr(self._local, "matched", {})
        with self._condition:
            for name in names:
                if selected is not None and selected.name == name:
                    snapshots[name] = selected
                elif round_id is None and seq is None and name in pinned:
                    snapshots[name] = pinned[name]
                else:
                    candidate = next((item for item in reversed(self._signals.get(name, ()))
                                      if (round_id is None or item.round_id == round_id)
                                      and (seq is None or item.seq == seq)), None)
                    if candidate is not None:
                        snapshots[name] = candidate
        return self._resolve_templates(value, snapshots)

    def _resolve_templates(self, value: Any, snapshots: dict[str, SyncEvent]) -> Any:
        if isinstance(value, dict):
            return {key: self._resolve_templates(item, snapshots) for key, item in value.items()}
        if isinstance(value, list):
            return [self._resolve_templates(item, snapshots) for item in value]
        if not isinstance(value, str):
            return value

        whole = _SIGNAL_TEMPLATE.fullmatch(value)
        if whole is not None:
            resolved = self._payload_value(whole, snapshots)
            return value if resolved is _MISSING else deepcopy(resolved)

        def substitute(match: re.Match[str]) -> str:
            resolved = self._payload_value(match, snapshots)
            return match[0] if resolved is _MISSING else str(resolved)

        return _SIGNAL_TEMPLATE.sub(substitute, value)

    def _payload_value(self, match: re.Match[str], snapshots: dict[str, SyncEvent]) -> Any:
        event = snapshots.get(match[1])
        if event is None:
            return _MISSING
        value: Any = event.payload
        for part in match[2].split("."):
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif isinstance(value, (list, tuple)) and part.isascii() and part.isdecimal():
                if len(part) > 9:
                    return _MISSING
                try:
                    index = int(part)
                except (ValueError, OverflowError):
                    return _MISSING
                if index >= len(value):
                    return _MISSING
                value = value[index]
            else:
                return _MISSING
        return value
