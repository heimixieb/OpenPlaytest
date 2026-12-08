"""Render patrol and stress results for GitHub Actions and pull requests."""

from __future__ import annotations

import argparse
import json
import os
import re
from collections.abc import Mapping
from html import escape
from pathlib import Path
from typing import Any

SUMMARY_MARKER = "<!-- openplaytest-pr-summary -->"
_SEVERITIES = ("P0", "P1", "P2")


def resolve_result_json(target: str | Path) -> Path:
    path = Path(target)
    if path.is_file():
        return path
    if path.is_dir():
        stress_result = path / "stress_result.json"
        if stress_result.is_file():
            return stress_result
        stress_results = [match for match in path.rglob("stress_result.json") if match.is_file()]
        stress_dirs = {match.parent for match in stress_results}
        matches = stress_results + [
            match
            for match in path.rglob("patrol_result.json")
            if match.is_file()
            and not any(
                parent.name.startswith("client-") and parent.parent in stress_dirs
                for parent in match.parents
            )
        ]
        newest = max(matches, key=lambda match: (match.stat().st_mtime_ns, match.as_posix()), default=None)
        if newest is not None:
            return newest
    raise FileNotFoundError(f"No patrol_result.json or stress_result.json found at {path}")


def load_patrol_result_json(target: str | Path) -> tuple[dict[str, Any], Path]:
    path = resolve_result_json(target)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data, path


def _is_stress_result(data: dict[str, Any]) -> bool:
    return isinstance(data.get("slots"), list) and isinstance(data.get("aggregated_findings"), list)


def _severity_counts(data: dict[str, Any]) -> dict[str, int]:
    is_stress = _is_stress_result(data)
    findings = data.get("aggregated_findings" if is_stress else "findings", [])
    if not findings and not is_stress:
        return {"P0": data.get("p0_count", 0), "P1": data.get("p1_count", 0), "P2": 0}
    counts = dict.fromkeys(_SEVERITIES, 0)
    for finding in findings:
        severity = finding.get("severity")
        if severity in counts:
            counts[severity] += 1
    return counts


def _quarantined_failed_steps(data: dict[str, Any], quarantine_steps: set[str]) -> list[str]:
    steps = data.get("steps") or data.get("step_results") or []
    return [
        step["name"]
        for step in steps
        if isinstance(step, dict)
        and step.get("name") in quarantine_steps
        and step.get("ok") is False
    ]


def evaluate_gate(
    data: dict[str, Any],
    fail_on: str = "P0",
    quarantine_steps: set[str] | None = None,
) -> tuple[bool, str]:
    threshold = fail_on.upper()
    if threshold == "NONE":
        return True, "Gate disabled (--fail-on none)"
    if threshold not in _SEVERITIES:
        raise ValueError(f"Invalid fail-on value {fail_on!r}. Expected NONE, P0, P1, or P2.")

    counts = _severity_counts(data)
    reasons = [
        f"{counts[severity]} {severity} finding(s)"
        for severity in _SEVERITIES[: _SEVERITIES.index(threshold) + 1]
        if counts[severity]
    ]
    is_stress = _is_stress_result(data)
    if is_stress:
        failed_clients = data.get("clients_total", 0) - data.get("clients_passed", 0)
        if failed_clients > 0:
            reasons.append(f"{failed_clients} failed client(s)")
    else:
        failed_steps = data.get("steps_total", 0) - data.get("steps_passed", 0)
        quarantined = (
            _quarantined_failed_steps(data, quarantine_steps)
            if quarantine_steps is not None else []
        )
        failed_steps = max(0, failed_steps - len(quarantined))
        if failed_steps > 0:
            reasons.append(f"{failed_steps} failed step(s)")
    if data.get("ok") is False and not reasons:
        if is_stress or not quarantined:
            reasons.append("stress reported failure" if is_stress else "patrol reported failure")
    if reasons:
        return False, f"Gate failed (--fail-on {threshold}): {', '.join(reasons)}"
    if not is_stress and quarantined:
        return True, f"Gate passed (--fail-on {threshold}); quarantined failed step(s): {', '.join(quarantined)}"
    return True, f"Gate passed (--fail-on {threshold})"


def _markdown_text(value: Any) -> str:
    text = escape(" ".join(str(value).split()))
    return re.sub(r"([\\|`*_\[\]~!])", r"\\\1", text)


