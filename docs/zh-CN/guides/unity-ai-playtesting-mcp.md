# 用 MCP 对 Unity 游戏做 AI 测试（Claude Code、Codex 与 Cursor）

[English](../../guides/unity-ai-playtesting-mcp.md) | **简体中文**

通过 OpenPlaytest 的 stdio MCP 服务，可以让 AI 客户端连接 Unity 测试场景。Unity L2 适配器提供场景状态和 uGUI 语义树，其中包括按钮 ID 和屏幕上的边界坐标。生成的 TOML 配置需要 Python 3.11 或更高版本。

## 安装 Unity L2 适配器

在现有 Unity 项目的根目录执行以下命令。

```bash
python -m pip install openplaytest
openplaytest init --engine unity
openplaytest validate openplaytest.toml
```

初始化命令会在 `Assets/Plugins/OpenPlaytest/` 下生成 `OpenPlaytestAdapter.cs`。确认项目已安装 Unity UI（uGUI），将适配器组件挂到一个处于激活状态的 GameObject 上，再添加一个包含可见、可交互 Button 的 Canvas。场景中的 EventSystem 使适配器能够向按钮发送事件。要搭建完整的 TownSquare 测试场景，请参阅 [Unity 示例说明](../../../examples/unity_sample/README.md)。

## 先启动游戏，再启动 MCP 服务

1. 启用监听器需要 Unity Editor 或 Development 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。默认监听 `127.0.0.1:19731`。每次运行都生成并导出新的随机令牌。以 PowerShell 为例：

   ```powershell
   $env:OPENPLAYTEST_ADAPTER_ENABLED = '1'
   $env:OPENPLAYTEST_ADAPTER_TOKEN = python -c "import secrets; print(secrets.token_hex(32))"
   ```

   启动 Unity 和 OpenPlaytest MCP 进程时，让两者继承相同的令牌。如果由 MCP 客户端启动 OpenPlaytest，可在客户端进程环境或 MCP 启动配置中传入令牌。如果生成的 TOML 含有 `[adapter].token`，将其更新为同一个值。进入 Play Mode 或启动 Development Build，并让游戏保持运行。

2. 在 Claude Code、Codex 或 Cursor 中配置以下命令，以 Unity 项目根目录为工作目录，通过 stdio 启动 MCP 服务。如果客户端使用其他工作目录，请传入配置文件的绝对路径。MCP 进程启动时会连接适配器。

   ```bash
   openplaytest mcp --config openplaytest.toml
   ```

   ```json
   {
     "command": "openplaytest",
     "args": ["mcp", "--config", "openplaytest.toml"]
   }
   ```

让客户端调用 `playtest_get_state` 和 `playtest_dump_ui`。查看返回的按钮 ID，再让客户端对该 ID 执行语义 `click` 操作。如果 MCP 报告连接失败，请检查场景是否正在运行、挂载适配器的 GameObject 是否处于激活状态，以及两端的端口和令牌是否一致。如果在 Unity 进程中修改了 `OPENPLAYTEST_ADAPTER_PORT`，请同步更新 TOML 中的 `adapter.port`。

## 检查和录制巡检（v0.3.0+）

根据 `openplaytest-rpc/1.1` 协商时适配器通告的能力选择可用操作。脚本巡检可用 `wait_for_*` 步骤（如 `wait_for_element`）等待 UI 条件，再用 `assert_*` 步骤（如 `assert_element_visible`）检查结果。编写选择器时，可用 `openplaytest inspect` 查看实时游戏状态和语义 UI 树，也可用 `openplaytest record` 将交互录制为脚本步骤。两个命令均可通过 `--web` 打开本地 Web 界面。

要在 `openplaytest run` 中使用内置的代理驱动巡检，在 `[brain]` 中设置 `kind = "agent"`。

## 扫描 Unity 待发布文件

适配器的 RPC 监听器会编译到 Unity Editor 和 Development Build 中。正式打包时请排除 QA 组件及其源代码。准备好待发布文件后，执行下面的命令，并将路径换成实际暂存目录。

```bash
openplaytest guardrail build/release
```

该命令会扫描文本文件中的已知适配器标记，发现违规时退出码为 `1`。请在打包前检查被标记的文件。注册游戏专用操作的方法见 [Unity 适配器说明](../../../src/openplaytest/adapters/unity/README.md)。
