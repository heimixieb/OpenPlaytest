"""Process, screen, and input primitives for OpenPlaytest."""

from __future__ import annotations

from openplaytest.core.capture import RingBufferRecorder, ScreenCapturer
from openplaytest.core.diff import (
    DiffFinding,
    RunDiffResult,
    TelemetryDelta,
    compare_run_dicts,
    compare_runs,
    evaluate_diff_gate,
    render_diff_markdown,
    write_diff_bundle,
)
from openplaytest.core.diff_report import generate_diff_html, render_diff_html
from openplaytest.core.input import DryRunInputDriver, Win32InputDriver, X11InputDriver
from openplaytest.core.multi_client import (
    ClientSlotResult,
    MultiClientConfig,
    MultiClientOrchestrator,
    StressResult,
)
from openplaytest.core.replay import ReplayResult, load_repro_actions, replay_repro_trace
from openplaytest.core.runner import LinuxXvfbWineRunner, LocalProcessRunner, WindowsVDDRunner
from openplaytest.core.vlm_judge import VLMJudgeConfig, VLMVisualJudge

__all__ = [
    "ClientSlotResult",
    "DiffFinding",
    "DryRunInputDriver",
    "LinuxXvfbWineRunner",
    "LocalProcessRunner",
    "MultiClientConfig",
    "MultiClientOrchestrator",
    "ReplayResult",
    "RingBufferRecorder",
    "RunDiffResult",
    "ScreenCapturer",
    "StressResult",
    "TelemetryDelta",
    "VLMJudgeConfig",
    "VLMVisualJudge",
    "Win32InputDriver",
    "WindowsVDDRunner",
    "X11InputDriver",
    "compare_run_dicts",
    "compare_runs",
    "evaluate_diff_gate",
    "generate_diff_html",
    "load_repro_actions",
    "render_diff_html",
    "render_diff_markdown",
    "replay_repro_trace",
    "write_diff_bundle",
]
