"""Patrol context and run lifecycle."""

from __future__ import annotations

import hashlib
import os
import re
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep, time
from typing import Any

from openplaytest.adapters.l0_blackbox import build_adapter
from openplaytest.config import PlaytestConfig
from openplaytest.core.blackbox import DualSideBlackbox, Watchdog
from openplaytest.core.build_info import collect_build, public_labels
from openplaytest.core.capture import RingBufferRecorder, ScreenCapturer, build_capturer
from openplaytest.core.input import build_input_driver
from openplaytest.core.report import ReportGenerator
from openplaytest.core.runner import _format_exit_code, _read_log_tail, build_runner
from openplaytest.core.sentinels import SentinelEngine
from openplaytest.core.telemetry import get_process_tree_rss_mb
from openplaytest.core.vdd import detect_windows_desktop
from openplaytest.core.vlm_judge import VLMJudgeConfig, VLMVisualJudge
from openplaytest.types import (
    BrainDriver,
    DisplayRunner,
    Finding,
    FindingCategory,
    FrameSample,
    GameAdapter,
    GameStateSnapshot,
    InputDriver,
    PatrolResult,
    RunStatus,
    Severity,
    StepResult,
)


@dataclass
class PatrolContext:
    config: PlaytestConfig
    runner: DisplayRunner
    adapter: GameAdapter
    input_driver: InputDriver
    capturer: ScreenCapturer
    recorder: RingBufferRecorder
    blackbox: DualSideBlackbox
    sentinels: SentinelEngine
    watchdog: Watchdog
    output_dir: Path
    relogin_verified: bool = False
    vlm_judge: VLMVisualJudge | None = None
    snapshots: dict[str, str] = field(default_factory=dict)
    snapshot_ui_trees: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    sync_coordinator: object | None = None
    role_name: str = "default"
    client_label: str = ""
    client_pid: int | None = None
    quiet: bool = False
    cancel_event: threading.Event | None = None
    run_status: str | None = None
    on_step: Callable[[StepResult], None] | None = None
    disconnected: bool = False
    _clip_count: int = 0
    _clip_ts: float = 0.0
    _clip_bundle: dict[str, str] = field(default_factory=dict)
    _clip_step: str = ""
    _clip_action: object | None = None

    def snapshot(
        self, run_id: str, brain_name: str, started: float, steps: list[StepResult],
        build_meta: dict[str, str],
    ) -> PatrolResult:
        result = PatrolResult(
            run_id=run_id, ok=False, adapter_level=self.adapter.level, brain_name=brain_name,
            started_ts=started, finished_ts=time(), output_dir=str(self.output_dir),
            steps=list(steps), findings=self.blackbox.findings(),
            telemetry=self.sentinels.telemetry_summary(),
            snapshots=dict(self.snapshots), snapshot_ui_trees=dict(self.snapshot_ui_trees),
            build_meta=build_meta, project_name=self.config.project_name,
        )
        if any(self.blackbox.ignored.values()):
            result.telemetry["ignored_events"] = dict(self.blackbox.ignored)
        return result

    def evaluate_coverage(self, result: PatrolResult, *, scripted: bool) -> None:
        def flag(name: str, detail: str) -> None:
            result.steps.append(StepResult(name, False, 0.0, detail, data={"diagnostic_error": True}))
            if self.run_status in (None, RunStatus.PASS.value):
                self.run_status = RunStatus.INCONCLUSIVE.value

        if not result.steps and scripted:
            flag("action_coverage", "No steps executed")
        gaps = self.blackbox.missing_events
        incomplete = self.blackbox.matcher.incomplete_batches
        unread = self.blackbox.unread_bytes
        if gaps or incomplete or unread:
            result.telemetry.update(
                dropped_events=gaps, incomplete_log_batches=incomplete, unread_log_bytes=unread,
            )
            flag("log_coverage", f"Missing {gaps} adapter events, {incomplete} incomplete "
                 f"regex batches, {unread} unread log bytes")
        minimum = self.config.brain.min_successful_actions
        if minimum and scripted:
            executed = sum(
                1 for step in result.steps if step.ok and not step.soft_failed
                and step.data.get("action_succeeded") and not step.data.get("blocked")
            )
            result.telemetry["successful_actions"] = executed
            if executed < minimum:
                flag("action_coverage", f"Only {executed} successful actions, expected at least "
                     f"{minimum}. Check preconditions.")

    def _attach_dashcam_bundle(self, finding: Finding, *, label_hint: str = "") -> None:
        if finding.meta.get("dashcam_bound"):
            return
        cfg = self.config.blackbox
        now = monotonic()
        action = self.recorder.actions[-1] if self.recorder.actions else None
        if (
            self._clip_bundle and now - self._clip_ts < cfg.dashcam_dedupe_window_sec
            and self._clip_step == self.blackbox.step_name and action is self._clip_action
        ):
            bundle = self._clip_bundle
            finding.meta["dashcam_shared"] = True
        elif self._clip_count >= cfg.max_dashcam_clips_per_run:
            finding.meta["dashcam_skipped"] = "clip limit"
            finding.meta["dashcam_bound"] = True
            finding.repro_actions = finding.repro_actions or self.recorder.recent_actions()
            return
        else:
            label = re.sub(r"[^a-zA-Z0-9_-]+", "_", label_hint or finding.fingerprint)
            bundle = self.recorder.dump_clip_bundle(self.output_dir, label=label)
            self._clip_count += 1
            self._clip_ts, self._clip_bundle = now, bundle
            self._clip_step, self._clip_action = self.blackbox.step_name, action
        if bundle.get("video"):
            finding.meta["video"] = str(bundle["video"])
        screenshot_path = bundle.get("screenshot_path") or bundle.get("keyframe")
        replay_path = bundle.get("replay_path") or bundle.get("repro")
        repro_actions = self.recorder.recent_actions()
        if screenshot_path and not finding.screenshot_path:
            finding.screenshot_path = str(screenshot_path)
        if replay_path and not finding.replay_path:
            finding.replay_path = str(replay_path)
        if repro_actions and not finding.repro_actions:
            finding.repro_actions = repro_actions
        finding.meta["dashcam_bound"] = True

    def drain_logs(self, *, final: bool = False, attach: bool = True) -> None:
        self.blackbox.poll_logs(final=final)
        self.blackbox.ingest_events(list(self.adapter.drain_errors()))
        self.blackbox.observe_dropped_count(getattr(self.adapter, "dropped_error_count", None))
        if attach:
            self._attach_pending()

    def _attach_pending(self) -> None:
        for finding in self.blackbox.findings():
            if finding.severity in (Severity.P0, Severity.P1) and not finding.meta.get("dashcam_bound"):
                self._attach_dashcam_bundle(finding)

    def check_connection(self, state: GameStateSnapshot | None = None) -> None:
        if not self.config.blackbox.fail_on_disconnect:
            return
        if self.config.blackbox.server_disconnect_patterns:
            self.blackbox.poll_logs()
        if self.blackbox.disconnected or (state is not None and state.extra.get("net_connected") is False):
            self.disconnected = True
            reason = "server disconnect marker" if self.blackbox.disconnected else "net_connected=false"
            raise ConnectionError(f"Session disconnected ({reason})")

    def capture_and_check(
        self,
        active_input: bool = False,
        save_label: str | None = None,
        state: GameStateSnapshot | None = None,
    ) -> tuple[FrameSample | None, list[Finding]]:
        self.drain_logs(attach=False)
        if state is not None:
            self.blackbox.observe_dropped_count(state.extra.get("dropped_error_count"))
        self.check_connection(state)
        if state is not None and state.memory_mb is None and self.client_pid:
            rss_mb = get_process_tree_rss_mb(self.client_pid)
            if rss_mb is not None:
                state.memory_mb = rss_mb
        synthetic_rgb = state.extra.get("synthetic_rgb") if state is not None else None
        frame = self.capturer.capture(synthetic_rgb=synthetic_rgb)
        if frame is not None:
            self.recorder.push_frame(frame)
            if save_label:
                cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", save_label).strip("_")
                if not cleaned or cleaned != save_label:
                    short_hash = hashlib.sha1(save_label.encode("utf-8")).hexdigest()[:6]
                    label = f"{cleaned}_{short_hash}" if cleaned else f"snap_{short_hash}"
                else:
                    label = cleaned
                screenshot = self.output_dir / f"{label}.{frame.image_format}"
                suffix = 1
                while screenshot.exists():
                    screenshot = self.output_dir / f"{label}_{suffix}.{frame.image_format}"
                    suffix += 1
                screenshot.write_bytes(frame.image_bytes)
                self.snapshots[save_label] = screenshot.name
                frame.meta["screenshot_path"] = str(screenshot)
                ui_nodes = state.ui_tree if (state is not None and state.ui_tree) else None
                if not ui_nodes:
                    with suppress(Exception):
                        ui_nodes = self.adapter.dump_ui()
                if ui_nodes:
                    self.snapshot_ui_trees[save_label] = [node.to_dict() for node in ui_nodes]

        self._attach_pending()
        findings = self.sentinels.observe(frame=frame, state=state, active_input=active_input)
        if self.vlm_judge is not None and frame is not None:
            findings.extend(
                self.vlm_judge.judge_frame(frame, context_hint=state.scene if state is not None else "")
            )
        for finding in findings:
            recorded = self.blackbox.record_finding(
                severity=finding.severity,
                category=finding.category,
                title=finding.title,
                source=finding.source,
                message=finding.sample_message or finding.title,
                ts=finding.last_seen_ts,
                screenshot_path=finding.screenshot_path,
                replay_path=finding.replay_path,
                repro_actions=finding.repro_actions or None,
                meta=finding.meta,
            )
            self._attach_dashcam_bundle(recorded, label_hint=finding.fingerprint)
            finding.screenshot_path, finding.replay_path = recorded.screenshot_path, recorded.replay_path
            finding.repro_actions = recorded.repro_actions
            finding.meta.update(recorded.meta)
        return frame, findings

    def verify_relogin(self) -> StepResult:
        started = monotonic()
        self.relogin_verified = True
        before_state: GameStateSnapshot | None = None
        with suppress(Exception):
            before_state = self.adapter.get_state()
        if hasattr(self.sentinels, "capture_relogin_baseline"):
            self.sentinels.capture_relogin_baseline(before_state)
        verification = self.watchdog.verify_relogin(
            self.runner,
            self.adapter,
            timeout_sec=self.config.adapter.timeout_sec,
            expected_scene_pattern=self.config.blackbox.expected_scene_pattern,
            capturer=self.capturer,
        )
        if isinstance(verification, dict):
            ok = verification.get("ok") is True
            detail = str(verification.get("detail") or "")
            restart_data = verification
        else:
            ok, detail = verification
            restart_data = getattr(self.runner, "last_restart_result", None)
        if not isinstance(restart_data, dict):
            restart_data = {}
        candidate_pid = restart_data.get("client_pid", restart_data.get("pid"))
        if candidate_pid is None:
            candidate_pid = getattr(self.runner, "client_pid", None)
        self.client_pid = candidate_pid if type(candidate_pid) is int and candidate_pid > 0 else None
        if self.client_pid is not None:
            try:
                os.kill(self.client_pid, 0)
            except (OSError, ValueError):
                self.client_pid = None
        if hasattr(self.capturer, "rebind_target"):
            with suppress(Exception):
                self.capturer.rebind_target(target_pid=self.client_pid)
        if ok and hasattr(self.sentinels, "verify_relogin_invariants"):
            after_state: GameStateSnapshot | None = None
            with suppress(Exception):
                after_state = self.adapter.get_state()
            inv_findings = self.sentinels.verify_relogin_invariants(after_state)
            for finding in inv_findings:
                self._attach_dashcam_bundle(finding)
                self.blackbox.record_finding(
                    severity=finding.severity,
                    category=finding.category,
                    title=finding.title,
                    source=finding.source,
                    message=finding.sample_message or finding.title,
                    ts=finding.last_seen_ts,
                    screenshot_path=finding.screenshot_path,
                    replay_path=finding.replay_path,
                    repro_actions=finding.repro_actions,
                    meta=finding.meta,
                )
        return StepResult("restart_client_and_verify", ok, monotonic() - started, detail=detail)


