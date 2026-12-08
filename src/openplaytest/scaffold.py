"""Create starter projects and validate playtest configuration files."""

from __future__ import annotations

import json
import re
import secrets
from pathlib import Path
from typing import Any

from openplaytest.config import PlaytestConfig, load_config
from openplaytest.plugins import resolve_plugin, validate_plugin_spec

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 supports JSON through load_config.
    tomllib = None  # type: ignore[assignment]


SUPPORTED_ENGINES = ("godot4", "unity", "unreal5", "python", "l0")
INSECURE_DEFAULT_TOKENS = frozenset(
    {
        "dev-openplaytest-token",
        "changeme",
        "test-token",
        "example-token",
        "secret",
        "token",
    }
)

_ADAPTER_FILES = {
    "godot4": {
        "openplaytest_adapter.gd": "addons/openplaytest/openplaytest_adapter.gd",
        "README.md": "addons/openplaytest/README.md",
    },
    "unity": {
        "OpenPlaytestAdapter.cs": "Assets/Plugins/OpenPlaytest/OpenPlaytestAdapter.cs",
        "README.md": "Assets/Plugins/OpenPlaytest/README.md",
    },
    "unreal5": {
        "OpenPlaytestAdapter.Build.cs": (
            "Plugins/OpenPlaytestAdapter/Source/OpenPlaytestAdapter/OpenPlaytestAdapter.Build.cs"
        ),
        "OpenPlaytestAdapter.h": (
            "Plugins/OpenPlaytestAdapter/Source/OpenPlaytestAdapter/OpenPlaytestAdapter.h"
        ),
        "OpenPlaytestAdapter.cpp": (
            "Plugins/OpenPlaytestAdapter/Source/OpenPlaytestAdapter/OpenPlaytestAdapter.cpp"
        ),
        "README.md": "Plugins/OpenPlaytestAdapter/README.md",
    },
    "python": {},
    "l0": {},
}

_ENGINE_SETUP = {
    "godot4": "Follow addons/openplaytest/README.md to register the Godot 4 adapter.",
    "unity": "Follow Assets/Plugins/OpenPlaytest/README.md to configure the Unity adapter.",
    "unreal5": "Follow Plugins/OpenPlaytestAdapter/README.md to integrate the Unreal Engine 5 module.",
    "python": "Wrap your game loop with playtest_adapter from openplaytest_adapter.py.",
    "l0": "Use an L0 scripted playtest with your game's launch command.",
}

_PYTHON_ADAPTER = '''\
"""Embed an L2 adapter in a pygame or custom Python game.

Set OPENPLAYTEST_ADAPTER_ENABLED=1 and export OPENPLAYTEST_ADAPTER_TOKEN
with the token from openplaytest.toml before launching the game.

    with playtest_adapter(game.snapshot, game.ui_elements, game.queue_action):
        game.run()

The callbacks run on RPC worker threads. Read synchronized snapshots and
enqueue actions for the game thread to apply in its update loop.
"""

import os
from contextlib import contextmanager

from openplaytest.adapters.protocol import L2AdapterServer


@contextmanager
def playtest_adapter(get_state, dump_ui, invoke_action, *, port=19731):
    """Expose a state dict, a list of UI element dicts, and named actions.

    get_state() can return {"scene": "MainMenu", "active_panels": []}.
    dump_ui() can return [{"id": "start", "role": "button"}].
    invoke_action(action, params) should return a dict such as {"ok": True}.
    """
    if os.environ.get("OPENPLAYTEST_ADAPTER_ENABLED") != "1":
        yield
        return
    token = os.environ.get("OPENPLAYTEST_ADAPTER_TOKEN", "")
    if not token.strip():
        raise RuntimeError("OPENPLAYTEST_ADAPTER_TOKEN is required to enable the adapter")

    def handle_action(request):
        params = dict(request)
        action = params.pop("action")
        return invoke_action(action, params)

    server = L2AdapterServer(
        port=port,
        token=token,
        require_token=True,
        handlers={
            "get_state": lambda _: get_state(),
            "dump_ui": lambda _: {"elements": dump_ui()},
            "invoke_action": handle_action,
            "drain_errors": lambda _: {"errors": []},
        },
    )
    server.start()
    try:
        yield
    finally:
        server.stop()
'''

