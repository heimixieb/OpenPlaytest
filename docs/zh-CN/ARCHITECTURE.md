# OpenPlaytest 架构蓝图

[English](../ARCHITECTURE.md) | **简体中文**

## 1. 设计目标

OpenPlaytest 解决游戏 QA 自动化中的四个长期瓶颈：

1. **不占用桌面**：在 Windows 虚拟显示驱动（VDD）或 Linux 无头环境（`Xvfb + Wine + DXVK`）中运行真实的 3D 游戏客户端，支持本机、Docker 或 Google Colab GPU。
2. **逐步接入（L0 → L1 → L2）**：开发者无需修改游戏代码，5 分钟即可从 L0 获益。L1 加入服务端日志与重新登录死锁的关联分析，L2 则可按需接入轻量的语义 UI 树适配器。
3. **客户端与服务端联合归因**：在同一时间线上关联视觉异常、客户端脚本异常和沙盒服务端日志。发现缺陷时，从内存中的 **30 秒环形缓冲录像**截取触发前 20 秒和触发后 10 秒。
4. **统一接入可插拔控制模块**：同一套测试框架可由确定性的**脚本巡检**驱动，用于快速 CI 门禁；可通过 **MCP Server** 让编码智能体修复缺陷后立即在实际游戏中验证；也可由 **Lumine 2** 从头开始，以玩家视角实时自主探索。

---

## 2. 模块边界

| 层 | 模块 | 职责 |
| :--- | :--- | :--- |
| 契约 | `openplaytest.types`、`openplaytest.config` | 冻结数据类、枚举、协议类型（Protocol）、TOML/JSON 加载器 |
| 运行 | `core.runner` | 隔离显示环境，管理游戏客户端和服务端的生命周期（本机、Windows VDD、Linux Xvfb+Wine+DXVK） |
| 采集 | `core.capture` | 帧捕获、感知哈希（pHash）、纯色帧统计、30 秒环形缓冲录像 |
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
