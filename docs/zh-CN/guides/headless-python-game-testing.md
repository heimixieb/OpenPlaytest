# 使用 Python 做无头 AI 游戏测试（Windows VDD、PrintWindow、Xvfb+Wine 与自定义插件）

[English](../../guides/headless-python-game-testing.md) | **简体中文**

OpenPlaytest 可以在由 Python 驱动的巡检中启动测试构建、捕获画面并收集故障证据。以下 TOML 示例需要 Python 3.11 或更高版本。文中的画面捕获与插件配置从 v0.2.0 起可用。

```bash
python -m pip install openplaytest
openplaytest doctor
```

## 在 Windows 上使用 VDD 和 PrintWindow 捕获画面

在用于启动游戏的同一个 Windows 会话中运行 `openplaytest doctor`。如果测试的是使用 DirectX 9/11 的图形界面版本，请在输出中查找 `Desktop Default (interactive)`。如果输出显示当前处于隔离桌面或服务桌面，请切换到已登录用户的交互式桌面运行。VDD 在该会话中提供一个虚拟**显示器**。将桌面扩展到该显示器，再在游戏显示设置中选用它。

运行 `openplaytest init --engine l0` 初始化 L0 配置。按以下示例调整生成的 `openplaytest.toml`，以启动 Windows 测试构建并捕获窗口画面。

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

使用 `capture.target_pid` 指定拥有窗口的进程，并将示例 PID 替换为实际 PID。如果游戏已经启动，请设置 `runner.client_cmd = []`。启动器与负责渲染的进程可能有不同的 PID。部分由 GPU 渲染的窗口经 PrintWindow 捕获后可能得到空白画面，使用视觉断言前请先查看保存的画面。

```bash
openplaytest validate openplaytest.toml
openplaytest run openplaytest.toml
```

## 在 Linux CI 中使用 Xvfb + Wine

在 CI 运行器上安装 Xvfb、Wine 和 `xdotool`，并安装 `openplaytest[vision]` 以支持截图。将前面的 `[runner]` 表替换为以下内容，并移除 Windows 专用的 `[capture]` 表。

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

按测试构建的实际情况替换可执行文件和 Wine 前缀路径。在包含 `build/` 的目录中运行。运行器会在指定的显示编号上启动 Xvfb，并为游戏设置 `DISPLAY`。为每个并行作业分配一个空闲的显示编号和独立的 Wine 前缀。

### 可选 DXVK

确认 CI 运行器上的 Vulkan 可用，并在 `wine_prefix` 指定的 Wine 前缀中安装与游戏 Direct3D 版本和架构匹配的 DXVK DLL。然后在已有的 `[runner]` 表中设置 `use_dxvk = true`。

## 接入自定义 Python 运行器、适配器或画面捕获器

用 `module:attribute` 指定可导入的 Python 工厂函数。各组件可以分别替换。要用一个小示例试用全部三个扩展点，请在项目目录中创建 `qa_plugins.py`。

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

将下面的配置保存为 `plugins.toml`，在同一个目录中运行 `python -m openplaytest.cli run plugins.toml`，这样 Python 就能导入 `qa_plugins`。集成时，将工厂函数的实现替换为适合你的游戏启动、状态读取及画面捕获的实现。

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

## 检查重新登录后是否进入预期场景

如果实际游戏的客户端可以重启，且 L2 适配器会返回场景名，就可以启用重新登录检查，并用正则表达式限定重启后应进入的场景。将 `TownSquare` 替换为成功恢复时适配器返回的场景名。步骤的 `label` 让这项检查在报告中更容易辨认，实际操作仍由 `op` 决定。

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

## 检查和录制巡检（v0.3.0+）

根据 `openplaytest-rpc/1.1` 协商时适配器通告的能力选择可用操作。脚本巡检可用 `wait_for_*` 步骤（如 `wait_for_element`）等待 UI 条件，再用 `assert_*` 步骤（如 `assert_element_visible`）检查结果。编写选择器时，可用 `openplaytest inspect` 查看实时游戏状态和语义 UI 树，也可用 `openplaytest record` 将交互录制为脚本步骤。两个命令均可通过 `--web` 打开本地 Web 界面。

要在 `openplaytest run` 中使用内置的代理驱动巡检，在 `[brain]` 中设置 `kind = "agent"`。 使用 `openplaytest export` 导出巡检产物。

各组件的接口约定见[架构说明](../ARCHITECTURE.md)和 [L2 适配器协议](../PROTOCOL.md)。