_CI_WORKFLOW = """\
name: OpenPlaytest
on:
  push:
  pull_request:
  workflow_dispatch:
    inputs:
      run_playtest:
        description: Run the configured game twice and compare the results
        type: boolean
        default: false

jobs:
  openplaytest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - run: python -m pip install openplaytest
      - run: openplaytest validate openplaytest.toml
      - run: openplaytest guardrail
      - name: Run and compare playtests
        if: github.event_name == 'workflow_dispatch' && inputs.run_playtest
        run: |
          # Set up your game build and any display requirements before this step.
          OPENPLAYTEST_OUTPUT_DIR=runs/baseline openplaytest run openplaytest.toml
          OPENPLAYTEST_OUTPUT_DIR=runs/candidate openplaytest run openplaytest.toml
          baseline=$(find runs/baseline -mindepth 1 -maxdepth 1 -type d -print -quit)
          candidate=$(find runs/candidate -mindepth 1 -maxdepth 1 -type d -print -quit)
          openplaytest summarize "$candidate"
          openplaytest diff "$baseline" "$candidate"
"""


def _starter_config(engine: str, project_name: str) -> str:
    # JSON basic string escapes are valid TOML escapes. TOML also forbids raw DEL.
    name = json.dumps(project_name, ensure_ascii=False).replace("\x7f", r"\u007f")
    level = "L0" if engine == "l0" else "L2"
    token = "" if engine == "l0" else secrets.token_urlsafe(24)
    return f"""\
# OpenPlaytest starter configuration for {engine}
project_name = {name}

[runner]
backend = "local"
# Set the game executable and its arguments as separate array entries.
client_cmd = []
resolution = "1280x720"

[adapter]
level = "{level}"
port = 19731
# For L2, set OPENPLAYTEST_ADAPTER_ENABLED=1 and OPENPLAYTEST_ADAPTER_TOKEN to this token.
token = "{token}"

[brain]
kind = "scripted"
# Replace this initial pause with steps for your game.
script_steps = [{{ op = "wait", seconds = 1.0 }}]
"""


