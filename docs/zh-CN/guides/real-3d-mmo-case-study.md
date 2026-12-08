[English](../../guides/real-3d-mmo-case-study.md) | **简体中文**

# 生产级 3D MMO 沙盒自动化 QA 案例

这次实测使用 Windows DX9/DX11 正式版客户端、本地沙盒服务端和一次性测试账号。同一份运行产物要回答三个问题：游戏是否真正启动、同一缺陷是否再次触发、客户端意外退出后角色能否重返游戏世界。v0.2.x 让这些故障可观测，v0.3.0 则用采集到的证据复验候选构建，并对画面和多人逻辑设置回归门禁。

下文的可执行文件名、场景名、动作名和日志示例均已匿名化。TOML 使用 OpenPlaytest 的实际配置格式，依赖本地 `sandbox_qa` 集成实现文中的接口约定。测试目标统一称为 `a production 3D MMO sandbox`。

## 测试环境

集成代码放在测试工具侧，正式版客户端二进制保持原样。runner 插件将客户端指向本地服务端，管理进程生命周期和双端日志路径，返回真正拥有渲染窗口的进程 PID。adapter 插件将沙盒操作映射为 L2 动作，并通过 `get_state` 暴露当前场景。capture 插件封装 `ScreenCapturer`，传入渲染进程 PID 和窗口抓取设置。adapter 和 capture 的工厂函数可以接收当前 `runner` 实例，共用启动信息。

```mermaid
flowchart LR
    P[脚本巡检] --> R[Runner 插件]
    R --> C[Windows DX9/DX11 客户端]
    R --> S[本地沙盒服务端]
    C <-->|游戏协议| S
    P --> A[Adapter 插件]
    A -->|动作与场景状态| C
    P --> W[Capture 插件]
    W -->|渲染进程 PID 和 HWND| C
    W --> E[运行产物]
    C -->|客户端日志| B[双端黑盒]
    S -->|服务端日志| B
    B -->|缺陷记录与上下文| E
    E --> H[Agent 简报与补丁]
    H --> V[候选版本回放与视觉差异对比]
```

将下面的配置保存为测试目录下的 `openplaytest.toml`，把启动命令指向本地沙盒二进制。让 adapter 暴露 `open_inventory` 动作，并在角色可操控后才报告 `TownSquare`。capture 工厂应将 `backend`、`target_pid` 和 `allow_desktop_fallback` 传给抓帧对象。在测试环境中安装 Pillow，以启用按窗口矩形抓取的回退路径。

```toml
project_name = "a production 3D MMO sandbox"

[runner]
backend = "windows_vdd"
cwd = "."
plugin = "sandbox_qa:make_runner"
client_cmd = ['.\sandbox\client.exe']
server_cmd = ['.\sandbox\server.exe']
client_log_path = "runs/client.log"
server_log_path = "runs/server.log"

[adapter]
level = "L2"
plugin = "sandbox_qa:make_adapter"
timeout_sec = 20.0

[capture]
backend = "printwindow"
plugin = "sandbox_qa:make_capturer"
allow_desktop_fallback = false

[blackbox]
correlation_window_sec = 5.0
client_error_patterns = ['(?i)\b(?:lua error|traceback|[a-z]*exception|[a-z]*error)\b']
server_error_patterns = ['(?i)\brpc ignored method_id=', '(?i)\b(?:error|fatal|deadlock|save failed)\b']
relogin_deadlock_check = true
expected_scene_pattern = '^TownSquare$'

[brain]
kind = "scripted"
script_steps = [
  { op = "wait_for_scene", scene = "TownSquare", timeout_sec = 15.0 },
  { op = "invoke", action = "open_inventory", label = "open_inventory" },
  { op = "snapshot", label = "inventory_hud" },
  { op = "restart_client_and_verify", label = "forced_relogin" },
]
```

从实际启动客户端的 Windows 登录会话运行以下命令。`validate --load-plugins` 会导入插件并执行模块代码，仅对可信配置和插件使用。默认的 `validate` 执行静态配置检查，巡检负责实际走通运行链路。参见[插件与 Windows 抓帧指南（英文）](../../guides/headless-python-game-testing.md)和 [L2 adapter 协议](../PROTOCOL.md)。

```powershell
openplaytest doctor
openplaytest validate --load-plugins .\openplaytest.toml
openplaytest run .\openplaytest.toml
```

## 脱敏量化验证结果（云端 GPU Wine + DXVK + Xvfb）

