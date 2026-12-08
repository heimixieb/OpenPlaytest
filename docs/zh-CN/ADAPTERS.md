# OpenPlaytest 引擎适配器与示例快速入门

英文适配器说明：[Godot 4](../../src/openplaytest/adapters/godot4/README.md) · [Unity](../../src/openplaytest/adapters/unity/README.md) · [Unreal Engine 5](../../src/openplaytest/adapters/unreal5/README.md)

TOML 配置需要 Python 3.11 或更高版本。使用 Python 3.10 时，将对应示例的配置以相同字段写入 JSON 文件，并运行 `openplaytest run openplaytest.json`。

用 `openplaytest init --engine <godot4|unity|unreal5|l0>` 生成配置脚手架。尖括号中的选项选其一，例如 `openplaytest init --engine godot4`。前三项对应内置的 L2 适配器，`l0` 对应无需修改游戏代码的黑盒模式。

## L2 通用配置

- 每次运行用 `python -c "import secrets; print(secrets.token_hex(32))"` 生成一个新的非空 `OPENPLAYTEST_ADAPTER_TOKEN`。手动启动游戏或编辑器时，由操作者向游戏和 OpenPlaytest 的启动环境导出同一个值。由 OpenPlaytest 启动游戏时，在 `[runner.env]` 中设置游戏所需的环境变量，并让 OpenPlaytest 使用相同的令牌。如果配置中已有 `adapter.token`，也将它更新为同一个值。
- 将 OpenPlaytest 的适配器级别设为 `L2`，主机设为 `127.0.0.1`，默认端口为 `19731`。如需改用其他端口，在游戏进程中设置 `OPENPLAYTEST_ADAPTER_PORT`，并在 OpenPlaytest 中配置相同端口。每个监听端口只运行一个游戏实例。
- 适配器仅用于测试。正式打包时应排除测试插件、Autoload 脚本及启用覆盖设置。接口和消息格式见[协议规范](PROTOCOL.md)。

## Godot 4

1. 将 `openplaytest_adapter.gd` 复制到测试项目中，在 **Project Settings → Globals → Autoload** 下以 `OpenPlaytestAdapter` 为名添加它。
2. 使用 Debug 构建，并向游戏传入 `OPENPLAYTEST_ADAPTER_ENABLED=1` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。Autoload 满足这三个条件后才在 `127.0.0.1` 上监听。`shutdown` 会退出正在运行的游戏。

`dump_ui` 遍历当前场景的 `Control` 节点。为需要稳定 ID 的控件添加字符串元数据 `openplaytest_id`。语义点击会发出可见、已启用的 `BaseButton` 的 `pressed` 信号。用 `register_action(name, callback)` 注册自定义动作。回调接收协议参数字典，返回包含 `ok` 和 `detail` 的字典。

在主线程的项目错误钩子中调用 `OpenPlaytestAdapter.record_error(message, stack)`。`drain_errors` 会读取并清空这些条目。状态模板提供当前场景、FPS 和 Godot 静态内存用量，巡检需要坐标或活动面板时由游戏补充。

## Unity

1. 将 `OpenPlaytestAdapter.cs` 复制到安装了 Unity UI（uGUI）的项目中，并把组件挂到测试场景中一个处于激活状态的 GameObject 上。
2. 使用 Unity Editor 的 Play Mode 或 Development Build，并向 Unity 进程传入 `OPENPLAYTEST_ADAPTER_ENABLED=1` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。每次运行都按上文生成随机令牌并导出给 Unity 和 OpenPlaytest。`shutdown` 会退出 Play Mode 或关闭独立运行的游戏。

`dump_ui` 遍历 uGUI Canvas，返回基于层级的 ID、标签和屏幕边界。`click` 可触发已激活且可交互的 `Button`。用 `RegisterAction` 注册自定义动作，并按需为 `ActionParameters` 扩展可序列化字段。回调和 UI 遍历均在主线程运行。

状态模板提供场景、帧率和已分配内存，巡检需要坐标或面板状态时由游戏补充。`drain_errors` 会读取并清空组件启动后捕获的 Unity 错误、断言和异常。

## Unreal Engine 5

