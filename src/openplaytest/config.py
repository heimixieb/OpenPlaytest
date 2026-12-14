"""Zero-dependency TOML/JSON configuration loader for OpenPlaytest."""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from openplaytest.types import AdapterLevel

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


class ConfigError(ValueError):
    """Invalid playtest configuration."""


class _RunnerConfigSource:
    __slots__ = ("_config_dir",)


@dataclass(slots=True)
class RunnerConfig(_RunnerConfigSource):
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
    build_meta: dict[str, str] = field(default_factory=dict)
    build_files: dict[str, str] = field(default_factory=dict)
    expected_sha256: dict[str, str] = field(default_factory=dict)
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
            r"\b(Exception|Error|ERROR|FATAL|PANIC|CRITICAL|NullReferenceException)\b",
            r"\b\w+(?:Error|Exception)\s*:",
        ]
    )
    server_error_patterns: list[str] = field(
        default_factory=lambda: [
            r"\b(ERROR|FATAL|PANIC|CRITICAL|rpc ignored|deadlock|save failed)\b",
        ]
    )
    correlation_window_sec: float = 5.0
    relogin_deadlock_check: bool = True
    expected_scene_pattern: str = ""
    max_context_lines: int = 50
    max_line_chars: int = 400
    max_sample_message_chars: int = 500
    client_ignore_patterns: list[str] = field(default_factory=list)
    server_ignore_patterns: list[str] = field(default_factory=list)
    normalize_resource_paths: bool = False
    cross_source_window_sec: float = 1.0
    max_dashcam_clips_per_run: int = 15
    dashcam_dedupe_window_sec: float = 3.0
    fail_on_disconnect: bool = False
    server_disconnect_patterns: list[str] = field(default_factory=list)
    skip_existing_logs: bool = False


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
    after_each_step: dict[str, Any] = field(default_factory=dict)
    min_successful_actions: int = 0


