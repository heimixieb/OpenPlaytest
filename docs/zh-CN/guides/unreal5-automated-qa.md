# Unreal Engine 5 自动化 QA 与发布检查

[English](../../guides/unreal5-automated-qa.md) | **简体中文**

使用 Unreal Engine 5 的 L2 适配器，可以查看 UMG 控件树、调用游戏操作，并收集测试构建中的错误。生成的 TOML 配置需要 Python 3.11 或更高版本。

## 生成并编译测试插件

在 Unreal 项目的根目录执行以下命令。

```bash
python -m pip install openplaytest
openplaytest init --engine unreal5
openplaytest validate openplaytest.toml
```

初始化命令会将模块源码和 README 写入 `Plugins/OpenPlaytestAdapter/`。通过 Unreal 的插件向导创建一个名为 `OpenPlaytestAdapter` 的空白 C++ 运行时插件。如果上述目录已经存在，先把初始化命令生成的模块文件临时移到目录之外，让向导能够创建插件。保留向导生成的 `.uplugin` 描述文件，并将其运行时模块的加载阶段保留为 `Default`。在 `Source/OpenPlaytestAdapter/` 中使用初始化命令生成的 `OpenPlaytestAdapter.Build.cs`，将 `OpenPlaytestAdapter.h` 放进该模块的 `Public/` 目录，将 `OpenPlaytestAdapter.cpp` 放进 `Private/` 目录。然后重新编译项目。详情见[适配器模块说明](../../../src/openplaytest/adapters/unreal5/README.md)。

## 运行自动化巡检

`UOpenPlaytestAdapterSubsystem` 随游戏实例启动。启用监听器需要非 Shipping 构建、非空的 `OPENPLAYTEST_ADAPTER_TOKEN`，以及 `OPENPLAYTEST_ADAPTER_ENABLED=1` 或 `-OpenPlaytestAdapter` 二选一。Play In Editor（PIE）同样需要满足这些条件。手动启动 Unreal 时，由操作者在编辑器或游戏的启动环境中导出变量，使用启动标志时将其加入命令行。监听器绑定 `127.0.0.1`，每个端口只运行一个测试游戏实例。

将生成的 `[adapter]` 级别保留为 `L2`，并将 `runner.client_cmd` 设为独立 Development Build 的可执行文件路径及其参数。OpenPlaytest 通过 `[runner.env]` 向独立游戏传递变量。使用 `-OpenPlaytestAdapter` 时，可将标志加入 `runner.client_cmd`，替代启用变量。为本次运行生成一个新令牌，并用同一个值替换配置中的两个令牌占位符。

```toml
[runner.env]
OPENPLAYTEST_ADAPTER_ENABLED = "1"
OPENPLAYTEST_ADAPTER_TOKEN = "<per-run-token>"
OPENPLAYTEST_ADAPTER_PORT = "19732"

[adapter]
level = "L2"
host = "127.0.0.1"
port = 19732
token = "<per-run-token>"

[brain]
kind = "scripted"
script_steps = [
    { op = "wait_ready" },
    { op = "get_state" },
    { op = "dump_ui" },
    { op = "assert_no_p0" },
]
```

默认端口为 `19731`。此示例在游戏环境和 OpenPlaytest 配置中都将端口改为 `19732`。在 Unreal 项目的根目录执行以下命令。

```bash
openplaytest run openplaytest.toml
```

打开 HTML 报告，在 `dump_ui` 步骤返回的语义 UI 树中选择一个可见且启用的 UMG 按钮。添加 `click_element` 步骤，将 `target` 设为报告中的对象路径 ID。状态与 UI 数据的格式见 [L2 适配器协议](../PROTOCOL.md)。

## 检查和录制巡检（v0.3.0+）

根据 `openplaytest-rpc/1.1` 协商时适配器通告的能力选择可用操作。脚本巡检可用 `wait_for_*` 步骤（如 `wait_for_element`）等待 UI 条件，再用 `assert_*` 步骤（如 `assert_element_visible`）检查结果。编写选择器时，可用 `openplaytest inspect` 查看实时游戏状态和语义 UI 树，也可用 `openplaytest record` 将交互录制为脚本步骤。两个命令均可通过 `--web` 打开本地 Web 界面。

## 执行发布检查

当 `UE_BUILD_SHIPPING` 为 `1` 时，监听器、RPC 处理器和日志钩子会在编译时被排除。正式打包时请排除测试插件，并对待发布文件执行检查。将以下路径替换为实际暂存目录。

```bash
openplaytest guardrail build/release
```

如果暂存目录中的文本文件包含 `UOpenPlaytestAdapterSubsystem` 或 `OpenPlaytestAdapter.h` 等适配器标记，CLI 会以退出码 `1` 结束。可根据 JSON 输出中的文件路径和行号定位误纳入发布流程的 QA 文件。
