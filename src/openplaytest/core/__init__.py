"""Process, screen, and input primitives for OpenPlaytest."""

from __future__ import annotations

from openplaytest.core.capture import RingBufferRecorder, ScreenCapturer
from openplaytest.core.input import DryRunInputDriver, Win32InputDriver, X11InputDriver
from openplaytest.core.multi_client import (
    ClientSlotResult,
    MultiClientConfig,
    MultiClientOrchestrator,
    StressResult,
)
from openplaytest.core.runner import LinuxXvfbWineRunner, LocalProcessRunner, WindowsVDDRunner
from openplaytest.core.vlm_judge import VLMJudgeConfig, VLMVisualJudge

__all__ = [
    "ClientSlotResult",
    "DryRunInputDriver",
    "LinuxXvfbWineRunner",
    "LocalProcessRunner",
    "MultiClientConfig",
    "MultiClientOrchestrator",
    "RingBufferRecorder",
    "ScreenCapturer",
    "StressResult",
    "VLMJudgeConfig",
    "VLMVisualJudge",
    "Win32InputDriver",
    "WindowsVDDRunner",
    "X11InputDriver",
]
