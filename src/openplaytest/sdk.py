"""Run scripted patrol steps directly from Python."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, time
from types import TracebackType
from typing import Any

from openplaytest.adapters.l0_blackbox import build_adapter
from openplaytest.brains.base import PatrolContext, PatrolOrchestrator, _connect_adapter
from openplaytest.brains.scripted import ScriptedPatrolBrain, _cleanup
from openplaytest.config import PlaytestConfig, load_config
from openplaytest.core.build_info import collect_build, public_labels
from openplaytest.core.report import ReportGenerator
from openplaytest.core.runner import build_runner
from openplaytest.types import PatrolResult, RunStatus, StepResult

_UNSET = object()


class PlaytestSession:
    """Execute and record fluent steps inside a managed playtest run.

    In strict mode any failed step raises AssertionError after being recorded.
    Reports are generated when leaving the context, including on assertion failures.
    """

    def __init__(
        self,
        config: PlaytestConfig | str | Path,
        *,
        runner=None,
        adapter=None,
        input_driver=None,
        capturer=None,
        quiet: bool = True,
        strict: bool = True,
    ) -> None:
        self.config = config if isinstance(config, PlaytestConfig) else load_config(config)
        self.strict = strict
        self.steps: list[StepResult] = []
        self.result: PatrolResult | None = None
        self._brain = ScriptedPatrolBrain()
        self._orchestrator = PatrolOrchestrator(
            self.config,
            runner=runner,
            adapter=adapter,
            input_driver=input_driver,
            capturer=capturer,
            quiet=quiet,
        )
        self._context: PatrolContext | None = None

    @classmethod
    def from_config(cls, path: str | Path, **kwargs: Any) -> PlaytestSession:
        return cls(path, **kwargs)

    def __enter__(self) -> PlaytestSession:
        if self._context is not None:
            raise RuntimeError("PlaytestSession is already active")
        self.steps = []
        self.result = None
        self._started = time()
        self._run_id = datetime.fromtimestamp(self._started, timezone.utc).strftime(
            "%Y%m%dT%H%M%S%fZ"
        )
        config = self.config
        output_dir = Path(config.report.output_dir) / self._run_id
        orchestrator = self._orchestrator
        self._build_meta: dict[str, str] = {}
        collect_build(config.runner, self._build_meta)
        with ExitStack() as cleanup:
            runner = orchestrator.runner
            if runner is None:
                runner = build_runner(config.runner, full_config=config)
            cleanup.callback(self._close, "runner", runner.stop)
            adapter = orchestrator.adapter
            if adapter is None:
                adapter = build_adapter(config.adapter, full_config=config, runner=runner)
            cleanup.callback(self._close, "adapter", adapter.close)

            blackbox = orchestrator._mark_logs()
            startup = runner.start()
            self._build_meta.update(public_labels(startup.get("build_meta")))
            if startup.get("ok") is False:
                raise RuntimeError(startup.get("detail") or "Runner failed to start")
            _connect_adapter(runner, adapter, config.adapter.timeout_sec)
            output_dir.mkdir(parents=True)
            self._context = orchestrator._build_context(
                runner, adapter, output_dir, client_pid=startup.get("client_pid"), blackbox=blackbox,
            )
            cleanup.callback(self._close, "blackbox", self._context.blackbox.close)
            self._cleanup = cleanup.pop_all()
        return self

    def _close(self, name: str, close: Callable[[], None]) -> None:
        try:
            close()
        except Exception as exc:
            self._orchestrator._emit_progress(f"Failed to close {name}: {exc}")
            if self.result is not None:
                self.result.steps.append(StepResult(
                    name + ".close", False, 0.0, str(exc), data={"diagnostic_error": True}
                ))
                if self.result.status != RunStatus.FAIL:
                    self.result.status = RunStatus.INCONCLUSIVE.value
                    self.result.ok = False

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        context = self._require_context()
        try:
            started = monotonic()
            try:
                context.drain_logs()
                context.blackbox.finish_logs()
                context._attach_pending()
            except Exception as error:
                self.steps.append(StepResult("drain_logs", False, monotonic() - started, str(error)))

            result = self._snapshot(context)
            context.evaluate_coverage(result, scripted=True)
            status = context.run_status
            if status == RunStatus.ABORTED or isinstance(exc, KeyboardInterrupt):
                result.status = RunStatus.ABORTED.value
            elif exc is not None or result.p0_count or not all(step.ok for step in self.steps):
                result.status = RunStatus.FAIL.value
            elif status in (RunStatus.INCONCLUSIVE, RunStatus.FAIL):
                result.status = RunStatus(status).value
            else:
                result.status = RunStatus.PASS.value
            result.ok = result.status == RunStatus.PASS.value
            self.result = result
            self._cleanup.close()
            result.report_paths = ReportGenerator(self.config.report).generate(
                result, context.output_dir
            )
        except Exception as error:
            if exc is None:
                raise
            self._orchestrator._emit_progress(f"Failed to finalize playtest: {error}")
        finally:
            self._context = None
            self._cleanup.close()

    def _snapshot(self, context: PatrolContext) -> PatrolResult:
        return context.snapshot(self._run_id, self._brain.name, self._started, self.steps, self._build_meta)

    def _require_context(self) -> PatrolContext:
        if self._context is None:
            raise RuntimeError("Use PlaytestSession inside a with block")
        return self._context

    def _step(self, op: str, **kwargs: Any) -> PlaytestSession:
        context = self._require_context()
        step = {"op": op, **kwargs}
        if context.disconnected:
            raise ConnectionError("Session disconnected")
        name = self._brain._step_name(step, op)
        context.blackbox.step_name = name
        started = monotonic()
        context.recorder.record_action(op, dict(step))
        result = self._brain._run_step(context, step, op, len(self.steps) + 1, name)
        if self.config.brain.after_each_step and not context.disconnected:
            _cleanup(context, self.config.brain.after_each_step, result)
        result.elapsed_sec = monotonic() - started
        self.steps.append(result)
        if self.config.report.checkpoint_after_step:
            ReportGenerator(self.config.report).checkpoint(self._snapshot(context))
        self._orchestrator._emit_progress(f"{'PASS' if result.ok else 'FAIL'} {result.name}")
        if self.strict and not result.ok:
            raise AssertionError(f"{result.name}: {result.detail}")
        return self

    def wait(self, seconds: float) -> PlaytestSession:
        return self._step("wait", seconds=seconds)

    def click(self, target: str, *, role: str | None = None, timeout_sec: float = 5.0) -> PlaytestSession:
        return self._step("click_element", target=target, role=role, timeout_sec=timeout_sec)

    def invoke(self, action: str, params: dict[str, Any] | None = None) -> PlaytestSession:
        return self._step("invoke", action=action, params=params if params is not None else {})

    def move_keys(self, keys: list[str], seconds: float = 1.0) -> PlaytestSession:
        return self._step("move_keys", keys=keys, seconds=seconds)

    def snapshot(self, label: str) -> PlaytestSession:
        return self._step("snapshot", label=label)

    def wait_for_scene(self, scene: str, timeout_sec: float = 10.0) -> PlaytestSession:
        return self._step("wait_for_scene", scene=scene, timeout_sec=timeout_sec)

    def wait_for_panel(self, panel: str, timeout_sec: float = 10.0) -> PlaytestSession:
        return self._step("wait_for_panel", panel=panel, timeout_sec=timeout_sec)

    def wait_for_element(self, target: str, timeout_sec: float = 10.0) -> PlaytestSession:
        return self._step("wait_for_element", target=target, timeout_sec=timeout_sec)

    def expect_scene(self, scene: str) -> PlaytestSession:
        return self._step("assert_scene", scene=scene)

    def expect_panel(self, panel: str) -> PlaytestSession:
        return self.wait_for_panel(panel, timeout_sec=0.0)

    def expect_element(self, target: str) -> PlaytestSession:
        return self._step("assert_element_visible", target=target)

    def expect_no_errors(self, max_severity: str = "P1") -> PlaytestSession:
        return self._step("assert_no_errors", max_severity=max_severity)

    def expect_state(
        self,
        field: str,
        *,
        eq: Any = _UNSET,
        ne: Any = _UNSET,
        gt: Any = _UNSET,
        gte: Any = _UNSET,
        lt: Any = _UNSET,
        lte: Any = _UNSET,
    ) -> PlaytestSession:
        """Check a dotted snapshot field immediately with exactly one comparator."""
        comparisons = {
            key: value
            for key, value in dict(eq=eq, ne=ne, gt=gt, gte=gte, lt=lt, lte=lte).items()
            if value is not _UNSET
        }
        if len(comparisons) != 1:
            raise ValueError("expect_state requires exactly one comparator")
        return self._step("wait_for_state", path=field, timeout_sec=0.0, **comparisons)

    def verify_relogin(self) -> PlaytestSession:
        return self._step("restart_client_and_verify")
