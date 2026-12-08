"""Export patrol findings as Markdown for coding agents or GitHub Issues."""

from __future__ import annotations

import json
import os
import re
from itertools import groupby
from pathlib import Path
from shlex import quote
from typing import Any

from openplaytest.ci_summary import load_patrol_result_json
from openplaytest.core.replay import load_repro_actions

EXPORT_FORMATS = ("agent-brief", "github-issue")
_SEVERITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "INFO": 3}
_TRUNCATION_NOTICE = "[Export truncated: character limit reached.]"


def _findings(data: dict[str, Any], fingerprint: str | None) -> list[dict[str, Any]]:
    findings = data.get("findings", [])
    if fingerprint is not None:
        for finding in findings:
            if finding.get("fingerprint") == fingerprint:
                return [finding]
        raise ValueError(f"Finding fingerprint not found: {fingerprint!r}")
    return sorted(findings, key=lambda item: _SEVERITY_ORDER.get(item.get("severity"), 4))


def _replay_path(finding: dict[str, Any], run_dir: Path) -> Path | None:
    value = finding.get("replay_path")
    if not value:
        return None
    path = Path(value)
    if path.is_absolute() or (not run_dir.is_absolute() and path.is_relative_to(run_dir)):
        return path
    local_path = run_dir / path
    # The recorder can store a path already prefixed with the run directory.
    if local_path.exists() or not path.exists():
        return local_path
    return path


def _reproduction_steps(finding: dict[str, Any], replay: Path | None) -> str:
    actions = finding.get("repro_actions") or []
    if not actions and replay is not None:
        trace = replay if replay.suffix.lower() == ".jsonl" else replay / "repro.jsonl"
        if trace.is_file():
            actions, _ = load_repro_actions(trace)
    if not actions:
        return "No reproduction actions recorded."

    start = next(
        (action["ts"] for action in actions if isinstance(action.get("ts"), (int, float))),
        0.0,
    )
    steps = []
    groups = groupby(actions, key=lambda action: action.get("type", "action"))
    for kind, group in groups:
        if kind == "move_keys_tick":
            ticks = list(group)
            if len(ticks) > 1:
                timestamp = ticks[0].get("ts")
                elapsed = timestamp - start if isinstance(timestamp, (int, float)) else 0.0
                steps.append(f"{len(steps) + 1}. [{elapsed:.2f}s] move_keys_tick ({len(ticks)} ticks)")
                continue
            group = iter(ticks)
        for action in group:
            steps.append(_reproduction_step(len(steps) + 1, start, kind, action))
    return "\n".join(steps)


def _reproduction_step(index: int, start: float, kind: str, action: dict[str, Any]) -> str:
    timestamp = action.get("ts")
    elapsed = timestamp - start if isinstance(timestamp, (int, float)) else 0.0
    payload = action.get("payload") or {}
    parts = []
    if kind == "invoke":
        target = payload.get("action") or payload.get("target")
        if target:
            parts.append(str(target))
            payload = {
                key: value for key, value in payload.items() if key not in {"action", "target"}
            }
    for key, value in payload.items():
        display = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        parts.append(f"{key}={display}")
    details = ": " + " ".join(parts) if parts else ""
    step = f"{kind}{details}".replace("\r", " ").replace("\n", " ")
    return f"{index}. [{elapsed:.2f}s] {step}"


def _code_block(content: str, language: str = "text") -> str:
    fences = re.findall(r"``+", content)
    fence = "`" * max(3, 1 + max(map(len, fences), default=0))
    return f"{fence}{language}\n{content}\n{fence}"


def _context(finding: dict[str, Any], key: str, max_lines: int) -> str:
    lines = finding.get(key) or []
    shown = lines[:max(0, max_lines)]
    block = _code_block("\n".join(shown) or "No logs recorded.") if shown or not lines else ""
    if len(shown) < len(lines):
        notice = f"[{len(lines) - len(shown)} context line(s) omitted.]"
        return f"{block}\n\n{notice}" if block else notice
    return block


