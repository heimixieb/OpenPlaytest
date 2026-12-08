"""Detect stuck play, visual glitches, performance regressions, and invariant violations."""

from __future__ import annotations

import operator
from collections import Counter
from copy import deepcopy
from dataclasses import fields
from hashlib import sha256
from math import dist
from time import monotonic
from typing import Any

from openplaytest.config import InvariantRule, SentinelConfig
from openplaytest.core.blackbox import normalize_fingerprint
from openplaytest.types import (
    Finding,
    FindingCategory,
    FrameSample,
    GameStateSnapshot,
    Severity,
    UIElement,
)


def _uniform_frame_kind(frame: FrameSample) -> str | None:
    red, green, blue = frame.mean_rgb
    mean = (red + green + blue) / 3
    if mean < 12:
        return "Solid black frame"
    if mean > 245:
        return "Solid white frame"
    if abs(red - green) < 10 and abs(green - blue) < 10 and 60 <= red <= 210:
        return "Blank gray panel"
    if red > 200 and green < 40 and blue > 200:
        return "Missing-texture magenta frame"
    return None


def _glyph_node(nodes: list[UIElement]) -> UIElement | None:
    for node in nodes:
        if any(glyph in node.text or glyph in node.name for glyph in ("□", "\ufffd")):
            return node
        if match := _glyph_node(node.children):
            return match
    return None


_STATE_FIELDS = frozenset(field.name for field in fields(GameStateSnapshot))
_COMPARISONS = {
    "gte": operator.ge,
    "lte": operator.le,
    "gt": operator.gt,
    "lt": operator.lt,
    "eq": operator.eq,
    "ne": operator.ne,
    "lte_field": operator.le,
    "gte_field": operator.ge,
}
_RELOGIN_OP = "unchanged_across_relogin"


def _resolve_state_field(state: GameStateSnapshot, path: str) -> tuple[bool, Any]:
    root, *parts = path.split(".")
    if root not in _STATE_FIELDS:
        return False, None

    value: Any = getattr(state, root)
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, (list, tuple)) and part.isascii() and part.isdecimal():
            try:
                value = value[int(part)]
            except (IndexError, ValueError):
                return False, None
        else:
            return False, None
    return True, value


class InvariantSentinel:
    def __init__(self, cfg: SentinelConfig) -> None:
        self._rules = [
            rule if isinstance(rule, InvariantRule) else InvariantRule(**rule)
            for rule in cfg.invariants
        ]
        self._reported: set[int] = set()
        self.rule_status: dict[str, str] = {}
        self.unevaluable_rules: dict[str, str] = {}
        self._relogin_baseline: dict[int, Any] = {}

    def observe(self, state: GameStateSnapshot) -> list[Finding]:
        findings: list[Finding] = []
        for index, rule in enumerate(self._rules):
            if rule.op == _RELOGIN_OP or index in self._reported:
                continue
            found, actual = _resolve_state_field(state, rule.field)
            if not found:
                self._unevaluable(rule, f"Missing field: {rule.field}")
                continue

            expected = rule.value
            expected_field = ""
            if rule.op in {"lte_field", "gte_field"}:
                expected_field = rule.other_field
                found, expected = _resolve_state_field(state, expected_field)
                if not found:
                    self._unevaluable(rule, f"Missing comparison field: {expected_field}")
                    continue

            try:
                holds = _COMPARISONS[rule.op](actual, expected)
            except TypeError as exc:
                self._unevaluable(rule, f"Comparison failed: {exc}")
                continue
            self.rule_status[rule.name] = "passed" if holds else "violated"
            if not holds:
                expected_label = f"{expected_field}={expected!r}" if expected_field else repr(expected)
                message = f"{rule.field}={actual!r}, expected {rule.op} {expected_label}"
                findings.append(self._violation(index, rule, state.ts, message))
        return findings

    def _unevaluable(self, rule: InvariantRule, reason: str) -> None:
        self.rule_status[rule.name] = "unevaluable"
        self.unevaluable_rules.setdefault(rule.name, reason)

    def capture_relogin_baseline(self, state: GameStateSnapshot | None) -> None:
        self._relogin_baseline.clear()
        if state is None:
            return
        for index, rule in enumerate(self._rules):
            if rule.op == _RELOGIN_OP:
                found, value = _resolve_state_field(state, rule.field)
                if found:
                    self._relogin_baseline[index] = deepcopy(value)
                else:
                    self._unevaluable(rule, f"Missing baseline field: {rule.field}")

    def verify_relogin_invariants(self, state: GameStateSnapshot | None) -> list[Finding]:
        if state is None:
            return []

        baseline = self._relogin_baseline
        self._relogin_baseline = {}
        findings: list[Finding] = []
        for index, previous in baseline.items():
            if index in self._reported:
                continue
            rule = self._rules[index]
            found, current = _resolve_state_field(state, rule.field)
            if not found:
                self._unevaluable(rule, f"Missing relogin field: {rule.field}")
                continue
            self.rule_status[rule.name] = "passed" if current == previous else "violated"
            if current != previous:
                current_label = repr(current) if found else "<missing>"
                message = f"{rule.field} before relogin: {previous!r}, after: {current_label}"
                findings.append(self._violation(index, rule, state.ts, message))
        return findings

    def _violation(self, index: int, rule: InvariantRule, ts: float, message: str) -> Finding:
        identity = repr((index, rule.name, rule.field, rule.op)).encode("utf-8")
        finding = Finding(
            fingerprint=sha256(identity).hexdigest(),
            severity=Severity(rule.severity),
            category=FindingCategory.INVARIANT_VIOLATION,
            title=f"Invariant violated: {rule.name}",
            source="sentinel",
            first_seen_ts=ts,
            last_seen_ts=ts,
            sample_message=message,
        )
        self._reported.add(index)
        return finding


