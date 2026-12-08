"""Correlate client, server, and adapter errors into deduplicated findings."""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import time as clock_time
from hashlib import sha1
from heapq import nsmallest
from os import fstat
from pathlib import Path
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
    r"\b(?:[\w.]+(?:Error|Exception)\s*:|rpc ignored\b|deadlock\b|save failed\b)",
    re.IGNORECASE,
)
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
    normalized = _LOG_LEVEL_PREFIX.sub("", message)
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


def _line_timestamp(line: str, polled_at: float, poll_date: datetime) -> float:
    match = _TIMESTAMP.search(line)
    if match is None:
        return polled_at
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
        return polled_at


def _log_title(source: str, level: str, message: str) -> str:
    label = f"{source.capitalize()} {level.strip().lower()}"
    phrase = " ".join(message.split())
    timestamp = _TIMESTAMP.match(phrase.lstrip("["))
    if timestamp is not None:
        phrase = phrase.lstrip("[")[timestamp.end():].lstrip("] :|-")
    if match := _ERROR_PHRASE.search(phrase):
        phrase = phrase[match.start():]
    else:
        phrase = _TITLE_PREFIX.sub("", phrase).strip()
    return _truncate(f"{label}: {phrase}" if phrase else label.capitalize(), 120)


@dataclass
class _LogTail:
    path: Path
    patterns: tuple[re.Pattern[str], ...]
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
                chunk = stream.read()
                self.offset = stream.tell()
        except FileNotFoundError:
            return []

        self.identity = identity
        *lines, self.partial = (self.partial + chunk).split(b"\n")
        return [line.rstrip(b"\r").decode("utf-8", errors="replace") for line in lines]


class DualSideBlackbox:
    def __init__(
        self,
        cfg: BlackboxConfig,
        client_log_path: str | Path | None = None,
        server_log_path: str | Path | None = None,
    ) -> None:
        self.cfg = cfg
        self._tails = {
            source: _LogTail(Path(path), tuple(re.compile(pattern) for pattern in patterns))
            for source, path, patterns in (
                ("client", client_log_path, cfg.client_error_patterns),
                ("server", server_log_path, cfg.server_error_patterns),
            )
            if path
        }
        self._context: dict[str, deque[tuple[float, str]]] = {
            "client": deque(),
            "server": deque(),
        }
        self._latest_context_ts = float("-inf")
        self._findings: dict[str, Finding] = {}

    def _remember_line(self, source: str, ts: float, line: str) -> None:
        self._context[source].append((ts, _truncate(line, self.cfg.max_line_chars)))
        self._latest_context_ts = max(self._latest_context_ts, ts)

    def _prune_context(self, now: float) -> None:
        self._latest_context_ts = max(self._latest_context_ts, now)
        retention = max(self.cfg.ring_buffer_sec, self.cfg.correlation_window_sec)
        cutoff = self._latest_context_ts - retention
        for source, lines in self._context.items():
            while lines and lines[0][0] < cutoff:
                lines.popleft()
            if any(ts < cutoff for ts, _ in lines):
                self._context[source] = deque((ts, line) for ts, line in lines if ts >= cutoff)

    def poll_logs(self) -> list[LogEvent]:
        ts = time.time()
        poll_date = datetime.fromtimestamp(ts)
        batches: dict[str, list[str]] = {}
        matches: list[tuple[LogEvent, int]] = []
        for source, tail in self._tails.items():
            lines = tail.read_lines()
            batches[source] = lines
            for index, line in enumerate(lines):
                line_ts = _line_timestamp(line, ts, poll_date)
                self._remember_line(source, line_ts, line)
                if any(pattern.search(line) for pattern in tail.patterns):
                    matches.append((LogEvent(line_ts, source, "ERROR", line, raw_line=line), index))

        limit = max(0, self.cfg.max_context_lines)
        for event, index in matches:
            lines = batches[event.source]
            contexts: dict[str, list[str]] = {}
            if len(lines) > limit:
                start = max(0, min(index - limit // 2, len(lines) - limit))
                contexts[f"{event.source}_context"] = lines[start:start + limit]
            self._record_event(event, **contexts)
        self._prune_context(ts)
        return [event for event, _ in matches]

    def ingest_event(self, event: LogEvent) -> Finding | None:
        source = event.source.strip().lower()
        if source in self._context:
            self._remember_line(source, event.ts, event.raw_line or event.message)
            self._prune_context(event.ts)
        return self._record_event(event)

    def _record_event(
        self,
        event: LogEvent,
        *,
        client_context: list[str] | None = None,
        server_context: list[str] | None = None,
    ) -> Finding | None:
        severity = _EVENT_SEVERITY.get(event.level.strip().upper())
        if severity is None:
            return None
        source = event.source.strip().lower()
        category = (
            FindingCategory.SERVER_ERROR if source == "server" else FindingCategory.CLIENT_ERROR
        )
        message = event.message or event.raw_line or event.stack or ""
        return self.record_finding(
            severity,
            category,
            _log_title(source, event.level, message),
            source,
            message,
            ts=event.ts,
            meta={"stack": event.stack} if event.stack else None,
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

    def recent_context(
        self, source: str, center_ts: float, window_sec: float | None = None
    ) -> list[str]:
        window = self.cfg.correlation_window_sec if window_sec is None else window_sec
        limit = self.cfg.max_context_lines
        if limit <= 0:
            return []
        candidates = (
            (abs(ts - center_ts), -index, line)
            for index, (ts, line) in enumerate(self._context.get(source.strip().lower(), ()))
            if abs(ts - center_ts) <= window
        )
        lines = nsmallest(limit, candidates)
        lines.sort(key=lambda item: -item[1])
        return [line for _, _, line in lines]

    def findings(self) -> list[Finding]:
        return sorted(
            self._findings.values(),
            key=lambda finding: (_SEVERITY_ORDER[finding.severity], finding.first_seen_ts),
        )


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
        deadline = time.monotonic() + timeout_sec
        stage = "restart"
        try:
            restart_info = runner.restart_client()
            if capturer is not None and isinstance(restart_info, dict):
                client_pid = restart_info.get("client_pid")
                if client_pid is not None:
                    rebind_target = getattr(capturer, "rebind_target", None)
                    if callable(rebind_target):
                        rebind_target(client_pid)
                    else:
                        capturer.target_pid = client_pid
                        capturer.hwnd = None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False, "Relogin timed out after client restart"
            stage = "reconnect"
            if not adapter.connect(remaining):
                return False, "Adapter could not reconnect after client restart"
            try:
                pattern = re.compile(expected_scene_pattern) if expected_scene_pattern else None
            except (re.error, OverflowError, RecursionError) as exc:
                return False, f"Invalid expected relogin scene pattern {expected_scene_pattern!r}: {exc}"
            stage = "reload or relogin"
            reload_or_relogin = getattr(adapter, "reload_or_relogin", None)
            if callable(reload_or_relogin):
                try:
                    reload_result = reload_or_relogin()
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
            while True:
                scene = adapter.get_state().scene
                if scene.strip():
                    if pattern is None or pattern.search(scene):
                        return True, f"Relogin succeeded in scene {scene}"
                    last_nonempty_scene = scene
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(0.2, remaining))
        except Exception as exc:
            return False, f"Relogin {stage} failed: {exc}"
        if last_nonempty_scene:
            return False, (
                f"Relogin scene {last_nonempty_scene!r} did not match expected pattern "
                f"{expected_scene_pattern!r}"
            )
        return False, "Adapter returned an empty scene after relogin"