def _shell_arg(value: str) -> str:
    if os.name != "nt":
        return quote(value)
    if re.fullmatch(r"[\w./:\\-]+", value):
        return value
    return '"' + re.sub(r'([`"$])', r'`\1', value) + '"'


def _verification(
    data: dict[str, Any], run_dir: Path, config_hint: str, fingerprint: str
) -> str:
    if data.get("live"):
        return "Save a patrol run to generate a repro-verify command."
    command = (
        f"openplaytest repro-verify {_shell_arg(str(run_dir))} "
        f"--config {_shell_arg(config_hint)} --finding {_shell_arg(fingerprint)}"
    )
    return _code_block(command, "powershell" if os.name == "nt" else "sh")


def _issue_title(finding: dict[str, Any]) -> str:
    return f"[{finding['severity']}] {finding['title']} ({finding['fingerprint']})"


def _markdown(sections: list[str], max_chars: int) -> str:
    size = sum(map(len, sections)) + 2 * len(sections) - 1
    if size <= max_chars:
        return "\n\n".join(sections) + "\n"
    notice = _TRUNCATION_NOTICE + "\n"
    remaining = max_chars - len(notice)
    if remaining < 0:
        return notice[:max(0, max_chars)]
    kept = []
    for section in sections:
        cost = len(section) + 2
        if cost > remaining:
            break
        kept.append(section)
        remaining -= cost
    return "\n\n".join([*kept, notice])


def render_agent_brief(
    data: dict[str, Any],
    run_dir: Path,
    *,
    finding_fingerprint: str | None = None,
    config_hint: str = "openplaytest.toml",
    max_findings: int = 10,
    max_context_lines: int = 30,
    max_chars: int | None = None,
) -> str:
    """Render the findings, evidence, and commands a coding agent needs."""
    findings = _findings(data, finding_fingerprint)
    run_id = data.get("run_id", run_dir.name)
    sections = [f"# OpenPlaytest Agent Brief — {run_id}"]
    if not findings:
        sections.append("No findings.")
    shown = findings[:max(0, max_findings)]
    for finding in shown:
        fingerprint = finding["fingerprint"]
        replay = _replay_path(finding, run_dir)
        screenshot = finding.get("screenshot_path") or "Unavailable"
        sections.extend(
            [
                f"## {_issue_title(finding)}",
                "\n".join(
                    [
                        f"- **Severity:** {finding['severity']}",
                        f"- **Category:** {finding['category']}",
                        f"- **Lifecycle:** {finding.get('lifecycle_state') or 'detected'}",
                        f"- **Fingerprint:** `{fingerprint}`",
                        f"- **Source:** {finding.get('source', 'Unknown')}",
                        f"- **Occurrences:** {finding.get('count', 1)}",
                        f"- **Run ID:** {run_id}",
                    ]
                ),
                "### Sample Message / Error Summary\n\n"
                + _code_block(finding.get("sample_message") or "No sample message recorded."),
                "### Reproduction Steps\n\n" + _reproduction_steps(finding, replay),
                "### Client Context / Stack Trace\n\n"
                + _context(finding, "client_context", max_context_lines),
                "### Correlated Server Context (±5s)\n\n"
                + _context(finding, "server_context", max_context_lines),
                f"### Evidence\n\n- **Keyframe Screenshot:** `{screenshot}`\n"
                f"- **Replay Clip:** `{replay or 'Unavailable'}`",
                "### Re-Verification Commands\n\n"
                + _verification(data, run_dir, config_hint, fingerprint),
            ]
        )
        if replay is not None:
            sections.append(
                _code_block(
                    f"openplaytest replay {_shell_arg(str(replay))} --dry-run",
                    "powershell" if os.name == "nt" else "sh",
                )
            )
    if len(shown) < len(findings):
        sections.append(f"[{len(findings) - len(shown)} finding(s) omitted.]")
    return _markdown(sections, 80000 if max_chars is None else max_chars)