class SentinelEngine:
    def __init__(self, cfg: SentinelConfig) -> None:
        self.cfg = cfg
        self._invariants = InvariantSentinel(cfg)
        self._first_ts: float | None = None
        self._fps_series: list[dict[str, float]] = []
        self._memory_series: list[dict[str, float]] = []
        self._frame_count = 0
        self._fps_count = 0
        self._fps_total = 0.0
        self._fps_min: float | None = None
        self._fps_max: float | None = None
        self._memory_baseline: float | None = None
        self._memory_peak: float | None = None
        self._frame_anchor: tuple[str, float] | None = None
        self._position_anchor: tuple[tuple[float, float, float], float] | None = None
        self._stuck_reported = False
        self._last_frame_ts: float | None = None
        self._last_position_ts: float | None = None
        self.max_gap_sec = getattr(cfg, "max_gap_sec", max(5.0, cfg.stuck_seconds * 0.5))
        self._capture_failures = 0
        self._triggered: Counter[str] = Counter()

    def observe(
        self,
        frame: FrameSample | None = None,
        state: GameStateSnapshot | None = None,
        active_input: bool = False,
    ) -> list[Finding]:
        findings: list[Finding] = []
        if frame is not None:
            self._frame_count += 1
            if frame.meta.get("capture_failed"):
                self._capture_failures += 1

        if self.cfg.enable_stuck:
            self._observe_stuck(frame, state, active_input, findings)
        if self.cfg.enable_visual_glitch:
            self._observe_visual(frame, state, findings)
        if state is not None:
            self._observe_perf(state, findings)
            findings.extend(self._invariants.observe(state))
        return findings

    def capture_relogin_baseline(self, state: GameStateSnapshot | None) -> None:
        self._invariants.capture_relogin_baseline(state)

    def verify_relogin_invariants(self, state: GameStateSnapshot | None) -> list[Finding]:
        return self._invariants.verify_relogin_invariants(state)

    def _observe_stuck(
        self,
        frame: FrameSample | None,
        state: GameStateSnapshot | None,
        active_input: bool,
        findings: list[Finding],
    ) -> None:
        capture_failed = frame is not None and bool(frame.meta.get("capture_failed"))
        if capture_failed or not active_input:
            self._frame_anchor = None
            self._position_anchor = None
            self._last_frame_ts = None
            self._last_position_ts = None
            self._stuck_reported = False
            return

        durations: list[tuple[float, float, str]] = []
        if frame is None:
            if self._frame_anchor is not None:
                self._stuck_reported = False
            self._frame_anchor = None
            self._last_frame_ts = None
        else:
            frame_ts = getattr(frame, "ts", None)
            if frame_ts is None:
                frame_ts = monotonic()
            if self._last_frame_ts is not None and not (
                0 <= frame_ts - self._last_frame_ts <= self.max_gap_sec
            ):
                self._frame_anchor = None
                self._stuck_reported = False
            self._last_frame_ts = frame_ts
            if self._frame_anchor is None or self._frame_anchor[0] != frame.phash:
                self._frame_anchor = (frame.phash, frame_ts)
            durations.append((frame_ts - self._frame_anchor[1], frame_ts, "Frame hash"))
        if state is None:
            if self._position_anchor is not None:
                self._stuck_reported = False
            self._position_anchor = None
            self._last_position_ts = None
        else:
            state_ts = getattr(state, "ts", None)
            if state_ts is None:
                state_ts = monotonic()
            if self._last_position_ts is not None and not (
                0 <= state_ts - self._last_position_ts <= self.max_gap_sec
            ):
                self._position_anchor = None
                self._stuck_reported = False
            self._last_position_ts = state_ts
            if state.position is None:
                self._position_anchor = None
            else:
                if (
                    self._position_anchor is None
                    or dist(state.position, self._position_anchor[0]) >= 0.05
                ):
                    self._position_anchor = (state.position, state_ts)
                durations.append((state_ts - self._position_anchor[1], state_ts, "Position"))
        if not durations:
            return

        duration, ts, signal = max(durations)
        if duration < self.cfg.stuck_seconds:
            self._stuck_reported = False
        elif not self._stuck_reported:
            self._stuck_reported = True
            self._emit(
                findings, Severity.P2, FindingCategory.STUCK, "Stuck during active input",
                f"{signal} remained unchanged for {duration:.2f} s during active input", ts,
            )

    def _observe_visual(
        self,
        frame: FrameSample | None,
        state: GameStateSnapshot | None,
        findings: list[Finding],
    ) -> None:
        if frame is not None and frame.meta.get("capture_failed"):
            self._frame_anchor = None
            frame = None
        if frame is not None and frame.dominant_ratio >= self.cfg.uniform_frame_threshold:
            if kind := _uniform_frame_kind(frame):
                self._emit(
                    findings, Severity.P1, FindingCategory.VISUAL_GLITCH, kind,
                    f"{kind} with dominant color ratio {frame.dominant_ratio:.1%}", frame.ts,
                )
        if state is not None and (node := _glyph_node(state.ui_tree)) is not None:
            self._emit(
                findings, Severity.P2, FindingCategory.VISUAL_GLITCH, "Missing UI glyph",
                f"Replacement glyph in UI element {node.id!r}: {node.name!r} {node.text!r}",
                state.ts,
            )

    def _observe_perf(self, state: GameStateSnapshot, findings: list[Finding]) -> None:
        if self._first_ts is None:
            self._first_ts = state.ts
        relative_ts = round(state.ts - self._first_ts, 3)
        if (fps := state.fps) is not None:
            self._fps_series.append({"t": relative_ts, "fps": round(fps, 2)})
            del self._fps_series[:-200]
            self._fps_count += 1
            self._fps_total += fps
            self._fps_min = fps if self._fps_min is None else min(self._fps_min, fps)
            self._fps_max = fps if self._fps_max is None else max(self._fps_max, fps)
            if self.cfg.enable_perf and fps < self.cfg.min_fps:
                self._emit(
                    findings, Severity.P2, FindingCategory.PERF_REGRESSION, "Low FPS",
                    f"FPS {fps:.2f} is below the {self.cfg.min_fps:.2f} minimum", state.ts,
                )

        if (memory := state.memory_mb) is None:
            return
        self._memory_series.append({"t": relative_ts, "mb": round(memory, 2)})
        del self._memory_series[:-200]
        if self._memory_baseline is None:
            self._memory_baseline = memory
        previous_peak = self._memory_peak
        if previous_peak is not None and memory <= previous_peak:
            return
        self._memory_peak = memory
        threshold = self.cfg.max_memory_growth_mb
        growth = memory - self._memory_baseline
        if self.cfg.enable_perf and growth >= threshold:
            previous_growth = (
                previous_peak - self._memory_baseline if previous_peak is not None else None
            )
            severity = Severity.P1 if growth >= 2 * threshold else Severity.P2
            if previous_growth is None or previous_growth < threshold or (
                severity == Severity.P1 and previous_growth < 2 * threshold
            ):
                self._emit(
                    findings, severity, FindingCategory.PERF_REGRESSION, "Memory growth",
                    f"Peak memory grew by {growth:.2f} MB above baseline", state.ts,
                )

    def _emit(
        self,
        findings: list[Finding],
        severity: Severity,
        category: FindingCategory,
        title: str,
        message: str,
        ts: float,
    ) -> None:
        self._triggered[category.value] += 1
        findings.append(
            Finding(
                fingerprint=normalize_fingerprint("sentinel", category, message),
                severity=severity,
                category=category,
                title=title,
                source="sentinel",
                first_seen_ts=ts,
                last_seen_ts=ts,
                sample_message=message,
            )
        )

    def telemetry_summary(self) -> dict[str, Any]:
        return {
            "fps_min": self._fps_min,
            "fps_avg": self._fps_total / self._fps_count if self._fps_count else None,
            "fps_max": self._fps_max,
            "memory_baseline_mb": self._memory_baseline,
            "memory_peak_mb": self._memory_peak,
            "frame_count": self._frame_count,
            "capture_failures": self._capture_failures,
            "invariant_rule_status": dict(self._invariants.rule_status),
            "unevaluable_rules": dict(self._invariants.unevaluable_rules),
            "fps_series": [sample.copy() for sample in self._fps_series],
            "memory_series": [sample.copy() for sample in self._memory_series],
            "min_fps_threshold": self.cfg.min_fps,
            "memory_growth_threshold_mb": self.cfg.max_memory_growth_mb,
            "sentinel_counts": {
                category.value: self._triggered[category.value]
                for category in (
                    FindingCategory.STUCK, FindingCategory.VISUAL_GLITCH,
                    FindingCategory.PERF_REGRESSION,
                )
            },
        }
