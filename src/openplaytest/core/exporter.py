"""Export patrol findings as Markdown for coding agents or GitHub Issues."""

from __future__ import annotations

import json
import re
from pathlib import Path
from shlex import quote
from typing import Any

from openplaytest.ci_summary import load_patrol_result_json
from openplaytest.core.replay import load_repro_actions

EXPORT_FORMATS = ("agent-brief", "github-issue")
_SEVERITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "INFO": 3}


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
    for index, action in enumerate(actions, 1):
        timestamp = action.get("ts")
        elapsed = timestamp - start if isinstance(timestamp, (int, float)) else 0.0
        kind = action.get("type", "action")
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
        steps.append(f"{index}. [{elapsed:.2f}s] {step}")
    return "\n".join(steps)


def _code_block(content: str, language: str = "text") -> str:
    fences = re.findall(r"``+", content)
    fence = "`" * max(3, 1 + max(map(len, fences), default=0))
    return f"{fence}{language}\n{content}\n{fence}"


def _context(finding: dict[str, Any], key: str) -> str:
    lines = finding.get(key) or []
    return _code_block("\n".join(lines) or "No logs recorded.")


def _verification(
    data: dict[str, Any], run_dir: Path, config_hint: str, fingerprint: str
) -> str:
    if data.get("live"):
        return "Save a patrol run to generate a repro-verify command."
    command = (
        f"openplaytest repro-verify {quote(str(run_dir))} "
        f"--config {quote(config_hint)} --finding {quote(fingerprint)}"
    )
    return _code_block(command, "sh")


def _issue_title(finding: dict[str, Any]) -> str:
    return f"[{finding['severity']}] {finding['title']} ({finding['fingerprint']})"


def _markdown(sections: list[str]) -> str:
    return "\n\n".join(sections) + "\n"


def render_agent_brief(
    data: dict[str, Any],
    run_dir: Path,
    *,
    finding_fingerprint: str | None = None,
    config_hint: str = "openplaytest.toml",
) -> str:
    """Render the findings, evidence, and commands a coding agent needs."""
    findings = _findings(data, finding_fingerprint)
    run_id = data.get("run_id", run_dir.name)
    sections = [f"# OpenPlaytest Agent Brief — {run_id}"]
    if not findings:
        sections.append("No findings.")
    for finding in findings:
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
                        f"- **Fingerprint:** `{fingerprint}`",
                        f"- **Source:** {finding.get('source', 'Unknown')}",
                        f"- **Occurrences:** {finding.get('count', 1)}",
                        f"- **Run ID:** {run_id}",
                    ]
                ),
                "### Sample Message / Error Summary",
                _code_block(finding.get("sample_message") or "No sample message recorded."),
                "### Reproduction Steps",
                _reproduction_steps(finding, replay),
                "### Client Context / Stack Trace",
                _context(finding, "client_context"),
                "### Correlated Server Context (±5s)",
                _context(finding, "server_context"),
                "### Evidence",
                f"- **Keyframe Screenshot:** `{screenshot}`\n"
                f"- **Replay Clip:** `{replay or 'Unavailable'}`",
                "### Re-Verification Commands",
                _verification(data, run_dir, config_hint, fingerprint),
            ]
        )
        if replay is not None:
            sections.append(
                _code_block(f"openplaytest replay {quote(str(replay))} --dry-run", "sh")
            )
    return _markdown(sections)


def render_github_issue(
    data: dict[str, Any],
    run_dir: Path,
    *,
    finding_fingerprint: str | None = None,
    config_hint: str = "openplaytest.toml",
) -> str:
    """Render a GitHub Issue draft for each selected finding."""
    findings = _findings(data, finding_fingerprint)
    run_id = data.get("run_id", run_dir.name)
    if not findings:
        return _markdown([f"# OpenPlaytest Issues — {run_id}", "No findings."])
    issues = []
    for finding in findings:
        replay = _replay_path(finding, run_dir)
        metadata = {
            "Severity": finding["severity"],
            "Category": finding["category"],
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
        issues.append(
            _markdown(
                [
                    f"# {_issue_title(finding)}",
                    "\n".join(["| Field | Value |", "| --- | --- |", *rows]),
                    "## Error Summary",
                    _code_block(finding.get("sample_message") or "No sample message recorded."),
                    "## Reproduction Steps",
                    _reproduction_steps(finding, replay),
                    "<details><summary>Client Logs / Stack Trace</summary>\n\n"
                    + _context(finding, "client_context")
                    + "\n\n</details>",
                    "<details><summary>Correlated Server Logs (±5s)</summary>\n\n"
                    + _context(finding, "server_context")
                    + "\n\n</details>",
                    "## Evidence",
                    f"- **Screenshot:** `{screenshot}`\n"
                    f"- **Replay:** `{replay or 'Unavailable'}`\n"
                    f"- **Report:** {report}",
                    "## Verification",
                    _verification(data, run_dir, config_hint, finding["fingerprint"]),
                ]
            )
        )
    return "\n---\n\n".join(issues)


def export_run(
    target: str | Path,
    *,
    fmt: str = "agent-brief",
    finding_fingerprint: str | None = None,
    out_path: str | Path | None = None,
    config_hint: str = "openplaytest.toml",
) -> tuple[str, Path | None]:
    """Load a saved patrol and optionally write the rendered Markdown to disk."""
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"Unsupported export format: {fmt!r}")
    data, result_path = load_patrol_result_json(target)
    render = render_agent_brief if fmt == "agent-brief" else render_github_issue
    markdown = render(
        data, result_path.parent, finding_fingerprint=finding_fingerprint, config_hint=config_hint
    )
    out = Path(out_path) if out_path else None
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(markdown, encoding="utf-8")
    return markdown, out