def render_github_issue(
    data: dict[str, Any],
    run_dir: Path,
    *,
    finding_fingerprint: str | None = None,
    config_hint: str = "openplaytest.toml",
    max_findings: int = 10,
    max_context_lines: int = 30,
    max_chars: int | None = None,
) -> str:
    """Render a GitHub Issue draft for each selected finding."""
    findings = _findings(data, finding_fingerprint)
    run_id = data.get("run_id", run_dir.name)
    budget = 60000 if max_chars is None else min(max_chars, 65535)
    if not findings:
        return _markdown([f"# OpenPlaytest Issues — {run_id}", "No findings."], budget)
    sections = []
    shown = findings[:max(0, max_findings)]
    for index, finding in enumerate(shown):
        replay = _replay_path(finding, run_dir)
        metadata = {
            "Severity": finding["severity"],
            "Category": finding["category"],
            "Lifecycle": finding.get("lifecycle_state") or "detected",
            "Fingerprint": finding["fingerprint"],
            "Run ID": run_id,
            "Adapter": data.get("adapter_level", "Unknown"),
            "Brain": data.get("brain_name", "Unknown"),
            "Occurrences": finding.get("count", 1),
        }
        rows = []
        for key, value in metadata.items():
            cell = str(value).replace("|", r"\|")
            rows.append(f"| {key} | {cell} |")
        screenshot = finding.get("screenshot_path") or "Unavailable"
        reports = [f"`{path}`" for path in (data.get("report_paths") or {}).values() if path]
        report = ", ".join(reports) or "Unavailable"
        divider = "---\n\n" if index else ""
        sections.extend(
            [
                f"{divider}# {_issue_title(finding)}",
                "\n".join(["| Field | Value |", "| --- | --- |", *rows]),
                "## Error Summary\n\n"
                + _code_block(finding.get("sample_message") or "No sample message recorded."),
                "## Reproduction Steps\n\n" + _reproduction_steps(finding, replay),
                "<details><summary>Client Logs / Stack Trace</summary>\n\n"
                + _context(finding, "client_context", max_context_lines)
                + "\n\n</details>",
                "<details><summary>Correlated Server Logs (±5s)</summary>\n\n"
                + _context(finding, "server_context", max_context_lines)
                + "\n\n</details>",
                f"## Evidence\n\n- **Screenshot:** `{screenshot}`\n"
                f"- **Replay:** `{replay or 'Unavailable'}`\n"
                f"- **Report:** {report}",
                "## Verification\n\n"
                + _verification(data, run_dir, config_hint, finding["fingerprint"]),
            ]
        )
    if len(shown) < len(findings):
        sections.append(f"[{len(findings) - len(shown)} finding(s) omitted.]")
    return _markdown(sections, budget)


export_agent_brief = render_agent_brief
export_github_issue = render_github_issue


def export_run(
    target: str | Path,
    *,
    fmt: str = "agent-brief",
    finding_fingerprint: str | None = None,
    out_path: str | Path | None = None,
    config_hint: str = "openplaytest.toml",
    max_findings: int = 10,
    max_context_lines: int = 30,
    max_chars: int | None = None,
) -> tuple[str, Path | None]:
    """Load a saved patrol and optionally write the rendered Markdown to disk."""
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"Unsupported export format: {fmt!r}")
    data, result_path = load_patrol_result_json(target)
    render = export_agent_brief if fmt == "agent-brief" else export_github_issue
    markdown = render(
        data,
        result_path.parent,
        finding_fingerprint=finding_fingerprint,
        config_hint=config_hint,
        max_findings=max_findings,
        max_context_lines=max_context_lines,
        max_chars=max_chars,
    )
    out = Path(out_path) if out_path else None
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(markdown, encoding="utf-8")
    return markdown, out
