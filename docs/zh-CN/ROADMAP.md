# OpenPlaytest 路线图

[English](../ROADMAP.md) | **简体中文**

## 第一阶段：核心测试框架与端到端演示（已完成 ✅）

- [x] 仓库基础、冻结的契约定义（`types.py`、`config.py`）及零依赖核心
- [x] 跨平台运行器（`local`、`windows_vdd`、`linux_xvfb_wine`）、30 秒环形缓冲录像、30 Hz 输入驱动
- [x] 双端黑盒（客户端与服务端日志关联、去重、看门狗），以及卡死、画面异常和性能检测
- [x] 自包含的交互式 HTML 仪表盘报告（深色和浅色主题、SVG 遥测图表、点击放大预览、双端日志）
- [x] 可插拔控制模块：脚本巡检、stdio MCP Server（7 个工具）、Lumine 2 HTTP 桥接
- [x] 支持逐步接入的 L0/L2 适配器、Godot 4 和 Unity 插件模板，以及发布保护
- [x] 可运行的 `openplaytest demo`，端到端捕获预设的客户端、服务端、画面、卡死和性能问题

## 第二阶段：真实 3D 游戏与云端 GPU 环境加固（已完成 ✅）

- [x] 零依赖的纯 Python PNG 编码，可选用 `ffmpeg` 将录像片段导出为 MP4
- [x] 使用内嵌 HTML5 视频播放器播放导出的 MP4 录像片段
- [x] 使用 `openplaytest replay` 确定性地回放复现轨迹
- [x] FPS 和内存的时序遥测数据及 SVG 阈值图表
- [x] Windows 显示器和 VDD 运行前检测（`core/vdd.py` 与 `openplaytest doctor`）
- [x] 可选的 OpenAI 兼容 VLM 画面异常判定模块（`core/vlm_judge.py`），使用 pHash 去重
- [x] GitHub Actions CI 流水线（`.github/workflows/ci.yml`）
- [x] 可复用的 GitHub Action（`action.yml`），以及用于发布 PR 摘要评论并执行严重级别门禁的 `openplaytest summarize`
- [x] 将可选的 VLM 画面异常判定模块接入 `PlaytestConfig`（`[vlm_judge]` / `OPENPLAYTEST_VLM_*`）和 `PatrolOrchestrator`
- [x] Colab GPU Notebook、基准测试工具，以及在 Colab T4 + Xvfb 环境中的实际运行验证（[基准测试记录](BENCHMARK.md)）

## 第三阶段：引擎生态与社区发布（已完成）

- [x] Unreal Engine 5 轻量级 L2 适配器插件（`adapters/unreal5/`，在 `UE_BUILD_SHIPPING` 构建中排除相关代码）
- [x] 多客户端并发压测编排（`MultiClientOrchestrator`、交互式 HTML 仪表盘、`openplaytest stress` 和 PR 摘要支持）
- [x] 使用 `openplaytest diff` 比较回归测试结果并生成 HTML 仪表盘
- [x] 使用 `openplaytest init` 生成引擎项目所需的脚手架，使用 `openplaytest validate` 校验配置
- [x] Godot 4、Unity 和 Unreal Engine 5 均支持完整的 8 个 `openplaytest-rpc/1.0` 方法及 `OPENPLAYTEST_ADAPTER_PORT`
- [x] 在 CI 中实际运行 Godot 4 无头示例项目（`godot4-e2e`），并提供 Unity 示例控制器和配置
- [x] PyPI 可信发布与 GitHub Release 自动化（`.github/workflows/release.yml` 及 CI 中的 wheel 验证）
- [x] 首次发布到 PyPI（`pip install openplaytest`），并公开发布 `v0.1.0`

## 第四阶段：真实 3D MMO 测试加固与插件生态（v0.2.0）

- [x] `openplaytest doctor` 检测 Windows 隔离桌面或非交互式桌面，提示在交互式桌面运行 DirectX 图形客户端。
- [x] 使用 PrintWindow 捕获 Win32 游戏窗口，并用 `capture.target_pid` 指定实际渲染进程。
- [x] 在客户端或服务端提前退出时提供进程退出码和最近的日志，便于定位崩溃。
- [x] 在 Xvfb + Wine 运行中报告显示启动故障，并在启动失败后清理运行器进程。
- [x] 用 `blackbox.expected_scene_pattern` 校验重启并重登后的场景，识别已重连却没有进入目标场景的问题。
- [x] 用 `label` 为报告中的巡检步骤命名，并在 `invoke` 步骤的默认名称中显示动作名。
- [x] 通过 TOML 插件设置和 Python 入口点加载自定义运行器、适配器和画面捕获组件。
- [x] 收录完整的 [Apache-2.0 许可证](../../LICENSE)文本。
- [x] 提供[可运行的 Lumine 2 集成教程](LUMINE2_GUIDE.md)，介绍随版本交付的独立模拟服务演示和 GPU 接入方式。
- [x] 发布 [Godot 4](guides/godot4-automated-testing.md)、[Unity](guides/unity-ai-playtesting-mcp.md)、[UE5](guides/unreal5-automated-qa.md) 和 [Python 无头测试](guides/headless-python-game-testing.md)指南。

## 第 4.1 阶段（`v0.2.1`）— 生产稳定性与 wheel 开箱体验

