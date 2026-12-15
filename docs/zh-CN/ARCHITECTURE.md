# OpenPlaytest 架构蓝图

[English](../ARCHITECTURE.md) | **简体中文**

## 1. 设计目标

OpenPlaytest 解决游戏 QA 自动化中的四个长期瓶颈：

1. **平台显示与输入**：Windows VDD 在交互式桌面上提供虚拟显示器。Win32 输入仍发往前台窗口，并检查目标游戏窗口的 HWND 和 PID。Linux Xvfb 提供独立的 X11 显示服务器，游戏画面与 X11 输入均使用该显示，包括通过 Wine 运行的游戏。
2. **逐步接入（L0 → L1 → L2）**：开发者无需修改游戏代码，5 分钟即可从 L0 获益。L1 加入服务端日志与重新登录死锁的关联分析，L2 则可按需接入轻量的语义 UI 树适配器。
3. **客户端与服务端联合归因**：在同一时间线上关联视觉异常、客户端脚本异常和沙盒服务端日志。行车记录仪的环形缓冲区保留故障前 20 秒，触发后继续录制 10 秒，合计导出 30 秒片段。
4. **统一接入可插拔控制模块**：同一套测试框架可由确定性的**脚本巡检**驱动，用于快速 CI 门禁；可通过 **MCP Server** 让编码智能体修复缺陷后立即在实际游戏中验证；也可由 **Lumine 2** 从头开始，以玩家视角实时自主探索。

---

## 2. 模块边界

| 层 | 模块 | 职责 |
| :--- | :--- | :--- |
| 契约 | `openplaytest.types`、`openplaytest.config` | 冻结数据类、枚举、协议类型（Protocol）、TOML/JSON 加载器 |
| 运行 | `core.runner` | 管理游戏客户端与服务端的生命周期及显示配置（本机、Windows VDD 虚拟显示器、Linux Xvfb 显示配合 Wine 和可选 DXVK） |
| 采集 | `core.capture` | 帧捕获、感知哈希（pHash）、纯色帧统计、行车记录仪（故障前缓冲 20 秒，触发后录制 10 秒） |
| 输入 | `core.input` | Win32 / Linux X11 输入驱动和 30 Hz（6 个 33 ms 子区间）动作块执行 |
| 黑盒 | `core.blackbox` | 实时跟踪客户端与服务端日志、生成错误指纹并去重、在时间线上按 ±5 秒窗口关联事件、看门狗 |
| 检测 | `core.sentinels` | 卡死检测、画面异常检测（黑屏、白屏、灰屏、洋红画面、缺字方框）、FPS 和内存性能检测 |
| 报告 | `core.report`、`ci_summary` | 自包含的交互式 HTML 报告、Markdown 摘要、机器可读的 JSON 输出、PR 摘要和严重级别门禁 |
| 压测 | `core.multi_client` | 编排多客户端并发压测，同步启动，隔离端口、令牌和日志，并汇总各客户端发现的问题 |
| 控制 | `brains.{base,scripted,mcp_server,lumine2}` | `PatrolOrchestrator`、`ScriptedPatrolBrain`、stdio MCP Server、Lumine 2 的 OpenAI 协议桥接 |
| 适配 | `adapters.{protocol,l0_blackbox,godot4,unity,unreal5}` | L0 零代码适配器、L2 语义 UI 树的 JSON-RPC v1 编解码器、Godot 4、Unity 和 Unreal Engine 5 模板 |
| 发布保护 | `openplaytest.guardrail` | 扫描发布构建，防止测试钩子混入正式交付产物 |

---

## 3. 双模式 QA 工作流（脚本巡检如何与 Lumine 2 配合）

- **快速回归门禁（5 分钟，每次 PR 或修复）**：通过 L2 运行 `ScriptedPatrolBrain` 或 MCP，以确定性的方式验证登录、核心 HUD 和面板、游戏操作，以及终止客户端后重新登录时的存档完整性。
- **夜间混沌探索（1–3 小时，发布前）**：在沙盒中运行 `Lumine2Brain`，像真人玩家一样从头游玩，触及脚本未覆盖的边缘情况。`DualSideBlackbox`、`Sentinels` 和 `RingBufferRecorder` 会自动记录静默异常、丢失的 RPC、卡在墙边或内存泄漏等问题。

## 4. 批次持久化

启用 JSON 的循环巡检由 `core.batch` 编排。写入进程持有本地系统文件锁。启动前保存尝试编号，每步结束后先原子替换检查点，再更新清单进度。清理资源、生成已启用的人类可读报告后，最后写入正式巡检 JSON。此后即使清单尚未更新就中断，也能识别已完成轮次。

`openplaytest.batch/1` 清单保存配置摘要、构建信息、轮数与时长限制、活动耗时和尝试历史。一轮可有多次中断记录，正式结果只有一份。`core.batch_report` 核对各轮文件，按指纹合并缺陷，对每轮正式结果单独执行 CI 门禁。HTML 通过相对路径链接本地证据，清单与各轮目录需一同保留，无需数据库或常驻服务。

从第 33 次尝试开始，`core.batch_store` 将运行中的清单切换到 `openplaytest.batch/2`。每页保存 32 条已结束的尝试、批次编号和上一页的 SHA-256 摘要。先把历史页写入 `batch-<id>.history/`，再原子替换主清单，记录最新页摘要、已归档条数和最近至多 32 条尝试。读取时只沿清单引用的历史页逐页核对摘要与顺序，合并后再校验完整轮次和证据。正常收尾时先发布完整的 v1 清单，再清理引用过的历史页。强制退出可能留下未引用的文件，读取时会忽略它们。