@dataclass(slots=True)
class ReportConfig:
    output_dir: str = "runs"
    generate_html: bool = True
    generate_markdown: bool = True
    generate_json: bool = True
    checkpoint_after_step: bool = False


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
    multi_client: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PlaytestConfig:
        from openplaytest.core.log_matcher import compile_patterns

        sections = {
            "runner": RunnerConfig,
            "capture": CaptureConfig,
            "blackbox": BlackboxConfig,
            "sentinels": SentinelConfig,
            "adapter": AdapterConfig,
            "brain": BrainConfig,
            "report": ReportConfig,
            "vlm_judge": VLMConfig,
            "agent": AgentConfig,
            "triage": TriageConfig,
        }
        _check_fields(raw, {*sections, "project_name", "multi_client"}, "config")
        config = cls(project_name=str(raw.get("project_name", "UntitledGame")))
        for section, model in sections.items():
            values = raw.get(section, {})
            _check_fields(values, {item.name for item in fields(model)}, section)
            defaults = getattr(config, section)
            for key, value in values.items():
                if (section, key) != ("adapter", "level"):
                    _check_value(f"{section}.{key}", value, getattr(defaults, key))
            setattr(config, section, model(**values))

        if not isinstance(config.adapter.level, str):
            raise ConfigError("adapter.level must be L0, L1, or L2")
        try:
            config.adapter.level = AdapterLevel(config.adapter.level.upper())
        except ValueError as exc:
            raise ConfigError("adapter.level must be L0, L1, or L2") from exc

        for key in ("client_cmd", "server_cmd"):
            for index, argument in enumerate(getattr(config.runner, key)):
                if not isinstance(argument, str) or not argument.strip():
                    raise ConfigError(f"runner.{key}[{index}] must be a non-empty string")
        if any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in config.runner.env.items()
        ):
            raise ConfigError("runner.env must map strings to strings")
        for key in ("build_meta", "build_files", "expected_sha256"):
            for name, value in getattr(config.runner, key).items():
                if not isinstance(name, str) or not name.strip() or not isinstance(value, str):
                    raise ConfigError(f"runner.{key} must map non-empty names to strings")
                if key == "build_files" and not value.strip():
                    raise ConfigError("runner.build_files requires non-empty paths")
                if key == "expected_sha256" and (
                    name not in config.runner.build_files or len(value) != 64
                    or any(c not in "0123456789abcdefABCDEF" for c in value)
                ):
                    raise ConfigError("runner.expected_sha256 requires a build_files name and SHA-256 hex digest")
        if config.brain.kind not in ("scripted", "mcp", "lumine2", "agent"):
            raise ConfigError("brain.kind must be scripted, mcp, lumine2, or agent")
        for key in ("client_error_patterns", "server_error_patterns"):
            patterns = getattr(config.blackbox, key)
            if len(patterns) > 64:
                raise ConfigError(f"blackbox.{key} supports up to 64 patterns")
            for i, pattern in enumerate(patterns):
                if not compile_patterns([pattern]) or not pattern.strip():
                    raise ConfigError(f"blackbox.{key}[{i}] has an invalid regular expression (1–1024 characters)")
        for key in ("client_ignore_patterns", "server_ignore_patterns", "server_disconnect_patterns"):
            patterns = getattr(config.blackbox, key)
            if len(compile_patterns(patterns)) != len(patterns) or any(not p.strip() for p in patterns):
                raise ConfigError(f"blackbox.{key} requires up to 64 non-empty regular expressions of at most 1024 characters")
        if config.report.checkpoint_after_step and not config.report.generate_json:
            raise ConfigError("report.checkpoint_after_step requires report.generate_json")
        _check_cleanup(config.brain.after_each_step, "brain.after_each_step")
        for index, step in enumerate(config.brain.script_steps):
            if isinstance(step, dict) and "teardown" in step:
                _check_cleanup(step["teardown"], f"brain.script_steps[{index}].teardown")
        for index, rule in enumerate(config.sentinels.invariants):
            if not isinstance(rule, InvariantRule):
                _check_fields(
                    rule, {item.name for item in fields(InvariantRule)},
                    f"sentinels.invariants[{index}]",
                )

        if "multi_client" in raw:
            # Resolve the stress schema lazily because it also consumes PlaytestConfig.
            from openplaytest.core.multi_client import MultiClientConfig

            values = raw["multi_client"]
            _check_fields(
                values, {item.name for item in fields(MultiClientConfig) if item.init}, "multi_client"
            )
            defaults = MultiClientConfig()
            for key, value in values.items():
                _check_value(f"multi_client.{key}", value, getattr(defaults, key))
            for i, role in enumerate(values.get("roles", [])):
                if not isinstance(role, dict):
                    raise ConfigError(f"multi_client.roles[{i}] must be an object")
                if role.get("brain_kind", "") not in ("", "scripted", "agent", "lumine2"):
                    raise ConfigError(f"Invalid multi_client.roles[{i}].brain_kind")
                overrides = role.get("agent", {})
                _check_fields(overrides, {f.name for f in fields(AgentConfig)}, f"multi_client.roles[{i}].agent")
                for key, value in overrides.items():
                    _check_value(f"agent.{key}", value, getattr(config.agent, key))
            config.multi_client = dict(values)
        return config


def _check_cleanup(cleanup: Any, key: str) -> None:
    if cleanup == {}:
        return
    if (
        not isinstance(cleanup, dict) or cleanup.get("op", "invoke") != "invoke"
        or not isinstance(cleanup.get("action"), str) or not cleanup["action"].strip()
        or not isinstance(cleanup.get("params", {}), dict)
        or set(cleanup) - {"op", "action", "params"}
    ):
        raise ConfigError(f"{key} requires an invoke action with optional params")


def _check_fields(value: Any, allowed: set[str], path: str) -> None:
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must be an object or table")
    for key in value:
        if key not in allowed:
            field_path = str(key) if path == "config" else f"{path}.{key}"
            raise ConfigError(f"Unknown configuration field: {field_path}")


