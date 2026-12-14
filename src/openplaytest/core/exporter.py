"""Export patrol findings as Markdown for coding agents or GitHub Issues."""

from __future__ import annotations

import json
import os
import re
from html import escape
from itertools import groupby, islice
from pathlib import Path
from shlex import quote
from typing import Any
from unicodedata import category

from openplaytest.ci_summary import load_patrol_result_json
from openplaytest.core.replay import load_repro_actions

EXPORT_FORMATS = ("agent-brief", "github-issue")
_SEVERITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "INFO": 3}
_TRUNCATION_NOTICE = "[Export truncated: character limit reached.]"


def _bounded(value: Any, limit: int) -> str:
    text = str(value)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _single_line(value: Any, limit: int) -> str:
    text = _bounded(value, limit)
    return " ".join(
        "".join(" " if category(char) in {"Cc", "Cs"} else char for char in text).split()
    )


def _markdown_text(value: Any, limit: int = 2000) -> str:
    text = escape(_single_line(value, limit), quote=False)
    text = re.sub(r"([\\\x60\[\]*~])", r"\\\1", text)
    return re.sub(r"^(\d*[.)]|[#\x2b-])(?= |$)", lambda m: (
        m[0][:-1] + "\\" + m[0][-1]
    ), text)


def _markdown_cell(value: Any, limit: int = 2000) -> str:
    return _markdown_text(value, limit).replace("|", r"\|")


def _markdown_code(value: Any) -> str:
    text = _single_line(value, 512)
    if not text:
        return ""
    delimiter = "\x60"
    fence = delimiter * (1 + max(map(len, re.findall(delimiter + "+", text)), default=0))
    if text.startswith(delimiter) or text.endswith(delimiter):
        text = f" {text} "
    return f"{fence}{text}{fence}"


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
        if len(steps) >= 40:
            steps.append("[Additional reproduction steps omitted.]")
            break
        if kind == "move_keys_tick":
            first = next(group)
            count = 1 + sum(1 for _ in group)
            if count > 1:
                timestamp = first.get("ts")
                elapsed = timestamp - start if isinstance(timestamp, (int, float)) else 0.0
                steps.append(f"{len(steps) + 1}. [{elapsed:.2f}s] move_keys_tick ({count} ticks)")
                continue
            group = iter((first,))
        for action in group:
            if len(steps) >= 40:
                steps.append("[Additional reproduction steps omitted.]")
                return "\n".join(steps)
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
            parts.append(_bounded(target, 160))
            payload = {
                key: value for key, value in payload.items() if key not in {"action", "target"}
            }
    for key, value in islice(payload.items(), 12):
        display = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        parts.append(f"{_bounded(key, 64)}={_bounded(display, 160)}")
    details = ": " + " ".join(parts) if parts else ""
    step = f"{kind}{details}".replace("\r", " ").replace("\n", " ")
    return f"{index}. [{elapsed:.2f}s] {_markdown_text(step, 240)}"


def _code_block(content: str, language: str = "text") -> str:
    content = _bounded(content, 12000)
    fences = re.findall(r"``+", content)
    fence = "`" * max(3, 1 + max(map(len, fences), default=0))
    return f"{fence}{language}\n{content}\n{fence}"


def _context(finding: dict[str, Any], key: str, max_lines: int) -> str:
    lines = finding.get(key) or []
    limit = max(0, min(max_lines, 40))
    shown = []
    consumed = 0
    for value, group in islice(groupby(lines), limit):
        count = sum(1 for _ in group)
        consumed += count
        suffix = f" … (repeated {count - 1} more times)" if count > 1 else ""
        shown.append(_bounded(value, 400) + suffix)
    block = _code_block("\n".join(shown) or "No logs recorded.") if shown or not lines else ""
    if consumed < len(lines):
        notice = f"[{len(lines) - consumed} context line(s) omitted.]"
        return f"{block}\n\n{notice}" if block else notice
    return block