def _stress_details(data: dict[str, Any]) -> list[str]:
    lines = [
        f"- **Project:** {_markdown_text(data.get('project_name', '—'))}",
        "- **Mode:** Multi-Client Stress",
        f"- **Elapsed:** {data.get('elapsed_sec', 0):.2f} s",
        f"- **Clients passed:** {data.get('clients_passed', 0)}/{data.get('clients_total', 0)}",
        "",
        "## Clients",
        "",
        "| Client | Port | Status | Steps | Findings | Elapsed |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    for slot in data["slots"]:
        cells = [
            slot.get("client_id", "—"),
            slot.get("port", "—"),
            "Passed" if slot.get("ok") else "Failed",
            f"{slot.get('steps_passed', 0)}/{slot.get('steps_total', 0)}",
            slot.get("findings_count", 0),
            f"{slot.get('elapsed_sec', 0):.2f} s",
        ]
        lines.append("| " + " | ".join(_markdown_text(cell) for cell in cells) + " |")
    return lines


def render_pr_summary(
    data: dict[str, Any],
    *,
    title: str = "OpenPlaytest Report",
    fail_on: str = "P0",
    max_findings: int = 15,
    quarantine_steps: set[str] | None = None,
) -> str:
    _, verdict = evaluate_gate(data, fail_on, quarantine_steps)
    run_ok = data["ok"] if "ok" in data else evaluate_gate(data)[0]
    status, color = ("Passed", "brightgreen") if run_ok else ("Failed", "red")
    counts = _severity_counts(data)
    is_stress = _is_stress_result(data)
    findings = data.get("aggregated_findings" if is_stress else "findings") or []
    unique = data.get("findings_unique", len(findings))
    total = data.get("findings_total", sum(finding.get("count", 1) for finding in findings))
    lines = [
        SUMMARY_MARKER,
        f"# {_markdown_text(title)}",
        "",
        f"![{status}](https://img.shields.io/badge/OpenPlaytest-{status}-{color}.svg)",
        "",
        f"- **Run ID:** {_markdown_text(data.get('run_id', '—'))}",
    ]
    if is_stress:
        lines.extend(_stress_details(data))
    else:
        lines.extend((
            f"- **Adapter:** {_markdown_text(data.get('adapter_level', '—'))}",
            f"- **Brain:** {_markdown_text(data.get('brain_name', '—'))}",
            f"- **Elapsed:** {data.get('elapsed_sec', 0):.2f} s",
            f"- **Steps passed:** {data.get('steps_passed', 0)}/{data.get('steps_total', 0)}",
        ))
    lines.extend((
        "",
        "## Aggregated Findings" if is_stress else "## Findings",
        "",
        f"**P0:** {counts['P0']} · **P1:** {counts['P1']} · **P2:** {counts['P2']}",
        f"({unique} unique / {total} total)",
        "",
    ))
    shown = findings[: max(0, max_findings)]
    if shown:
        header = "| Severity | Category | Title | Source | Count |"
        separator = "| --- | --- | --- | --- | ---: |"
        if is_stress:
            header += " Clients |"
            separator += " --- |"
        header += " Message | Fingerprint |"
        separator += " --- | --- |"
        lines.extend((header, separator))
        for finding in shown:
            cells = [finding.get(key, "") for key in ("severity", "category", "title", "source")]
            cells.append(finding.get("count", 1))
            if is_stress:
                client_ids = (finding.get("meta") or {}).get("client_ids") or []
                cells.append(", ".join(map(str, client_ids)))
            message = " ".join(str(finding.get("sample_message") or "").split())
            if len(message) > 100:
                message = message[:97] + "..."
            cells.extend((message, str(finding.get("fingerprint") or "")[:10]))
            lines.append("| " + " | ".join(_markdown_text(cell) for cell in cells) + " |")
    if len(shown) < len(findings):
        lines.extend(("", f"... and {len(findings) - len(shown)} more"))
    elif not findings:
        lines.append("No finding details available." if unique or any(counts.values()) else "No findings recorded.")

    telemetry = {} if is_stress else data.get("telemetry") or {}
    highlights = (
        ("fps_min", "FPS min", ""),
        ("fps_avg", "FPS avg", ""),
        ("fps_max", "FPS max", ""),
        ("memory_baseline_mb", "Memory baseline", " MB"),
        ("memory_peak_mb", "Memory peak", " MB"),
    )
    metrics = [
        f"- **{label}:** {telemetry[key]:.2f}{unit}"
        for key, label, unit in highlights
        if telemetry.get(key) is not None
    ]
    if metrics:
        lines.extend(("", "## Telemetry", "", *metrics))
    if quarantine_steps is not None and not is_stress:
        quarantined = _quarantined_failed_steps(data, quarantine_steps)
        if quarantined:
            lines.extend(("", "## Quarantined Flaky Steps", ""))
            lines.extend(f"- {_markdown_text(name)}" for name in quarantined)
    lines.extend(("", "## Gate verdict", "", verdict))
    return "\n".join(lines)


def append_github_step_summary(
    markdown: str, env: Mapping[str, str] | None = None
) -> Path | None:
    destination = (os.environ if env is None else env).get("GITHUB_STEP_SUMMARY")
    if not destination:
        return None
    path = Path(destination)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(markdown + "\n")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--fail-on", default="P0")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--append-step-summary", action="store_true")
    args = parser.parse_args()

    try:
        data, result_path = load_patrol_result_json(args.target)
        markdown = render_pr_summary(data, fail_on=args.fail_on)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown + "\n", encoding="utf-8")
        if args.append_step_summary:
            append_github_step_summary(markdown)
        if output := os.environ.get("GITHUB_OUTPUT"):
            passed, _ = evaluate_gate(data, args.fail_on)
            with Path(output).open("a", encoding="utf-8") as handle:
                handle.write(f"passed={str(passed).lower()}\n")
                handle.write(f"result-json={result_path}\n")
                handle.write(f"summary-file={args.out}\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"openplaytest summarize: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
