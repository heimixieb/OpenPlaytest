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
    steps: list[dict[str, Any]] = []
    source = ""
    if replay_path := finding.get("replay_path"):
        path = Path(replay_path)
        for candidate in (path, baseline_dir / path):
            trace = candidate / "repro.jsonl" if candidate.is_dir() else candidate
            if trace.name == "repro.jsonl" and trace.is_file():
                steps, resolved = extract_steps_from_repro(trace)
                source = str(resolved)
                break

    actions = finding.get("repro_actions")
    inline_source = "patrol_result.json:repro_actions"
    if not replay_path and not actions and run_data is not None:
        actions = run_data.get("steps", [])
        inline_source = "patrol_result.json:steps"

    if not steps and actions:
        with TemporaryDirectory() as temp_dir:
            trace = Path(temp_dir) / "repro.jsonl"
            with trace.open("w", encoding="utf-8") as stream:
                for action in actions:
                    if not isinstance(action, dict):
                        continue
                    event = action
                    if "type" not in action and "op" in action:
                        event = {"type": "script_step", "payload": action}
                        if "ts" in action:
                            event["ts"] = action["ts"]
                    stream.write(json.dumps(event) + "\n")
            steps, _ = extract_steps_from_repro(trace)
        source = inline_source

    if steps:
        steps.append({"op": "wait", "seconds": 0.2})
    return steps, source


def _core_log_message(message: str | None) -> str:
    return " ".join(_LOG_TIMESTAMP.sub("", message or "").casefold().split())


def _matches_finding(baseline: dict[str, Any], candidate: Any) -> bool:
    if candidate.fingerprint == baseline["fingerprint"]:
        return True
    category = baseline.get("category")
    if candidate.category != category:
        return False
    if category in _LOG_CATEGORIES:
        message = _core_log_message(baseline.get("sample_message"))
        candidate_message = _core_log_message(getattr(candidate, "sample_message", None))
        if message or candidate_message:
            return bool(message) and message == candidate_message
        title = (baseline.get("title") or "").strip()
        if title.casefold() in {"client error", "server error", ""}:
            return False
        return candidate.title == title
    return candidate.title == baseline["title"]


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
            patrol = (orchestrator_factory or PatrolOrchestrator)(cfg).run()
            result.candidate_run_id = patrol.run_id
            result.candidate_output_dir = str(patrol.output_dir)
            startup_failure = next(
                (
                    step
                    for step in patrol.steps
                    if step.name in ("start_runner", "connect_adapter") and not step.ok
                ),
                None,
            )
            if startup_failure is None:
                result.steps_replayed = len(repro_steps)
            result.matched_fingerprints = [
                candidate.fingerprint
                for candidate in patrol.findings
                if _matches_finding(finding, candidate)
            ]
            if result.matched_fingerprints:
                result.status = STATUS_STILL_REPRODUCING
                result.detail = "The candidate patrol reported a matching finding."
            elif startup_failure is not None:
                result.detail = (
                    f"Startup failed at {startup_failure.name} before reproduction could run."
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
        f"**{result.status}**",
        "",
        f"- Finding: {result.finding_severity} {result.finding_title}",
        f"- Fingerprint: `{result.finding_fingerprint}`",
        f"- Lifecycle: {result.lifecycle_state}",
        f"- Baseline: `{result.baseline_path}`",
        f"- Reproduction source: {result.repro_source or 'Unavailable'}",
        f"- Steps replayed: {result.steps_replayed}",
    ]
    if result.candidate_run_id:
        lines.append(f"- Candidate run: `{result.candidate_run_id}`")
    if result.matched_fingerprints:
        lines.append(f"- Matched fingerprints: {', '.join(result.matched_fingerprints)}")
    lines.extend(["", result.detail, ""])
    return "\n".join(lines)