def _trigger(finding: dict[str, Any]) -> str:
    meta = finding.get("meta")
    return str(meta.get("step") or "") if isinstance(meta, dict) else ""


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
    if sum(map(len, (str(run_dir), config_hint, fingerprint))) > 700:
        return "Verification command omitted because its arguments exceed the export limit."
    command = (
        f"openplaytest repro-verify {_shell_arg(str(run_dir))} "
        f"--config {_shell_arg(config_hint)} --finding {_shell_arg(fingerprint)}"
    )
    return _code_block(command, "powershell" if os.name == "nt" else "sh")


def _issue_title(finding: dict[str, Any]) -> str:
    return (
        f"[{_markdown_text(finding['severity'], 16)}] "
        f"{_markdown_text(finding['title'], 160)} "
        f"({_markdown_text(finding['fingerprint'], 80)})"
    )


def _markdown(sections: list[str], max_chars: int, max_bytes: int) -> str:
    sections = [re.sub(r"[\ud800-\udfff]", "\ufffd", section) for section in sections]
    rendered = "\n\n".join(sections) + "\n"
    if len(rendered) <= max_chars and len(rendered.encode("utf-8")) <= max_bytes:
        return rendered
    notice = _TRUNCATION_NOTICE + "\n"
    remaining_chars = max_chars - len(notice)
    remaining_bytes = max_bytes - len(notice.encode("utf-8"))
    if min(remaining_chars, remaining_bytes) < 0:
        return notice[:max(0, min(max_chars, max_bytes))]
    kept = set()
    # Reserve the title, repro steps, and verification commands before log sections.
    priorities = []
    finding = -1
    for index, section in enumerate(sections):
        priority = _section_priority(section)
        if section.startswith(("## [", "# [", "---\n\n# [")):
            finding += 1
        priorities.append((priority == 3, finding, priority, index))
    order = [index for _, _, _, index in sorted(priorities)]
    for index in order:
        section = sections[index]
        if section.startswith(("### Reproduction Steps\n", "## Reproduction Steps\n")):
            section = _reproduction_section(section, remaining_chars - 2, remaining_bytes - 2)
        char_cost = len(section) + 2
        byte_cost = len(section.encode("utf-8")) + 2
        if char_cost <= remaining_chars and byte_cost <= remaining_bytes:
            sections[index] = section
            kept.add(index)
            remaining_chars -= char_cost
            remaining_bytes -= byte_cost
    return "\n\n".join([*(section for index, section in enumerate(sections) if index in kept), notice])


def _section_priority(section: str) -> int:
    if section.startswith(("# ", "---\n\n# ", "## ")) and "\n\n" not in section.removeprefix("---\n\n"):
        return 0
    if section.startswith(("### Re-Verification Commands\n", "## Verification\n")):
        return 1
    if section.startswith(("### Reproduction Steps\n", "## Reproduction Steps\n")):
        return 2
    return 3


def _reproduction_section(section: str, max_chars: int, max_bytes: int) -> str:
    if len(section) <= max_chars and len(section.encode("utf-8")) <= max_bytes:
        return section
    heading, _, steps = section.partition("\n\n")
    notice = "[Additional reproduction steps omitted.]"
    overhead = heading + "\n\n" + notice
    remaining_chars = max_chars - len(overhead)
    remaining_bytes = max_bytes - len(overhead.encode("utf-8"))
    selected = [heading, ""]
    for step in steps.splitlines():
        char_cost = len(step) + 1
        byte_cost = len(step.encode("utf-8")) + 1
        if char_cost > remaining_chars or byte_cost > remaining_bytes:
            break
        selected.append(step)
        remaining_chars -= char_cost
        remaining_bytes -= byte_cost
    return "\n".join([*selected, notice])