def begin_step(context: PatrolContext, name: str) -> None:
    blackbox = getattr(context, "blackbox", None)
    if isinstance(blackbox, DualSideBlackbox):
        blackbox.step_name = name


def finish_step(context: PatrolContext, step: StepResult) -> None:
    callback = getattr(context, "on_step", None)
    if callable(callback):
        callback(step)


def _connect_adapter(runner: DisplayRunner, adapter: GameAdapter, timeout_sec: float) -> None:
    deadline = monotonic() + max(0.0, timeout_sec)
    while runner.is_alive():
        if adapter.connect(timeout_sec=min(1.0, max(0.0, deadline - monotonic()))):
            return
        if not runner.is_alive():
            break
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise RuntimeError("Adapter connection timed out")
        sleep(min(0.1, remaining))
    raise RuntimeError("Runner stopped before the adapter connected")


def _startup_failure_detail(context: PatrolContext, stage: str, detail: str) -> str:
    detail = " ".join(detail.split())
    runner = context.runner
    with suppress(Exception):
        context.drain_logs()
    alive = None
    with suppress(Exception):
        alive = runner.is_alive()
    diagnostics = {}
    diagnose = getattr(runner, "crash_diagnostics", None)
    if callable(diagnose):
        with suppress(Exception):
            diagnostics = diagnose() or {}
    exit_codes = diagnostics.get("exit_codes") or {}
    if not exit_codes:
        get_exit_codes = getattr(runner, "exit_codes", None)
        if callable(get_exit_codes):
            with suppress(Exception):
                exit_codes = get_exit_codes() or {}
    if alive is not False and diagnostics.get("alive") is not False and not any(
        code not in (0, None) for code in exit_codes.values()
    ):
        return detail

    formatted = diagnostics.get("formatted_exit_codes") or {}
    exits = ", ".join(
        f"{process} exited with code {formatted.get(process) or _format_exit_code(code)}"
        for process, code in exit_codes.items() if code is not None
    )
    summary = diagnostics.get("summary") or exits or "Runner is not running"
    message = f"{stage} failed: {summary}"
    if exits and exits not in summary:
        message += f". {exits}"
    if detail and detail not in summary and detail != "Adapter connection timed out":
        message += f". {detail}"
    desktop = detect_windows_desktop()
    if desktop.get("name") and not desktop.get("is_interactive_default"):
        warning = desktop.get("warning") or "non-interactive desktop"
        desktop_note = (
            f"Windows desktop={desktop['name']} ({warning}). "
            "Run GUI clients on the interactive Windows Default desktop."
        )
        if desktop_note not in message:
            message = f"{message}. {desktop_note}"
    message = " ".join(message.split())

    log_tails = {}
    for source in ("client", "server"):
        tail = diagnostics.get(f"{source}_log_tail")
        if tail is None:
            path = getattr(context.config.runner, f"{source}_log_path")
            tail = _read_log_tail(path, 20)
        log_tails[source] = tail.splitlines() if isinstance(tail, str) else list(tail)
    finding_meta = {"stage": stage, "exit_codes": exit_codes}
    if desktop.get("name"):
        finding_meta["desktop"] = desktop
    context.blackbox.record_finding(
        severity=Severity.P0,
        category=FindingCategory.CRASH_OR_HANG,
        title="Runner process exited during startup",
        source="runner",
        message=message,
        client_context=log_tails["client"],
        server_context=log_tails["server"],
        meta=finding_meta,
    )
    return message


