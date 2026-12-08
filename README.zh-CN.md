# OpenPlaytest — 开源 AI 游戏自动化测试与无头巡检框架

[![CI](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml/badge.svg)](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heimixieb/OpenPlaytest?include_prereleases)](https://github.com/heimixieb/OpenPlaytest/releases)
[![PyPI](https://img.shields.io/pypi/v/openplaytest)](https://pypi.org/project/openplaytest/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/heimixieb/OpenPlaytest/blob/main/deploy/colab/OpenPlaytest_Colab_GPU.ipynb)

[English](README.md) | **简体中文**

**面向游戏的 Playwright**。OpenPlaytest 是一套开源 AI 游戏测试框架，支持虚拟显示和无头运行，集成了**隔离式显示运行器**、**可分级接入的 L0/L1/L2 语义 UI 树适配器**、**带 30 秒环形缓冲录制的客户端／服务端双端黑匣子**、**多维度 QA 哨兵**和 **MCP**，并原生支持 **Lumine 2**。

> **为 AI 游戏智能体提供 QA 基础设施。** AI 负责玩游戏，OpenPlaytest 负责确保游戏在被玩的时候不会悄悄出错。
>
> *“Lumine 2 让 AI 像真实玩家一样观察和操作游戏。OpenPlaytest 则为它提供隔离沙箱、黑匣子记录，以及资深 QA 团队那样的自动化缺陷分诊能力。”*

---

## 为什么选择 OpenPlaytest？

| 现有方案 | 在实际游戏开发中遇到的问题 | OpenPlaytest 的解决方案 |
| :--- | :--- | :--- |
| UI 宏或脆弱的脚本 | 按钮移动 5 像素，整套测试就会失效 | **语义 UI 树（L2）** + **Lumine 2 视觉识别** |
| 仅限引擎内的 MCP 插件 | 需要重新编译源码，且只能在前台运行的编辑器中使用 | **Windows VDD / Linux Xvfb+Wine+DXVK** 无头运行器 + **L0 零代码模式** |
| 直接使用 AI 玩家（Lumine 2 / VLM） | 占用桌面，漏掉客户端或服务端的静默错误和存档死锁 | **双端黑匣子** + **30 秒环形缓冲录制** + **发行防护** |
| 直接转储遥测数据 | 数 GB 的无关数据让小团队难以找出问题 | **基于指纹去重** + **交互式 HTML 缺陷报告** |

---

## 架构概览

```mermaid
flowchart LR
    subgraph Brains["Pluggable Brains"]
        B1["Scripted Patrol\n(5-min CI regression)"]
        B2["MCP Server\n(Claude / Codex / Cursor)"]
        B3["Lumine 2 Driver\n(5Hz vision -> 30Hz input)"]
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

使用 TOML 配置需要 Python 3.11 或更高版本。Python 3.10 可使用 JSON 配置。为 `validate` 添加 `--json` 可输出机器可读的诊断结果。运行两次演示以生成对比报告，再通过干跑模式回放记录的操作。

```bash
openplaytest demo
openplaytest demo --out runs-candidate
openplaytest diff runs runs-candidate --fail-on-new P0 --out runs/diff
openplaytest replay runs --dry-run
openplaytest stress --demo --clients 3
```

打开 `runs/diff/diff_report.html` 查看新增和已修复的问题。要回放指定片段，可向 `replay` 传入对应的 `repro.jsonl`。演示会故意触发缺陷。如果已安装的 wheel 运行 `demo` 或 `stress --demo` 时提示 `No module named 'examples'`，请按 B 节克隆仓库，再从仓库根目录运行相同命令。

### B. 克隆源码仓库后运行示例（`git clone`）

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e .
openplaytest run examples/configs/l2_demo_patrol.toml
```

当检出的源码已包含 v0.2.0 集成示例时，在同一目录运行独立的 Lumine 2 模拟服务演示。

```bash
python examples/lumine2_integration/run_lumine2_demo.py
```

使用包含插件支持的 v0.2.0 源码，可自定义游戏启动、状态读取和画面捕获。在自己的 TOML 中设置 `runner.plugin`、`adapter.plugin` 或 `capture.plugin`，并确保 OpenPlaytest 所在的 Python 环境能导入对应模块。接入方法见 [Python 无头游戏测试指南](docs/guides/headless-python-game-testing.md)。

### 通过 `openplaytest mcp` 连接 AI 客户端

`openplaytest mcp` 默认连接已运行的游戏所提供的 L2 适配器（`127.0.0.1:19731`），然后通过标准输入输出（stdio）提供 MCP 服务。可以启动已接入 Godot、Unity 或 UE5 适配器的测试构建，也可以按以下两步运行仓库示例。

1. 完成 B 节的安装后，在仓库根目录打开一个终端启动游戏。看到 `TownSquare listening on 127.0.0.1:19731` 后，保持该终端运行。

   ```bash
   python -m examples.demo_game.buggy_demo --port 19731 --token local-demo-token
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

1. **L0 — 零代码黑匣子（5 分钟）**：将 OpenPlaytest 指向任意游戏可执行文件，无需改动引擎。即可使用隔离显示、崩溃与日志监控、画面异常与卡住检测哨兵、30 秒环形缓冲录制，以及 Lumine 2 驱动的游戏操作。
2. **L1 — 双端沙箱**：在 TOML 中添加客户端与服务端的日志路径和重启命令，将客户端异常与服务端错误关联起来，并通过终止进程和重新登录检查存档死锁。
3. **L2 — 语义 UI 树**：接入轻量级引擎适配器（`adapters/godot4/`、`adapters/unity/`、`adapters/unreal5/` 或任意 TCP JSON-RPC 客户端），即可确定性地点击界面元素、检查实体与位置，并通过 MCP 精确控制游戏。

---

## 专题指南与集成教程

- Lumine 2 接入与自主游戏智能体 QA（[中文指南](docs/zh-CN/LUMINE2_GUIDE.md) · [英文指南](docs/guides/lumine2-integration.md)）
- [Python 无头游戏测试：Windows VDD、PrintWindow 与 Xvfb + Wine](docs/guides/headless-python-game-testing.md)
- [Godot 4 自动化测试：无头 CI 与语义 UI 树](docs/guides/godot4-automated-testing.md)
- [Unity AI 游戏测试：连接 Claude Code、Codex 和 Cursor 的 MCP](docs/guides/unity-ai-playtesting-mcp.md)
- [Unreal Engine 5 自动化 QA 与发行防护](docs/guides/unreal5-automated-qa.md)
- [Lumine 2 独立集成演示说明](examples/lumine2_integration/README.md)（v0.2.0 集成示例）

## 文档

- [架构蓝图](docs/zh-CN/ARCHITECTURE.md)（[英文原文](docs/ARCHITECTURE.md)）
- [语义 UI 树与 Lumine 2 协议规范](docs/zh-CN/PROTOCOL.md)（[英文原文](docs/PROTOCOL.md)）
- [路线图](docs/zh-CN/ROADMAP.md)（[英文原文](docs/ROADMAP.md)）
- [Colab GPU 基准测试](docs/zh-CN/BENCHMARK.md)（[英文原文](deploy/colab/BENCHMARK.md)）
- [引擎适配器](docs/zh-CN/ADAPTERS.md)
- [贡献指南](docs/zh-CN/CONTRIBUTING.md)（[英文原文](CONTRIBUTING.md)）
- [安全政策](docs/zh-CN/SECURITY.md)（[英文原文](SECURITY.md)）

## 安全与预期用途

OpenPlaytest 的设计用途严格限定为**游戏质量保障、自动化游戏测试、CI 回归测试，以及开发者自有或已获授权的沙箱环境**。请勿使用它对正式运营的第三方网络游戏执行自动化操作，也不得违反这些游戏的服务条款。

## 许可证

本项目采用 Apache-2.0 许可证，详见 [LICENSE](LICENSE)。