def _run_warning(data: dict[str, Any]) -> list[str]:
    status = "PARTIAL" if data.get("partial") else data.get("status")
    if status not in ("PARTIAL", "ABORTED", "INCONCLUSIVE", "FAIL"):
        return []
    notes = [f"> **Run status — {status}**"]
    for step in data.get("steps") or []:
        if isinstance(step, dict) and not step.get("ok") and step.get("detail"):
            notes.append(f"> {_markdown_text(step.get('name'), 80)} — {_markdown_text(step['detail'], 240)}")
            if len(notes) >= 4:
                break
    return ["\n".join(notes)]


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
    sections = [f"# OpenPlaytest Agent Brief — {_markdown_text(run_id, 100)}"]
    sections.extend(_run_warning(data))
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
                        f"- **Severity:** {_markdown_text(finding['severity'], 80)}",
                        f"- **Category:** {_markdown_text(finding['category'], 160)}",
                        f"- **Lifecycle:** {_markdown_text(finding.get('lifecycle_state') or 'detected', 160)}",
                        f"- **Fingerprint:** {_markdown_code(fingerprint)}",
                        f"- **Source:** {_markdown_text(finding.get('source', 'Unknown'), 160)}",
                        f"- **Occurrences:** {_markdown_text(finding.get('count', 1), 48)}",
                        f"- **Run ID:** {_markdown_text(run_id, 100)}",
                        *([f"- **Step:** {_markdown_text(_trigger(finding), 180)}"] if _trigger(finding) else []),
                    ]
                ),
                "### Sample Message / Error Summary\n\n"
                + _code_block(finding.get("sample_message") or "No sample message recorded."),
                "### Reproduction Steps\n\n" + _reproduction_steps(finding, replay),
                "### Client Context / Stack Trace\n\n"
                + _context(finding, "client_context", max_context_lines),
                "### Correlated Server Context (±5s)\n\n"
                + _context(finding, "server_context", max_context_lines),
                f"### Evidence\n\n- **Keyframe Screenshot:** {_markdown_code(screenshot)}\n"
                f"- **Replay Clip:** {_markdown_code(replay or 'Unavailable')}",
                "### Re-Verification Commands\n\n"
                + _verification(data, run_dir, config_hint, fingerprint),
            ]
        )
        if replay is not None and len(str(replay)) <= 700:
            sections.append(
                _code_block(
                    f"openplaytest replay {_shell_arg(str(replay))} --dry-run",
                    "powershell" if os.name == "nt" else "sh",
                )
            )
    if len(shown) < len(findings):
        sections.append(f"[{len(findings) - len(shown)} finding(s) omitted.]")
    return _markdown(sections, 80000 if max_chars is None else min(max_chars, 80000), 81920)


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
    budget = 60000 if max_chars is None else min(max_chars, 60000)
    if not findings:
        return _markdown([
            f"# OpenPlaytest Issues — {_markdown_text(run_id, 100)}",
            *_run_warning(data), "No findings.",
        ], budget, 65536)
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
            **({"Step": _trigger(finding)} if _trigger(finding) else {}),
        }
        rows = []
        for key, value in metadata.items():
            cell = _markdown_cell(value, 180)
            rows.append(f"| {key} | {cell} |")
        screenshot = finding.get("screenshot_path") or "Unavailable"
        reports = [
            _markdown_code(path) for path in islice((data.get("report_paths") or {}).values(), 5)
            if path
        ]
        report = ", ".join(reports) or "Unavailable"
        divider = "---\n\n" if index else ""
        sections.extend(
            [
                f"{divider}# {_issue_title(finding)}",
                *(_run_warning(data) if not index else []),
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
                f"## Evidence\n\n- **Screenshot:** {_markdown_code(screenshot)}\n"
                f"- **Replay:** {_markdown_code(replay or 'Unavailable')}\n"
                f"- **Report:** {report}",
                "## Verification\n\n"
                + _verification(data, run_dir, config_hint, finding["fingerprint"]),
            ]
        )
    if len(shown) < len(findings):
        sections.append(f"[{len(findings) - len(shown)} finding(s) omitted.]")
    return _markdown(sections, budget, 65536)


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
