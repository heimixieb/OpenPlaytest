"""Render patrol and stress results for GitHub Actions and pull requests."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Mapping
from html import escape
from pathlib import Path
from typing import Any

from openplaytest.types import RunStatus, normalize_run_status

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
    _validate_result(data)
    return data, path


def _is_stress_result(data: dict[str, Any]) -> bool:
    return bool({"slots", "aggregated_findings", "clients_total", "clients_passed"} & data.keys())


def _validate_result(data: Any) -> None:
    if not isinstance(data, dict):
        raise ValueError("Result must be a JSON object")
    result_fields = {
        "run_id", "ok", "status", "mode", "findings", "p0_count", "p1_count",
        "steps", "step_results", "steps_total", "steps_passed", "clients_total",
        "clients_passed", "slots", "aggregated_findings",
    }
    if not result_fields & data.keys():
        raise ValueError("Result must include a known patrol or stress result field")
    for key in ("run_id", "mode"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            raise ValueError(f"Result.{key} must be a non-empty string")
    if "partial" in data and type(data["partial"]) is not bool:
        raise ValueError("Result.partial must be boolean")
    _validate_outcome(data, "Result")
    _validate_elapsed(data, "Result")

    for key in ("steps", "step_results", "findings", "slots", "aggregated_findings"):
        if key not in data:
            continue
        entries = data[key]
        if not isinstance(entries, list):
            raise ValueError(f"Result.{key} must be an array of objects")
        for index, entry in enumerate(entries):
            path = f"Result.{key}[{index}]"
            if not isinstance(entry, dict):
                raise ValueError(f"{path} must be an object")
            if key in ("steps", "step_results"):
                if not isinstance(entry.get("name"), str) or type(entry.get("ok")) is not bool:
                    raise ValueError(f"{path} requires a string name and a boolean ok")
                if "soft_failed" in entry and type(entry["soft_failed"]) is not bool:
                    raise ValueError(f"{path}.soft_failed must be a boolean")
            elif key == "slots":
                if "status" not in entry and "ok" not in entry:
                    raise ValueError(f"{path} requires a status or boolean ok")
                if entry.get("patrol_result") is not None:
                    child = entry["patrol_result"]
                    if not isinstance(child, dict) or _is_stress_result(child):
                        raise ValueError(f"{path}.patrol_result must be a patrol")
                    _validate_result(child)
                _validate_outcome(entry, path)
                _validate_elapsed(entry, path)
            else:
                if entry.get("severity") not in (*_SEVERITIES, "INFO"):
                    raise ValueError(f"{path}.severity must be P0, P1, P2, or INFO")
                _validate_counts(entry, path, ("count",))
                if entry.get("meta") is not None and not isinstance(entry["meta"], dict):
                    raise ValueError(f"{path}.meta must be an object")
                if (entry.get("meta") or {}).get("client_ids") is not None and not isinstance(
                    entry["meta"]["client_ids"], list
                ):
                    raise ValueError(f"{path}.meta.client_ids must be an array")

    _validate_counts(data, "Result", (
        "p0_count", "p1_count", "steps_total", "steps_passed",
        "clients_total", "clients_passed", "findings_unique", "findings_total",
    ))
    for prefix in ("steps", "clients"):
        total, passed = f"{prefix}_total", f"{prefix}_passed"
        if total in data and passed in data and data[passed] > data[total]:
            raise ValueError(f"Result.{passed} exceeds {total}")
    telemetry = data.get("telemetry")
    if telemetry is not None:
        if not isinstance(telemetry, dict):
            raise ValueError("Result.telemetry must be an object")
        for key in ("fps_min", "fps_avg", "fps_max", "memory_baseline_mb", "memory_peak_mb"):
            if telemetry.get(key) is not None:
                _validate_number(telemetry[key], f"Result.telemetry.{key}")


def _validate_outcome(data: dict[str, Any], path: str) -> None:
    if "ok" in data and type(data["ok"]) is not bool:
        raise ValueError(f"{path}.ok must be a boolean")
    if "status" in data:
        status = data["status"]
        if not isinstance(status, str) or not status.strip():
            raise ValueError(f"{path}.status must be a non-empty run status")
        try:
            normalize_run_status(status)
        except ValueError as exc:
            raise ValueError(f"{path}.status: {exc}") from exc


def _validate_counts(data: dict[str, Any], path: str, keys: tuple[str, ...]) -> None:
    for key in keys:
        if key in data and (type(data[key]) is not int or data[key] < 0):
            raise ValueError(f"{path}.{key} must be a non-negative integer")


def _validate_number(value: Any, path: str) -> None:
    if type(value) not in (int, float) or abs(value) > 1e308 or not math.isfinite(value):
        raise ValueError(f"{path} must be a finite number")


def _validate_elapsed(data: dict[str, Any], path: str) -> None:
    if "elapsed_sec" in data:
        _validate_number(data["elapsed_sec"], f"{path}.elapsed_sec")


def _severity_counts(data: dict[str, Any]) -> dict[str, int]:
    findings = data.get("aggregated_findings", data.get("findings", []))
    counts = dict.fromkeys(_SEVERITIES, 0)
    for finding in findings:
        severity = finding["severity"]
        if severity in counts:
            counts[severity] += 1
    for severity in ("P0", "P1"):
        counts[severity] = max(counts[severity], data.get(f"{severity.lower()}_count", 0))
    return counts


def _failed_steps(data: dict[str, Any]) -> tuple[list[str], int]:
    steps = data.get("steps") or data.get("step_results") or []
    failed = [step["name"] for step in steps if not step["ok"] and not step.get("soft_failed")]
    soft_failures = sum(not step["ok"] and step.get("soft_failed", False) for step in steps)
    reported = data.get("steps_total", 0) - data.get("steps_passed", 0)
    return failed, max(len(failed), reported - soft_failures)


def _failed_clients(data: dict[str, Any]) -> int:
    failed = sum(
        normalize_run_status(slot.get("status"), ok=slot.get("ok")) != RunStatus.PASS
        for slot in data.get("slots", [])
    )
    return max(failed, data.get("clients_total", 0) - data.get("clients_passed", 0))


def incomplete_reason(data: dict[str, Any]) -> str:
    """Evidence checks cannot be disabled by a severity or quarantine policy."""
    if data.get("partial"):
        return "partial checkpoint"
    if not any(key in data for key in (
        "status", "ok", "steps_total", "steps", "step_results", "findings", "p0_count",
        "p1_count", "clients_total", "slots", "aggregated_findings",
    )):
        return "missing outcome"
    status = normalize_run_status(data["status"]) if "status" in data else None
    if status in (RunStatus.ABORTED, RunStatus.INCONCLUSIVE):
        return f"run status {status}"
    if status and "ok" in data and (status == RunStatus.PASS) != data["ok"]:
        return "contradictory status and ok"
    stress = _is_stress_result(data)
    if status:
        prefix = "clients" if stress else "steps"
        entries = data.get("slots" if stress else "steps", data.get("step_results"))
        passed_count = sum(bool(x.get("ok")) for x in entries or [])
        if entries is not None and (
            data.get(prefix + "_total", len(entries)) != len(entries)
            or data.get(prefix + "_passed", passed_count) != passed_count
        ):
            return "inconsistent progress counts"
        if status == RunStatus.PASS and (entries == [] or data.get(prefix + "_total") == 0):
            return "zero test coverage"
    findings = data.get("aggregated_findings" if stress else "findings")
    if findings is not None and status:
        if data.get("findings_unique", len(findings)) != len(findings):
            return "inconsistent finding counts"
        total = sum(f.get("count", 1) for f in findings)
        if data.get("findings_total", total) != total:
            return "inconsistent occurrence counts"
        for severity in _SEVERITIES:
            unique = sum(f["severity"] == severity for f in findings)
            if data.get(severity.lower() + "_count", unique) != unique:
                return "inconsistent severity counts"
    for slot in data.get("slots", []):
        child = slot.get("patrol_result") or {}
        if not isinstance(child, dict):
            return "invalid client result"
        if slot.get("ok") is True and child.get("ok") is False:
            return "contradictory client status"
        if slot.get("status") in ("ABORTED", "INCONCLUSIVE") or (
            child and incomplete_reason(child)
        ):
            return "incomplete client patrol"
    failed = _failed_clients(data) if stress else _failed_steps(data)[1]
    if (status == RunStatus.PASS or data.get("ok") is True) and (
        failed or _severity_counts(data)["P0"]
    ):
        return "passing result contradicts failures"
    return ""


def _run_status(data: dict[str, Any]) -> str:
    if incomplete_reason(data):
        return "ABORTED" if str(data.get("status")).upper() == "ABORTED" else "INCONCLUSIVE"
    if "status" in data:
        return normalize_run_status(data["status"])
    failed = _failed_clients(data) if _is_stress_result(data) else _failed_steps(data)[1]
    ok = data.get("ok") is not False and not failed and not _severity_counts(data)["P0"]
    return normalize_run_status(ok=ok)


def _quarantined_failed_steps(data: dict[str, Any], quarantine_steps: set[str]) -> list[str]:
    from openplaytest.core.trend import QuarantineSteps, run_step_scope

    if isinstance(quarantine_steps, QuarantineSteps):
        quarantine_steps = quarantine_steps.for_scope(run_step_scope(data))
    return [name for name in _failed_steps(data)[0] if name in quarantine_steps]


def evaluate_gate(
    data: dict[str, Any],
    fail_on: str = "P0",
    quarantine_steps: set[str] | None = None,
) -> tuple[bool, str]:
    threshold = fail_on.upper()
    if threshold not in (*_SEVERITIES, "NONE"):
        raise ValueError(f"Invalid fail-on value {fail_on!r}. Expected NONE, P0, P1, or P2.")
    _validate_result(data)
    if reason := incomplete_reason(data):
        return False, f"Gate failed: {reason}"
    if threshold == "NONE" and "status" not in data:
        return True, "Gate disabled (--fail-on none)"

    status = _run_status(data)

    counts = _severity_counts(data)
    blocking = () if threshold == "NONE" else _SEVERITIES[: _SEVERITIES.index(threshold) + 1]
    reasons = [f"{counts[severity]} {severity} finding(s)" for severity in blocking if counts[severity]]
    quarantined: list[str] = []
    if status == RunStatus.FAIL:
        if _is_stress_result(data):
            failed_clients = _failed_clients(data)
            if failed_clients:
                reasons.append(f"{failed_clients} failed client(s)")
            elif not reasons:
                reasons.append("stress reported failure")
        else:
            _, failed_steps = _failed_steps(data)
            if quarantine_steps is not None and failed_steps and not reasons and not counts["P0"]:
                candidates = _quarantined_failed_steps(data, quarantine_steps)
                if len(candidates) == failed_steps:
                    quarantined = candidates
            if not quarantined:
                if failed_steps:
                    reasons.append(f"{failed_steps} failed step(s)")
                elif not reasons:
                    reasons.append("patrol reported failure")

    if reasons:
        return False, f"Gate failed (--fail-on {threshold}): {', '.join(reasons)}"
    if quarantined:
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
    for slot in data.get("slots", []):
        cells = [
            slot.get("client_id", "—"),
            slot.get("port", "—"),
            normalize_run_status(slot.get("status"), ok=slot.get("ok", False)),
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
    passed, verdict = evaluate_gate(data, fail_on, quarantine_steps)
    status = _run_status(data)
    badge, color = {
        RunStatus.PASS: ("Passed", "brightgreen"),
        RunStatus.FAIL: ("Failed", "red"),
        RunStatus.INCONCLUSIVE: ("INCONCLUSIVE", "yellow"),
        RunStatus.ABORTED: ("ABORTED", "lightgrey"),
    }[status]
    counts = _severity_counts(data)
    is_stress = _is_stress_result(data)
    findings = data.get("aggregated_findings", data.get("findings", []))
    unique = data.get("findings_unique", len(findings))
    total = data.get("findings_total", sum(finding.get("count", 1) for finding in findings))
    lines = [
        SUMMARY_MARKER,
        f"# {_markdown_text(title)}",
        "",
        f"![{badge}](https://img.shields.io/badge/OpenPlaytest-{badge}-{color}.svg)",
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
    if quarantine_steps is not None:
        from openplaytest.core.trend import QuarantineSteps

        if isinstance(quarantine_steps, QuarantineSteps) and (warning := quarantine_steps.migration_warning):
            lines.extend(("", f"> **Warning** {_markdown_text(warning)}"))
    if passed and status == RunStatus.FAIL and quarantine_steps is not None and not is_stress:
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


def append_github_output(entries: dict[str, Any]) -> None:
    from openplaytest.core.path_safety import format_github_output

    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8", newline="") as handle:
            handle.write(format_github_output(entries))


def add_summary_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("target", type=Path, help="Path to a result JSON file or a runs directory")
    parser.add_argument("--fail-on", default="P0", help="Finding threshold: P0, P1, P2, or none")
    parser.add_argument("--out", type=Path, help="Optional Markdown output file")
    parser.add_argument("--title", default="OpenPlaytest Report")
    parser.add_argument("--quarantine", type=Path, help="Optional flaky_quarantine.json path")
    parser.add_argument("--append-step-summary", action="store_true")


def summarize_command(args: argparse.Namespace) -> int:
    try:
        target = args.target
        if target.is_dir():
            manifests = [p for p in target.glob("batch-*.json") if not p.name.endswith(".summary.json")]
            if len(manifests) > 1:
                raise ValueError("Multiple batches. Specify the batch manifest explicitly.")
            if manifests:
                target = manifests[0]
        is_batch = target.name.startswith("batch-") and target.suffix == ".json"
        if is_batch:
            from openplaytest.core.batch_report import markdown as batch_markdown
            from openplaytest.core.batch_report import summarize_batch

            result_path = target
            data = summarize_batch(target, args.fail_on)
        else:
            data, result_path = load_patrol_result_json(target)
            if not any(k in data for k in ("ok", "steps_total", "clients_total", "p0_count", "p1_count")) and not any(
                data.get(k) for k in ("steps", "step_results", "findings", "slots", "aggregated_findings")
            ):
                raise ValueError("Result lacks execution evidence")
    except (OSError, ValueError) as exc:
        print(f"openplaytest summarize: {exc}", file=sys.stderr)
        return 2

    try:
        quarantine_steps = None
        if args.quarantine is not None:
            from openplaytest.core.trend import load_quarantine

            if is_batch:
                raise ValueError("Batch failures cannot be quarantined")
            quarantine_steps = load_quarantine(args.quarantine)
            if warning := quarantine_steps.migration_warning:
                print(f"Warning           {warning}", file=sys.stderr)
        if is_batch:
            passed = data["passed"]
            verdict = "Batch passed" if passed else "Batch blocked: " + data["reasons"][0]
            markdown = batch_markdown(data, args.title)
        else:
            passed, verdict = evaluate_gate(data, args.fail_on, quarantine_steps)
            markdown = render_pr_summary(
                data, title=args.title, fail_on=args.fail_on, quarantine_steps=quarantine_steps
            )
        outputs = {"passed": str(passed).lower(), "result-json": result_path}
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(markdown + "\n", encoding="utf-8")
            outputs["summary-file"] = args.out
            print(f"Summary           {args.out}")
        else:
            print(markdown)
        if args.append_step_summary:
            append_github_step_summary(markdown)
        append_github_output(outputs)
    except (OSError, ValueError) as exc:
        print(f"openplaytest summarize: {exc}", file=sys.stderr)
        return 1
    print(f"Gate              {verdict}")
    return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_summary_arguments(parser)
    return summarize_command(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
