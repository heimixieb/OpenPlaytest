"""Zero-dependency TOML/JSON configuration loader for OpenPlaytest."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openplaytest.types import AdapterLevel

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


@dataclass(slots=True)
class RunnerConfig:
    backend: str = "local"  # "local" | "windows_vdd" | "linux_xvfb_wine"
    client_cmd: list[str] = field(default_factory=list)
    server_cmd: list[str] = field(default_factory=list)
    cwd: str = "."
    env: dict[str, str] = field(default_factory=dict)
    display: str = ":99"
    resolution: str = "1280x720"
    wine_prefix: str = ""
    use_dxvk: bool = True
    ready_timeout_sec: float = 60.0
    client_log_path: str = ""
    server_log_path: str = ""
    plugin: str = ""
    plugin_options: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CaptureConfig:
    backend: str = "auto"
    plugin: str = ""
    plugin_options: dict[str, Any] = field(default_factory=dict)
    target_pid: int | None = None
    window_title: str = ""
    analysis_width: int = 64
    analysis_height: int = 36
    allow_desktop_fallback: bool = False
    prefer_in_game_capture: bool = True


@dataclass(slots=True)
class BlackboxConfig:
    ring_buffer_sec: float = 30.0
    capture_hz: float = 2.0
    client_error_patterns: list[str] = field(
        default_factory=lambda: [
            r"Traceback \(most recent call last\)",
            r"\b(Exception|Error|FATAL|PANIC|NullReferenceException)\b",
            r"\b\w+(?:Error|Exception)\s*:",
        ]
    )
    server_error_patterns: list[str] = field(
        default_factory=lambda: [
            r"\b(ERROR|FATAL|PANIC|rpc ignored|deadlock|save failed)\b",
        ]
    )
    correlation_window_sec: float = 5.0
    relogin_deadlock_check: bool = True
    expected_scene_pattern: str = ""
    max_context_lines: int = 50
    max_line_chars: int = 400
    max_sample_message_chars: int = 500


@dataclass(slots=True)
class InvariantRule:
    name: str
    field: str
    op: str
    value: Any = None
    other_field: str = ""
    severity: str = "P1"


@dataclass(slots=True)
class SentinelConfig:
    enable_stuck: bool = True
    stuck_seconds: float = 5.0
    enable_visual_glitch: bool = True
    uniform_frame_threshold: float = 0.96
    enable_perf: bool = True
    min_fps: float = 15.0
    max_memory_growth_mb: float = 512.0
    invariants: list[InvariantRule | dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class AdapterConfig:
    level: AdapterLevel = AdapterLevel.L0
    host: str = "127.0.0.1"
    port: int = 19731
    token: str = ""
    timeout_sec: float = 10.0
    plugin: str = ""
    plugin_options: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class BrainConfig:
    kind: str = "scripted"  # "scripted" | "mcp" | "lumine2" | "agent"
    script_steps: list[dict[str, Any]] = field(default_factory=list)
    lumine2_base_url: str = "http://127.0.0.1:8000"
    lumine2_model: str = "Lumine2"
    lumine2_goal: str = "Explore the game naturally, interact with menus and gameplay, and progress."
    lumine2_hz: float = 5.0
    lumine2_max_steps: int = 150
    lumine2_dry_run: bool = False
    time_scale: float = 1.0


@dataclass(slots=True)
class ReportConfig:
    output_dir: str = "runs"
    generate_html: bool = True
    generate_markdown: bool = True
    generate_json: bool = True


@dataclass(slots=True)
class VLMConfig:
    enabled: bool = False
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    timeout_sec: float = 20.0
    min_hamming_distance: int = 6


@dataclass(slots=True)
class AgentConfig:
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    api_key_env: str = "OPENAI_API_KEY"
    goal: str = (
        "Explore scenes, interact with UI elements, and uncover crashes or gameplay bugs."
    )
    hz: float = 0.3
    max_steps: int = 40
    max_llm_calls: int = 30
    timeout_sec: float = 30.0
    # Enabling this sends game frames to the configured LLM endpoint.
    send_screenshot: bool = False
    max_action_seconds: float = 10.0
    max_total_sec: float = 300.0
    allowed_actions: list[str] = field(default_factory=list)
    # Auxiliary defense only. Keyword matching is not a security sandbox.
    forbidden_keywords: list[str] = field(
        default_factory=lambda: ["delete", "logout", "purchase", "buy", "pay", "充值", "注销"]
    )


@dataclass(slots=True)
class TriageConfig:
    enabled: bool = False
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    api_key_env: str = "OPENAI_API_KEY"
    timeout_sec: float = 30.0
    max_calls: int = 10
    send_screenshot: bool = False


@dataclass(slots=True)
class PlaytestConfig:
    project_name: str = "UntitledGame"
    runner: RunnerConfig = field(default_factory=RunnerConfig)
    blackbox: BlackboxConfig = field(default_factory=BlackboxConfig)
    sentinels: SentinelConfig = field(default_factory=SentinelConfig)
    adapter: AdapterConfig = field(default_factory=AdapterConfig)
    brain: BrainConfig = field(default_factory=BrainConfig)
    report: ReportConfig = field(default_factory=ReportConfig)
    vlm_judge: VLMConfig = field(default_factory=VLMConfig)
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    triage: TriageConfig = field(default_factory=TriageConfig)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PlaytestConfig:
        runner_raw = dict(raw.get("runner", {}))
        capture_raw = dict(raw.get("capture", {}))
        blackbox_raw = dict(raw.get("blackbox", {}))
        sentinels_raw = dict(raw.get("sentinels", {}))
        adapter_raw = dict(raw.get("adapter", {}))
        brain_raw = dict(raw.get("brain", {}))
        report_raw = dict(raw.get("report", {}))
        vlm_judge_raw = dict(raw.get("vlm_judge", {}))

        if "level" in adapter_raw and isinstance(adapter_raw["level"], str):
            adapter_raw["level"] = AdapterLevel(adapter_raw["level"].upper())

        return cls(
            project_name=str(raw.get("project_name", "UntitledGame")),
            runner=RunnerConfig(**runner_raw),
            capture=CaptureConfig(**capture_raw),
            blackbox=BlackboxConfig(**blackbox_raw),
            sentinels=SentinelConfig(**sentinels_raw),
            adapter=AdapterConfig(**adapter_raw),
            brain=BrainConfig(**brain_raw),
            report=ReportConfig(**report_raw),
            vlm_judge=VLMConfig(**vlm_judge_raw),
            agent=AgentConfig(**dict(raw.get("agent", {}))),
            triage=TriageConfig(**dict(raw.get("triage", {}))),
        )


def load_config(path: str | Path) -> PlaytestConfig:
    """Load a `.toml` or `.json` playtest configuration with env overrides."""
    cfg_path = Path(path)
    text = cfg_path.read_text(encoding="utf-8")
    if cfg_path.suffix.lower() == ".json":
        raw = json.loads(text)
    elif cfg_path.suffix.lower() == ".toml":
        if tomllib is None:
            raise RuntimeError("Reading .toml requires Python 3.11+ (or use .json on Python 3.10).")
        raw = tomllib.loads(text)
    else:
        raise ValueError(f"Unsupported config format: {cfg_path.suffix} (expected .toml or .json)")

    cfg = PlaytestConfig.from_dict(raw)

    # Allow CI/cloud env overrides without editing files
    if env_url := os.environ.get("OPENPLAYTEST_LUMINE2_URL"):
        cfg.brain.lumine2_base_url = env_url
    if env_out := os.environ.get("OPENPLAYTEST_OUTPUT_DIR"):
        cfg.report.output_dir = env_out
    if env_token := os.environ.get("OPENPLAYTEST_ADAPTER_TOKEN"):
        cfg.adapter.token = env_token
    if (vlm_base_url := os.environ.get("OPENPLAYTEST_VLM_BASE_URL")) is not None:
        cfg.vlm_judge.base_url = vlm_base_url
    if (vlm_model := os.environ.get("OPENPLAYTEST_VLM_MODEL")) is not None:
        cfg.vlm_judge.model = vlm_model
    if (vlm_api_key := os.environ.get("OPENPLAYTEST_VLM_API_KEY")) is not None:
        cfg.vlm_judge.api_key = vlm_api_key
    vlm_enabled = os.environ.get("OPENPLAYTEST_VLM_ENABLED", "").strip().lower()
    if vlm_enabled in {"1", "true", "yes", "on"}:
        cfg.vlm_judge.enabled = True
    elif vlm_enabled in {"0", "false", "no", "off"}:
        cfg.vlm_judge.enabled = False
    if (agent_base_url := os.environ.get("OPENPLAYTEST_AGENT_BASE_URL")) is not None:
        cfg.agent.base_url = agent_base_url
    if (agent_model := os.environ.get("OPENPLAYTEST_AGENT_MODEL")) is not None:
        cfg.agent.model = agent_model
    if (agent_api_key := os.environ.get("OPENPLAYTEST_AGENT_API_KEY")) is not None:
        cfg.agent.api_key = agent_api_key
    if (triage_base_url := os.environ.get("OPENPLAYTEST_TRIAGE_BASE_URL")) is not None:
        cfg.triage.base_url = triage_base_url
    if (triage_model := os.environ.get("OPENPLAYTEST_TRIAGE_MODEL")) is not None:
        cfg.triage.model = triage_model
    if (triage_api_key := os.environ.get("OPENPLAYTEST_TRIAGE_API_KEY")) is not None:
        cfg.triage.api_key = triage_api_key
    triage_enabled = os.environ.get("OPENPLAYTEST_TRIAGE_ENABLED", "").strip().lower()
    if triage_enabled in {"1", "true", "yes", "on"}:
        cfg.triage.enabled = True
    elif triage_enabled in {"0", "false", "no", "off"}:
        cfg.triage.enabled = False
    return cfg
