"""Shared frozen contracts, data models, and Protocols for OpenPlaytest."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


class Severity(str, Enum):
    P0 = "P0"  # Crash, deadlock, save corruption, launch failure
    P1 = "P1"  # Gameplay blocker, script exception, blank UI, dropped RPC
    P2 = "P2"  # Visual glitch, stuck warning, perf regression, minor error
    INFO = "INFO"


class RunStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"
    ABORTED = "ABORTED"


VALID_RUN_STATUSES = frozenset(s.value for s in RunStatus)


def normalize_run_status(
    status: str | RunStatus | None = None,
    *,
    ok: bool | None = None,
) -> str:
    """Return a canonical 4-state RunStatus string (PASS/FAIL/INCONCLUSIVE/ABORTED)."""
    if isinstance(status, RunStatus):
        return status.value
    if isinstance(status, str) and status.strip():
        upper = status.strip().upper()
        if upper in VALID_RUN_STATUSES:
            return upper
        raise ValueError(f"Invalid RunStatus value: {status!r}")
    if ok is False:
        return RunStatus.FAIL.value
    return RunStatus.PASS.value


class FindingCategory(str, Enum):
    CLIENT_ERROR = "client_error"
    SERVER_ERROR = "server_error"
    CRASH_OR_HANG = "crash_or_hang"
    SAVE_DEADLOCK = "save_deadlock"
    STUCK = "stuck"
    VISUAL_GLITCH = "visual_glitch"
    PERF_REGRESSION = "perf_regression"
    ASSERTION_FAILED = "assertion_failed"
    GUARDRAIL_VIOLATION = "guardrail_violation"
    INVARIANT_VIOLATION = "invariant_violation"


class AdapterLevel(str, Enum):
    L0 = "L0"  # Zero-code blackbox (screen + OS input + process/log watch)
    L1 = "L1"  # Dual-side blackbox (client + server sandbox logs + relogin)
    L2 = "L2"  # In-game Semantic UI Tree + entity/state JSON-RPC adapter


@dataclass(slots=True)
class UIElement:
    """Single node in the Semantic UI Tree (Playwright-for-Games locator model)."""

    id: str
    role: str  # button, panel, label, input, toggle, list, unknown
    name: str = ""
    text: str = ""
    visible: bool = True
    enabled: bool = True
    bounds: tuple[int, int, int, int] | None = None  # (x, y, width, height)
    children: list[UIElement] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "name": self.name,
            "text": self.text,
            "visible": self.visible,
            "enabled": self.enabled,
            "bounds": list(self.bounds) if self.bounds is not None else None,
            "children": [c.to_dict() for c in self.children],
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UIElement:
        raw_bounds = data.get("bounds")
        bounds: tuple[int, int, int, int] | None = None
        if isinstance(raw_bounds, (list, tuple)) and len(raw_bounds) == 4:
            try:
                parsed = tuple(int(v) for v in raw_bounds)
                bounds = (parsed[0], parsed[1], parsed[2], parsed[3])
            except (TypeError, ValueError):
                bounds = None
        raw_children = data.get("children")
        children = (
            [cls.from_dict(c) for c in raw_children if isinstance(c, dict)]
            if isinstance(raw_children, list)
            else []
        )
        raw_meta = data.get("meta")
        meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        return cls(
            id=str(data.get("id", "")),
            role=str(data.get("role", "unknown")),
            name=str(data.get("name", "")),
            text=str(data.get("text", "")),
            visible=bool(data.get("visible", True)),
            enabled=bool(data.get("enabled", True)),
            bounds=bounds,
            children=children,
            meta=meta,
        )


@dataclass(slots=True)
class GameStateSnapshot:
    """Unified game state snapshot returned by L0/L1/L2 adapters."""

    ts: float
    scene: str = ""
    position: tuple[float, float, float] | None = None
    fps: float | None = None
    memory_mb: float | None = None
    active_panels: list[str] = field(default_factory=list)
    ui_tree: list[UIElement] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "scene": self.scene,
            "position": list(self.position) if self.position is not None else None,
            "fps": self.fps,
            "memory_mb": self.memory_mb,
            "active_panels": list(self.active_panels),
            "ui_tree": [u.to_dict() for u in self.ui_tree],
            "extra": dict(self.extra),
        }


@dataclass(slots=True)
class FrameSample:
    """Single captured frame stored inside the ring-buffer recorder."""

    ts: float
    width: int
    height: int
    phash: str
    mean_rgb: tuple[float, float, float] = (0.0, 0.0, 0.0)
    dominant_ratio: float = 0.0
    image_bytes: bytes = b""
    image_format: str = "png"
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ActionChunk30Hz:
    """200ms action block matching Lumine 2's 5Hz vision / 30Hz input protocol.

    Contains relative mouse displacement/wheel plus six 33ms keyboard sub-intervals.
    """

    dx: int = 0
    dy: int = 0
    wheel: int = 0
    key_chunks: list[list[str]] = field(default_factory=lambda: [[] for _ in range(6)])
    step_ms: int = 200
    raw_text: str = ""

    def normalized_chunks(self) -> list[list[str]]:
        chunks = [list(c) for c in self.key_chunks[:6]]
        while len(chunks) < 6:
            chunks.append([])
        return chunks

    def to_dict(self) -> dict[str, Any]:
        return {
            "dx": self.dx,
            "dy": self.dy,
            "wheel": self.wheel,
            "key_chunks": self.normalized_chunks(),
            "step_ms": self.step_ms,
        }


@dataclass(slots=True)
class LogEvent:
    """Normalized log entry from client stdout/file, server log, or in-game hook."""

    ts: float
    source: str  # "client" | "server" | "adapter" | "sentinel"
    level: str  # "ERROR" | "WARN" | "INFO"
    message: str
    stack: str = ""
    raw_line: str = ""
    count: int = 1
    first_ts: float | None = None
    seq: int | None = None
    dropped_before: int = 0
    samples: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.samples, (tuple, list)) or len(self.samples) > 3 or not all(
            isinstance(sample, str) for sample in self.samples
        ):
            raise ValueError("LogEvent.samples must contain at most three strings")
        self.samples = tuple(self.samples)
        if type(self.count) is not int or self.count < 1:
            raise ValueError("LogEvent.count must be a positive integer")
        for value in (self.dropped_before, self.seq if self.seq is not None else 0):
            if type(value) is not int or value < 0:
                raise ValueError("LogEvent sequence and lost event counts must be non-negative integers")
        if self.first_ts is not None and (
            type(self.first_ts) not in (int, float) or not math.isfinite(self.first_ts)
        ):
            raise ValueError("LogEvent.first_ts must be a finite timestamp")


@dataclass(slots=True)
class Finding:
    """Deduplicated bug finding ready for HTML/Markdown/JSON reporting."""

    fingerprint: str
    severity: Severity
    category: FindingCategory
    title: str
    source: str
    first_seen_ts: float
    last_seen_ts: float
    count: int = 1
    sample_message: str = ""
    client_context: list[str] = field(default_factory=list)
    server_context: list[str] = field(default_factory=list)
    screenshot_path: str | None = None
    replay_path: str | None = None
    repro_actions: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    lifecycle_state: str = "detected"

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "severity": self.severity.value,
            "category": self.category.value,
            "title": self.title,
            "source": self.source,
            "first_seen_ts": self.first_seen_ts,
            "last_seen_ts": self.last_seen_ts,
            "count": self.count,
            "sample_message": self.sample_message,
            "client_context": list(self.client_context),
            "server_context": list(self.server_context),
            "screenshot_path": self.screenshot_path,
            "replay_path": self.replay_path,
            "repro_actions": list(self.repro_actions),
            "meta": dict(self.meta),
            "lifecycle_state": self.lifecycle_state,
        }


@dataclass(slots=True)
class StepResult:
    """Outcome of a single scripted or autonomous playtest step."""

    name: str
    ok: bool
    elapsed_sec: float
    detail: str = ""
    screenshot_path: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    soft_failed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _ui_evidence(node: dict[str, Any]) -> dict[str, Any]:
    """Keep fields used by visual diff, omitting plugin metadata and editable values."""
    keys = ("id", "role", "name", "text", "visible", "enabled", "bounds")
    item = {key: node[key] for key in keys if key in node}
    if str(node.get("role", "")).casefold() in {"input", "textbox", "password", "textfield"}:
        item.pop("text", None)
    if node.get("children"):
        item["children"] = [_ui_evidence(child) for child in node["children"]]
    return item


@dataclass(slots=True)
class PatrolResult:
    """Top-level run summary produced by PatrolOrchestrator."""

    run_id: str
    ok: bool
    adapter_level: AdapterLevel
    brain_name: str
    started_ts: float
    finished_ts: float
    output_dir: str
    steps: list[StepResult] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    telemetry: dict[str, Any] = field(default_factory=dict)
    report_paths: dict[str, str] = field(default_factory=dict)
    snapshots: dict[str, str] = field(default_factory=dict)
    snapshot_ui_trees: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    status: str = ""
    build_meta: dict[str, str] = field(default_factory=dict)
    partial: bool = False
    project_name: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.status, RunStatus):
            self.status = self.status.value
        elif isinstance(self.status, str) and self.status.strip():
            self.status = normalize_run_status(self.status)
        else:
            self.status = RunStatus.PASS.value if self.ok else RunStatus.FAIL.value
        # Keep ok strictly aligned with canonical 4-state status.
        self.ok = self.status == RunStatus.PASS.value

    @property
    def elapsed_sec(self) -> float:
        return max(0.0, self.finished_ts - self.started_ts)

    @property
    def p0_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.P0)

    @property
    def p1_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.P1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "ok": self.ok,
            "status": self.status,
            "adapter_level": self.adapter_level.value,
            "brain_name": self.brain_name,
            "started_ts": self.started_ts,
            "finished_ts": self.finished_ts,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "output_dir": self.output_dir,
            "steps_passed": sum(1 for s in self.steps if s.ok),
            "build_meta": dict(self.build_meta),
            "partial": self.partial,
            "project_name": self.project_name,
            "steps_total": len(self.steps),
            "findings_unique": len(self.findings),
            "findings_total": sum(f.count for f in self.findings),
            "p0_count": self.p0_count,
            "p1_count": self.p1_count,
            "steps": [s.to_dict() for s in self.steps],
            "findings": [f.to_dict() for f in self.findings],
            "telemetry": dict(self.telemetry),
            "report_paths": dict(self.report_paths),
            "snapshots": dict(self.snapshots),
            "snapshot_ui_trees": {
                label: [_ui_evidence(node) for node in tree]
                for label, tree in self.snapshot_ui_trees.items()
            },
        }


@runtime_checkable
class DisplayRunner(Protocol):
    """Launches and manages game client (and optional server) on an isolated display."""

    def start(self) -> dict[str, Any]: ...
    def is_alive(self) -> bool: ...
    def restart_client(self) -> dict[str, Any]: ...
    def stop(self) -> None: ...


@runtime_checkable
class InputDriver(Protocol):
    """Cross-platform input executor supporting both high-level clicks and 30Hz chunks."""

    def click(self, x: int, y: int, button: str = "left") -> None: ...
    def move_mouse(self, dx: int, dy: int) -> None: ...
    def key_tap(self, key: str, hold_ms: int = 50) -> None: ...
    def execute_chunk_30hz(self, chunk: ActionChunk30Hz) -> None: ...


@runtime_checkable
class GameAdapter(Protocol):
    """Progressive L0/L1/L2 bridge between OpenPlaytest and the running game."""

    level: AdapterLevel

    def connect(self, timeout_sec: float = 15.0) -> bool: ...
    def get_state(self) -> GameStateSnapshot: ...
    def dump_ui(self) -> list[UIElement]: ...
    def invoke_action(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...
    def drain_errors(self) -> list[LogEvent]: ...
    def close(self) -> None: ...


@runtime_checkable
class BrainDriver(Protocol):
    """Decision maker driving the game: Scripted, MCP, or Lumine 2."""

    name: str

    def run(self, context: Any) -> list[StepResult]: ...


def ensure_dir(path: str | Path) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target
