"""Correlate client, server, and adapter errors into deduplicated findings."""

from __future__ import annotations

import math
import re
import time
from bisect import bisect_left
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import time as clock_time
from hashlib import sha1
from heapq import nsmallest
from inspect import Parameter, signature
from os import fstat
from pathlib import Path
from time import monotonic as _system_monotonic
from typing import Any

from openplaytest.config import BlackboxConfig
from openplaytest.core.log_matcher import LogMatcher
from openplaytest.core.log_matcher import compile_patterns as _compile_patterns
from openplaytest.types import (
    DisplayRunner,
    Finding,
    FindingCategory,
    GameAdapter,
    LogEvent,
    Severity,
)

_TIMESTAMP = re.compile(
    r"\b(?:\d{4}[-/]\d{2}[-/]\d{2}[T ]+)?\d{2}:\d{2}:\d{2}"
    r"(?:[.,]\d+)?(?:\s?(?:Z\b|[+-]\d{2}:?\d{2}\b))?",
    re.IGNORECASE,
)
_HEX_ADDRESS = re.compile(r"\b0x[0-9a-f]+\b", re.IGNORECASE)
_UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
)
_LONG_HEX = re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{16,}(?![0-9a-fA-F])", re.IGNORECASE)
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?!\w)")
_LOG_LEVELS = r"CRITICAL|FATAL|PANIC|ERROR|WARNING|WARN|INFO|DEBUG|TRACE"
_LOG_LEVEL_PREFIX = re.compile(
    rf"^\s*(?:\[(?:{_LOG_LEVELS})\][ \t]*:?\s*|(?:{_LOG_LEVELS})\s*:\s*)+",
    re.IGNORECASE,
)
_TITLE_PREFIX = re.compile(
    rf"^(?:\[(?:{_LOG_LEVELS})\]|(?:{_LOG_LEVELS})\b)[\s:|-]*", re.IGNORECASE
)
_ERROR_PHRASE = re.compile(
    r"(?<![\w.])[\w.]*(?:Error|Exception)[ \t]*:|\b(?:rpc ignored|deadlock|save failed)\b",
    re.IGNORECASE,
)
_TAIL_LEVEL = re.compile(
    rf"^\s*(?:\[(?P<bracketed>{_LOG_LEVELS})\]|(?P<plain>{_LOG_LEVELS})\b)",
    re.IGNORECASE,
)
_MAX_MATCH_CHARS = 4096
_MAX_CONTEXT_ENTRIES = 4096
_MAX_CLOCK_SKEW_SEC = 300.0
_RESOURCE_PATH = re.compile(r"""(?i)(\b(?:path|file|asset)=)(?:"[^"]*"|'[^']*'|[^\s,;]+)""")
_TRACEBACK = "Traceback (most recent call last):"
_TRACE_PREFIX = re.compile(rf"^(?:\[(?:{_LOG_LEVELS})\]|(?:{_LOG_LEVELS})[|:])[ \t]?")
_FRAME = re.compile(r'File "([^"\n]+)"(?:, line (\d+))?(?:, in ([^\r\n]+))?')
_EXCEPTION = re.compile(r"^(?:[\w.]+\.)?[A-Z]\w*(?:Error|Exception|Interrupt|Exit|Warning|Iteration|Fault|Failure)\b|^(?:Error|Exception|SystemExit)\b")
_TRUNCATED = "... [truncated]"
_SEVERITY_ORDER = {severity: index for index, severity in enumerate(Severity)}
_EVENT_SEVERITY = {
    "FATAL": Severity.P0,
    "PANIC": Severity.P0,
    "CRITICAL": Severity.P0,
    "ERROR": Severity.P1,
    "WARN": Severity.P2,
    "WARNING": Severity.P2,
}


