# OpenPlaytest — 本地优先、证据驱动的游戏 QA 框架

[![CI](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml/badge.svg)](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heimixieb/OpenPlaytest?include_prereleases)](https://github.com/heimixieb/OpenPlaytest/releases)
[![PyPI](https://img.shields.io/pypi/v/openplaytest)](https://pypi.org/project/openplaytest/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/heimixieb/OpenPlaytest/blob/main/deploy/colab/OpenPlaytest_Colab_GPU.ipynb)

[English](README.md) | **简体中文**

**本地优先、证据驱动的游戏 QA 框架**  
*让每次游戏测试都留下可复现的证据。*  
*Playwright for Games（游戏版 Playwright）*

**证据闭环**　运行 → 捕获 → 关联 → 复现 → 验证  
**编码智能体闭环**　`openplaytest run` → `openplaytest export --format agent-brief` → `openplaytest repro-verify`

![OpenPlaytest 端到端实机演示](docs/assets/showcase.gif)

在具备 GPU 算力时，还可选配 **Lumine 2** 具身视觉智能体（5 Hz 视觉 → 30 Hz 输入）。

## 60 秒快速上手

TOML 配置需要 Python 3.11 或更高版本。使用 Python 3.10 时，将相同字段写入 JSON 配置，再运行 `openplaytest run openplaytest.json`。

已有 `uvx` 时，运行无头演示，然后在 `runs/` 中打开 HTML 报告。演示会故意触发缺陷，无需 GPU。

```bash
uvx openplaytest demo
```

需要长期使用 CLI 时，执行 `pip install openplaytest`。要通过 stdio 接入 Claude Code、Cursor 或 Codex，可将 `uvx openplaytest mcp` 设为启动命令，并按下文的 MCP 接入步骤传入正在运行的适配器连接参数。

<details>
<summary><strong>30 秒 AI Agent 接入提示词</strong></summary>

```text
请为当前游戏仓库接入 OpenPlaytest。先查看引擎、开发启动命令和 CI 工作流，
再选择最小可行的接入方式。对支持的引擎用 openplaytest init 生成
openplaytest.toml，也可按项目情况使用黑盒配置。添加一条可稳定复现的
冒烟用例，验证一项游戏内断言。若使用 L2 适配器，仅在开发或测试构建中
启用，绑定回环地址，并从环境变量读取适配器令牌。保留本地证据截图，
默认关闭向远程 LLM 发送截图。

校验配置后运行 openplaytest run openplaytest.toml，再用
openplaytest export <run-dir> --format agent-brief 导出证据。
修复已复现的问题后，用 openplaytest repro-verify <run-dir> --config openplaytest.toml
复验。汇报 RunStatus、产物路径和仍需人工验证的接入步骤。
```

</details>

## v0.6.0 · 连续巡检与续跑

安装此版本后即可测量本机的检查点写入开销。基准测试只使用临时文件，无需游戏或显卡。

```shell
python -m pip install --upgrade "openplaytest==0.6.0"
openplaytest measure writes --rounds 32 33 --samples 3
```

也可以在[源码仓库](https://github.com/heimixieb/OpenPlaytest/tree/v0.6.0)根目录使用示例配置和日志，离线试跑两轮。

```shell
openplaytest run examples/configs/long_patrol.toml --loop 2
openplaytest summarize runs/long-patrol --fail-on P0
```

第一行输出的 `Batch` 路径指向本次批次清单。同名 HTML 可离线查看各轮证据和重复缺陷。意外中断后，使用 `openplaytest run game.toml --resume <批次清单路径>`，已通过的轮次会跳过，中断轮从头开始。正式失败及结果未定的批次不可续跑。多个批次共用目录时，汇总请指定清单文件。

批次收尾前请保留整个输出目录，包括可能出现的 `.history` 文件夹。[续跑条件与 CI 门禁](docs/zh-CN/guides/long-patrol.md#批次续跑) · [测量检查点写入和录像占用](docs/zh-CN/guides/long-patrol.md#测量检查点写入和录像占用)

### v0.5.0 更新亮点

- 启动前核对实际安装文件的摘要，在回归报告中对照基线与候选版本。
- 跨日志与适配器合并 Python 异常堆栈，过滤已知噪声，同一次操作共享录像。
- 逐步保存巡检进度，标明错误采集缺口、成功操作数不足和会话断连。
- 命令行支持配置覆盖、连续巡检与自动导出。可直接试用[离线示例与接入指南](docs/zh-CN/guides/long-patrol.md)。

### v0.4.0 更新回顾

- 四态 `RunStatus`（`PASS`、`FAIL`、`INCONCLUSIVE`、`ABORTED`），限制双端黑盒的证据保留量，并按 Token 预算导出。
- `AgentBrain` 支持动作允许列表（`allowed_actions`），默认 `send_screenshot = false`。本地证据采集仍可将截图写入运行产物。设置 `send_screenshot = true` 后，请求会携带截图，远程 LLM 端点会收到这些图像。
- MCP `2026-07-28` 无状态 `server/discover` 与旧版协议流程并行支持，共 11 个工具。`openplaytest-rpc/1.1` 增加可选的 `capture_frame` 和 `set_time_scale` 能力。
- Visual Diff v2 提供 Pillow 快速路径、L2 SSIM 与 L3 语义 UI 树差异对比。
- Business Invariant Sentinel（业务不变量检测器）、`openplaytest trend` 和 `flaky_quarantine.json`。趋势命令用于追踪结果，隔离文件记录不稳定的问题。
- Python Fluent SDK、`pytest` fixture 和 `openplaytest init --engine python`。

## 为什么选择 OpenPlaytest？

- **Playwright 级脚本体验与实时工作台**：内置自动等待（`wait_for_scene`、`wait_for_element`、`wait_for_panel`、`wait_for_state`）、声明式断言（`assert_no_errors`）、步骤重试，以及零依赖 Web 探针（`openplaytest inspect --web`）与点击录制台（`openplaytest record --web` / `--from-repro`）。
- **像素级视觉回归（Visual Snapshot Diff）**：零依赖纯 Python PNG 编解码比对（支持 Pillow 可选加速），支持动态 HUD 屏蔽区（`--ignore-region`）、红黑差异热图、`--max-visual-diff` CI 门禁，以及 `diff_report.html` 交互式左右卷帘滑块。
- **无显卡 `agent` 探索与 AI 修 Bug 闭环**：基于 OpenAI 兼容接口的 0.2–0.5 Hz 自主探索（支持动作允许列表）、一键导出给 Coding Agent 的 `openplaytest export --format agent-brief`（CLI + MCP）、自动复现确认 `openplaytest repro-verify` 与可选 LLM 缺陷分诊（醒目标注待人工核实的 AI 推测）。
- **双端黑匣子、多角色协同压测与 30 秒行车记录仪**：±5 秒关联客户端与服务端日志，通过 `SyncCoordinator`（`signal`/`wait_signal`）编排异构多玩家角色协同（如 `host` 建房 + `guest` 入房交易），环形缓冲区保留故障前 20 秒，触发后继续录制 10 秒，合计导出 30 秒回放片段。

---

## 架构概览

```mermaid
flowchart LR
    subgraph Brains["Pluggable Brains"]
        B1["Scripted Patrol v2\n(自动等待 + 断言 + 信号)"]
        B2["AgentBrain (无显卡)\n(OpenAI 兼容 LLM/VLM)"]
        B3["MCP Server (11 工具)\n(Claude / Codex / Cursor)"]
        B4["可选 Lumine 2 驱动\n(5Hz vision -> 30Hz input)"]
    end

    subgraph Core["OpenPlaytest Harness"]
        O["PatrolOrchestrator"]
        R["DisplayRunner\nWindows VDD / Linux Xvfb+Wine+DXVK"]
        C["截图与行车记录仪（故障前 20 秒、后 10 秒）"]
        I["InputDriver (Win32 / X11 / 30Hz)"]
        BB["Dual-Side Blackbox\nClient + Server Logs + Watchdog"]
        S["Sentinels\nStuck / Visual Glitch / Perf"]
        RP["HTML + Markdown + JSON Report"]
    end

    subgraph Game["Target Game (L0 / L1 / L2)"]
        GC["Game Client"]
        GS["Optional Sandbox Server"]
    end

    Brains --> O
    O --> R --> GC
    R --> GS
    O --> I --> GC
    GC --> C --> S --> BB
    GC --> BB
    GS --> BB
    BB --> RP
```

---

## 交互式仪表板（零依赖的单文件 HTML）

每次运行都会生成独立的 HTML 仪表板，内嵌 SVG 遥测图表，可在弹层中查看录制视频和关键帧，并一键导出 Markdown。三种仪表板均支持 Observatory Dark/Light 深浅主题，内置 `EN / 中文`，可即时切换语言。

<details open>
<summary><strong>1. 游戏测试运行仪表板</strong> — FPS／内存遥测、步骤甘特图、客户端／服务端双端日志和内嵌录制视频</summary>

![游戏测试运行仪表板](docs/assets/patrol-report.png)

</details>

<details>
<summary><strong>2. 多客户端并发压力测试仪表板</strong> — N 个同步客户端的槽位矩阵、延迟对比和跨客户端缺陷去重</summary>

![多客户端压力测试仪表板](docs/assets/stress-dashboard.png)

</details>

<details>
<summary><strong>3. 回归对比仪表板</strong> — 对比基线与候选版本中的新增、已修复和仍存在的问题，查看遥测差异及 CI 回归门禁结果</summary>

![回归对比仪表板](docs/assets/regression-diff.png)

</details>

---

## 安装与工作流示例

### A. 从 PyPI 安装（`pip install openplaytest`）

下方 TOML 工作流需要 Python 3.11 或更高版本。使用 Python 3.10 时，将等效配置写入 `my-game/openplaytest.json`，并运行 `openplaytest validate my-game/openplaytest.json`。

```bash
pip install openplaytest
openplaytest doctor
openplaytest init --engine godot4 --dir my-game --with-ci
openplaytest validate my-game/openplaytest.toml
```

`openplaytest validate` 默认执行静态**配置校验**，加上 `--json` 可输出机器可读的诊断结果。需要执行**插件运行时检查**时，仅对可信配置和插件使用 `openplaytest validate --load-plugins my-game/openplaytest.toml`。详见[安全政策](docs/zh-CN/SECURITY.md)。

wheel 同时内置了纯无头演示（`openplaytest.demos.buggy_demo`）和零依赖 `tkinter` 2D 可视化演示（`openplaytest.demos.visual_demo`），安装后即可体验以下工作流：

```bash
openplaytest demo                       # 无头 L2 巡检（CI 就绪）
openplaytest demo --visual              # 零依赖 tkinter 2D 可视化窗口演示
openplaytest demo --out runs-candidate
openplaytest diff runs runs-candidate --fail-on-new P0 --max-visual-diff 1.5 --out runs/diff
openplaytest export runs --format agent-brief --out bug_brief.md
openplaytest replay runs --dry-run
openplaytest record --from-repro runs --out recorded_patrol.toml
openplaytest stress --coop-demo         # 双角色（host + guest）建房交易协同压测
```

通过零依赖本地浏览器界面实时检视 UI 树或点击录制脚本：

```bash
openplaytest inspect --port 19731 --web
openplaytest record --port 19731 --out openplaytest.toml --web
```

自动复现确认补丁修复，或显式启用 LLM 缺陷分诊（结果强制标注为待人工核实的 AI 推测）：

```bash
openplaytest repro-verify runs --config openplaytest.toml
openplaytest triage runs --base-url http://127.0.0.1:11434/v1 --model qwen2.5:7b
```

打开 `runs/diff/diff_report.html` 查看新增/已修复缺陷并拖拽视觉快照对比卷帘滑块。演示会故意触发缺陷。

### B. 克隆源码仓库后运行示例（`git clone`）

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e .
openplaytest run examples/configs/l2_demo_patrol.toml
```

在同一目录即可运行独立的 Lumine 2 模拟服务集成演示（无需 GPU，也可传入 `--lumine2-url` 直连真实 GPU 服务）：

```bash
python examples/lumine2_integration/run_lumine2_demo.py
```

如需自定义游戏启动、状态桥接或画面捕获，可在自己的 TOML 中设置 `runner.plugin`、`adapter.plugin` 或 `capture.plugin`，并确保 OpenPlaytest 所在的 Python 环境能导入对应模块。接入方法见 [Python 无头游戏测试指南](docs/zh-CN/guides/headless-python-game-testing.md)。

### 通过 `openplaytest mcp` 连接 AI 客户端

`openplaytest mcp` 默认连接已运行的游戏所提供的 L2 适配器（`127.0.0.1:19731`），然后通过标准输入输出（stdio）提供 MCP 服务。可以启动已接入 Godot、Unity 或 UE5 适配器的测试构建，也可以按以下两步运行 PyPI 安装包内置的演示。

1. 从 PyPI 安装后，在终端启动内置演示。看到 `TownSquare listening on 127.0.0.1:19731` 后，保持该终端运行。

   ```bash
   python -m openplaytest.demos.buggy_demo --port 19731 --token local-demo-token
   ```

2. 等适配器开始监听后，将以下命令配置为 MCP 客户端的 stdio 启动命令。端口和令牌需与游戏适配器一致。接入自己的引擎项目时，也可用 `--config openplaytest.toml` 读取连接参数、日志路径和画面捕获设置。

   ```bash
   openplaytest mcp --host 127.0.0.1 --port 19731 --token local-demo-token
   ```

### Colab GPU 基准测试

在 Google Colab 中打开 [Colab GPU 笔记本](deploy/colab/OpenPlaytest_Colab_GPU.ipynb)，选择 GPU 运行时，再按笔记本中的单元格操作。也可从源码仓库运行以下命令，将环境探测结果写入 JSON。

```bash
python deploy/colab/run_colab_playtest.py --probe-only --benchmark-json runs/colab_probe.json
```

---

## 集成 GitHub Actions

检出仓库后，将 `config` 设为项目的巡检配置。下面的示例使用本仓库的离线样例运行两轮。如果要扫描发行产物，请在构建完成后将 `guardrail-dir` 指向已生成文件的目录。启用 PR 评论需要 `pull-requests: write` 权限。请将 Action 固定到已审查的提交 SHA。

```yaml
- uses: heimixieb/OpenPlaytest@1c9a6004cbf8efd63c9cfaf5257361e86a8c8601
  with:
    mode: run
    config: examples/configs/long_patrol.toml
    loop: "2"
    fail-on: P0
    post-pr-comment: "false"
```

---

## 分级接入（L0 → L1 → L2）

1. **L0 — 零代码黑盒（5 分钟）**：指定游戏可执行文件，即可监控崩溃和日志、检测画面异常和卡死，并保留 30 秒录像。显示与输入能力取决于平台，可选接入 Lumine 2。
2. **L1 — 双端沙箱**：在 TOML 中添加客户端与服务端的日志路径和重启命令，将客户端异常与服务端错误关联起来，并通过终止进程和重新登录检查存档死锁。
3. **L2 — 语义 UI 树**：接入轻量级引擎适配器（`adapters/godot4/`、`adapters/unity/`、`adapters/unreal5/` 或任意 TCP JSON-RPC 客户端），即可确定性地点击界面元素、检查实体与位置，并通过 MCP 精确控制游戏。

---

## 支持与验证矩阵

| 目标 | 验证级别 | 覆盖范围 |
| :--- | :--- | :--- |
| Godot 4.3 无头端到端测试 | **CI Verified**（CI 已验证） | `godot4-e2e` 作业运行无头示例并验证 L2 适配器。 |
| 无头视觉演示（Headless Visual Demo） | **CI Verified**（CI 已验证） | 覆盖无头视觉路径。 |
| Python 3.10–3.13 | **CI Verified**（CI 已验证） | Python CI 矩阵。Python 3.10 使用 JSON 配置。 |
| Tkinter GUI 演示 | **Manually Verified**（人工验证） | 需要 Tkinter 和交互式图形会话。 |
| Windows 上的真实 3D MMO | **Manually Verified**（人工验证） | 使用交互式桌面。GPU 渲染窗口可能导致 `PrintWindow` 无法获取有效画面。按窗口边界使用 `ImageGrab` 时，窗口必须可见。默认关闭整桌面捕获回退（`allow_desktop_fallback=false`）。 |
| Colab T4 上通过 Wine + DXVK 运行的真实 3D MMO | **Manually Verified**（人工验证） | 在 Colab T4 上使用 Xvfb 验证。 |
| Unity L2 适配器 | **Contract Verified / Template**（契约验证／模板） | 覆盖静态协议契约。Unity 编辑器构建未纳入 CI。 |
| Unreal Engine 5 L2 适配器 | **Contract Verified / Template**（契约验证／模板） | 覆盖静态协议契约与发布保护。UE5 编辑器构建未纳入 CI。 |

### 显示与输入隔离

- **Linux Xvfb** 在隔离的虚拟 X 显示上运行游戏，X11 输入送往该显示。
- **Windows VDD** 在当前交互式桌面内提供虚拟显示器。`Win32InputDriver` 向整个桌面发送输入，发送时游戏窗口必须处于前台。焦点变化可能让同一桌面的其他窗口收到输入。

---

## 专题指南与集成教程

- [长时间巡检、构建核验与错误排查](docs/zh-CN/guides/long-patrol.md) · [离线示例](examples/configs/long_patrol.toml)
- 真实 3D MMO 自动化 QA 实战复盘（[中文指南](docs/zh-CN/guides/real-3d-mmo-case-study.md) · [英文指南](docs/guides/real-3d-mmo-case-study.md)）
- Lumine 2 接入与自主游戏智能体 QA（[中文指南](docs/zh-CN/LUMINE2_GUIDE.md) · [英文指南](docs/guides/lumine2-integration.md)）
- Python 无头游戏测试：Windows VDD、PrintWindow 与 Xvfb + Wine（[中文指南](docs/zh-CN/guides/headless-python-game-testing.md) · [英文指南](docs/guides/headless-python-game-testing.md)）
- Godot 4 自动化测试：无头 CI 与语义 UI 树（[中文指南](docs/zh-CN/guides/godot4-automated-testing.md) · [英文指南](docs/guides/godot4-automated-testing.md)）
- Unity AI 游戏测试：连接 Claude Code、Codex 和 Cursor 的 MCP（[中文指南](docs/zh-CN/guides/unity-ai-playtesting-mcp.md) · [英文指南](docs/guides/unity-ai-playtesting-mcp.md)）
- Unreal Engine 5 自动化 QA 与发行防护（[中文指南](docs/zh-CN/guides/unreal5-automated-qa.md) · [英文指南](docs/guides/unreal5-automated-qa.md)）
- [Lumine 2 独立集成演示说明（英文）](examples/lumine2_integration/README.md)

## 文档

- [架构蓝图](docs/zh-CN/ARCHITECTURE.md)（[英文原文](docs/ARCHITECTURE.md)）
- [语义 UI 树与 Lumine 2 协议规范](docs/zh-CN/PROTOCOL.md)（[英文原文](docs/PROTOCOL.md)）
- [路线图](docs/zh-CN/ROADMAP.md)（[英文原文](docs/ROADMAP.md)）
- [Colab GPU 基准测试](docs/zh-CN/BENCHMARK.md)（[英文原文](deploy/colab/BENCHMARK.md)）
- [引擎适配器](docs/zh-CN/ADAPTERS.md)
- [贡献指南](docs/zh-CN/CONTRIBUTING.md)（[英文原文](CONTRIBUTING.md)）
- [安全政策](docs/zh-CN/SECURITY.md)（[英文原文](SECURITY.md)）

## 非目标与安全边界

OpenPlaytest 是自动化 QA 框架，仅用于开发者自有及已获授权的测试环境，在这些环境中开展游戏质量保障、自动化游戏测试和 CI 回归。

OpenPlaytest 不是游戏外挂或挂机机器人，也不是反作弊绕过工具，或用于正式运营的第三方服务器的独立 AI 玩家。

## 许可证

本项目采用 Apache-2.0 许可证，详见 [LICENSE](LICENSE)。
