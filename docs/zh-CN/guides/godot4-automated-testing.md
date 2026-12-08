# Godot 4 自动化游戏测试（无头 CI 与语义 UI 树）

[English](../../guides/godot4-automated-testing.md) | **简体中文**

通过 L2 语义适配器，可以在 Godot 4 项目中按固定步骤巡检 UI。运行仓库自带的 TownSquare 示例需要 Godot 4.3，并且能通过 `PATH` 调用 `godot4`。请使用 Python 3.11 或更高版本来读取 TOML 配置。

## 运行 Godot 4 无头示例

克隆仓库并在仓库根目录运行以下命令。

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e .
```

适配器仅在同时满足三个条件时才在 `127.0.0.1` 上监听：使用 Debug 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 且 `OPENPLAYTEST_ADAPTER_TOKEN` 非空。运行示例前，在 `[runner.env]` 中设置这两个环境变量，并在 `[adapter]` 中设置相同的令牌。手动启动游戏时，由操作者在游戏的启动环境中导出变量，并为 OpenPlaytest 配置同一个令牌。

将适配器复制到示例项目的 Autoload 所使用的位置。

```sh
mkdir -p examples/godot4_sample/addons/openplaytest
cp src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/
openplaytest run examples/configs/godot4_sample.toml
```

如果使用 PowerShell，请执行以下等效命令。

```powershell
New-Item -ItemType Directory -Force examples/godot4_sample/addons/openplaytest | Out-Null
Copy-Item src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/
openplaytest run examples/configs/godot4_sample.toml
```

该配置以 `--headless` 启动 Godot，连接 L2 适配器，读取当前状态和 UI 树，点击 `btn_bag`，然后重置场景。无头示例禁用了画面异常检测。HTML 报告位于 `runs/godot4-sample/`。完整说明见[示例项目 README](../../../examples/godot4_sample/README.md)。

## 为 Godot 项目生成配置和 CI 工作流

在现有 Godot 项目的根目录执行以下命令。

```bash
python -m pip install openplaytest
openplaytest init --engine godot4 --with-ci
openplaytest validate openplaytest.toml
```

在 **Project Settings → Globals → Autoload** 中，将 `addons/openplaytest/openplaytest_adapter.gd` 注册为 `OpenPlaytestAdapter`。在 `openplaytest.toml` 的 `[runner]` 表中将启动命令设为 `["godot4", "--headless", "--path", "."]`。使用 Debug 构建，在 `[runner.env]` 中为要启动的游戏设置 `OPENPLAYTEST_ADAPTER_ENABLED = "1"` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`，并在 `[adapter]` 中设置相同的 `token`。可以使用默认端口 `19731`，也可以在两端改用同一个端口。

给需要测试的 `Control` 节点添加字符串类型的 `openplaytest_id` 元数据。以下示例点击 ID 为 `btn_bag` 的可见且启用的按钮。将这些步骤加入已有的 `[brain]` 表。

```toml
script_steps = [
    { op = "wait_ready" },
    { op = "dump_ui" },
    { op = "click_element", target = "btn_bag" },
    { op = "assert_no_p0" },
]
```

在游戏项目根目录运行 `openplaytest run openplaytest.toml`。在生成的 `.github/workflows/openplaytest.yml` 中，启用巡检步骤前先配置 Godot 安装和所需资源的准备步骤。将发布检查命令的位置参数设为工作流存放待发布文件的目录，例如 `openplaytest guardrail build/release`。正式导出时排除 QA Autoload。适配器配置细节见[适配器模板说明](../../../src/openplaytest/adapters/godot4/README.md)。

## 检查和录制巡检（v0.3.0+）

根据 `openplaytest-rpc/1.1` 协商时适配器通告的能力选择可用操作。脚本巡检可用 `wait_for_*` 步骤（如 `wait_for_element`）等待 UI 条件，再用 `assert_*` 步骤（如 `assert_element_visible`）检查结果。编写选择器时，可用 `openplaytest inspect` 查看实时游戏状态和语义 UI 树，也可用 `openplaytest record` 将交互录制为脚本步骤。两个命令均可通过 `--web` 打开本地 Web 界面。