1. 在测试项目中创建名为 `OpenPlaytestAdapter` 的空白 C++ 插件。保留生成的 `.uplugin` 描述文件，其中 `OpenPlaytestAdapter` 模块类型为 Runtime、加载阶段为 `Default`。
2. 替换 `Source/OpenPlaytestAdapter/` 下生成的模块文件。`OpenPlaytestAdapter.Build.cs` 放在模块根目录，`OpenPlaytestAdapter.h` 放在 `Public/`，`OpenPlaytestAdapter.cpp` 放在 `Private/`。
3. 使用非 Shipping 构建（含 Play In Editor），设置 `OPENPLAYTEST_ADAPTER_ENABLED=1` 或传入 `-OpenPlaytestAdapter`，并向游戏或编辑器传入非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。游戏实例子系统会自动启动。Shipping 构建会排除监听器、RPC 处理程序和日志钩子。

`dump_ui` 遍历视口中的 UMG 控件及其控件树，边界以视口像素为单位。点击可见且已启用的 `UButton` 时，将返回的对象路径 ID 用作 `target_id`。`get_state` 返回首个玩家 Pawn 的坐标、可见的顶层 UMG 面板、帧率和进程物理内存用量。`drain_errors` 会读取并清空缓冲的警告、错误和致命日志。`reload_or_relogin` 会重新打开当前地图，`shutdown` 会结束游戏会话或退出测试进程。

注册自定义动作时，在调用方模块中添加 `OpenPlaytestAdapter` 依赖并包含 `OpenPlaytestAdapter.h`。在游戏线程上通过子系统的 `RegisterAction` 注册，回调也在游戏线程上执行，并接收完整的 RPC 参数对象。

## TownSquare Godot 4.3 示例

安装 OpenPlaytest，并确保 Godot 4.3 可以通过 PATH 上的 `godot4` 启动。从仓库根目录把适配器复制到示例指定的 Autoload 路径。CI 中使用相同的复制步骤，正式导出时排除该副本。

PowerShell

```powershell
New-Item -ItemType Directory -Force examples/godot4_sample/addons/openplaytest | Out-Null
Copy-Item src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/openplaytest_adapter.gd
```

POSIX shell

```sh
mkdir -p examples/godot4_sample/addons/openplaytest && cp src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/openplaytest_adapter.gd
```

从仓库根目录运行无头巡检。使用 Debug 构建，并在示例的 `[runner.env]` 中设置 `OPENPLAYTEST_ADAPTER_ENABLED = "1"` 和本次运行的 `OPENPLAYTEST_ADAPTER_TOKEN`。将 `[adapter]` 中的 `token` 设置为同一个值。

```sh
openplaytest run examples/configs/godot4_sample.toml
```

巡检通过 `btn_bag` 打开背包并重新加载场景。可单独对 `btn_buggy` 发起语义点击，记录模拟错误。[英文示例说明](../../examples/godot4_sample/README.md)

## TownSquare Unity 示例

1. 创建带 Unity UI（uGUI）包的 Unity 项目，把 `src/openplaytest/adapters/unity/OpenPlaytestAdapter.cs` 和 `examples/unity_sample/OpenPlaytestSampleScene.cs` 复制到 `Assets`。
2. 创建并保存 `TownSquare` 场景。在一个激活的 GameObject 上挂载两个脚本，添加 Canvas 和 EventSystem。在 Canvas 下创建一个传统 UI Text（内容为 `TownSquare Unity`）和两个传统 UI Button，分别命名为 `BagButton` 和 `BuggyButton`，标签依次设为 `Open Bag` 和 `Trigger Fault`。调整布局，确保三个控件均可见。
3. 在示例组件的 Inspector 中绑定适配器、标题 Text 和两个 Button。在 Build Settings 或 Build Profiles 中将 `TownSquare` 放在构建场景列表首位，然后构建独立的 Development Build。配置默认使用相对仓库根目录的 Windows 可执行文件 `examples/unity_sample/build/TownSquare.exe`。使用其他路径或平台时，修改 `runner.client_cmd`。
4. 退出 Unity Editor 的 Play Mode，让独立运行的游戏可以绑定端口 `19731`，在示例的 `[runner.env]` 中设置 `OPENPLAYTEST_ADAPTER_ENABLED = "1"` 和本次运行新生成的 `OPENPLAYTEST_ADAPTER_TOKEN`，在 `[adapter]` 中设置相同的 `token`，然后从仓库根目录运行巡检。

```sh
openplaytest run examples/configs/unity_sample.toml
```

巡检会点击 `BagButton`、调用 `open_bag`，并通过 `reset_scene` 重新加载场景。可单独点击 `Trigger Fault`，向适配器发送模拟错误。[英文示例说明](../../examples/unity_sample/README.md)
