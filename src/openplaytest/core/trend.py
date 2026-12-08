"""Aggregate patrol results across builds and maintain flaky-step quarantine lists."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _timestamp(data: dict[str, Any], path: Path) -> float:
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
    return path.stat().st_mtime


def collect_trend(
    runs_dir: str | Path, *, last: int = 30, flaky_threshold: float = 0.0
) -> TrendReport:
    source = Path(runs_dir)
    runs = []
    for path in source.rglob("patrol_result.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Expected a JSON object in {path}")
        runs.append((_timestamp(data, path), path.as_posix(), path, data))
    runs.sort(key=lambda run: (run[0], run[1]))
    runs = runs[-last:] if last > 0 else []

    points = []
    status_counts: dict[str, int] = {}
    outcomes: dict[str, list[bool]] = {}
    fingerprints: list[set[str]] = []
    for _, _, path, data in runs:
        status = data.get("status") or ("PASS" if data.get("ok") else "FAIL")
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
        for step in data.get("steps") or data.get("step_results") or []:
            if isinstance(step, dict) and step.get("name") and isinstance(step.get("ok"), bool):
                outcomes.setdefault(step["name"], []).append(step["ok"])

    flaky_steps = []
    for name, values in outcomes.items():
        passes = sum(values)
        failures = len(values) - passes
        fail_rate = failures / len(values)
        if passes and failures and fail_rate >= flaky_threshold:
            flaky_steps.append(FlakyStep(name, len(values), failures, passes, fail_rate, values))
    flaky_steps.sort(key=lambda step: (-step.fail_rate, -step.failures, step.name))
    persisting = set.intersection(*fingerprints) if fingerprints else set()
    previous = set.union(*fingerprints[:-1]) if len(fingerprints) > 1 else set()
    latest = fingerprints[-1] if fingerprints else set()
    first = fingerprints[0] if fingerprints else set()
    return TrendReport(str(source), len(points), points, status_counts, flaky_steps,
                       sorted(persisting), sorted(latest - previous), sorted(first - latest))


def export_quarantine(
    report: TrendReport, out_path: str | Path, *,
    min_fail_rate: float = 0.0, max_fail_rate: float = 0.8,
) -> Path:
    path = Path(out_path)
    selected = [step for step in report.flaky_steps
                if min_fail_rate <= step.fail_rate <= max_fail_rate]
    payload = {"schema_version": 1, "source_dir": report.source_dir,
               "runs_analyzed": report.runs_analyzed,
               "quarantined_steps": [step.name for step in selected],
               "details": [asdict(step) for step in selected]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def load_quarantine(path: str | Path) -> set[str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return set(data["quarantined_steps"])


def render_trend_markdown(report: TrendReport) -> str:
    def cell(value: Any) -> str:
        return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")

    lines = ["# Cross-build Trend", "", f"Runs analyzed: {report.runs_analyzed}", "",
             "| Run | Started | Status | Steps | Findings |", "| --- | --- | --- | --- | ---: |"]
    for point in report.points:
        lines.append(f"| {cell(point.run_id)} | {cell(point.started_ts)} | {cell(point.status)} | "
                     f"{point.steps_passed}/{point.steps_total} | {point.finding_count} |")
    lines.extend(["", "## Flaky Steps", "", "| Step | Failures | Runs | Fail rate |",
                  "| --- | ---: | ---: | ---: |"])
    for step in report.flaky_steps:
        lines.append(f"| {cell(step.name)} | {step.failures} | {step.runs_seen} | {step.fail_rate:.1%} |")
    return "\n".join(lines)