class PatrolOrchestrator:
    def __init__(
        self,
        config: PlaytestConfig,
        runner: DisplayRunner | None = None,
        adapter: GameAdapter | None = None,
        input_driver: InputDriver | None = None,
        capturer: ScreenCapturer | None = None,
        brain: BrainDriver | None = None,
        vlm_judge: VLMVisualJudge | None = None,
        *,
        quiet: bool = False,
        heartbeat_sec: float = 20.0,
        on_attempt: Callable[[str], None] | None = None,
        on_checkpoint: Callable[[int], None] | None = None,
        expected_build: dict[str, str] | None = None,
    ) -> None:
        self.config = config
        self.runner = runner
        self.adapter = adapter
        self.input_driver = input_driver
        self.capturer = capturer
        self.brain = brain
        self.vlm_judge = vlm_judge
        self.quiet = quiet
        self.on_attempt = on_attempt
        self.on_checkpoint = on_checkpoint
        self.expected_build = expected_build
        self.heartbeat_sec = max(1.0, float(heartbeat_sec))

    def _emit_progress(self, message: str) -> None:
        if not self.quiet:
            print(f"[openplaytest] {message}", file=sys.stderr, flush=True)

    def _mark_logs(self) -> DualSideBlackbox | None:
        cfg = self.config
        if not cfg.blackbox.skip_existing_logs:
            return None
        box = DualSideBlackbox(cfg.blackbox, cfg.runner.client_log_path, cfg.runner.server_log_path)
        box.mark_start()
        return box

    def run(self) -> PatrolResult:
        from openplaytest.brains.agent import AgentBrain
        from openplaytest.brains.lumine2 import Lumine2Brain
        from openplaytest.brains.scripted import ScriptedPatrolBrain

        config = self.config
        started_ts = time()
        run_id = datetime.fromtimestamp(started_ts, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        output_dir = Path(config.report.output_dir) / run_id
        if self.brain is None and config.brain.kind not in ("scripted", "lumine2", "agent"):
            raise ValueError("Unsupported patrol brain. Use openplaytest mcp for MCP sessions.")
        if self.on_attempt:
            self.on_attempt(run_id)
        output_dir.mkdir(parents=True)
        brain = self.brain
        if brain is None:
            if config.brain.kind == "lumine2":
                brain = Lumine2Brain()
            elif config.brain.kind == "agent":
                brain = AgentBrain()
            else:
                brain = ScriptedPatrolBrain()
        build_meta: dict[str, str] = {}
        reports = ReportGenerator(config.report)
        try:
            collect_build(config.runner, build_meta)
            if self.expected_build is not None and build_meta != self.expected_build:
                raise ValueError("Build changed during batch. Start a new batch.")
        except (ValueError, OSError) as exc:
            failed = PatrolResult(
                run_id, False, config.adapter.level, brain.name, started_ts, time(), str(output_dir),
                steps=[StepResult("build_preflight", False, time() - started_ts, str(exc))],
                build_meta=build_meta, project_name=config.project_name,
            )
            failed.report_paths = reports.generate(failed, output_dir)
            return failed
        runner = self.runner if self.runner is not None else build_runner(config.runner, full_config=config)
        adapter = self.adapter
        if adapter is None:
            adapter = build_adapter(config.adapter, full_config=config, runner=runner)

        result = None
        publish = False
        context = None
        steps: list[StepResult] = []
        try:
            stage = "start_runner"
            stage_started = monotonic()
            startup = {}
            startup_error = None
            box = None
            try:
                box = self._mark_logs()
                startup = runner.start()
                build_meta.update(public_labels(startup.get("build_meta")))
                if startup.get("ok") is False:
                    raise RuntimeError(startup.get("detail") or "Runner failed to start")
            except Exception as exc:
                startup_error = exc

            context = self._build_context(
                runner, adapter, output_dir,
                client_pid=startup.get("client_pid") if startup_error is None else None,
                capture_enabled=startup_error is None,
                blackbox=box,
            )
            total_steps = {
                "scripted": len(config.brain.script_steps),
                "agent": config.agent.max_steps,
                "lumine2": 2,
            }.get(brain.name, 0)

            def snapshot() -> PatrolResult:
                return context.snapshot(run_id, brain.name, started_ts, steps, build_meta)

            def on_step(step: StepResult) -> None:
                steps.append(step)
                if config.report.checkpoint_after_step:
                    reports.checkpoint(snapshot())
                    if self.on_checkpoint:
                        self.on_checkpoint(len(steps))
                if not self.quiet:
                    findings = context.blackbox.findings()
                    mark = "PASS" if step.ok else "FAIL"
                    if step.soft_failed or step.data.get("blocked"):
                        mark = "BLOCKED" if step.data.get("blocked") else "SOFT_FAIL"
                    self._emit_progress(
                        f"[{len(steps):02d}/{total_steps:02d}] {mark} {step.name} "
                        f"({step.elapsed_sec:.2f}s) | P0={sum(f.severity == Severity.P0 for f in findings)} "
                        f"P1={sum(f.severity == Severity.P1 for f in findings)}"
                    )

            context.on_step = on_step
            stop_heartbeat = threading.Event()
            current_stage = [stage, stage_started]

            def _heartbeat_loop() -> None:
                while not stop_heartbeat.wait(self.heartbeat_sec):
                    findings = context.blackbox.findings()
                    p0 = sum(1 for f in findings if f.severity == Severity.P0)
                    p1 = sum(1 for f in findings if f.severity == Severity.P1)
                    elapsed = monotonic() - current_stage[1]
                    self._emit_progress(
                        f"heartbeat: {current_stage[0]} running ({elapsed:.1f}s) | P0={p0} P1={p1}"
                    )

            hb_thread: threading.Thread | None = None
            if not self.quiet:
                hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
                hb_thread.start()
            applied_time_scale = False
            try:
                if startup_error is not None:
                    raise startup_error
                stage = "connect_adapter"
                stage_started = monotonic()
                current_stage[:] = [stage, stage_started]
                _connect_adapter(runner, adapter, config.adapter.timeout_sec)
                if (
                    config.brain.time_scale != 1.0
                    and getattr(adapter, "supports", lambda _: False)("set_time_scale")
                    and callable(getattr(adapter, "set_time_scale", None))
                ):
                    with suppress(Exception):
                        adapter.set_time_scale(config.brain.time_scale)
                        applied_time_scale = True
                stage = brain.name
                stage_started = monotonic()
                current_stage[:] = [stage, stage_started]
                brain_steps = brain.run(context)
                if not steps:
                    total_steps = len(brain_steps)
                    for step in brain_steps:
                        on_step(step)
            except Exception as exc:
                detail = str(exc)
                if stage in ("start_runner", "connect_adapter"):
                    detail = _startup_failure_detail(context, stage, detail)
                steps.append(StepResult(stage, False, monotonic() - stage_started, detail))
            finally:
                if applied_time_scale:
                    with suppress(Exception):
                        adapter.set_time_scale(1.0)
                stop_heartbeat.set()
                if hb_thread is not None:
                    hb_thread.join(timeout=0.5)

            context.blackbox.step_name = ""
            stopped = False
            if stage == brain.name:
                try:
                    stopped = runner.is_alive() is False
                    if stopped:
                        codes = getattr(runner, "exit_codes", lambda: {})()
                        detail = f"Runner exited during patrol: {codes}"
                        steps.append(StepResult("runner_exit", False, 0, detail))
                        context.blackbox.record_finding(
                            severity=Severity.P0, category=FindingCategory.CRASH_OR_HANG,
                            title="Runner exited during patrol", source="runner", message=detail,
                        )
                except Exception as exc:
                    stopped = True
                    steps.append(StepResult("runner_liveness", False, 0, str(exc)))
            cancelled = context.cancel_event is not None and context.cancel_event.is_set()
            aborted = cancelled or (context.run_status or "").upper() == RunStatus.ABORTED.value
            if stage not in ("start_runner", "connect_adapter"):
                try:
                    context.drain_logs()
                except Exception as exc:
                    steps.append(StepResult("final_drain_logs", False, 0.0, f"{type(exc).__name__}: {exc}", data={"diagnostic_error": True}))
            if (
                stage == brain.name
                and config.blackbox.relogin_deadlock_check
                and not context.relogin_verified
                and not context.disconnected
                and not aborted and not stopped
            ):
                stage_started = monotonic()
                try:
                    steps.append(context.verify_relogin())
                except Exception as exc:
                    steps.append(
                        StepResult(
                            "restart_client_and_verify", False, monotonic() - stage_started, str(exc)
                        )
                    )
                try:
                    context.drain_logs()
                except Exception as exc:
                    steps.append(StepResult("relogin_drain_logs", False, 0.0, f"{type(exc).__name__}: {exc}", data={"diagnostic_error": True}))

            try:
                context.blackbox.finish_logs()
                context._attach_pending()
            except Exception as exc:
                steps.append(StepResult("final_evidence", False, 0, str(exc), data={"diagnostic_error": True}))
                if context.run_status in (None, RunStatus.PASS.value):
                    context.run_status = RunStatus.INCONCLUSIVE.value
            result = snapshot()
            context.evaluate_coverage(result, scripted=brain.name == "scripted" and stage == brain.name)
            if config.triage.enabled and result.findings:
                from openplaytest.core.triage import triage_findings

                triage_items = triage_findings(
                    result.findings, cfg=config.triage, base_dir=output_dir
                )
                by_fp = {item.fingerprint: item.to_dict() for item in triage_items}
                for finding in result.findings:
                    if finding.fingerprint in by_fp:
                        finding.meta["triage"] = by_fp[finding.fingerprint]
            base_ok = result.p0_count == 0 and all(step.ok or step.soft_failed for step in steps)
            ctx_status = (context.run_status or "").upper()
            hard_fail = result.p0_count > 0 or any(not s.ok and not s.soft_failed and not s.data.get("diagnostic_error") for s in steps)
            status_priority = (RunStatus.ABORTED, RunStatus.FAIL, RunStatus.INCONCLUSIVE, RunStatus.PASS)
            explicit = ctx_status if ctx_status in {s.value for s in status_priority} else None
            if aborted:
                explicit = RunStatus.ABORTED.value
            elif hard_fail:
                explicit = RunStatus.FAIL.value
            elif explicit is None:
                explicit = RunStatus.PASS.value if base_ok else RunStatus.FAIL.value
            result.status = explicit
            result.ok = explicit == RunStatus.PASS.value
            publish = True
            return result
        except KeyboardInterrupt:
            if self.on_attempt:
                if context is not None:
                    with suppress(Exception):
                        context.drain_logs()
                    with suppress(Exception):
                        context.blackbox.finish_logs()
                        context._attach_pending()
                    result = context.snapshot(run_id, brain.name, started_ts, steps, build_meta)
                else:
                    result = PatrolResult(
                        run_id, False, config.adapter.level, brain.name, started_ts, time(),
                        str(output_dir), build_meta=build_meta, project_name=config.project_name,
                    )
                result.status = RunStatus.ABORTED.value
                result.ok = False
                publish = True
            raise
        finally:
            cleanups = [("adapter.close", adapter.close), ("runner.stop", runner.stop)]
            if context is not None:
                cleanups.insert(0, ("blackbox.close", context.blackbox.close))
            for name, cleanup in cleanups:
                try:
                    cleanup()
                except Exception as exc:
                    if result is not None:
                        result.steps.append(StepResult(
                            name, False, 0.0, f"{type(exc).__name__}: {exc}",
                            data={"diagnostic_error": True},
                        ))
                        if result.status != RunStatus.FAIL:
                            result.status = RunStatus.INCONCLUSIVE.value
                            result.ok = False
            if publish and result is not None:
                result.report_paths = reports.generate(result, output_dir)

    def _build_context(
        self, runner: DisplayRunner, adapter: GameAdapter, output_dir: Path,
        *, client_pid: int | None = None, capture_enabled: bool = True,
        blackbox: DualSideBlackbox | None = None,
    ) -> PatrolContext:
        config = self.config
        input_driver = self.input_driver
        if input_driver is None:
            backend = {
                "windows_vdd": "win32",
                "linux_xvfb_wine": "x11",
            }.get(config.runner.backend, "dry_run")
            input_driver = build_input_driver(backend=backend, display=config.runner.display)
        capturer = self.capturer
        if capturer is None and capture_enabled:
            capturer = build_capturer(
                config.capture,
                display=config.runner.display,
                resolution=config.runner.resolution,
                target_pid=client_pid,
                full_config=config,
                runner=runner,
            )
        if capturer is None:
            capturer = ScreenCapturer()
        if hasattr(capturer, "set_adapter"):
            with suppress(Exception):
                capturer.set_adapter(adapter)
        if hasattr(capturer, "prefer_in_game_capture"):
            capturer.prefer_in_game_capture = bool(
                getattr(config.capture, "prefer_in_game_capture", True)
            )
        recorder = RingBufferRecorder(max_seconds=config.blackbox.ring_buffer_sec)
        blackbox = blackbox or DualSideBlackbox(
            config.blackbox,
            client_log_path=config.runner.client_log_path,
            server_log_path=config.runner.server_log_path,
        )
        vlm_judge = self.vlm_judge
        if vlm_judge is None and config.vlm_judge.enabled:
            vlm_config = config.vlm_judge
            vlm_judge = VLMVisualJudge(
                VLMJudgeConfig(
                    base_url=vlm_config.base_url,
                    model=vlm_config.model,
                    api_key=vlm_config.api_key,
                    timeout_sec=vlm_config.timeout_sec,
                    min_hamming_distance=vlm_config.min_hamming_distance,
                )
            )
        return PatrolContext(
            config=config,
            runner=runner,
            adapter=adapter,
            input_driver=input_driver,
            capturer=capturer,
            recorder=recorder,
            blackbox=blackbox,
            sentinels=SentinelEngine(config.sentinels),
            watchdog=Watchdog(),
            output_dir=output_dir,
            vlm_judge=vlm_judge,
            client_pid=client_pid,
            quiet=self.quiet,
        )
