"""Patrol context and run lifecycle."""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep, time

from openplaytest.adapters.l0_blackbox import build_adapter
from openplaytest.config import PlaytestConfig
from openplaytest.core.blackbox import DualSideBlackbox, Watchdog
from openplaytest.core.capture import RingBufferRecorder, ScreenCapturer, build_capturer
from openplaytest.core.input import build_input_driver
from openplaytest.core.report import ReportGenerator
from openplaytest.core.runner import _format_exit_code, _read_log_tail, build_runner
from openplaytest.core.sentinels import SentinelEngine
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
    sync_coordinator: object | None = None
    role_name: str = "default"
    client_label: str = ""

    def drain_logs(self) -> None:
        self.blackbox.poll_logs()
        for event in self.adapter.drain_errors():
            self.blackbox.ingest_event(event)

    def capture_and_check(
        self,
        active_input: bool = False,
        save_label: str | None = None,
        state: GameStateSnapshot | None = None,
    ) -> tuple[FrameSample | None, list[Finding]]:
        self.drain_logs()
        synthetic_rgb = state.extra.get("synthetic_rgb") if state is not None else None
        frame = self.capturer.capture(synthetic_rgb=synthetic_rgb)
        if frame is not None:
            self.recorder.push_frame(frame)
            if save_label:
                label = re.sub(r"[^a-zA-Z0-9_-]+", "_", save_label)
                screenshot = self.output_dir / f"{label}.{frame.image_format}"
                screenshot.write_bytes(frame.image_bytes)
                self.snapshots[save_label] = screenshot.name
                frame.meta["screenshot_path"] = str(screenshot)

        findings = self.sentinels.observe(frame=frame, state=state, active_input=active_input)
        if self.vlm_judge is not None and frame is not None:
            findings.extend(
                self.vlm_judge.judge_frame(frame, context_hint=state.scene if state is not None else "")
            )
        for finding in findings:
            label = re.sub(r"[^a-zA-Z0-9_-]+", "_", finding.fingerprint)
            bundle = self.recorder.dump_clip_bundle(self.output_dir, label=label)
            if bundle.get("video"):
                finding.meta["video"] = str(bundle["video"])
            screenshot_path = bundle.get("screenshot_path") or bundle.get("keyframe")
            replay_path = bundle.get("replay_path") or bundle.get("repro")
            repro_actions = self.recorder.recent_actions()
            finding.screenshot_path = str(screenshot_path) if screenshot_path else None
            finding.replay_path = str(replay_path) if replay_path else None
            finding.repro_actions = repro_actions
            self.blackbox.record_finding(
                severity=finding.severity,
                category=finding.category,
                title=finding.title,
                source=finding.source,
                message=finding.sample_message or finding.title,
                ts=finding.last_seen_ts,
                screenshot_path=finding.screenshot_path,
                replay_path=finding.replay_path,
                repro_actions=repro_actions,
                meta=finding.meta,
            )
        return frame, findings

    def verify_relogin(self) -> StepResult:
        started = monotonic()
        self.relogin_verified = True
        ok, detail = self.watchdog.verify_relogin(
            self.runner,
            self.adapter,
            timeout_sec=self.config.adapter.timeout_sec,
            expected_scene_pattern=self.config.blackbox.expected_scene_pattern,
            capturer=self.capturer,
        )
        return StepResult("restart_client_and_verify", ok, monotonic() - started, detail=detail)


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
    message = " ".join(message.split())

    log_tails = {}
    for source in ("client", "server"):
        tail = diagnostics.get(f"{source}_log_tail")
        if tail is None:
            path = getattr(context.config.runner, f"{source}_log_path")
            tail = _read_log_tail(path, 20)
        log_tails[source] = tail.splitlines() if isinstance(tail, str) else list(tail)
    context.blackbox.record_finding(
        severity=Severity.P0,
        category=FindingCategory.CRASH_OR_HANG,
        title="Runner process exited during startup",
        source="runner",
        message=message,
        client_context=log_tails["client"],
        server_context=log_tails["server"],
        meta={"stage": stage, "exit_codes": exit_codes},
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
    ) -> None:
        self.config = config
        self.runner = runner
        self.adapter = adapter
        self.input_driver = input_driver
        self.capturer = capturer
        self.brain = brain
        self.vlm_judge = vlm_judge

    def run(self) -> PatrolResult:
        from openplaytest.brains.agent import AgentBrain
        from openplaytest.brains.lumine2 import Lumine2Brain
        from openplaytest.brains.scripted import ScriptedPatrolBrain

        config = self.config
        started_ts = time()
        run_id = datetime.fromtimestamp(started_ts, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        output_dir = Path(config.report.output_dir) / run_id
        output_dir.mkdir(parents=True)
        brain = self.brain
        if brain is None:
            if config.brain.kind == "lumine2":
                brain = Lumine2Brain()
            elif config.brain.kind == "agent":
                brain = AgentBrain()
            else:
                brain = ScriptedPatrolBrain()
        runner = self.runner if self.runner is not None else build_runner(config.runner, full_config=config)
        adapter = self.adapter
        if adapter is None:
            adapter = build_adapter(config.adapter, full_config=config, runner=runner)

        try:
            steps: list[StepResult] = []
            stage = "start_runner"
            stage_started = monotonic()
            startup = {}
            startup_error = None
            try:
                startup = runner.start()
                if startup.get("ok") is False:
                    raise RuntimeError(startup.get("detail") or "Runner failed to start")
            except Exception as exc:
                startup_error = exc

            context = self._build_context(
                runner, adapter, output_dir,
                client_pid=startup.get("client_pid") if startup_error is None else None,
                capture_enabled=startup_error is None,
            )
            try:
                if startup_error is not None:
                    raise startup_error
                stage = "connect_adapter"
                stage_started = monotonic()
                _connect_adapter(runner, adapter, config.adapter.timeout_sec)
                stage = brain.name
                stage_started = monotonic()
                steps.extend(brain.run(context))
            except Exception as exc:
                detail = str(exc)
                if stage in ("start_runner", "connect_adapter"):
                    detail = _startup_failure_detail(context, stage, detail)
                steps.append(StepResult(stage, False, monotonic() - stage_started, detail))

            if stage not in ("start_runner", "connect_adapter"):
                context.drain_logs()
            if (
                stage == brain.name
                and config.blackbox.relogin_deadlock_check
                and not context.relogin_verified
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
                context.drain_logs()

            result = PatrolResult(
                run_id=run_id,
                ok=True,
                adapter_level=adapter.level,
                brain_name=brain.name,
                started_ts=started_ts,
                finished_ts=time(),
                output_dir=str(output_dir),
                steps=steps,
                findings=list(context.blackbox.findings()),
                telemetry=context.sentinels.telemetry_summary(),
                snapshots=dict(context.snapshots),
            )
            if config.triage.enabled and result.findings:
                from openplaytest.core.triage import triage_findings

                triage_items = triage_findings(
                    result.findings, cfg=config.triage, base_dir=output_dir
                )
                by_fp = {item.fingerprint: item.to_dict() for item in triage_items}
                for finding in result.findings:
                    if finding.fingerprint in by_fp:
                        finding.meta["triage"] = by_fp[finding.fingerprint]
            result.ok = result.p0_count == 0 and all(step.ok for step in steps)
            result.report_paths = ReportGenerator(config.report).generate(result, output_dir)
            return result
        finally:
            try:
                adapter.close()
            finally:
                runner.stop()

    def _build_context(
        self, runner: DisplayRunner, adapter: GameAdapter, output_dir: Path,
        *, client_pid: int | None = None, capture_enabled: bool = True,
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
        recorder = RingBufferRecorder(max_seconds=config.blackbox.ring_buffer_sec)
        blackbox = DualSideBlackbox(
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
        )
