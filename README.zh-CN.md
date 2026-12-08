# OpenPlaytest — 独立于引擎的开源 AI 游戏自动化测试与无头 QA 框架

[![CI](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml/badge.svg)](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heimixieb/OpenPlaytest?include_prereleases)](https://github.com/heimixieb/OpenPlaytest/releases)
[![PyPI](https://img.shields.io/pypi/v/openplaytest)](https://pypi.org/project/openplaytest/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/heimixieb/OpenPlaytest/blob/main/deploy/colab/OpenPlaytest_Colab_GPU.ipynb)

[English](README.md) | **简体中文**

**OpenPlaytest 是一套独立于游戏引擎的开源自动化 QA 框架（“游戏版 Playwright”），从第一天起即可在无 GPU 环境零核心依赖运行。** 内置无头与 2D 可视化演示、Playwright 级脚本巡检、像素级视觉回归对比（Visual Snapshot Diff）、无显卡 `agent` 探索大脑、多角色协同压测与 8 工具 MCP 控制均开箱即用。

![OpenPlaytest v0.3.0 端到端实机演示](docs/assets/showcase.gif)

在具备 GPU 算力时，还可选配 **Lumine 2** 具身视觉智能体（5 Hz 视觉 → 30 Hz 输入）。

## 为什么选择 OpenPlaytest？

- **Playwright 级脚本体验与实时工作台**：内置自动等待（`wait_for_scene`、`wait_for_element`、`wait_for_panel`、`wait_for_state`）、声明式断言（`assert_no_errors`）、步骤重试，以及零依赖 Web 探针（`openplaytest inspect --web`）与点击录制台（`openplaytest record --web` / `--from-repro`）。
- **像素级视觉回归（Visual Snapshot Diff）**：零依赖纯 Python PNG 编解码比对（支持 Pillow 可选加速），支持动态 HUD 屏蔽区（`--ignore-region`）、红黑差异热图、`--max-visual-diff` CI 门禁，以及 `diff_report.html` 交互式左右卷帘滑块。
- **无显卡 `agent` 探索与 AI 修 Bug 闭环**：基于 OpenAI 兼容接口的 0.2–0.5 Hz 自主探索（内置危险词安全黑名单）、一键导出给 Coding Agent 的 `openplaytest export --format agent-brief`（CLI + MCP）、自动复现确认 `openplaytest repro-verify` 与可选 LLM 缺陷分诊（醒目标注待人工核实的 AI 推测）。
- **双端黑匣子、多角色协同压测与 30 秒行车记录仪**：±5 秒关联客户端与服务端日志，通过 `SyncCoordinator`（`signal`/`wait_signal`）编排异构多玩家角色协同（如 `host` 建房 + `guest` 入房交易），自动留存故障前 30 秒回放证据。

---

## 架构概览

```mermaid
flowchart LR
    subgraph Brains["Pluggable Brains"]
        B1["Scripted Patrol v2\n(自动等待 + 断言 + 信号)"]
        B2["AgentBrain (无显卡)\n(OpenAI 兼容 LLM/VLM)"]
        B3["MCP Server (8 工具)\n(Claude / Codex / Cursor)"]
        B4["可选 Lumine 2 驱动\n(5Hz vision -> 30Hz input)"]
    end

    subgraph Core["OpenPlaytest Harness"]
        O["PatrolOrchestrator"]
        R["DisplayRunner\nWindows VDD / Linux Xvfb+Wine+DXVK"]
        C["Capture + 30s Ring-Buffer Dashcam"]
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

## 快速上手

### A. 从 PyPI 安装（`pip install openplaytest`）

```bash
pip install openplaytest
openplaytest doctor
openplaytest init --engine godot4 --dir my-game --with-ci
openplaytest validate my-game/openplaytest.toml
```

使用 TOML 配置需要 Python 3.11 或更高版本。Python 3.10 可使用 JSON 配置。`openplaytest validate` 默认执行静态**配置校验**，加上 `--json` 可输出机器可读的诊断结果。需要执行**插件运行时检查**时，仅对可信配置和插件使用 `openplaytest validate --load-plugins my-game/openplaytest.toml`。详见[安全政策](docs/zh-CN/SECURITY.md)。

v0.3.0 的 wheel 同时内置了纯无头演示（`openplaytest.demos.buggy_demo`）和零依赖 `tkinter` 2D 可视化演示（`openplaytest.demos.visual_demo`），安装后即可体验完整工作流：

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

如需自定义游戏启动、状态桥接或画面捕获，可在自己的 TOML 中设置 `runner.plugin`、`adapter.plugin` 或 `capture.plugin`，并确保 OpenPlaytest 所在的 Python 环境能导入对应模块。接入方法见 [Python 无头游戏测试指南](docs/guides/headless-python-game-testing.md)。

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

将可复用的 Action 加入任意工作流，即可运行游戏测试、执行发行防护检查、上传 HTML／Markdown／JSON 报告，并在拉取请求中创建或更新摘要评论：

```yaml
- uses: heimixieb/OpenPlaytest@main
  with:
    mode: run
    config: examples/configs/l2_demo_patrol.toml
    fail-on: P0
    guardrail-dir: build/release
    post-pr-comment: "true"
```

---

## 分级接入（L0 → L1 → L2）

1. **L0 — 零代码黑匣子（5 分钟）**：将 OpenPlaytest 指向任意游戏可执行文件，无需改动引擎。即可使用隔离显示、崩溃与日志监控、画面异常与卡住检测哨兵、30 秒环形缓冲录制，并可选用 Lumine 2 驱动游戏操作。
2. **L1 — 双端沙箱**：在 TOML 中添加客户端与服务端的日志路径和重启命令，将客户端异常与服务端错误关联起来，并通过终止进程和重新登录检查存档死锁。
3. **L2 — 语义 UI 树**：接入轻量级引擎适配器（`adapters/godot4/`、`adapters/unity/`、`adapters/unreal5/` 或任意 TCP JSON-RPC 客户端），即可确定性地点击界面元素、检查实体与位置，并通过 MCP 精确控制游戏。

---

## 兼容性与验证矩阵

| 测试目标 | 验证级别 | 覆盖范围与要求 |
| :--- | :--- | :--- |
| 内置演示（无头 + 可视化）、多角色协同压测、视觉回归对比、探针/录制、导出、自动复现、Agent/分诊离线套件与发行防护 | **CI 已验证** | Linux（`ubuntu-latest`）CI 覆盖 Python 3.10–3.12（含独立虚拟环境 wheel 实装冒烟测试）；Windows 已完成实测及无头 Edge 仪表板截图验收。 |
| Godot 4.3 无头 L2 端到端测试（`openplaytest-rpc/1.1`） | **CI 已验证** | `godot4-e2e` 在无头示例项目中运行 L2 适配器测试。 |
| Windows PrintWindow / VDD 与真实 3D MMO 沙箱 | **真机/手动实测** | 需要交互式 `Default` 桌面。GPU 渲染窗口（尤其是 DX9 客户端）的 `PrintWindow` 画面可能为空白或不可用。窗口可见时，`ImageGrab` 可按窗口边界框回退捕获。隐私默认值 `allow_desktop_fallback=false` 禁用整个桌面的回退捕获。 |
| Linux Xvfb + Wine + DXVK | **真机/手动实测** | 已在 Colab T4 + Xvfb 上做过基准测试。Colab L4/A100 跑 Lumine 2 + Wine 需要付费 GPU 算力，未纳入免费 CI。 |
| Unity L2 适配器（`OpenPlaytestAdapter.cs`，`rpc/1.1`） | **协议合约已验 / 模板** | 8 方法协议与能力协商均纳入静态合约单测；免费 CI 暂不包含商业 Unity 编辑器构建。 |
| Unreal Engine 5 L2 适配器（`UOpenPlaytestAdapterSubsystem`，`rpc/1.1`） | **协议合约已验 / 模板** | C++ 子系统模板已纳入静态合约单测与发行防护 CI；免费 CI 暂不包含商业 UE5 编辑器构建。 |

---

## 专题指南与集成教程

- 真实 3D MMO 自动化 QA 实战复盘（[中文指南](docs/zh-CN/guides/real-3d-mmo-case-study.md) · [英文指南](docs/guides/real-3d-mmo-case-study.md)）
- Lumine 2 接入与自主游戏智能体 QA（[中文指南](docs/zh-CN/LUMINE2_GUIDE.md) · [英文指南](docs/guides/lumine2-integration.md)）
- Python 无头游戏测试：Windows VDD、PrintWindow 与 Xvfb + Wine（[中文指南](docs/zh-CN/guides/headless-python-game-testing.md) · [英文指南](docs/guides/headless-python-game-testing.md)）
- Godot 4 自动化测试：无头 CI 与语义 UI 树（[中文指南](docs/zh-CN/guides/godot4-automated-testing.md) · [英文指南](docs/guides/godot4-automated-testing.md)）
- Unity AI 游戏测试：连接 Claude Code、Codex 和 Cursor 的 MCP（[中文指南](docs/zh-CN/guides/unity-ai-playtesting-mcp.md) · [英文指南](docs/guides/unity-ai-playtesting-mcp.md)）
- Unreal Engine 5 自动化 QA 与发行防护（[中文指南](docs/zh-CN/guides/unreal5-automated-qa.md) · [英文指南](docs/guides/unreal5-automated-qa.md)）
- [Lumine 2 独立集成演示说明](examples/lumine2_integration/README.md)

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