本次云端实测使用真实的 32.9 GB Windows 3D MMO 客户端和 Go 沙盒服务端。巡检运行于 Ubuntu Colab 环境，使用 NVIDIA Tesla T4（15,360 MiB 显存）、Wine 11.23 WoW64、DXVK 3.2、1600×900 的 Xvfb 显示和用于回放编码的 ffmpeg。

| 指标 | 实测结果 |
| --- | --- |
| 完整巡检 | 共 21 步，耗时 590.81 秒。登录并进入可操控的 3D 世界耗时 202.06 秒。巡检覆盖 3D 场景四向移动、实体交互、67.7 KB 实时 UI 树转储和 6 个 UI 面板探测。 |
| 强杀与重登死锁检查 | 耗时 168.98 秒，结果为 **PASS**。客户端被强制结束后成功返回可操控的 3D 世界。 |
| 帧遥测 | 采样 21 帧，FPS 最低 8.20、平均 73.61、最高 90.29。低 FPS 自动触发 Dashcam，生成 1600×900 关键帧和 401 KB 的 `replay.mp4`。 |
| 帧完整性 | 21 个采样帧全部（100%）呈现已渲染的 3D 内容。像素标准差为 35–67，Xvfb 下误采的黑帧或空白帧为 0。 |
| 捕获的实际缺陷 | 检出 6 种不同的客户端或服务端异常类别，包括 `KeyError`、`TypeError`、`ImportError`、`AttributeError` 和服务端忽略 RPC。 |

在 Windows 上，DX9 客户端在隔离的服务桌面启动时崩溃，在已登录用户的交互桌面上成功初始化。另一次 Wine 巡检在 Xvfb 上完成初始化并采集到已渲染的帧。上表中的帧完整性数据来自该 Xvfb 巡检。

### v0.4.0 规模优化前后对照

| 指标 | 优化前 | v0.4.0 优化后 |
| --- | --- | --- |
| `report.html`（2,268 行启动日志、64 条缺陷记录） | 28.84 MB | < 1.2 MB |
| `agent_brief.md` / `github_issue.md` | 11.12 MB，约为 GitHub 64 KB 上限的 170 倍 | 严格限制输出体积，< 60 KB |
| `diff_report.html`（3 张 1600×900 快照） | 29.28 MB | < 1.5 MB |
| 单张 1600×900 图像差异计算 | 2.42 秒 | 使用 Pillow C 快速路径，< 0.06 秒 |
| 约 10 分钟巡检中的进度输出 | 0 行，存在 CI 无输出超时风险 | 实时输出步骤进度，每 20 秒输出一次心跳 |

### 脱敏巡检摘要与配置

以下静态 JSON 摘要用于分享本次实测结果，字段名仅作示例，已省略游戏专有数据。

```json
{
  "duration_sec": 590.81,
  "steps": 21,
  "login_to_world_sec": 202.06,
  "ui_tree_dump_kb": 67.7,
  "ui_panel_probes": 6,
  "kill_and_relogin": {"status": "PASS", "duration_sec": 168.98},
  "frames_sampled": 21,
  "fps": {"min": 8.20, "avg": 73.61, "max": 90.29},
  "frame_integrity": {"rendered": 21, "black_or_blank": 0, "pixel_std_dev_min": 35, "pixel_std_dev_max": 67},
  "dashcam": {"trigger": "low_fps", "keyframe_size_px": [1600, 900], "video": "replay.mp4", "video_kb": 401},
  "distinct_defect_classes": 6
}
```

将这些 v0.4.0 设置合并到测试配置的对应表中，并按 adapter 的实际返回值填写不变量的状态路径和期望值。示例假定在监控的游戏阶段，`get_state().extra.world_ready` 始终为真。上下文行数限制控制日志摘录的长度。adapter 能提供游戏内帧时，抓帧会优先采用该来源。

```toml
[blackbox]
max_context_lines = 20

[capture]
prefer_in_game_capture = true

[[sentinels.invariants]]
name = "world_ready"
path = "extra.world_ready"
equals = true
```

## 1. 隔离桌面上的启动崩溃

最初看到的是 adapter 连接超时。实际情况是，客户端在 GUI 启动阶段已经以 NTSTATUS `0xC000041D`（`STATUS_FATAL_USER_CALLBACK_EXCEPTION`）退出。从 Windows 服务启动时，窗口创建和 DirectX 初始化落在隔离桌面上。同一客户端切换到已登录用户的交互桌面后成功完成初始化。该状态码表示用户态回调中有异常未被处理，现场的启动环境解释了这次崩溃为何发生。

从 v0.2.0 起，`openplaytest doctor` 通过 `GetThreadDesktop` 查询当前线程所在线程桌面，并检查桌面名称。遇到隔离桌面告警时，可在启动游戏前切换到已登录用户的交互式 `Default` 桌面。虚拟显示驱动在该桌面上提供一台显示器。

