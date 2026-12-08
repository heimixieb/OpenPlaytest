# Headless AI Game Testing with Python (Windows VDD, PrintWindow, Xvfb+Wine & Custom Plugins)

**English** | [简体中文](../zh-CN/guides/headless-python-game-testing.md)

OpenPlaytest can launch a test build, capture frames, and collect failure evidence from a Python-driven patrol. Use Python 3.11+ for the TOML examples. The capture and plugin settings below require the v0.2.0 implementation.

```bash
python -m pip install openplaytest
openplaytest doctor
```

## Windows VDD and PrintWindow capture

Run `openplaytest doctor` from the same Windows session that will launch the game. For a DirectX 9/11 GUI build, look for `Desktop Default (interactive)`. If the command reports an isolated or service desktop, move the run to the signed-in interactive desktop. A VDD is a virtual **monitor** in that session. Extend the desktop to that monitor and select it in the game's display settings.

Initialize an L0 config with `openplaytest init --engine l0`. Adapt these tables in the generated `openplaytest.toml` to launch your Windows test build and capture its window.

```toml
[runner]
backend = "windows_vdd"
client_cmd = ['C:\Games\MyGame\MyGame.exe']
client_log_path = "runs/client.log"

[capture]
backend = "printwindow"
# For an existing window, set the current PID of the game process:
# target_pid = 12345

[brain]
kind = "scripted"
script_steps = [
    { op = "wait", seconds = 3, label = "wait_for_main_menu" },
    { op = "snapshot", label = "main_menu" },
]
```

Use `capture.target_pid` to select the process that owns the window. Replace the example PID with the live one. For a previously launched game, set `runner.client_cmd = []`. A launcher can have a different PID from the render process. Inspect the saved frame before relying on visual assertions, since some GPU-rendered windows can produce blank PrintWindow captures.

```bash
openplaytest validate openplaytest.toml
openplaytest run openplaytest.toml
```

## Linux Xvfb + Wine in CI

Install Xvfb, Wine, and `xdotool` on the CI runner, and install `openplaytest[vision]` for screenshot capture. Replace the previous `[runner]` table with the one below and remove the Windows-specific `[capture]` table.

```toml
[runner]
backend = "linux_xvfb_wine"
client_cmd = ["wine", "./build/MyGame.exe"]
display = ":99"
resolution = "1280x720"
wine_prefix = ".wine-playtest"
use_dxvk = false
client_log_path = "runs/client.log"
```

Replace the executable and prefix paths with those of the test build. Run from the directory containing `build/`. The runner starts Xvfb for the configured display and sets `DISPLAY` for the game. Assign each parallel job a free display number and its own Wine prefix.

### Optional DXVK

Verify that Vulkan works on the CI runner and install the DXVK DLLs for the game's Direct3D version and architecture in the Wine prefix selected by `wine_prefix`. Then set `use_dxvk = true` in the existing `[runner]` table.

## Plug in a custom Python runner, adapter, or capturer

Use `module:attribute` to refer to an importable Python factory. You can replace one component at a time. To exercise all three hooks with a small fixture, create `qa_plugins.py` in your own project directory.

```python
from openplaytest.adapters.l0_blackbox import L0BlackboxAdapter
from openplaytest.core.capture import ScreenCapturer
from openplaytest.core.runner import LocalProcessRunner


def make_runner(cfg):
    return LocalProcessRunner(cfg)


def make_adapter(cfg):
    return L0BlackboxAdapter(level=cfg.level)


def make_capturer(full_config):
    runner = full_config.runner
    return ScreenCapturer(display=runner.display, resolution=runner.resolution)
```

Save this as `plugins.toml`. Run it with `python -m openplaytest.cli run plugins.toml` from that same directory so Python can import `qa_plugins`. Replace the factory bodies with your game's launch, state, and capture implementations as you integrate them.

```toml
[runner]
plugin = "qa_plugins:make_runner"

[adapter]
level = "L0"
plugin = "qa_plugins:make_adapter"

[capture]
plugin = "qa_plugins:make_capturer"

[blackbox]
relogin_deadlock_check = false

[brain]
kind = "scripted"
script_steps = [{ op = "snapshot", label = "plugin_capture" }]
```

## Verify that a relogin reaches the expected scene

For a real game with a restartable client and an L2 adapter that reports scene names, enable the relogin check and constrain the post-restart scene with a regular expression. Change `TownSquare` to the scene your adapter returns when recovery succeeds. The step `label` gives the restart check a recognizable name in the report without changing its operation.

```toml
[blackbox]
relogin_deadlock_check = true
expected_scene_pattern = '^TownSquare$'

[brain]
kind = "scripted"
script_steps = [
    { op = "get_state", label = "state_before_restart" },
    { op = "restart_client_and_verify", label = "relogin_reaches_town_square" },
]
```

## Inspect and record patrols (v0.3.0+)

Use the capabilities advertised during `openplaytest-rpc/1.1` negotiation to choose supported adapter operations. For scripted patrols, use `wait_for_*` steps such as `wait_for_element` to wait for UI conditions and `assert_*` steps such as `assert_element_visible` to check the result. Use `openplaytest inspect` to see live game state and the semantic UI tree when choosing selectors. Use `openplaytest record` to record interactions as scripted steps. Both commands offer a local browser UI with `--web`.

To use the built-in agent-driven patrol with `openplaytest run`, set `kind = "agent"` under `[brain]`. Use `openplaytest export` to export patrol artifacts.

See the [architecture](../ARCHITECTURE.md) and [L2 adapter protocol](../PROTOCOL.md) for the component contracts.
