"""OpenPlaytest — Playwright for Games.

Virtual-display & headless AI playtesting harness combining:
- Isolated display runners (Windows VDD / Linux Xvfb + Wine + DXVK)
- Progressive L0/L1/L2 adapters (zero-code blackbox up to Semantic UI Tree)
- Dual-side blackbox (client + server logs, timeline correlation, watchdog, ring-buffer replay)
- Multi-dimensional sentinels (stuck, visual glitch, perf telemetry)
- Pluggable brains (Scripted Patrol v2, No-GPU AgentBrain, MCP Server, Lumine 2 native bridge)
"""

from __future__ import annotations

__version__ = "0.3.0"

from openplaytest.types import (
    ActionChunk30Hz,
    AdapterLevel,
    Finding,
    FindingCategory,
    FrameSample,
    GameStateSnapshot,
    LogEvent,
    PatrolResult,
    Severity,
    StepResult,
    UIElement,
)

__all__ = [
    "__version__",
    "ActionChunk30Hz",
    "AdapterLevel",
    "Finding",
    "FindingCategory",
    "FrameSample",
    "GameStateSnapshot",
    "LogEvent",
    "PatrolResult",
    "Severity",
    "StepResult",
    "UIElement",
]