启动或连接失败时，诊断逻辑向 runner 查询 `crash_diagnostics()` 或 `exit_codes()`。发现进程退出后，巡检会生成 P0 `CRASH_OR_HANG` 缺陷记录。v0.2.1 将失败阶段和 Windows 退出码保存在单行 `sample_message` 和 `StepResult.detail` 中，并在 `client_context`、`server_context` 分别保留配置日志的末尾最多 20 行。自定义 runner 应暴露子进程退出码，可以直接提供日志尾部，也可以让巡检从配置路径读取。即使客户端在写出有效堆栈前就退出，v0.3.0 导出的简报仍可保留服务端启动上下文。

## 2. 重启后保持窗口范围，处理 DX9 黑帧

重启会更换渲染进程 PID，原来的 HWND 也无法指向当前客户端窗口。在这个空档回退到整桌面抓取，可能把无关窗口写入报告。将抓帧后端显式设为 `printwindow`，并设置 `CaptureConfig.allow_desktop_fallback = false`。runner 重启后应通过 `client_pid` 返回**渲染进程** PID。从 v0.2.1 起，watchdog 会调用可用的 `rebind_target(target_pid)` 清除旧 HWND，下一帧重新定位窗口。显式窗口后端也能在暂时没有 PID 时保持抓取范围。

旧版 DX9 窗口的 `PrintWindow` 可能返回成功，但 RGB 缓冲区全黑。v0.2.1 检测到这种缓冲区后，会自动尝试用 Pillow `ImageGrab` 抓取窗口矩形。回退读取的是矩形范围内实际可见的屏幕像素，遮挡游戏的窗口仍可能出现在画面中。让游戏在 QA 显示器上保持可见且无遮挡，并在建立视觉基线前查看命名快照。回退不可用时可能保留黑帧，抓取失败时也可能生成合成占位帧。

## 3. 在 ±5 秒内关联 UI 异常与服务端 RPC

打开背包时，客户端出现 Lua/Python UI 异常。服务端日志显示，同一次操作触发了一个未注册的 RPC，服务端忽略了该调用。以下匿名化片段展示了时间关系以及原始证据中保留的动态字段。

```text
12:40:17.182 server rpc ignored method_id=701 session=9ef0d724c6164562
12:40:17.401 client Lua error: inventory response missing request=1f036dc2-5b28-4dd4-9c65-2ec3eaf0bd7a
```

`DualSideBlackbox` 缓存双端日志，并将记录缺陷时已采集到的、位于该事件前后 5 秒内的日志行附到缺陷上。文件日志使用轮询读取时间，adapter 事件可携带自己的时间戳。让双端及时刷新日志，并在触发步骤前后持续轮询。时间接近的事件提供排查线索。同一窗口内存在并发调用时，可用原始 RPC 方法和请求或会话标识确认对应关系。

v0.2.1 扩展了 `normalize_fingerprint`，将 UUID 和长十六进制会话 ID 替换为固定占位符，再将规范化后的消息与来源、类别一起计算指纹。这样即使每次连接分配了新 ID，同一缺陷在 `openplaytest diff` 中也能匹配。原始消息和上下文仍保留实际值。用同一个 OpenPlaytest 版本和一致的日志格式采集基线与候选版本，使两份结果使用同样的规范化规则。

## 4. 强制结束客户端后检查存档死锁与重登

正常退出会走清理流程，客户端被强杀时可能跳过这条路径。在这个场景中，让 `runner.restart_client()` 强制结束渲染进程，并使用同一个沙盒角色重新启动客户端，同时保留服务端进程和存档状态。重启前先让角色执行一次会产生待写入存档变更的操作。要捕获的故障是，残留的角色会话允许客户端建立连接，却迟迟无法完成进场。

`restart_client_and_verify` 调用 `Watchdog.verify_relogin`。v0.2.1 在重启前按 `adapter.timeout_sec` 设置单调时钟截止时间，只把剩余预算交给 `adapter.connect()`。如果 `reload_or_relogin()` 返回 `{"ok": false, "error": "..."}`，巡检会立即报错。发起重登后，watchdog 轮询 `get_state().scene`。示例中的 `expected_scene_pattern` 使用锚点，要求最终进入可操控场景。空场景、角色选择界面和错误地图都无法通过。插件方法也需要设置自身超时，因为 watchdog 的截止时间无法中断阻塞的插件调用。

## 5. 用 v0.3.0 把现场证据接入回归门禁

### 导出缺陷并回放