def normalize_fingerprint(source: str, category: FindingCategory, message: str) -> str:
    normalized = _LOG_LEVEL_PREFIX.sub("", message[:_MAX_MATCH_CHARS])
    normalized = _TIMESTAMP.sub("<time>", normalized)
    normalized = _HEX_ADDRESS.sub("<hex>", normalized)
    normalized = _UUID.sub("<uuid>", normalized)
    normalized = _LONG_HEX.sub("<hex>", normalized)
    normalized = " ".join(_NUMBER.sub("<num>", normalized).split())
    fingerprint_source = (
        "client" if source == "adapter" and category == FindingCategory.CLIENT_ERROR else source
    )
    value = "\0".join((fingerprint_source, category.value, normalized))
    return sha1(value.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def _truncate(text: str, limit: int) -> str:
    limit = max(0, limit)
    if len(text) <= limit:
        return text
    return text[:max(0, limit - len(_TRUNCATED))] + _TRUNCATED[:limit]


def _sample(text: str, limit: int) -> str:
    if "\n" not in text or len(text) <= limit:
        return _truncate(text, limit)
    if limit <= len(_TRUNCATED) + 4:
        return text[-limit:] if limit > 0 else ""
    marker = f"\n{_TRUNCATED}\n"
    room = limit - len(marker)
    head = min(len(text.partition("\n")[0]), room // 4)
    tail = text[-(room - head):]
    if _TRACEBACK in text:
        # Start on a complete frame, avoiding half a file name or function.
        complete = re.search(r'(?m)^[ \t]*File "', tail)
        if complete:
            tail = tail[complete.start():]
    return text[:head] + marker + tail


def _trace_body(line: str) -> str:
    """Drop log envelopes without swallowing Python's source-line indentation."""
    stripped = line.lstrip("[")
    if stamp := _TIMESTAMP.match(stripped):
        line = stripped[stamp.end():].lstrip("]:|-").removeprefix(" ")
    return _TRACE_PREFIX.sub("", line, count=1)


def _stack_signature(message: str, stack: str) -> str:
    """Include the last Python frame, without normalizing its line number away."""
    frames = _FRAME.findall(stack or message)
    if not frames:
        return ""
    path, line, func = frames[-1]
    if not (line or func):
        return ""
    for text in (message, stack):
        for raw in reversed(text.splitlines()):
            body = _trace_body(raw).strip()
            if match := _EXCEPTION.match(body):
                return f"{match[0]}|{path.replace(chr(92), '/')}|L{line}|{func.strip()}"
    return ""


def _line_timestamp(line: str, polled_at: float, poll_date: datetime) -> float | None:
    match = _TIMESTAMP.search(line)
    if match is None:
        return None
    value = re.sub(r"\s+(?=[Zz+-])", "", match[0]).replace("z", "Z").replace("Z", "+00:00")
    try:
        if len(value) >= 19 and value[4] in "-/":
            return datetime.fromisoformat(value.replace("/", "-")).timestamp()
        time_of_day = clock_time.fromisoformat(value)
        candidates = (
            datetime.combine(poll_date.date() + timedelta(days=day), time_of_day).timestamp()
            for day in (-1, 0, 1)
        )
        return min(candidates, key=lambda candidate: abs(candidate - polled_at))
    except (ValueError, OverflowError, OSError):
        return None


def _tail_level(line: str, default: str) -> str:
    header = line.lstrip()
    timestamp = _TIMESTAMP.match(header.lstrip("["))
    if timestamp is not None:
        header = header.lstrip("[")[timestamp.end():].lstrip("] :|-")
    match = _TAIL_LEVEL.match(header)
    return (match["bracketed"] or match["plain"]).upper() if match else default


def _match_indices(patterns: tuple[str, ...], lines: list[str], *, timeout: float = 1.0) -> set[int]:
    matcher = LogMatcher()
    try:
        return set(matcher.match(lines, patterns, timeout=timeout))
    finally:
        matcher.close()


def _log_title(source: str, level: str, message: str) -> str:
    label = f"{source.capitalize()} {level.strip().lower()}"
    phrase = " ".join(message[:_MAX_MATCH_CHARS].split())
    timestamp = _TIMESTAMP.match(phrase.lstrip("["))
    if timestamp is not None:
        phrase = phrase.lstrip("[")[timestamp.end():].lstrip("] :|-")
    phrase = _TITLE_PREFIX.sub("", phrase).strip()
    if match := _ERROR_PHRASE.search(phrase):
        phrase = phrase[match.start():]
    return _truncate(f"{label}: {phrase}" if phrase else label.capitalize(), 120)


class _ContextIndex:
    """Search nearest timestamp buckets once per source instead of rescanning a burst."""

    def __init__(self, history: list[tuple[float, str]], batch: list[tuple[float, str]]) -> None:
        self.entries = history + batch
        self.offset = len(history)
        self.buckets: dict[float, list[int]] = {}
        for index, (ts, _) in enumerate(self.entries):
            self.buckets.setdefault(ts, []).append(index)
        self.times = sorted(self.buckets)

    def select(self, ts: float, anchor: int | None, window: float, limit: int) -> list[str]:
        if limit <= 0 or not self.times:
            return []
        pivot = None if anchor is None else self.offset + anchor
        right = bisect_left(self.times, ts)
        left = right - 1
        ranked = []
        while len(ranked) < limit:
            before = ts - self.times[left] if left >= 0 else math.inf
            after = self.times[right] - ts if right < len(self.times) else math.inf
            delta = min(before, after)
            if delta > window or not math.isfinite(delta):
                break
            # Include both sides of a tie before applying the stable line-order tie-break.
            nearby = []
            if before == delta:
                nearby.append(self.times[left])
                left -= 1
            if after == delta:
                nearby.append(self.times[right])
                right += 1
            for stamp in nearby:
                indices = self.buckets[stamp]
                if pivot is None:
                    ranked.extend((delta, -i, i) for i in indices[-limit:])
                else:
                    middle = bisect_left(indices, pivot)
                    ranked.extend(
                        (delta, abs(i - pivot), i)
                        for i in indices[max(0, middle - limit):middle + limit]
                    )
        chosen = sorted(i for _, _, i in sorted(ranked)[:limit])
        return [self.entries[i][1] for i in chosen]


@dataclass
class _LogTail:
    path: Path
    patterns: tuple[str, ...]
    max_bytes_per_poll: int = 4 * 1024 * 1024
    max_partial_bytes: int = 64 * 1024
    max_lines_per_poll: int = 4096
    offset: int = 0
    identity: tuple[int, int] | None = None
    partial: bytes = b""
    rotated: bool = False
    unread: int = 0
    boundary: bytes = b""

    def mark_start(self) -> None:
        """For append-mode logs, remember the end before the runner starts."""
        try:
            with self.path.open("rb") as stream:
                stat = fstat(stream.fileno())
                self.identity = (stat.st_dev, stat.st_ino)
                self.offset = stat.st_size
                stream.seek(max(0, self.offset - 256))
                self.boundary = stream.read(256)
        except FileNotFoundError:
            pass

    def read_lines(self, *, final: bool = False) -> list[str]:
        self.rotated = False
        try:
            with self.path.open("rb") as stream:
                stat = fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                self.rotated = identity != self.identity or stat.st_size < self.offset
                if self.boundary and not self.rotated:
                    stream.seek(self.offset - len(self.boundary))
                    self.rotated = stream.read(len(self.boundary)) != self.boundary
                self.boundary = b""
                if self.rotated:
                    self.offset = 0
                    self.partial = b""
                stream.seek(self.offset)
                chunk = stream.read(self.max_bytes_per_poll)
        except FileNotFoundError:
            return []

        self.identity = identity
        parts = chunk.split(b"\n", self.max_lines_per_poll)
        *lines, remainder = parts
        if len(lines) == self.max_lines_per_poll:
            self.offset += len(chunk) - len(remainder)
            remainder = b""
        else:
            self.offset += len(chunk)
        if lines:
            lines[0] = self.partial + lines[0][:self.max_partial_bytes - len(self.partial)]
            self.partial = b""
        self.partial += remainder[:self.max_partial_bytes - len(self.partial)]
        self.unread = max(0, stat.st_size - self.offset)
        if final and not self.unread and self.partial:
            lines.append(self.partial)
            self.partial = b""
        return [
            line[:_MAX_MATCH_CHARS * 4].rstrip(b"\r").decode("utf-8", errors="replace")
            [:_MAX_MATCH_CHARS]
            for line in lines
        ]


@dataclass
class _Trace:
    event: LogEvent
    matched: bool
    lines: deque[str]

    def finish(self) -> LogEvent | None:
        if not self.matched:
            return None
        self.event.message = "\n".join([self.event.message, *self.lines])
        self.event.stack = self.event.message
        return self.event


@dataclass(slots=True)
class _Unpaired:
    channel: str
    first: float
    last: float
    count: int


class DualSideBlackbox:
    def __init__(
        self,
        cfg: BlackboxConfig,
        client_log_path: str | Path | None = None,
        server_log_path: str | Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.matcher = LogMatcher()
        self._ignore = {
            "client": _compile_patterns(cfg.client_ignore_patterns),
            "server": _compile_patterns(cfg.server_ignore_patterns),
        }
        self._disconnect = _compile_patterns(cfg.server_disconnect_patterns)
        self.disconnected = False
        self.ignored = {"client": 0, "server": 0}
        self.dropped_events = 0
        self._reported_drops = 0
        self.unread_bytes = 0
        self._last_seq: dict[str, int] = {}
        self._pending: dict[str, _Trace] = {}
        self._paired: dict[str, deque[_Unpaired]] = {}
        self.step_name = ""
        self._tails = {
            source: _LogTail(Path(path), _compile_patterns(patterns))
            for source, path, patterns in (
                ("client", client_log_path, cfg.client_error_patterns),
                ("server", server_log_path, cfg.server_error_patterns),
            )
            if path
        }
        self._context: dict[str, deque[tuple[float, float, str]]] = {
            source: deque(maxlen=min(_MAX_CONTEXT_ENTRIES, max(0, cfg.max_context_lines) * 8))
            for source in ("client", "server")
        }
        default = getattr(cfg, "default_log_level", getattr(cfg, "default_severity", "ERROR"))
        default = str(getattr(default, "value", default)).strip().upper()
        self._default_log_level = {"P0": "FATAL", "P1": "ERROR", "P2": "WARN"}.get(default, default)
        self._findings: dict[str, Finding] = {}

    def _remember_line(self, source: str, now: float, ts: float, line: str) -> None:
        self._context[source].append((now, ts, _truncate(line, self.cfg.max_line_chars)))

    def _prune_context(self, now: float) -> None:
        retention = max(self.cfg.ring_buffer_sec, self.cfg.correlation_window_sec)
        cutoff = now - retention
        for lines in self._context.values():
            while lines and lines[0][0] < cutoff:
                lines.popleft()

    def close(self) -> None:
        self.matcher.close()

    def mark_start(self) -> None:
        for tail in self._tails.values():
            tail.mark_start()

    def observe_dropped_count(self, count: Any) -> None:
        if type(count) is int and count >= 0:
            self._reported_drops = max(self._reported_drops, count)

    @property
    def missing_events(self) -> int:
        # The same lost records can be reported by both a sequence gap and a counter.
        return max(self._reported_drops, self.dropped_events)

    def _flush_trace(self, source: str) -> LogEvent | None:
        trace = self._pending.pop(source, None)
        return trace.finish() if trace else None

    def _consume_line(
        self, source: str, line: str, ts: float, flags: int
    ) -> list[LogEvent]:
        """Assemble Python tracebacks across polls, keeping the header and a bounded tail."""
        level = _tail_level(line, self._default_log_level)
        if source == "server" and flags & 4:
            self.disconnected = True
        hit = bool(flags & 1)
        ignored = bool(flags & 2) and _EVENT_SEVERITY.get(level) != Severity.P0
        if ignored:
            if hit:
                self.ignored[source] += 1
            hit = False
        header = _TRACEBACK in line
        trace = self._pending.get(source)
        ready = []
        if trace:
            body = _trace_body(line)
            end = _EXCEPTION.match(body) or (
                not body.startswith((" ", "\t")) and re.match(r"^[\w.]+:\s", body)
            )
            if not header and (end or not body or body.startswith((" ", "\t", "File ", "^", "[Previous line"))):
                trace.lines.append(line)
                trace.matched |= hit
                if _EVENT_SEVERITY.get(level) == Severity.P0:
                    trace.event.level = level
                elif end and _EVENT_SEVERITY.get(trace.event.level) != Severity.P0:
                    if ignored:
                        trace.matched = False
                    elif trace.event.level not in _EVENT_SEVERITY:
                        trace.event.level = self._default_log_level
                if end and (event := self._flush_trace(source)):
                    ready.append(event)
                return ready
            if event := self._flush_trace(source):
                ready.append(event)
        if header:
            self._pending[source] = _Trace(
                LogEvent(ts, source, level, line, raw_line=line), hit, deque(maxlen=48)
            )
        elif hit:
            ready.append(LogEvent(ts, source, level, line, raw_line=line))
        return ready

    def finish_logs(self) -> None:
        """Catch up bounded batches at shutdown, including an unterminated last line."""
        for _ in range(8):
            self.poll_logs(final=True)
            self.unread_bytes = sum(tail.unread for tail in self._tails.values())
            if not self.unread_bytes:
                break

    def poll_logs(self, *, final: bool = False) -> list[LogEvent]:
        ts = time.time()
        now = time.monotonic()
        self._prune_context(now)
        poll_date = datetime.fromtimestamp(ts)
        history = {
            source: [(line_ts, line) for _, line_ts, line in entries]
            for source, entries in self._context.items()
        }
        batches: dict[str, list[tuple[float, str]]] = {}
        matches: list[tuple[LogEvent, bool, int]] = []
        for source, tail in self._tails.items():
            lines = tail.read_lines(final=final)
            if tail.rotated and (pending := self._flush_trace(source)):
                matches.append((pending, False, 0))
            flags = self.matcher.match(
                lines, tail.patterns, self._ignore[source], self._disconnect if source == "server" else ()
            )
            batch = batches[source] = []
            for index, line in enumerate(lines):
                line_ts = _line_timestamp(line, ts, poll_date)
                event_ts = ts if line_ts is None else line_ts
                batch.append((event_ts, line))
                self._remember_line(source, now, event_ts, line)
                for event in self._consume_line(source, line, event_ts, flags.get(index, 0)):
                    matches.append((event, line_ts is not None, index))
            if final and not tail.unread and (pending := self._flush_trace(source)):
                matches.append((pending, False, max(0, len(lines) - 1)))

        if not matches:
            return []
        indexes = {
            source: _ContextIndex(history[source], batches.get(source, []))
            for source in self._context
        }
        for event, has_timestamp, index in matches:
            contexts = {
                f"{source}_context": lookup.select(
                    event.ts, index if not has_timestamp and source == event.source else None,
                    self.cfg.correlation_window_sec, self.cfg.max_context_lines,
                )
                for source, lookup in indexes.items()
            }
            self._record_event(event, **contexts, observed_at=ts)
        return [event for event, _, _ in matches]

    def ingest_events(self, events: list[LogEvent]) -> list[Finding | None]:
        """Batch filters for plugin events. Sequence diagnostics precede noise suppression."""
        sides = ["server" if e.source.strip().lower() == "server" else "client" for e in events]
        ignored = set()
        for side, patterns in self._ignore.items():
            if not patterns:
                continue
            indices = [i for i, value in enumerate(sides) if value == side]
            hits = self.matcher.match([events[i].message[:_MAX_MATCH_CHARS] for i in indices], patterns)
            ignored.update(indices[i] for i in hits)
        results = []
        for i, event in enumerate(events):
            source = event.source.strip().lower()
            lost = event.dropped_before
            if event.seq is not None:
                last = self._last_seq.get(source)
                if last is not None and event.seq > last + 1:
                    lost = max(lost, event.seq - last - 1)
                self._last_seq[source] = event.seq
            self.dropped_events += lost
            if source in self._context:
                now = time.monotonic()
                self._prune_context(now)
                self._remember_line(
                    source, now, event.ts, (event.raw_line or event.message)[:_MAX_MATCH_CHARS]
                )
            if i in ignored and _EVENT_SEVERITY.get(event.level.strip().upper()) != Severity.P0:
                self.ignored[sides[i]] += event.count
                results.append(None)
            else:
                results.append(self._record_event(event, observed_at=time.time(), channel="adapter"))
        return results

    def ingest_event(self, event: LogEvent) -> Finding | None:
        return self.ingest_events([event])[0]

    def _record_event(
        self,
        event: LogEvent,
        *,
        client_context: list[str] | None = None,
        server_context: list[str] | None = None,
        observed_at: float | None = None,
        channel: str = "log",
    ) -> Finding | None:
        severity = _EVENT_SEVERITY.get(event.level.strip().upper())
        if severity is None:
            return None
        source = event.source.strip().lower()
        category = (
            FindingCategory.SERVER_ERROR if source == "server" else FindingCategory.CLIENT_ERROR
        )
        message = event.message or event.raw_line or event.stack or ""
        stack = event.stack[-32768:]
        signature = _stack_signature(message[-32768:], stack)
        meta: dict[str, Any] = {"stack": _sample(stack, 8192)} if stack else {}
        if signature:
            meta["stack_signature"] = signature
        if stack and "\n" not in message and message not in stack:
            message = stack.rstrip() + "\n" + message
        elif stack and message in stack:
            message = stack
        if observed_at is not None and abs(event.ts - observed_at) > _MAX_CLOCK_SKEW_SEC:
            meta["clock_skew_sec"] = event.ts - observed_at
        return self.record_finding(
            severity,
            category,
            _log_title(source, event.level, message.rstrip().split("\n")[-1] if signature else message),
            source,
            message,
            ts=event.ts,
            meta=meta,
            client_context=client_context,
            server_context=server_context,
            signature=signature, channel=channel, count=event.count, first_ts=event.first_ts,
            event_samples=event.samples,
        )

    def _unmatched_count(self, key: str, channel: str, first: float, last: float, count: int) -> int:
        """Pair only observations whose entire time range fits in the correlation window."""
        window = self.cfg.cross_source_window_sec
        if not window or last - first > window:
            return count
        pending = self._paired.setdefault(key, deque(maxlen=128))
        for other in pending:
            if other.channel == channel or max(last, other.last) - min(first, other.first) > window:
                continue
            paired = min(count, other.count)
            count -= paired
            other.count -= paired
            if not count:
                break
        while pending and not pending[0].count:
            pending.popleft()
        if count:
            # Compact dense bursts without expanding a plugin count into individual records.
            if pending and pending[-1].count and pending[-1].channel == channel:
                tail = pending[-1]
                start, end = min(first, tail.first), max(last, tail.last)
                if end - start <= window / 32:
                    tail.first, tail.last = start, end
                    tail.count += count
                    return count
            pending.append(_Unpaired(channel, first, last, count))
        return count

    def record_finding(
        self,
        severity: Severity,
        category: FindingCategory,
        title: str,
        source: str,
        message: str,
        ts: float | None = None,
        screenshot_path: str | None = None,
        replay_path: str | None = None,
        repro_actions: list[dict[str, Any]] | None = None,
        meta: dict[str, Any] | None = None,
        *,
        client_context: list[str] | None = None,
        server_context: list[str] | None = None,
        signature: str = "",
        channel: str = "",
        count: int = 1,
        first_ts: float | None = None,
        event_samples: tuple[str, ...] = (),
    ) -> Finding:
        seen_ts = time.time() if ts is None else ts
        key = signature or message
        if not signature and channel and self.cfg.normalize_resource_paths:
            key = _RESOURCE_PATH.sub(r"\1<path>", key[:_MAX_MATCH_CHARS])
        fingerprint = normalize_fingerprint(source, category, key)
        first = min(first_ts, seen_ts) if first_ts is not None else seen_ts
        increment = count
        if signature and channel:
            increment = self._unmatched_count(fingerprint, channel, first, seen_ts, count)
        limit = max(0, self.cfg.max_context_lines)
        if client_context is None:
            client_context = self.recent_context("client", seen_ts)
        else:
            client_context = [_truncate(line, self.cfg.max_line_chars) for line in client_context[:limit]]
        if server_context is None:
            server_context = self.recent_context("server", seen_ts)
        else:
            server_context = [_truncate(line, self.cfg.max_line_chars) for line in server_context[:limit]]
        finding = self._findings.get(fingerprint)
        if finding is None:
            finding = Finding(fingerprint, severity, category, title, source, first, seen_ts, count=count)
            finding.sample_message = _sample(message, self.cfg.max_sample_message_chars)
            if self.step_name:
                finding.meta["step"] = self.step_name
            self._findings[fingerprint] = finding
        else:
            finding.count += increment
            finding.first_seen_ts = min(finding.first_seen_ts, first)
            finding.last_seen_ts = max(finding.last_seen_ts, seen_ts)
            if _SEVERITY_ORDER[severity] < _SEVERITY_ORDER[finding.severity]:
                finding.severity = severity
                finding.title = title
                finding.sample_message = _sample(message, self.cfg.max_sample_message_chars)

        if channel:
            sources = finding.meta.setdefault("sources", [])
            name = f"{source}_log" if channel == "log" else channel
            if name not in sources:
                sources.append(name)
            if increment != count:
                finding.meta["paired_events"] = finding.meta.get("paired_events", 0) + count - increment
            if event_samples or signature or (self.cfg.normalize_resource_paths and key != message):
                samples = finding.meta.setdefault("samples", [])
                for example in (message, *event_samples):
                    if len(samples) >= 3:
                        break
                    sample = _sample(example, self.cfg.max_sample_message_chars)
                    if sample not in samples:
                        samples.append(sample)
        if seen_ts == finding.last_seen_ts:
            finding.client_context = client_context or finding.client_context
            finding.server_context = server_context or finding.server_context
        if screenshot_path is not None:
            finding.screenshot_path = screenshot_path
        if replay_path is not None:
            finding.replay_path = replay_path
        if repro_actions is not None:
            finding.repro_actions = list(repro_actions)
        if meta is not None:
            finding.meta.update(meta)
        return finding

    def _select_context(
        self,
        center_ts: float,
        history: list[tuple[float, str]],
        batch: list[tuple[float, str]],
        anchor: int | None,
        window_sec: float | None = None,
    ) -> list[str]:
        window = self.cfg.correlation_window_sec if window_sec is None else window_sec
        limit = self.cfg.max_context_lines
        if limit <= 0:
            return []

        entries = history + batch
        anchor_index = len(history) + anchor if anchor is not None else None
        candidates = (
            (
                abs(ts - center_ts),
                abs(index - anchor_index) if anchor_index is not None else -index,
                index,
                line,
            )
            for index, (ts, line) in enumerate(entries)
            if abs(ts - center_ts) <= window
        )
        selected = nsmallest(limit, candidates)
        selected.sort(key=lambda item: item[2])
        return [line for _, _, _, line in selected]

    def recent_context(
        self, source: str, center_ts: float, window_sec: float | None = None
    ) -> list[str]:
        self._prune_context(time.monotonic())
        history = [(ts, line) for _, ts, line in self._context.get(source.strip().lower(), ())]
        return self._select_context(center_ts, history, [], None, window_sec)

    def findings(self) -> list[Finding]:
        return sorted(
            self._findings.values(),
            key=lambda finding: (_SEVERITY_ORDER[finding.severity], finding.first_seen_ts),
        )


def _call_with_remaining(
    method: Any, remaining: Callable[[], float], *, timeout_names: tuple[str, ...]
) -> Any:
    try:
        parameters = signature(method).parameters
    except (TypeError, ValueError):
        parameters = {}
    for name in timeout_names:
        parameter = parameters.get(name)
        if parameter is not None and parameter.kind in (
            Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY
        ):
            return method(**{name: remaining()})
    return method()


class Watchdog:
    @staticmethod
    def check_liveness(
        runner: DisplayRunner, adapter: GameAdapter | None = None
    ) -> tuple[bool, str]:
        try:
            if not runner.is_alive():
                return False, "Client process is not running"
            if adapter is not None:
                adapter.get_state()
        except Exception as exc:
            return False, f"Liveness check failed: {exc}"
        return True, "Client is alive"

    @staticmethod
    def verify_relogin(
        runner: DisplayRunner,
        adapter: GameAdapter,
        timeout_sec: float = 15.0,
        expected_scene_pattern: str = "",
        capturer: Any = None,
    ) -> tuple[bool, str]:
        if not math.isfinite(timeout_sec) or timeout_sec <= 0:
            return False, "Relogin timeout must be finite and positive"
        last_sample = time.monotonic()
        sampled_at = _system_monotonic()
        deadline = last_sample + timeout_sec
        stage = "scene pattern"
        adapter_timeout_names = ("timeout_sec", "timeout", "timeout_seconds")

        def estimated_now() -> float:
            return last_sample + (_system_monotonic() - sampled_at)

        def read_clock() -> float:
            nonlocal last_sample, sampled_at
            try:
                last_sample = time.monotonic()
            except StopIteration:
                # A finite injected clock can run out of samples.
                return estimated_now()
            sampled_at = _system_monotonic()
            return last_sample

        def remaining(*, sample: bool = True) -> float:
            now = read_clock() if sample else estimated_now()
            seconds = deadline - now
            if seconds <= 0:
                raise TimeoutError("Relogin deadline expired")
            return seconds

        try:
            if expected_scene_pattern:
                if not _compile_patterns((expected_scene_pattern,)):
                    return False, "Invalid expected relogin scene pattern"
            stage = "restart"
            remaining(sample=False)
            restart_info = _call_with_remaining(
                runner.restart_client, remaining, timeout_names=("timeout_sec",)
            )
            if capturer is not None and isinstance(restart_info, dict):
                client_pid = restart_info.get("client_pid")
                if client_pid is not None:
                    rebind_target = getattr(capturer, "rebind_target", None)
                    if callable(rebind_target):
                        rebind_target(client_pid)
                    else:
                        capturer.target_pid = client_pid
                        capturer.hwnd = None
            stage = "reconnect"
            connected = adapter.connect(remaining())
            if not connected:
                return False, "Adapter could not reconnect after client restart"
            stage = "reload or relogin"
            remaining(sample=False)
            reload_or_relogin = getattr(adapter, "reload_or_relogin", None)
            if callable(reload_or_relogin):
                try:
                    reload_result = _call_with_remaining(
                        reload_or_relogin, remaining, timeout_names=adapter_timeout_names
                    )
                except NotImplementedError:
                    pass
                else:
                    if isinstance(reload_result, dict) and reload_result.get("ok") is False:
                        error = (
                            reload_result.get("error") or reload_result.get("detail") or "unknown error"
                        )
                        return False, f"Relogin reload_or_relogin failed: {error}"
            stage = "state check"
            last_nonempty_scene = ""
            while estimated_now() < deadline:
                scene = _call_with_remaining(
                    adapter.get_state, remaining, timeout_names=adapter_timeout_names
                ).scene
                matched = False
                if scene.strip():
                    last_nonempty_scene = scene
                    budget = deadline - estimated_now()
                    matched = not expected_scene_pattern or (
                        budget > 0 and bool(_match_indices(
                            (expected_scene_pattern,), [scene[:_MAX_MATCH_CHARS]], timeout=budget
                        ))
                    )
                now = read_clock()
                if matched and now <= deadline:
                    return True, f"Relogin succeeded in scene {scene}"
                if now >= deadline:
                    break
                time.sleep(min(0.2, deadline - now))
        except Exception as exc:
            return False, f"Relogin {stage} failed: {exc}"
        if last_nonempty_scene and expected_scene_pattern:
            return False, (
                f"Relogin deadline expired while verifying scene {last_nonempty_scene!r} "
                f"against {expected_scene_pattern!r}"
            )
        return False, "Relogin deadline expired while waiting for a scene"
