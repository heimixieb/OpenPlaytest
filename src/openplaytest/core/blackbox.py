"""Correlate client, server, and adapter errors into deduplicated findings."""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import time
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
_MAX_REGEX_CHARS = 1024
_MAX_TAIL_PATTERNS = 64
_REGEX_TIMEOUT_SEC = 1.0
_REGEX_WORKER = """
import json
import re
import sys

patterns, lines = json.load(sys.stdin)
compiled = [re.compile(pattern) for pattern in patterns]
for index, line in enumerate(lines):
    if any(pattern.search(line) for pattern in compiled):
        print(index, flush=True)
"""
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


def _compile_patterns(patterns: Any) -> tuple[str, ...]:
    valid = []
    for index, pattern in enumerate(patterns):
        if index >= _MAX_TAIL_PATTERNS:
            break
        if not isinstance(pattern, str) or len(pattern) > _MAX_REGEX_CHARS:
            continue
        try:
            re.compile(pattern)
        except (ValueError, OverflowError, RecursionError, re.error):
            continue
        valid.append(pattern)
    return tuple(valid)


def _match_indices(
    patterns: tuple[str, ...], lines: list[str], *, timeout: float = _REGEX_TIMEOUT_SEC
) -> set[int]:
    if not patterns or not lines:
        return set()
    # The standard regex engine has no per-match timeout. Isolate configured
    # patterns in a process that subprocess.run can kill and reap on timeout.
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", _REGEX_WORKER],
            input=json.dumps((patterns, lines)).encode("ascii"),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=min(timeout, _REGEX_TIMEOUT_SEC),
        )
        output = completed.stdout
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b""
    except (OSError, subprocess.SubprocessError):
        return set()
    # A timeout may interrupt the last write. Keep only complete results.
    return {
        int(index) for raw in output.split(b"\n")[:-1]
        if (index := raw.rstrip(b"\r")).isdigit()
    }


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

    def read_lines(self) -> list[str]:
        try:
            with self.path.open("rb") as stream:
                stat = fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                if identity != self.identity or stat.st_size < self.offset:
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
        self.partial = (self.partial + remainder[:self.max_partial_bytes - len(self.partial)])
        return [
            line[:_MAX_MATCH_CHARS * 4].rstrip(b"\r").decode("utf-8", errors="replace")
            [:_MAX_MATCH_CHARS]
            for line in lines
        ]


class DualSideBlackbox:
    def __init__(
        self,
        cfg: BlackboxConfig,
        client_log_path: str | Path | None = None,
        server_log_path: str | Path | None = None,
    ) -> None:
        self.cfg = cfg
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

    def poll_logs(self) -> list[LogEvent]:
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
            lines = tail.read_lines()
            hit_indices = _match_indices(tail.patterns, lines)
            batch = batches[source] = []
            for index, line in enumerate(lines):
                line_ts = _line_timestamp(line, ts, poll_date)
                event_ts = ts if line_ts is None else line_ts
                batch.append((event_ts, line))
                self._remember_line(source, now, event_ts, line)
                if index in hit_indices:
                    level = _tail_level(line, self._default_log_level)
                    event = LogEvent(event_ts, source, level, line, raw_line=line)
                    matches.append((event, line_ts is not None, index))

        for event, has_timestamp, index in matches:
            contexts = {
                f"{source}_context": self._select_context(
                    event.ts,
                    history[source],
                    batches.get(source, []),
                    index if not has_timestamp and source == event.source else None,
                )
                for source in self._context
            }
            self._record_event(event, **contexts, observed_at=ts)
        return [event for event, _, _ in matches]

    def ingest_event(self, event: LogEvent) -> Finding | None:
        source = event.source.strip().lower()
        if source in self._context:
            now = time.monotonic()
            self._prune_context(now)
            self._remember_line(
                source, now, event.ts, (event.raw_line or event.message)[:_MAX_MATCH_CHARS]
            )
        return self._record_event(event, observed_at=time.time())

    def _record_event(
        self,
        event: LogEvent,
        *,
        client_context: list[str] | None = None,
        server_context: list[str] | None = None,
        observed_at: float | None = None,
    ) -> Finding | None:
        severity = _EVENT_SEVERITY.get(event.level.strip().upper())
        if severity is None:
            return None
        source = event.source.strip().lower()
        category = (
            FindingCategory.SERVER_ERROR if source == "server" else FindingCategory.CLIENT_ERROR
        )
        message = event.message or event.raw_line or event.stack or ""
        meta = {"stack": event.stack} if event.stack else {}
        if observed_at is not None and abs(event.ts - observed_at) > _MAX_CLOCK_SKEW_SEC:
            meta["clock_skew_sec"] = event.ts - observed_at
        return self.record_finding(
            severity,
            category,
            _log_title(source, event.level, message),
            source,
            message,
            ts=event.ts,
            meta=meta,
            client_context=client_context,
            server_context=server_context,
        )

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
    ) -> Finding:
        seen_ts = time.time() if ts is None else ts
        fingerprint = normalize_fingerprint(source, category, message)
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
            finding = Finding(fingerprint, severity, category, title, source, seen_ts, seen_ts)
            finding.sample_message = _truncate(message, self.cfg.max_sample_message_chars)
            self._findings[fingerprint] = finding
        else:
            finding.count += 1
            finding.first_seen_ts = min(finding.first_seen_ts, seen_ts)
            finding.last_seen_ts = max(finding.last_seen_ts, seen_ts)
            if _SEVERITY_ORDER[severity] < _SEVERITY_ORDER[finding.severity]:
                finding.severity = severity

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
