"""Replay a baseline finding against a candidate and report the verdict."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Any

from openplaytest.brains.base import PatrolOrchestrator
from openplaytest.ci_summary import load_patrol_result_json
from openplaytest.config import PlaytestConfig, load_config
from openplaytest.core.exporter import _markdown_code, _markdown_text
from openplaytest.core.recorder import extract_steps_from_repro

STATUS_VERIFIED_FIXED = "VERIFIED_FIXED"
STATUS_STILL_REPRODUCING = "STILL_REPRODUCING"
STATUS_INCONCLUSIVE = "INCONCLUSIVE"

_SEVERITY_ORDER = ("P0", "P1", "P2", "INFO")
_LOG_CATEGORIES = {"client_error", "server_error"}
_LOG_TIMESTAMP = re.compile(
    r"^\s*\[?(?:\d{4}-\d{2}-\d{2}[T ])?\d{2}:\d{2}:\d{2}"
    r"(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\]?\s+"
)


@dataclass
class ReproVerifyResult:
    status: str
    finding_fingerprint: str
    finding_title: str
    finding_severity: str
    baseline_path: str
    repro_source: str
    steps_replayed: int
    candidate_run_id: str = ""
    candidate_output_dir: str = ""
    matched_fingerprints: list[str] = field(default_factory=list)
    elapsed_sec: float = 0.0
    detail: str = ""
    report_paths: dict[str, str] = field(default_factory=dict)

    @property
    def lifecycle_state(self) -> str:
        return self.status.lower()

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "lifecycle_state": self.lifecycle_state}


def select_target_finding(
    run_data: dict[str, Any], finding_fingerprint: str | None = None
) -> dict[str, Any]:
    findings = run_data.get("findings", [])
    if not findings:
        raise ValueError("Baseline contains no findings")
    if finding_fingerprint is None:
        severity_rank = {severity: rank for rank, severity in enumerate(_SEVERITY_ORDER)}
        return min(
            findings,
            key=lambda finding: (
                not (finding.get("replay_path") or finding.get("repro_actions")),
                severity_rank.get(finding.get("severity"), len(_SEVERITY_ORDER)),
            ),
        )

    for finding in findings:
        if finding.get("fingerprint") == finding_fingerprint:
            return finding
    matches = [
        finding
        for finding in findings
        if finding.get("fingerprint", "").startswith(finding_fingerprint)
    ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValueError(f"Ambiguous finding fingerprint prefix: {finding_fingerprint!r}")
    raise ValueError(f"Finding fingerprint not found: {finding_fingerprint!r}")


def build_repro_steps(
    finding: dict[str, Any], baseline_dir: Path, run_data: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], str]:
    replay_path = finding.get("replay_path")
    if isinstance(replay_path, (str, Path)) and replay_path:
        path = Path(replay_path)
        candidates = (path,) if path.is_absolute() else (baseline_dir / path, path)
        for candidate in dict.fromkeys(candidates):
            try:
                trace = candidate / "repro.jsonl" if candidate.is_dir() else candidate
                if trace.name == "repro.jsonl" and trace.is_file():
                    steps, resolved = extract_steps_from_repro(trace)
                    if steps:
                        return [*steps, {"op": "wait", "seconds": 0.2}], str(resolved)
                    break
            except (OSError, ValueError, KeyError, TypeError):
                break

    sources = [("repro_actions", finding.get("repro_actions")), ("steps", (run_data or {}).get("steps"))]
    if replay_path:
        sources.reverse()
    for name, actions in sources:
        if not isinstance(actions, list) or not actions:
            continue
        try:
            with TemporaryDirectory() as temp_dir:
                trace = Path(temp_dir) / "repro.jsonl"
                with trace.open("w", encoding="utf-8") as stream:
                    for action in actions:
                        if not isinstance(action, dict):
                            continue
                        event = action
                        meta = action.get("meta")
                        if "op" not in action and isinstance(meta, dict) and "op" in meta:
                            action = {**meta, **action}
                        if "type" not in action and "op" in action:
                            event = {"type": "script_step", "payload": action}
                            if "ts" in action:
                                event["ts"] = action["ts"]
                        stream.write(json.dumps(event) + "\n")
                steps, _ = extract_steps_from_repro(trace)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if steps:
            return [*steps, {"op": "wait", "seconds": 0.2}], f"patrol_result.json:{name}"
    return [], ""


def _core_log_message(message: str | None) -> str:
    return " ".join(_LOG_TIMESTAMP.sub("", message or "").casefold().split())


def _fallback_match(baseline: dict[str, Any], candidate: Any) -> str:
    category = baseline.get("category")
    if not category or candidate.category != category:
        return ""
    source = baseline.get("source")
    candidate_source = getattr(candidate, "source", None)
    if source and candidate_source and candidate_source != source:
        return ""
    title = (baseline.get("title") or "").strip()
    same_title = bool(title) and title.casefold() == candidate.title.strip().casefold()
    if category in _LOG_CATEGORIES:
        message = _core_log_message(baseline.get("sample_message"))
        candidate_message = _core_log_message(getattr(candidate, "sample_message", None))
        if message and candidate_message:
            if message != candidate_message:
                return ""
        elif same_title and title.casefold() not in {"client error", "server error"}:
            return "low"
        else:
            return ""
    elif not same_title:
        return ""
    return "high" if source and source == candidate_source else "low"


def _executed_repro_steps(patrol: Any, planned: list[dict[str, Any]]) -> tuple[int, bool]:
    """Read recorded scripted-action results and explicit execution counters."""
    records = summary_count = 0
    direct_actions = []
    interrupted = False
    operations = {entry["op"] for entry in planned}
    for step in patrol.steps:
        name = step.name.casefold()
        meta = getattr(step, "meta", None) or {}
        label = str(meta.get("label") or "").casefold()
        scripted = meta.get("script_step_index") is not None or re.fullmatch(
            r"(?:script(?:ed)?(?:[: _-]+step)?|step)[\[(: _#-]*\d+[\])]*(?:[: _-].*)?",
            name,
        ) or name.startswith(("script:", "scripted:")) or label.startswith(("script:", "scripted:"))
        if scripted:
            records += 1
        else:
            action = meta.get("op") or name
            if isinstance(action, str) and action in operations:
                direct_actions.append(action)
        if scripted or name in {"brain", "run_brain", "scripted", "script"} or name.startswith(
            ("brain:", "brain_", "scripted_", "script_")
        ):
            for key in ("steps_executed", "executed_steps", "steps_replayed"):
                value = meta.get(key)
                if type(value) is int and value >= 0:
                    summary_count = max(summary_count, value)
            interrupted |= bool(meta.get("aborted") or meta.get("interrupted"))
            interrupted |= meta.get("completed") is False
        interrupted |= not step.ok
    for key in ("steps_executed", "executed_steps", "steps_replayed"):
        value = getattr(patrol, key, None)
        if type(value) is int and value >= 0:
            summary_count = max(summary_count, value)
    for recorded, expected in zip(direct_actions, planned, strict=False):
        if recorded != expected["op"]:
            direct_actions = []
            break
    return max(records, summary_count, len(direct_actions)), interrupted


def verify_reproduction(
    baseline_target: str | Path,
    config_or_path: PlaytestConfig | str | Path,
    *,
    finding_fingerprint: str | None = None,
    out_dir: str | Path | None = None,
    orchestrator_factory: Callable[[PlaytestConfig], Any] | None = None,
) -> ReproVerifyResult:
    started = monotonic()
    data, result_path = load_patrol_result_json(baseline_target)
    if data.get("partial") or data.get("status") in ("ABORTED", "INCONCLUSIVE"):
        raise ValueError("Cannot verify a fix against an incomplete patrol")
    finding = select_target_finding(data, finding_fingerprint)
    result = ReproVerifyResult(
        status=STATUS_INCONCLUSIVE,
        finding_fingerprint=finding["fingerprint"],
        finding_title=finding["title"],
        finding_severity=finding["severity"],
        baseline_path=str(result_path),
        repro_source="",
        steps_replayed=0,
    )
    try:
        repro_steps, result.repro_source = build_repro_steps(finding, result_path.parent, data)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result.detail = f"Could not extract reproduction steps: {exc}"
    else:
        if repro_steps:
            cfg = (
                deepcopy(config_or_path)
                if isinstance(config_or_path, PlaytestConfig)
                else load_config(config_or_path)
            )
            cfg.brain.kind = "scripted"
            cfg.brain.script_steps = repro_steps
            category = (finding.get("category") or "").casefold()
            if "deadlock" not in category and "deadlock" not in result.finding_title.casefold():
                cfg.blackbox.relogin_deadlock_check = False
            if out_dir is not None:
                cfg.report.output_dir = str(out_dir)
            try:
                patrol = (orchestrator_factory or PatrolOrchestrator)(cfg).run()
            except Exception as exc:
                result.detail = f"Candidate execution interrupted before producing a run result: {exc}"
            else:
                result.candidate_run_id = patrol.run_id
                result.candidate_output_dir = str(patrol.output_dir)
                result.steps_replayed, interrupted = _executed_repro_steps(patrol, repro_steps)
                exact = [c.fingerprint for c in patrol.findings if c.fingerprint == finding["fingerprint"]]
                fallback = [] if exact else [
                    (c.fingerprint, confidence) for c in patrol.findings
                    if (confidence := _fallback_match(finding, c))
                ]
                result.matched_fingerprints = list(dict.fromkeys(exact or [fp for fp, _ in fallback]))
                startup_failure = next(
                    (step.name for step in patrol.steps
                     if step.name in {"start_runner", "connect_adapter"} and not step.ok),
                    None,
                )
                ok = getattr(patrol, "ok", None)
                status = getattr(patrol, "status", None)
                status = getattr(status, "value", status)
                if exact or (len(fallback) == 1 and fallback[0][1] == "high"):
                    result.status = STATUS_STILL_REPRODUCING
                    result.detail = "The candidate patrol reported a matching finding."
                elif startup_failure:
                    result.detail = f"Candidate startup failed at {startup_failure}."
                elif len(fallback) > 1:
                    result.detail = "Multiple fallback finding matches make reproduction ambiguous."
                elif fallback:
                    result.detail = "The candidate reported a low-confidence fallback finding match."
                elif (
                    interrupted
                    or (ok is not None and not ok)
                    or (status is not None and str(status).upper() != "PASS")
                    or getattr(patrol, "aborted", False)
                    or getattr(patrol, "interrupted", False)
                    or getattr(patrol, "completed", None) is False
                    or result.steps_replayed != len(repro_steps)
                ):
                    result.detail = (
                        "Candidate execution did not establish a complete passing reproduction "
                        f"({result.steps_replayed}/{len(repro_steps)} recorded steps)."
                    )
                else:
                    result.status = STATUS_VERIFIED_FIXED
                    result.detail = "The candidate patrol completed without a matching finding."
        else:
            result.detail = "No replayable steps could be extracted from the baseline finding."

    result.elapsed_sec = monotonic() - started
    if out_dir is not None:
        dest = Path(out_dir)
        dest.mkdir(parents=True, exist_ok=True)
        json_path = dest / "repro_verify.json"
        markdown_path = dest / "REPRO_VERIFY.md"
        result.report_paths = {"json": str(json_path), "markdown": str(markdown_path)}
        json_path.write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        markdown_path.write_text(render_repro_verify_markdown(result), encoding="utf-8")
    return result


def render_repro_verify_markdown(result: ReproVerifyResult) -> str:
    lines = [
        "# Reproduction Verification",
        "",
        f"**{_markdown_text(result.status)}**",
        "",
        f"- Finding: {_markdown_text(result.finding_severity)} {_markdown_text(result.finding_title)}",
        f"- Fingerprint: {_markdown_code(result.finding_fingerprint)}",
        f"- Lifecycle: {_markdown_text(result.lifecycle_state)}",
        f"- Baseline: {_markdown_code(result.baseline_path)}",
        f"- Reproduction source: {_markdown_text(result.repro_source or 'Unavailable')}",
        f"- Steps replayed: {result.steps_replayed}",
    ]
    if result.candidate_run_id:
        lines.append(f"- Candidate run: {_markdown_code(result.candidate_run_id)}")
    if result.matched_fingerprints:
        lines.append(f"- Matched fingerprints: {_markdown_text(', '.join(result.matched_fingerprints))}")
    lines.extend(["", _markdown_text(result.detail), ""])
    return "\n".join(lines)