- [x] 将演示模块 `openplaytest.demos.buggy_demo` 打包进 wheel，并在 CI 的隔离虚拟环境中对 `openplaytest demo` 和 `openplaytest stress --demo` 执行冒烟测试。
- [x] 向插件工厂注入 `runner`，并将 `runner.cwd` 加入 `sys.path`，以便导入插件。
- [x] 重启后刷新 `target_pid`。DX9 窗口的 `PrintWindow` 捕获不可用时，使用 `ImageGrab` 按窗口范围回退捕获。默认关闭整桌面回退（`allow_desktop_fallback=false`）。
- [x] 将启动崩溃摘要压缩为单行，并规范化缺陷指纹中的 UUID 和十六进制值。
- [x] 为 `verify_relogin` 增加超时和错误检查。
- [x] 增加 `openplaytest validate --load-plugins`，允许显式执行插件运行时检查。

## 第 5 阶段（`v0.3.0`，已完成 ✅）— 视觉回归、无 GPU 探索与多智能体协作测试

- [x] **视觉快照对比** — 实现零依赖纯 Python PNG 比对引擎（支持 Pillow 可选加速、`--ignore-region`、`--max-visual-diff`），并在 `diff_report.html` 中加入左右卷帘、差异热图与并排三视图。
- [x] **轻量级无 GPU LLM/VLM 探索模块** — 新增复用统一零依赖 `core/llm_client.py` 的 `AgentBrain`（`brain.kind = "agent"`），基于 L2 UI 树与关键帧自主探索，内置访问记忆与危险词安全黑名单。
- [x] **多智能体与多角色协作测试** — 新增 `SyncCoordinator`（`signal`/`wait_signal` + 负载模板替换）、异构 `[[multi_client.roles]]`、`openplaytest stress --coop-demo` 以及 `stress_report.html` 角色/信号时间线。
- [x] **Playwright 级开发体验** — 新增自动等待与声明式断言（`wait_for_scene`、`wait_for_element`、`wait_for_panel`、`wait_for_state`、`assert_scene`、`assert_element_visible`、`assert_no_errors` 与步骤重试），提供 `openplaytest inspect [--web]`、`openplaytest record [--from-repro|--web]`、`openplaytest export --format agent-brief|github-issue`（+ MCP 第 8 工具）、`openplaytest repro-verify` 以及默认关闭的 `openplaytest triage`。
- [x] 在 Python、Godot 4、Unity 与 Unreal Engine 5 全面实现 `openplaytest-rpc/1.1` 的 `ping` 能力协商。
- [x] 将 `core/report.py` / `stress_report.py` / `diff_report.py` 的报告样式与脚本资产解耦至 `core/report_assets/`。
- [x] 发布双语[真实 3D MMO 自动化 QA 实战复盘](guides/real-3d-mmo-case-study.md)与全部 4 篇中文引擎专题教程。
- [x] 内置零依赖 `tkinter` 2D 可视化演示（`openplaytest demo --visual`）并录制端到端实机演示动画（`docs/assets/showcase.gif`）。

## 第 6 阶段（`v0.4.0`，已完成 ✅）— 证据框架加固、安全机制对齐与闭环 QA

- [x] 提供四态 `RunStatus`（`PASS`、`FAIL`、`INCONCLUSIVE`、`ABORTED`），限制双端黑盒的证据保留量，并按 Token 预算导出。
- [x] Godot 4、Unity 和 Unreal Engine 5 适配器统一要求绑定回环地址、显式启用和非空令牌。`openplaytest init` 生成随机令牌，Inspector 和 Recorder 统一请求与文件保存保护。每次运行 Unity 测试时，按 [Unity 指南](guides/unity-ai-playtesting-mcp.md)生成随机 `OPENPLAYTEST_ADAPTER_TOKEN`，并把同一个值导出给 Unity 和 OpenPlaytest。
- [x] 新增 `AgentBrain` 动作允许列表（`allowed_actions`），默认 `send_screenshot = false`。
- [x] 同时支持 MCP `2026-07-28` 无状态 `server/discover` 和旧版协议流程，共 11 个工具。`openplaytest-rpc/1.1` 增加可选的 `capture_frame` 与 `set_time_scale`。
- [x] 发布 Visual Diff v2，提供 Pillow 快速路径、L2 SSIM 及 L3 语义 UI 树差异对比。
- [x] 新增 Business Invariant Sentinel（业务不变量检测器）、`openplaytest trend` 和 `flaky_quarantine.json`。
- [x] 发布 Python Fluent SDK、`pytest` fixture 和 `openplaytest init --engine python`。
- [x] 记录证据闭环和编码智能体的运行、导出、复验流程。新增 60 秒 `uvx` 快速上手和 30 秒 AI Agent 接入提示词，明确平台隔离边界和三级验证矩阵。

## 第 7 阶段（v0.5.0–v0.6.0）— 巡检可靠性

- [x] 记录构建摘要，关联多源异常，提供覆盖率诊断与步骤检查点。
- [x] 支持[按批次续跑](guides/long-patrol.md#批次续跑)、跨轮缺陷汇总及不完整证据拦截。
- [x] 限制每次检查点重写的尝试条数，完成[万轮合成写入基准](guides/long-patrol.md#测量检查点写入和录像占用)，提供只读录像占用统计工具。
- [ ] 在代表性游戏项目中测量数小时录像存储占用和检查点的端到端开销。
- [ ] 在真实 GPU 主机验证意外重启后的恢复，并记录运行限制。

[可靠性审查与后续维护清单](RELIABILITY.md)

## 第 8 阶段 — 生态扩展与云端运行器

- [ ] 面向 Unity/UE5 编辑器构建和 Lumine 2 + Wine + DXVK 实测的自托管 Windows/GPU CI 运行器。
- [ ] 在 Colab L4/A100 实际运行 Lumine 2 Server 与 Xvfb + Wine + DXVK 并完成基准测试。
- [ ] 社区引擎适配器扩展（Cocos Creator、Bevy、LÖVE、HTML5/WebGL）。
