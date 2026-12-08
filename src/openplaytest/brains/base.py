"""Patrol context and run lifecycle."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, time

from openplaytest.adapters.l0_blackbox import build_adapter
from openplaytest.config import PlaytestConfig
from openplaytest.core.blackbox import DualSideBlackbox, Watchdog
from openplaytest.core.capture import RingBufferRecorder, ScreenCapturer
from openplaytest.core.input import build_input_driver
from openplaytest.core.report import ReportGenerator
from openplaytest.core.runner import build_runner
from openplaytest.core.sentinels import SentinelEngine
from openplaytest.core.vlm_judge import VLMJudgeConfig, VLMVisualJudge
from openplaytest.types import (
    BrainDriver,
    DisplayRunner,
    Finding,
    FrameSample,
    GameAdapter,
    GameStateSnapshot,
    InputDriver,
    PatrolResult,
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
            self.runner, self.adapter, timeout_sec=self.config.adapter.timeout_sec
        )
        return StepResult("restart_client_and_verify", ok, monotonic() - started, detail=detail)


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
        from openplaytest.brains.lumine2 import Lumine2Brain
        from openplaytest.brains.scripted import ScriptedPatrolBrain

        config = self.config
        started_ts = time()
        run_id = datetime.fromtimestamp(started_ts, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        output_dir = Path(config.report.output_dir) / run_id
        output_dir.mkdir(parents=True)
        brain = self.brain
        if brain is None:
            brain = Lumine2Brain() if config.brain.kind == "lumine2" else ScriptedPatrolBrain()
        runner = self.runner if self.runner is not None else build_runner(config.runner)
        adapter = self.adapter if self.adapter is not None else build_adapter(config.adapter)

        try:
            context = self._build_context(runner, adapter, output_dir)
            steps: list[StepResult] = []
            stage = "start_runner"
            stage_started = monotonic()
            try:
                startup = runner.start()
                if startup.get("ok") is False:
                    raise RuntimeError(startup.get("detail") or "Runner failed to start")
                stage = "connect_adapter"
                stage_started = monotonic()
                if not adapter.connect(timeout_sec=config.adapter.timeout_sec):
                    raise RuntimeError("Adapter connection timed out")
                stage = brain.name
                stage_started = monotonic()
                steps.extend(brain.run(context))
            except Exception as exc:
                steps.append(StepResult(stage, False, monotonic() - stage_started, str(exc)))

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
            )
            result.ok = result.p0_count == 0 and all(step.ok for step in steps)
            result.report_paths = ReportGenerator(config.report).generate(result, output_dir)
            return result
        finally:
            try:
                adapter.close()
            finally:
                runner.stop()

    def _build_context(
        self, runner: DisplayRunner, adapter: GameAdapter, output_dir: Path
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
        if capturer is None:
            capturer = ScreenCapturer(
                display=config.runner.display, resolution=config.runner.resolution
            )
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
