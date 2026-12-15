"""Aggregate patrol results across builds and maintain flaky-step quarantine lists."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openplaytest.core.exporter import _markdown_cell, _markdown_text


@dataclass
class TrendPoint:
    run_id: str
    started_ts: str
    status: str
    ok: bool
    elapsed_sec: float
    fps_avg: float | None
    fps_min: float | None
    memory_peak_mb: float | None
    p0_count: int
    p1_count: int
    p2_count: int
    steps_passed: int
    steps_total: int
    soft_failed_steps: int
    finding_count: int
    output_dir: str


@dataclass
class FlakyStep:
    name: str
    runs_seen: int
    failures: int
    passes: int
    fail_rate: float
    recent_outcomes: list[bool]
    project: str = ''
    suite: str = ''


@dataclass
class TrendReport:
    source_dir: str
    runs_analyzed: int
    points: list[TrendPoint]
    status_counts: dict[str, int]
    flaky_steps: list[FlakyStep]
    persisting_fingerprints: list[str]
    new_in_latest: list[str]
    resolved_since_first: list[str]
    corrupted_files: list[str] = field(default_factory=list)
    ambiguous_step_names: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _timestamp(data: dict[str, Any], fallback: float) -> float:
    value = data.get("started_ts")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return fallback


def run_step_scope(data: dict[str, Any]) -> tuple[str, str]:
    return (
        str(data.get("project_name") or data.get("project") or ""),
        str(data.get("suite_name") or data.get("suite") or data.get("brain_name") or data.get("brain") or ""),
    )


def collect_trend(
    runs_dir: str | Path, *, last: int = 30, flaky_threshold: float = 0.0
) -> TrendReport:
    source = Path(runs_dir)
    corrupted_files = []
    candidates = []
    if last > 0:
        for path in source.rglob("patrol_result.json"):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = float("-inf")
            candidates.append((_timestamp({"started_ts": path.parent.name}, mtime), path.as_posix(), path))
    runs = []
    for timestamp, name, path in sorted(candidates, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            if data.get("partial") or data.get("status") == "ABORTED":
                continue
            collections = [
                data.get("findings") or [],
                data.get("steps") or data.get("step_results") or [],
            ]
            if (
                any(not isinstance(items, list) for items in collections)
                or any(not isinstance(finding, dict) for finding in collections[0])
                or not isinstance(data.get("telemetry") or {}, dict)
            ):
                raise ValueError("Invalid result structure")
        except (OSError, ValueError, RecursionError):
            corrupted_files.append(str(path))
            continue
        runs.append((_timestamp(data, timestamp), name, path, data))
        if len(runs) == last:
            break
    runs.sort(key=lambda run: (run[0], run[1]))

    points = []
    status_counts: dict[str, int] = {}
    outcomes: dict[tuple[str, str, str], list[bool]] = {}
    scopes_by_name: dict[str, set[tuple[str, str]]] = {}
    fingerprints: list[set[str]] = []
    for _, _, path, data in runs:
        status = str(data.get("status") or ("PASS" if data.get("ok") else "FAIL"))
        status_counts[status] = status_counts.get(status, 0) + 1
        findings = data.get("findings") or []
        telemetry = data.get("telemetry") or {}
        counts = {severity: sum(f.get("severity") == severity for f in findings)
                  for severity in ("P0", "P1", "P2")}
        points.append(TrendPoint(
            run_id=data.get("run_id", ""), started_ts=data.get("started_ts", ""),
            status=status, ok=bool(data.get("ok")), elapsed_sec=data.get("elapsed_sec", 0),
            fps_avg=telemetry.get("fps_avg"), fps_min=telemetry.get("fps_min"),
            memory_peak_mb=telemetry.get("memory_peak_mb"),
            p0_count=data.get("p0_count", counts["P0"]),
            p1_count=data.get("p1_count", counts["P1"]),
            p2_count=data.get("p2_count", counts["P2"]),
            steps_passed=data.get("steps_passed", 0), steps_total=data.get("steps_total", 0),
            soft_failed_steps=data.get("soft_failed_steps", 0), finding_count=len(findings),
            output_dir=str(data.get("output_dir") or path.parent),
        ))
        fingerprints.append({str(f["fingerprint"]) for f in findings if f.get("fingerprint")})
        project, suite = run_step_scope(data)
        run_outcomes: dict[str, bool] = {}
        for step in data.get("steps") or data.get("step_results") or []:
            if isinstance(step, dict) and step.get("name") and isinstance(step.get("ok"), bool):
                name = str(step["name"])
                run_outcomes[name] = run_outcomes.get(name, True) and step["ok"]
        for name, ok in run_outcomes.items():
            outcomes.setdefault((project, suite, name), []).append(ok)
            scopes_by_name.setdefault(name, set()).add((project, suite))

    flaky_steps = []
    for (project, suite, name), values in outcomes.items():
        passes = sum(values)
        failures = len(values) - passes
        fail_rate = failures / len(values)
        if passes and failures and fail_rate >= flaky_threshold:
            flaky_steps.append(FlakyStep(name, len(values), failures, passes, fail_rate, values, project, suite))
    flaky_steps.sort(key=lambda step: (-step.fail_rate, -step.failures, step.name, step.project, step.suite))
    persisting = set.intersection(*fingerprints) if fingerprints else set()
    previous = set.union(*fingerprints[:-1]) if len(fingerprints) > 1 else set()
    latest = fingerprints[-1] if fingerprints else set()
    first = fingerprints[0] if fingerprints else set()
    return TrendReport(str(source), len(points), points, status_counts, flaky_steps,
                       sorted(persisting), sorted(latest - previous), sorted(first - latest),
                       corrupted_files, sorted(name for name, scopes in scopes_by_name.items()
                                               if len(scopes) > 1))


def export_quarantine(
    report: TrendReport, out_path: str | Path, *,
    min_fail_rate: float = 0.0, max_fail_rate: float = 0.8,
) -> Path:
    path = Path(out_path)
    selected = [step for step in report.flaky_steps
                if min_fail_rate <= step.fail_rate <= max_fail_rate]
    ambiguous = set(report.ambiguous_step_names)
    payload = {
        "schema_version": 1,
        "source_dir": report.source_dir,
        "runs_analyzed": report.runs_analyzed,
        "quarantined_steps": sorted({step.name for step in selected if step.name not in ambiguous}),
        "details": [asdict(step) for step in selected],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


class QuarantineSteps(set[str]):
    """Expose unambiguous legacy names and preserve scoped entries for diff."""

    def __init__(self, names: list[str], scoped: set[tuple[str, str, str]]) -> None:
        super().__init__(names)
        self.scoped = scoped

    @property
    def unscoped(self) -> set[str]:
        return self.difference(name for _, _, name in self.scoped)

    @property
    def migration_warning(self) -> str:
        count = len(self.unscoped)
        if not count:
            return ""
        return (
            f"Legacy quarantine matches {count} step name(s) across all projects and suites. "
            "Set distinct project_name values, collect fresh runs and regenerate with "
            "openplaytest trend RUNS_DIR --export-quarantine scoped.json"
        )

    def for_scope(self, scope: tuple[str, str]) -> set[str]:
        return self.unscoped | {
            name for project, suite, name in self.scoped if (project, suite) == scope
        }


def load_quarantine(path: str | Path) -> QuarantineSteps:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("quarantined_steps"), list) or not all(
        isinstance(name, str) for name in data["quarantined_steps"]
    ):
        raise ValueError("Invalid quarantine list")
    if not isinstance(data.get("details", []), list) or any(
        not isinstance(step, dict) or any(not isinstance(step.get(k, ""), str)
                                          for k in ("project", "suite", "name"))
        for step in data.get("details", [])
    ):
        raise ValueError("Invalid quarantine scope")
    scoped = {
        (step["project"], step["suite"], step["name"])
        for step in data.get("details", [])
        if {"project", "suite", "name"} <= step.keys()
    }
    return QuarantineSteps(data["quarantined_steps"], scoped)


def render_trend_markdown(report: TrendReport) -> str:
    cell = _markdown_cell
    lines = ["# Cross-build Trend", "", f"Runs analyzed: {report.runs_analyzed}", "",
             "| Run | Started | Status | Steps | Findings |", "| --- | --- | --- | --- | ---: |"]
    for point in report.points:
        lines.append(f"| {cell(point.run_id)} | {cell(point.started_ts)} | {cell(point.status)} | "
                     f"{point.steps_passed}/{point.steps_total} | {point.finding_count} |")
    lines.extend(["", "## Flaky Steps", "", "| Project | Suite / Brain | Step | Failures | Runs | Fail rate |",
                  "| --- | --- | --- | ---: | ---: | ---: |"])
    for step in report.flaky_steps:
        lines.append(f"| {cell(step.project)} | {cell(step.suite)} | {cell(step.name)} | {step.failures} | {step.runs_seen} | {step.fail_rate:.1%} |")
    if report.corrupted_files:
        lines.extend(["", "## Skipped Results", ""])
        lines.extend(f"- {_markdown_text(path)}" for path in report.corrupted_files)
    return "\n".join(lines)
