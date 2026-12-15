"""Compare patrol and stress results and render regression summaries."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from html import escape
from inspect import Parameter, signature
from pathlib import Path
from typing import Any

from openplaytest.ci_summary import incomplete_reason, load_patrol_result_json
from openplaytest.core.trend import QuarantineSteps, run_step_scope
from openplaytest.core.visual_diff import (
    IgnoreRegion,
    VisualDiffItem,
    _heatmap_paths,
    collect_run_ui_trees,
    compare_png_files,
    compare_run_snapshots,
    compare_ui_trees,
    parse_ignore_region,
)

DIFF_SUMMARY_MARKER = "<!-- openplaytest-diff-summary -->"
_SEVERITIES = ("P0", "P1", "P2")
_SEVERITY_ORDER = {severity: index for index, severity in enumerate(_SEVERITIES)}


@dataclass
class DiffFinding:
    fingerprint: str
    status: str
    severity: str
    category: str
    title: str
    source: str
    baseline_count: int
    candidate_count: int
    count_delta: int
    sample_message: str = ""
    client_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TelemetryDelta:
    metric: str
    label: str
    unit: str
    baseline: float | None
    candidate: float | None
    delta: float | None
    pct_change: float | None
    direction: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunDiffResult:
    mode: str
    baseline_run_id: str
    candidate_run_id: str
    baseline_path: str
    candidate_path: str
    baseline_project: str
    candidate_project: str
    baseline_ok: bool
    candidate_ok: bool
    baseline_severity_counts: dict[str, int]
    candidate_severity_counts: dict[str, int]
    new_severity_counts: dict[str, int]
    fixed_severity_counts: dict[str, int]
    new_findings: list[DiffFinding]
    fixed_findings: list[DiffFinding]
    persisting_findings: list[DiffFinding]
    telemetry_deltas: list[TelemetryDelta]
    steps_baseline: dict[str, int]
    steps_candidate: dict[str, int]
    fail_on_new: str
    passed: bool
    verdict: str
    visual_diffs: list[VisualDiffItem] = field(default_factory=list)
    max_visual_diff_pct: float | None = None
    ignore_regions: list[dict[str, Any]] = field(default_factory=list)
    min_ssim: float | None = None
    quarantine_steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ui_diffs: list[dict[str, Any]] = field(default_factory=list)
    allow_external_snapshots: bool = False
    baseline_build: dict[str, str] = field(default_factory=dict)
    candidate_build: dict[str, str] = field(default_factory=dict)
    incomplete: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class _Finding:
    severity: str
    category: str
    title: str
    source: str
    count: int = 0
    sample_message: str = ""
    client_ids: list[str] = field(default_factory=list)


def _is_stress(run: dict[str, Any]) -> bool:
    return any(key in run for key in ("aggregated_findings", "slots", "clients_total", "clients_passed"))


def _index_findings(run: dict[str, Any], *, stress: bool) -> dict[str, _Finding]:
    indexed: dict[str, _Finding] = {}
    key = "aggregated_findings" if stress else "findings"
    for raw in run.get(key) or []:
        severity = str(raw.get("severity") or "").upper()
        category = str(raw.get("category") or "")
        title = str(raw.get("title") or "")
        source = str(raw.get("source") or "")
        fingerprint = str(raw.get("fingerprint") or f"{severity}:{category}:{title}:{source}")
        if fingerprint not in indexed:
            indexed[fingerprint] = _Finding(severity, category, title, source)
        finding = indexed[fingerprint]
        finding.count += int(raw.get("count", 1))
        if not finding.sample_message:
            finding.sample_message = str(raw.get("sample_message") or raw.get("message") or "")
        meta = raw.get("meta") or {}
        client_ids = raw.get("client_ids") or meta.get("client_ids") or []
        finding.client_ids = list(dict.fromkeys([*finding.client_ids, *map(str, client_ids)]))
    return indexed


def _severity_counts(severities: list[str]) -> dict[str, int]:
    counts = dict.fromkeys(_SEVERITIES, 0)
    for severity in severities:
        if severity in counts:
            counts[severity] += 1
    return counts


def _run_severity_counts(
    run: dict[str, Any], indexed: dict[str, _Finding], *, stress: bool
) -> dict[str, int]:
    if not indexed and not stress:
        return {severity: int(run.get(f"{severity.lower()}_count") or 0) for severity in _SEVERITIES}
    return _severity_counts([finding.severity for finding in indexed.values()])


def _compare_findings(
    baseline: dict[str, _Finding], candidate: dict[str, _Finding]
) -> dict[str, list[DiffFinding]]:
    groups: dict[str, list[DiffFinding]] = {"new": [], "fixed": [], "persisting": []}
    for fingerprint in baseline.keys() | candidate.keys():
        before = baseline.get(fingerprint)
        after = candidate.get(fingerprint)
        if before is None:
            status = "new"
        elif after is None:
            status = "fixed"
        else:
            status = "persisting"
        finding = after or before
        assert finding is not None
        baseline_count = before.count if before is not None else 0
        candidate_count = after.count if after is not None else 0
        groups[status].append(DiffFinding(
            fingerprint=fingerprint,
            status=status,
            severity=finding.severity,
            category=finding.category,
            title=finding.title,
            source=finding.source,
            baseline_count=baseline_count,
            candidate_count=candidate_count,
            count_delta=candidate_count - baseline_count,
            sample_message=finding.sample_message,
            client_ids=finding.client_ids,
        ))
    for findings in groups.values():
        findings.sort(key=lambda finding: (
            _SEVERITY_ORDER.get(finding.severity, len(_SEVERITIES)),
            -(finding.baseline_count if finding.status == "fixed" else finding.candidate_count),
            finding.title,
            finding.fingerprint,
        ))
    return groups


# The last two fields give the absolute and percentage regression thresholds.
_SINGLE_METRICS = (
    ("fps_min", "FPS min", "FPS", True, 0.5, 2.0),
    ("fps_avg", "FPS avg", "FPS", True, 0.5, 2.0),
    ("fps_max", "FPS max", "FPS", True, 0.5, 2.0),
    ("memory_baseline_mb", "Memory baseline", "MB", False, 5.0, 5.0),
    ("memory_peak_mb", "Memory peak", "MB", False, 5.0, 5.0),
)


def _metric_values(run: dict[str, Any], *, stress: bool) -> dict[str, Any]:
    values = {"elapsed_sec": run.get("elapsed_sec")}
    if stress:
        values["clients_passed"] = run.get("clients_passed")
    else:
        telemetry = run.get("telemetry") or {}
        values.update({metric: telemetry.get(metric) for metric, *_ in _SINGLE_METRICS})
        values["steps_passed"] = run.get("steps_passed")
    return values


def _compare_telemetry(
    baseline: dict[str, Any], candidate: dict[str, Any]
) -> list[TelemetryDelta]:
    specs = (
        *_SINGLE_METRICS,
        ("elapsed_sec", "Elapsed", "s", False, 0.5, 5.0),
        ("steps_passed", "Steps passed", "steps", True, 0.0, 0.0),
        ("clients_passed", "Clients passed", "clients", True, 0.0, 0.0),
    )
    results = []
    for metric, label, unit, higher_is_better, absolute_limit, percent_limit in specs:
        before = baseline.get(metric)
        after = candidate.get(metric)
        if before is None and after is None:
            continue
        before = float(before) if before is not None else None
        after = float(after) if after is not None else None
        delta = None
        pct_change = None
        direction = "neutral"
        if before is not None and after is not None:
            delta = after - before
            pct_change = (delta / abs(before)) * 100 if before != 0 else None
            loss = -delta if higher_is_better else delta
            if loss < 0:
                direction = "improved"
            elif loss > 0:
                exceeds_absolute = loss > absolute_limit
                exceeds_percent = pct_change is not None and abs(pct_change) > percent_limit
                if metric == "elapsed_sec":
                    regressed = exceeds_absolute and exceeds_percent
                else:
                    regressed = exceeds_absolute or exceeds_percent
                if regressed:
                    direction = "regressed"
        results.append(TelemetryDelta(metric, label, unit, before, after, delta, pct_change, direction))
    return results


def _progress_counts(run: dict[str, Any], *, stress: bool) -> dict[str, int]:
    prefix = "clients" if stress else "steps"
    return {key: int(run.get(f"{prefix}_{key}") or 0) for key in ("passed", "total")}


def _run_ok(run: dict[str, Any], severity_counts: dict[str, int], progress: dict[str, int]) -> bool:
    if "ok" in run:
        return bool(run["ok"])
    return severity_counts["P0"] == 0 and progress["passed"] >= progress["total"]


def compare_run_dicts(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    baseline_path: str = "",
    candidate_path: str = "",
    fail_on_new: str = "P0",
    max_visual_diff_pct: float | None = None,
    ignore_regions: list[str | IgnoreRegion] | None = None,
    heatmap_dir: str | Path | None = None,
    min_ssim: float | None = None,
    include_keyframes: bool = False,
    quarantine_steps: set[str] | None = None,
    allow_external_snapshots: bool = False,
) -> RunDiffResult:
    """Compare findings, telemetry, completion counts, and captured UI from two runs."""
    if baseline.get("partial") or candidate.get("partial"):
        raise ValueError("Cannot compare a partial checkpoint. Wait for both patrols to finish.")
    baseline_stress = _is_stress(baseline)
    candidate_stress = _is_stress(candidate)
    mode = "stress" if baseline_stress else "single"
    if baseline_stress != candidate_stress:
        mode = "mixed"

    baseline_findings = _index_findings(baseline, stress=baseline_stress)
    candidate_findings = _index_findings(candidate, stress=candidate_stress)
    groups = _compare_findings(baseline_findings, candidate_findings)
    baseline_counts = _run_severity_counts(baseline, baseline_findings, stress=baseline_stress)
    candidate_counts = _run_severity_counts(candidate, candidate_findings, stress=candidate_stress)
    baseline_progress = _progress_counts(baseline, stress=baseline_stress)
    candidate_progress = _progress_counts(candidate, stress=candidate_stress)
    diff = RunDiffResult(
        mode=mode,
        baseline_run_id=str(baseline.get("run_id") or ""),
        baseline_build=public_labels_for_diff(baseline),
        candidate_build=public_labels_for_diff(candidate),
        candidate_run_id=str(candidate.get("run_id") or ""),
        baseline_path=baseline_path,
        candidate_path=candidate_path,
        baseline_project=str(baseline.get("project_name") or ""),
        candidate_project=str(candidate.get("project_name") or ""),
        baseline_ok=_run_ok(baseline, baseline_counts, baseline_progress),
        candidate_ok=_run_ok(candidate, candidate_counts, candidate_progress),
        baseline_severity_counts=baseline_counts,
        candidate_severity_counts=candidate_counts,
        new_severity_counts=_severity_counts([finding.severity for finding in groups["new"]]),
        fixed_severity_counts=_severity_counts([finding.severity for finding in groups["fixed"]]),
        new_findings=groups["new"],
        fixed_findings=groups["fixed"],
        persisting_findings=groups["persisting"],
        telemetry_deltas=_compare_telemetry(
            _metric_values(baseline, stress=baseline_stress),
            _metric_values(candidate, stress=candidate_stress),
        ),
        steps_baseline=baseline_progress,
        steps_candidate=candidate_progress,
        fail_on_new=fail_on_new.upper(),
        passed=False,
        verdict="",
        max_visual_diff_pct=max_visual_diff_pct,
        min_ssim=min_ssim,
        quarantine_steps=sorted(
            quarantine_steps.for_scope(run_step_scope(baseline))
            if isinstance(quarantine_steps, QuarantineSteps) else (quarantine_steps or ())
        ),
        allow_external_snapshots=allow_external_snapshots,
    )
    regions = [
        region if isinstance(region, IgnoreRegion) else parse_ignore_region(region)
        for region in ignore_regions or []
    ]
    diff.ignore_regions = [asdict(region) for region in regions]
    diff.visual_diffs = compare_run_snapshots(
        baseline,
        _run_directory(baseline_path),
        candidate,
        _run_directory(candidate_path),
        heatmap_dir=Path(heatmap_dir) if heatmap_dir is not None else None,
        ignore_regions=regions,
        max_diff_pct=max_visual_diff_pct,
        include_keyframes=include_keyframes,
        allow_external_snapshots=allow_external_snapshots,
    )
    if (max_visual_diff_pct is not None or min_ssim is not None) and not any(
        item.status in {"unchanged", "changed", "regressed"} for item in diff.visual_diffs
    ):
        diff.warnings.append(
            "Visual gate requested but 0 snapshot pairs were found. "
            "Check that both runs captured screenshots with matching labels."
        )
    if isinstance(quarantine_steps, QuarantineSteps):
        if warning := quarantine_steps.migration_warning:
            diff.warnings.append(warning)
        if run_step_scope(baseline) != run_step_scope(candidate):
            diff.quarantine_steps = sorted(
                set(diff.quarantine_steps) & quarantine_steps.for_scope(run_step_scope(candidate))
            )
    before_trees = collect_run_ui_trees(baseline)
    after_trees = collect_run_ui_trees(candidate)
    for label in sorted(before_trees.keys() | after_trees.keys()):
        entry = {
            "label": label,
            **compare_ui_trees(before_trees.get(label, []), after_trees.get(label, [])),
        }
        if label not in before_trees:
            entry["status"] = "added"
        elif label not in after_trees:
            entry["status"] = "removed"
        diff.ui_diffs.append(entry)
    for label, run in (("baseline", baseline), ("candidate", candidate)):
        # In-memory visual comparisons may supply snapshots alone. Files and
        # explicit patrol outcomes must always pass the evidence checks.
        if {"status", "ok", "slots", "run_id"} & run.keys():
            if reason := incomplete_reason(run):
                diff.incomplete.append(f"{label}: {reason}")
    if str(candidate.get("status", "")).upper() == "FAIL":
        diff.incomplete.append("candidate: run status FAIL")
    diff.passed, diff.verdict = evaluate_diff_gate(diff, fail_on_new)
    return diff


def _run_directory(result_path: str) -> Path:
    path = Path(result_path)
    return path if path.is_dir() else path.parent


def compare_runs(
    baseline_target: str | Path,
    candidate_target: str | Path,
    *,
    fail_on_new: str = "P0",
    max_visual_diff_pct: float | None = None,
    ignore_regions: list[str | IgnoreRegion] | None = None,
    heatmap_dir: str | Path | None = None,
    min_ssim: float | None = None,
    include_keyframes: bool = False,
    quarantine_steps: set[str] | None = None,
    allow_external_snapshots: bool = False,
) -> RunDiffResult:
    """Load patrol or stress results from files or run directories and compare them."""
    baseline, baseline_path = load_patrol_result_json(baseline_target)
    candidate, candidate_path = load_patrol_result_json(candidate_target)
    return compare_run_dicts(
        baseline,
        candidate,
        baseline_path=str(baseline_path),
        candidate_path=str(candidate_path),
        fail_on_new=fail_on_new,
        max_visual_diff_pct=max_visual_diff_pct,
        ignore_regions=ignore_regions,
        heatmap_dir=heatmap_dir,
        min_ssim=min_ssim,
        include_keyframes=include_keyframes,
        allow_external_snapshots=allow_external_snapshots,
        quarantine_steps=quarantine_steps,
    )


def public_labels_for_diff(run: dict[str, Any]) -> dict[str, str]:
    labels = run.get("build_meta")
    if not isinstance(labels, dict):
        return {}
    return {str(key)[:128]: str(value)[:512] for key, value in list(labels.items())[:128]}


def evaluate_diff_gate(diff: RunDiffResult, fail_on_new: str = "P0") -> tuple[bool, str]:
    """Evaluate finding, completion, and visual regression thresholds."""
    threshold = fail_on_new.upper()
    if threshold != "NONE" and threshold not in _SEVERITY_ORDER:
        raise ValueError(f"Invalid fail-on-new value {fail_on_new!r}. Expected NONE, P0, P1, or P2.")

    if diff.incomplete:
        return False, "Diff gate failed: " + ", ".join(diff.incomplete)
    reasons = []
    options = f"--fail-on-new {threshold}"
    if threshold != "NONE":
        for severity in _SEVERITIES[: _SEVERITY_ORDER[threshold] + 1]:
            count = diff.new_severity_counts.get(severity, 0)
            if count > 0:
                reasons.append(f"{count} new {severity} finding(s)")
        base_failed = diff.steps_baseline["total"] - diff.steps_baseline["passed"]
        cand_failed = diff.steps_candidate["total"] - diff.steps_candidate["passed"]
        if cand_failed > base_failed:
            unit = {"single": "steps", "stress": "clients", "mixed": "steps/clients"}[diff.mode]
            reasons.append(f"failed {unit} increased from {base_failed} to {cand_failed}")
    quarantine = set(diff.quarantine_steps)
    gated_visual_diffs = [
        item for item in diff.visual_diffs
        if item.label not in quarantine and re.sub(r"#\d+$", "", item.label) not in quarantine
    ]
    if diff.max_visual_diff_pct is not None or diff.min_ssim is not None:
        expected = [
            item for item in gated_visual_diffs
            if getattr(item, "baseline_expected", None) is not False and item.status != "added"
        ]
        valid_pairs = [
            item for item in expected if item.status in {"unchanged", "changed", "regressed"}
        ]
        if not valid_pairs and (gated_visual_diffs or not diff.visual_diffs):
            reasons.append("0 valid visual snapshot pairs")
        for item in expected:
            if item.status == "removed":
                reasons.append(f"{item.label}: baseline snapshot missing from candidate")
            elif item.status == "unavailable":
                reasons.append(f"{item.label}: {item.detail or 'snapshot evidence unavailable'}")
            elif item.status == "size_mismatch":
                reasons.append(f"{item.label}: visual snapshot changed dimensions")
            elif diff.min_ssim is not None and item.ssim is None:
                reasons.append(f"{item.label}: SSIM unavailable")
    if diff.max_visual_diff_pct is not None:
        limit = diff.max_visual_diff_pct
        options += f", --max-visual-diff {limit:.2f}%"
        regressed = sum(
            item.status in {"changed", "regressed", "unchanged"} and item.changed_pct > limit
            for item in gated_visual_diffs
        )
        if regressed:
            reasons.append(f"{regressed} visual snapshot(s) exceeded {limit:.2f}% diff limit")
    if diff.min_ssim is not None:
        limit = diff.min_ssim
        options += f", --min-ssim {limit:g}"
        below_limit = [
            f"{item.label} ({item.ssim:.4f})"
            for item in gated_visual_diffs
            if item.ssim is not None and item.ssim < limit
        ]
        if below_limit:
            reasons.append(f"SSIM below {limit:g} for {', '.join(below_limit)}")
    if threshold == "NONE" and diff.max_visual_diff_pct is None and diff.min_ssim is None:
        return True, "Diff gate disabled (--fail-on-new none)"
    if reasons:
        return False, f"Diff gate failed ({options}): {', '.join(reasons)}"
    return True, f"Diff gate passed ({options})"


def _markdown_text(value: Any) -> str:
    text = escape(" ".join(str(value).split()))
    return re.sub(r"([\\|`*_\[\]~!#])", r"\\\1", text)


def _markdown_code(value: str) -> str:
    text = re.sub(r"[\r\n\t]+", " ", value)
    fence = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    if text.startswith("`") or text.endswith("`") or (
        text.startswith(" ") and text.endswith(" ") and text.strip()
    ):
        text = f" {text} "
    return f"{fence}{text}{fence}"


def _markdown_row(*cells: Any) -> str:
    return "| " + " | ".join(_markdown_text(cell) for cell in cells) + " |"


def _format_decimal(value: float | None, *, signed: bool = False, suffix: str = "") -> str:
    if value is None:
        return "—"
    return format(value, "+.2f" if signed else ".2f") + suffix


def render_diff_markdown(
    diff: RunDiffResult, *, title: str = "OpenPlaytest Regression Diff", max_findings: int = 20
) -> str:
    """Render a Markdown summary for a regression comparison."""
    badge, color = ("No Regressions", "brightgreen") if diff.passed else ("Regression Detected", "red")
    badge_url = f"https://img.shields.io/badge/OpenPlaytest-{badge.replace(' ', '%20')}-{color}.svg"
    lines = [DIFF_SUMMARY_MARKER, f"# {_markdown_text(title)}", "", f"![{badge}]({badge_url})", ""]
    if diff.warnings:
        lines.extend(f"> **Warning:** {_markdown_text(warning)}" for warning in diff.warnings)
        lines.append("")
    for label, run_id, project, path in (
        ("Baseline", diff.baseline_run_id, diff.baseline_project, diff.baseline_path),
        ("Candidate", diff.candidate_run_id, diff.candidate_project, diff.candidate_path),
    ):
        metadata = [_markdown_text(value) for value in (run_id, project) if value]
        if path:
            metadata.append(_markdown_code(path))
        lines.append(f"- **{label}:** " + (" · ".join(metadata) or "—"))
    lines.extend((
        f"- **Mode:** {_markdown_text(diff.mode)}",
        f"- **New / Fixed / Persisting:** {len(diff.new_findings)} / "
        f"{len(diff.fixed_findings)} / {len(diff.persisting_findings)}",
    ))

    if diff.baseline_build or diff.candidate_build:
        lines.extend(("", "## Build", "", "| Field | Baseline | Candidate |", "| --- | --- | --- |"))
        for key in sorted(diff.baseline_build.keys() | diff.candidate_build.keys()):
            lines.append(_markdown_row(key, diff.baseline_build.get(key, "—"), diff.candidate_build.get(key, "—")))

    if diff.telemetry_deltas:
        lines.extend((
            "", "## Telemetry Delta", "",
            "| Metric | Baseline | Candidate | Delta | Change | Direction |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
        ))
        for delta in diff.telemetry_deltas:
            unit = f" {delta.unit}" if delta.unit else ""
            lines.append(_markdown_row(
                delta.label,
                _format_decimal(delta.baseline, suffix=unit),
                _format_decimal(delta.candidate, suffix=unit),
                _format_decimal(delta.delta, signed=True, suffix=unit),
                _format_decimal(delta.pct_change, signed=True, suffix="%"),
                delta.direction,
            ))

    if diff.visual_diffs:
        lines.extend((
            "", "## Visual Snapshot Diff", "",
            "| Snapshot | Status | Changed % | RMSE | SSIM | Dimensions |",
            "| --- | --- | ---: | ---: | ---: | --- |",
        ))
        for item in diff.visual_diffs:
            sizes = [f"{width}×{height}" for width, height in dict.fromkeys(
                size for size in (item.baseline_size, item.candidate_size) if size is not None
            )]
            lines.append(_markdown_row(
                item.label,
                item.status,
                _format_decimal(item.changed_pct, suffix="%"),
                _format_decimal(item.rmse),
                f"{item.ssim:.4f}" if item.ssim is not None else "—",
                " → ".join(sizes) or "—",
            ))

    lines.extend(("", "## New Regressions", ""))
    shown = diff.new_findings[: max(0, max_findings)]
    if diff.new_findings:
        lines.extend((
            "| Severity | Category | Title | Source | Count | Clients |",
            "| --- | --- | --- | --- | ---: | --- |",
        ))
        for finding in shown:
            lines.append(_markdown_row(
                finding.severity, finding.category, finding.title, finding.source,
                finding.candidate_count, ", ".join(finding.client_ids),
            ))
        if len(shown) < len(diff.new_findings):
            lines.extend(("", f"... and {len(diff.new_findings) - len(shown)} more"))
    else:
        lines.append("No new findings.")

    if diff.fixed_findings:
        counts = " · ".join(f"{severity}: {diff.fixed_severity_counts.get(severity, 0)}" for severity in _SEVERITIES)
        lines.extend(("", "## Fixed Findings", "", f"{len(diff.fixed_findings)} fixed ({counts})."))
    lines.extend(("", "## Gate verdict", "", _markdown_text(diff.verdict)))
    return "\n".join(lines)


def write_diff_bundle(
    diff: RunDiffResult,
    output_dir: str | Path,
    *,
    title: str = "OpenPlaytest Regression Diff",
    embed_max_width: int = 960,
    external_assets: bool = False,
) -> dict[str, str]:
    """Write the JSON result and its Markdown and HTML reports."""
    from openplaytest.core import diff_report

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    heatmaps = _heatmap_paths([item.label for item in diff.visual_diffs], directory / "visual_diffs")
    regions = [parse_ignore_region(region) for region in diff.ignore_regions]
    for item in diff.visual_diffs:
        if item.heatmap_path or not item.baseline_path or not item.candidate_path:
            continue
        if item.status in {"size_mismatch", "unavailable"}:
            continue
        comparison = compare_png_files(
            item.label,
            Path(item.baseline_path),
            Path(item.candidate_path),
            heatmap_out=heatmaps[item.label],
            ignore_regions=regions,
            baseline_root=_run_directory(diff.baseline_path),
            candidate_root=_run_directory(diff.candidate_path),
            allow_external_snapshots=diff.allow_external_snapshots,
        )
        item.heatmap_path = comparison.heatmap_path

    json_path = directory / "diff_result.json"
    md_path = directory / "diff_summary.md"
    html_path = directory / "diff_report.html"
    json_path.write_text(json.dumps(diff.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_diff_markdown(diff, title=title) + "\n", encoding="utf-8")
    report_options = {"embed_max_width": embed_max_width, "external_assets": external_assets}
    generate_options = _supported_report_options(diff_report.generate_diff_html, report_options)
    render_html = getattr(diff_report, "render_diff_html", None)
    render_options = _supported_report_options(render_html, report_options) if render_html else {}
    if render_options.keys() - generate_options.keys():
        html_path.write_text(render_html(diff, title=title, **render_options), encoding="utf-8")
    else:
        diff_report.generate_diff_html(diff, html_path, title=title, **generate_options)
    return {"json": str(json_path), "markdown": str(md_path), "html": str(html_path)}


def _supported_report_options(renderer, options: dict[str, Any]) -> dict[str, Any]:
    parameters = signature(renderer).parameters
    if any(parameter.kind == Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return options
    return {
        key: value for key, value in options.items()
        if key in parameters and parameters[key].kind != Parameter.POSITIONAL_ONLY
    }
