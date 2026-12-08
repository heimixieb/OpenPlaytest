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

## 第二阶段：真实 3D 游戏与云端 GPU 环境加固（进行中）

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
- [ ] 在 Colab L4/A100 云端环境中运行 `Lumine 2 Server + Xvfb + Wine + DXVK`，完成实际基准测试

## 第三阶段：引擎生态与社区发布（进行中）

- [x] Unreal Engine 5 轻量级 L2 适配器插件（`adapters/unreal5/`，在 `UE_BUILD_SHIPPING` 构建中排除相关代码）
- [x] 多客户端并发压测编排（`MultiClientOrchestrator`、交互式 HTML 仪表盘、`openplaytest stress` 和 PR 摘要支持）
- [x] 使用 `openplaytest diff` 比较回归测试结果并生成 HTML 仪表盘
- [x] 使用 `openplaytest init` 生成引擎项目所需的脚手架，使用 `openplaytest validate` 校验配置
- [x] Godot 4、Unity 和 Unreal Engine 5 均支持完整的 8 个 `openplaytest-rpc/1.0` 方法及 `OPENPLAYTEST_ADAPTER_PORT`
- [x] 在 CI 中实际运行 Godot 4 无头示例项目（`godot4-e2e`），并提供 Unity 示例控制器和配置
- [x] PyPI 可信发布与 GitHub Release 自动化（`.github/workflows/release.yml` 及 CI 中的 wheel 验证）
- [x] 首次发布到 PyPI（`pip install openplaytest`），并公开发布 `v0.1.0`
