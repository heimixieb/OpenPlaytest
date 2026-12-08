"""Zero-code game adapter for L0 and L1 runs."""

from __future__ import annotations

import time
from typing import Any

from openplaytest.adapters.protocol import L2AdapterClient
from openplaytest.config import AdapterConfig
from openplaytest.plugins import instantiate_plugin
from openplaytest.types import AdapterLevel, GameAdapter, GameStateSnapshot, LogEvent, UIElement


class L0BlackboxAdapter:
    def __init__(self, level: AdapterLevel = AdapterLevel.L0) -> None:
        self.level = level

    def connect(self, timeout_sec: float = 15.0) -> bool:
        return True

    def get_state(self) -> GameStateSnapshot:
        return GameStateSnapshot(ts=time.time(), scene="l0_blackbox")

    def dump_ui(self) -> list[UIElement]:
        return []

    def invoke_action(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "ok": False,
            "detail": f"{self.level.value} blackbox mode does not support in-game semantic invoke",
        }

    def drain_errors(self) -> list[LogEvent]:
        return []

    def close(self) -> None:
        pass


def build_adapter(cfg: AdapterConfig, full_config: Any = None, *, runner: Any = None) -> GameAdapter:
    if cfg.plugin:
        return instantiate_plugin(
            cfg.plugin, group="openplaytest.adapters", cfg=cfg, full_config=full_config, runner=runner
        )
    if cfg.level == AdapterLevel.L2:
        return L2AdapterClient(cfg.host, cfg.port, cfg.token, cfg.timeout_sec)
    return L0BlackboxAdapter(level=cfg.level)