def init_project(
    engine: str,
    target_dir: str | Path,
    *,
    project_name: str | None = None,
    with_ci: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Write an engine-specific starter project, preserving existing files by default."""
    engine = engine.strip().lower()
    if engine not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported engine {engine!r} (expected {', '.join(SUPPORTED_ENGINES)})")

    target = Path(target_dir).resolve()
    target.mkdir(parents=True, exist_ok=True)
    resolved_name = project_name or target.name or "MyGame"
    source_dir = Path(__file__).resolve().parent / "adapters" / engine
    files: dict[str, Path | str] = {
        destination: source_dir / filename
        for filename, destination in _ADAPTER_FILES[engine].items()
    }
    files["openplaytest.toml"] = _starter_config(engine, resolved_name)
    if engine == "python":
        files["openplaytest_adapter.py"] = _PYTHON_ADAPTER
    if with_ci:
        files[".github/workflows/openplaytest.yml"] = _CI_WORKFLOW

    created: list[str] = []
    overwritten: list[str] = []
    skipped: list[str] = []
    for relative_path, source in files.items():
        destination = target / relative_path
        existed = destination.exists() or destination.is_symlink()
        if existed and not force:
            skipped.append(str(destination))
            continue
        content = source.read_bytes() if isinstance(source, Path) else source.encode("utf-8")
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            with destination.open("wb" if force else "xb") as output:
                output.write(content)
        except FileExistsError:
            if force:
                raise
            skipped.append(str(destination))
            continue
        (overwritten if existed else created).append(str(destination))

    return {
        "engine": engine,
        "target_dir": str(target),
        "project_name": resolved_name,
        "created": created,
        "overwritten": overwritten,
        "skipped": skipped,
        "next_steps": [
            _ENGINE_SETUP[engine],
            "Set runner.client_cmd and customize brain.script_steps in openplaytest.toml.",
            "Run openplaytest validate openplaytest.toml, then openplaytest run openplaytest.toml.",
        ],
    }


def validate_config_file(config_path: str | Path, *, load_plugins: bool = False) -> dict[str, Any]:
    """Validate a playtest config and optionally check that its plugins can be imported."""
    path = Path(config_path)
    errors: list[str] = []
    warnings: list[str] = []
    summary: dict[str, Any] = {
        "project_name": None,
        "backend": None,
        "adapter_level": None,
        "brain": None,
        "vlm_enabled": None,
        "plugins_checked": load_plugins,
    }
    result = {"ok": False, "path": str(path), "errors": errors, "warnings": warnings, "summary": summary}

    try:
        if not path.exists():
            raise FileNotFoundError(f"Configuration file does not exist: {path}")
        if path.suffix.lower() == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
        elif path.suffix.lower() == ".toml":
            if tomllib is None:
                raise RuntimeError("Reading .toml requires Python 3.11+ (or use .json on Python 3.10).")
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        else:
            raise ValueError(f"Unsupported config format: {path.suffix} (expected .toml or .json)")
        if not isinstance(raw, dict):
            raise ValueError("Configuration must be a top-level object or table")
    except (OSError, ValueError, RuntimeError) as exc:
        errors.append(str(exc))
        return result

    try:
        config = load_config(path)
    except Exception as exc:
        errors.append(f"Configuration schema: {exc}")
        config = None
    defaults = config if config is not None else PlaytestConfig()

    def setting(section: str, key: str) -> Any:
        default = getattr(getattr(defaults, section), key)
        if config is None and isinstance(raw.get(section), dict):
            return raw[section].get(key, default)
        return default

    def raw_section(section: str) -> dict[str, Any]:
        value = raw.get(section)
        return value if isinstance(value, dict) else {}

    def number(label: str, value: Any, *, allow_zero: bool = False) -> None:
        if type(value) in (int, float) and (value >= 0 if allow_zero else value > 0):
            return
        constraint = "non-negative" if allow_zero else "positive"
        errors.append(f"{label} must be a {constraint} number")

    plugin_groups = {
        "runner": "openplaytest.runners",
        "adapter": "openplaytest.adapters",
        "capture": "openplaytest.capturers",
    }
    for section, group in plugin_groups.items():
        spec = setting(section, "plugin")
        if spec == "":
            continue
        if (error := validate_plugin_spec(spec)) is not None:
            errors.append(f"{section}.plugin: {error}")
            continue
        if load_plugins:
            try:
                search_paths: list[str] = []
                cwd = setting("runner", "cwd")
                if isinstance(cwd, str) and cwd:
                    directory = Path(cwd)
                    search_paths = list(dict.fromkeys((
                        str((path.parent / directory).resolve()),
                        str(directory.resolve()),
                    )))
                plugin = resolve_plugin(spec, group=group, search_paths=search_paths)
                if not callable(plugin):
                    raise TypeError("resolved object is not callable")
            except Exception as exc:
                errors.append(f"{section}.plugin: failed to load {spec!r}: {exc}")

    backend = setting("runner", "backend")
    if backend not in ("local", "windows_vdd", "linux_xvfb_wine"):
        errors.append("runner.backend must be local, windows_vdd, or linux_xvfb_wine")
    resolution = setting("runner", "resolution")
    dimensions = re.fullmatch(r"(\d+)x(\d+)", resolution) if isinstance(resolution, str) else None
    if dimensions is None or not all(any(int(digit) for digit in part) for part in dimensions.groups()):
        errors.append("runner.resolution must be WIDTHxHEIGHT with positive dimensions")
    if not setting("runner", "plugin") and not setting("runner", "client_cmd"):
        warnings.append("runner.client_cmd is empty")

    level = setting("adapter", "level")
    level = getattr(level, "value", level)
    if isinstance(level, str):
        level = level.upper()
    if level not in ("L0", "L1", "L2"):
        errors.append("adapter.level must be L0, L1, or L2")
    port = setting("adapter", "port")
    if type(port) is not int or not 1 <= port <= 65535:
        errors.append("adapter.port must be an integer from 1 to 65535")
    token = setting("adapter", "token")
    if not isinstance(token, str):
        errors.append("adapter.token must be a string")
    elif level == "L2" and not token.strip():
        warnings.append("adapter.token is empty for L2")
    elif level == "L2" and token.strip().lower() in INSECURE_DEFAULT_TOKENS:
        warnings.append(
            "adapter.token uses a known placeholder token; generate a unique per-run token"
        )

    scene_pattern = setting("blackbox", "expected_scene_pattern")
    if not isinstance(scene_pattern, str):
        errors.append("blackbox.expected_scene_pattern must be a string")
    elif scene_pattern:
        try:
            re.compile(scene_pattern)
        except (re.error, OverflowError, RecursionError) as exc:
            errors.append(f"blackbox.expected_scene_pattern has an invalid regular expression: {exc}")

    number("blackbox.capture_hz", setting("blackbox", "capture_hz"))
    number("blackbox.ring_buffer_sec", setting("blackbox", "ring_buffer_sec"))
    if "ring_buffer_seconds" in raw_section("blackbox"):
        number("blackbox.ring_buffer_seconds", raw["blackbox"]["ring_buffer_seconds"])
    for key in ("client_error_patterns", "server_error_patterns"):
        patterns = setting("blackbox", key)
        if not isinstance(patterns, list):
            errors.append(f"blackbox.{key} must be an array of strings")
            continue
        for index, pattern in enumerate(patterns):
            label = f"blackbox.{key}[{index}]"
            if not isinstance(pattern, str):
                errors.append(f"{label} must be a string")
                continue
            try:
                re.compile(pattern)
            except (re.error, OverflowError, RecursionError) as exc:
                errors.append(f"{label} has an invalid regular expression: {exc}")

    number("sentinels.stuck_seconds", setting("sentinels", "stuck_seconds"))
    number("sentinels.min_fps", setting("sentinels", "min_fps"), allow_zero=True)
    number("sentinels.max_memory_growth_mb", setting("sentinels", "max_memory_growth_mb"))
    if "memory_growth_mb" in raw_section("sentinels"):
        number("sentinels.memory_growth_mb", raw["sentinels"]["memory_growth_mb"])

    kind = setting("brain", "kind")
    if kind not in ("scripted", "mcp", "lumine2", "agent"):
        errors.append("brain.kind must be scripted, mcp, lumine2, or agent")
    elif kind == "scripted":
        steps = setting("brain", "script_steps")
        if not isinstance(steps, list):
            errors.append("brain.script_steps must be an array of objects")
        elif not steps:
            warnings.append("brain.script_steps is empty for the scripted brain")
        else:
            for index, step in enumerate(steps):
                op = step.get("op") if isinstance(step, dict) else None
                if not isinstance(op, str) or not op.strip():
                    errors.append(f"brain.script_steps[{index}] must be an object with a non-empty string op")
    elif kind == "lumine2":
        urls = {"lumine2_base_url": setting("brain", "lumine2_base_url")}
        if "lumine2_url" in raw_section("brain"):
            urls["lumine2_url"] = raw["brain"]["lumine2_url"]
        for key, url in urls.items():
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                errors.append(f"brain.{key} must start with http:// or https://")

    vlm_enabled = setting("vlm_judge", "enabled")
    if type(vlm_enabled) is not bool:
        errors.append("vlm_judge.enabled must be a boolean")
    elif vlm_enabled:
        for key in ("base_url", "model"):
            value = setting("vlm_judge", key)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"vlm_judge.{key} is required when the VLM judge is enabled")
    for key in ("max_calls_per_run", "cooldown_sec"):
        if key in raw_section("vlm_judge"):
            number(f"vlm_judge.{key}", raw["vlm_judge"][key], allow_zero=True)
    number("vlm_judge.timeout_sec", setting("vlm_judge", "timeout_sec"))

    multi_client = raw_section("multi_client")
    if "clients" in multi_client:
        clients = multi_client["clients"]
        if type(clients) is not int or clients < 1:
            errors.append("multi_client.clients must be an integer of at least 1")
    if "stagger_sec" in multi_client:
        number("multi_client.stagger_sec", multi_client["stagger_sec"], allow_zero=True)
    if "base_port" in multi_client:
        base_port = multi_client["base_port"]
        if type(base_port) is not int or not 0 <= base_port <= 65535:
            errors.append("multi_client.base_port must be an integer from 0 to 65535")

    project_name = defaults.project_name
    if config is None:
        project_name = str(raw.get("project_name", project_name))
    summary.update(
        project_name=project_name,
        backend=backend,
        adapter_level=level,
        brain=kind,
        vlm_enabled=vlm_enabled,
    )
    result["ok"] = not errors
    return result