_NUMERIC_BOUNDS = {
    "runner.ready_timeout_sec": (0, 86400),
    "capture.target_pid": (1, 2**32 - 1),
    "capture.analysis_width": (1, 16384),
    "capture.analysis_height": (1, 16384),
    "blackbox.ring_buffer_sec": (0, 86400),
    "blackbox.capture_hz": (0, 1000),
    "blackbox.correlation_window_sec": (0, 86400),
    "blackbox.cross_source_window_sec": (0, 60),
    "blackbox.dashcam_dedupe_window_sec": (0, 86400),
    "sentinels.stuck_seconds": (0, 86400),
    "sentinels.uniform_frame_threshold": (0, 1),
    "sentinels.min_fps": (0, 10000),
    "adapter.port": (1, 65535),
    "adapter.timeout_sec": (0, 86400),
    "brain.lumine2_hz": (0, 1000),
    "vlm_judge.timeout_sec": (0, 86400),
    "vlm_judge.min_hamming_distance": (0, 64),
    "agent.hz": (0, 1000),
    "agent.timeout_sec": (0, 86400),
    "agent.max_action_seconds": (0, 86400),
    "agent.max_total_sec": (0, 86400),
    "triage.timeout_sec": (0, 86400),
    "multi_client.clients": (1, 65535),
    "multi_client.stagger_sec": (0, 86400),
    "multi_client.base_port": (0, 65535),
}
_POSITIVE_FIELDS = {
    "runner.ready_timeout_sec", "blackbox.ring_buffer_sec", "blackbox.capture_hz",
    "sentinels.stuck_seconds", "sentinels.max_memory_growth_mb", "adapter.timeout_sec",
    "brain.lumine2_hz", "brain.time_scale", "vlm_judge.timeout_sec", "agent.hz",
    "agent.timeout_sec", "agent.max_action_seconds", "agent.max_total_sec", "triage.timeout_sec",
}


def _check_value(path: str, value: Any, default: Any) -> None:
    if path == "capture.target_pid" and value is None:
        return
    expected = int if path == "capture.target_pid" else type(default)
    if expected in (int, float) or path in _NUMERIC_BOUNDS:
        minimum, maximum = _NUMERIC_BOUNDS.get(path, (0, 2**31 - 1))
        integer_only = (
            expected is int and path != "multi_client.stagger_sec"
            or path in ("multi_client.clients", "multi_client.base_port")
        )
        numeric_types = (int,) if integer_only else (int, float)
        if (
            type(value) not in numeric_types
            or not minimum <= value <= maximum
            or not math.isfinite(value)
            or (path in _POSITIVE_FIELDS and value == 0)
        ):
            lower_bound = "above 0" if path in _POSITIVE_FIELDS else f"at least {minimum}"
            kind = "integer" if numeric_types == (int,) else "number"
            raise ConfigError(f"{path} must be a finite {kind} {lower_bound} and at most {maximum}")
    elif default is not None and not isinstance(value, expected):
        raise ConfigError(f"{path} must be of type {expected.__name__}")


def load_config(path: str | Path) -> PlaytestConfig:
    """Load a TOML or JSON playtest configuration with env overrides."""
    cfg_path = Path(path)
    try:
        text = cfg_path.read_text(encoding="utf-8")
        if cfg_path.suffix.lower() == ".json":
            raw = json.loads(text)
        elif cfg_path.suffix.lower() == ".toml":
            if tomllib is None:
                raise ConfigError("Reading .toml requires Python 3.11+ (or use .json on Python 3.10).")
            raw = tomllib.loads(text)
        else:
            raise ConfigError(f"Unsupported config format: {cfg_path.suffix} (expected .toml or .json)")
    except ValueError as exc:
        raise ConfigError(f"{cfg_path}: {exc}") from exc

    cfg = PlaytestConfig.from_dict(raw)
    cfg.runner._config_dir = cfg_path.absolute().parent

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