准备一份已保存的失败运行和指向补丁版本的候选配置。保留与录制轨迹兼容的动作名和场景数据。Agent 简报汇总缺陷指纹、已录制的复现动作、客户端上下文、关联的服务端日志和证据路径。如果日志缺陷没有可回放动作，交接时应附上触发问题的脚本步骤，并补录可回放的复现轨迹后再依赖自动复验。共享简报前检查路径、日志和截图是否含有敏感信息。

```powershell
$baseline = Read-Host 'Failing run directory or patrol_result.json'
$fingerprint = Read-Host 'Finding fingerprint from the run'
openplaytest export $baseline --format agent-brief --finding $fingerprint --config .\candidate.toml --out .\agent-brief.md
openplaytest repro-verify $baseline --config .\candidate.toml --finding $fingerprint --out .\runs\verify
```

也可以调用 MCP 工具 `playtest_export_agent_brief`，传入 `run_dir`、`finding` 和 `format = "agent-brief"`。目标缺陷再次出现时，复验结果为 `STILL_REPRODUCING`。回放完成且没有匹配到目标缺陷时，结果为 `VERIFIED_FIXED`。缺少可回放步骤或在回放前启动失败时，可能得到 `INCONCLUSIVE`。评审补丁时同时查看候选运行中的步骤和场景，尤其是补丁改动了报错文本的情况。

### 保留 HUD 视觉基线

用补丁版本跑完整巡检，生成同名的 `inventory_hud` 快照。保持分辨率、UI 缩放和场景状态一致。下例同时检查新增的 P1 及更严重缺陷，将变化像素的上限设为 0.5%，并仅屏蔽指定坐标处大小为 96×24 像素的动态时钟。按实际快照调整矩形，门禁失败时查看差异热图。

```powershell
openplaytest run .\candidate.toml
$candidate = Read-Host 'Candidate run directory or patrol_result.json'
openplaytest diff $baseline $candidate --fail-on-new P1 --max-visual-diff 0.5 --ignore-region '16,16,96,24' --out .\runs\diff
```

### 用两个客户端检查房间归属和交易

将沙盒配置复制为 `coop.toml`，在这个场景中关闭 `blackbox.relogin_deadlock_check`，然后追加以下配置。为两个客户端分配独立账号、窗口和 adapter 实例。压力巡检为每个客户端分配独立的回环地址端口和令牌，并通过 `runner.server_cmd` 启动一个共享服务端。沙盒服务端命令应支持独立启动，各客户端 runner 接入该共享服务。实现示例中的动作，并通过各 adapter 的 `get_state().extra` 暴露服务端确认的房间 ID 和已提交交易数。每次运行创建新房间，使一次成功交易对应一次提交。

```toml
[multi_client]
shared_server = true
sync_barrier = true
barrier_timeout_sec = 30.0

[[multi_client.roles]]
name = "host"
count = 1
script_steps = [
  { op = "invoke", action = "create_room" },
  { op = "signal", name = "room_ready", from_last_data = { room_id = "room_id" } },
  { op = "wait_signal", name = "trade_done", timeout_sec = 20.0 },
  { op = "wait_for_state", path = "extra.room_id", equals = "{signals.room_ready.room_id}", timeout_sec = 5.0 },
  { op = "wait_for_state", path = "extra.committed_trades", equals = 1, timeout_sec = 5.0 },
]

[[multi_client.roles]]
name = "guest"
count = 1
script_steps = [
  { op = "wait_signal", name = "room_ready", timeout_sec = 20.0 },
  { op = "invoke", action = "join_room", params = { room_id = "{signals.room_ready.room_id}" } },
  { op = "wait_for_state", path = "extra.room_id", equals = "{signals.room_ready.room_id}", timeout_sec = 5.0 },
  { op = "invoke", action = "trade_item", params = { room_id = "{signals.room_ready.room_id}", item = "test_item" } },
  { op = "wait_for_state", path = "extra.committed_trades", equals = 1, timeout_sec = 5.0 },
  { op = "signal", name = "trade_done" },
]
```

```powershell
openplaytest stress .\coop.toml --out .\runs\coop
```

`SyncCoordinator` 把房主拿到的实际房间 ID 传给访客。访客看到交易提交后发出信号，房主随后读取自己的状态。双方都必须观察到同一个房间以及恰好一次交易提交。若要检查道具总量守恒，可通过 adapter 暴露交易提交后的道具数量，并断言发送方扣减和接收方增加。压力报告中的分角色步骤和信号历史可用于区分信号交接失败与游戏状态错误。内置的双角色协作示例可通过 `openplaytest stress --coop-demo` 运行。
