# Google Colab GPU 验证与基准测试

[English](../../deploy/colab/BENCHMARK.md) | **简体中文**

在 **Google Colab** 上使用 [`OpenPlaytest_Colab_GPU.ipynb`](../../deploy/colab/OpenPlaytest_Colab_GPU.ipynb) 一键运行全部单元格，完成实际验证。

## 已验证的运行（2026-12-08）

| 项目 | 验证结果 |
| :--- | :--- |
| **云端运行时** | Google Colab Python 3 Google Compute Engine 后端（GPU） |
| **GPU** | NVIDIA Tesla T4（显存 `15360 MiB`，驱动 `580.82.07`） |
| **Python** | `3.13.16` |
| **已安装的无头环境组件** | `xvfb-run`（`/usr/bin/xvfb-run`）、`xdotool`（`/usr/bin/xdotool`）、`ffmpeg`（`/usr/bin/ffmpeg`）、`xauth` |
| **配置** | `examples/configs/l2_demo_patrol.toml`（`--wrap-xvfb`、`1280x720x24`） |
| **运行 ID** | `20261208T020221458770Z` |
| **实际总耗时** | `5.20 s`（巡检耗时 `4.55 s`） |
| **已执行步骤** | `9 / 9`（`100%`） |
| **去重后发现的问题** | `6` 个（`P0: 0 · P1: 3 · P2: 3`，原始事件 `10` 条） |
| **帧采样** | `16` 帧（最低 `9.5`、平均 `53.7`、最高 `60.0` FPS，内存从 `180 MB` 增至 `820 MB`） |
| **门禁与报告** | `openplaytest summarize runs/colab --fail-on P0` 的退出码为 `0`，`report.html` 在 Colab 内嵌显示 |

## L4 / A100 + Lumine 2 + Wine + DXVK 的配置说明

- 配额可用时，在 Colab 的「更改运行时类型」中选择 **L4 GPU** 或 **A100 GPU**。
- 要通过 Wine + DXVK 运行 Windows 二进制程序，在第 1 个单元格中设置 `INSTALL_WINE = True`。
- 在第 3 个单元格中将 `LUMINE2_URL` 设为 Lumine 2 服务端根地址（`--lumine2-url`），以 5 Hz 的画面采样和 30 Hz 的输入频率驱动 3D 游戏。

`http://127.0.0.1:<port>` 仅用于本机回环演示。连接远程 GPU 主机时，须使用 `https://` 或经过身份验证的 SSH／VPN 隧道。远程运行时，截图和目标提示词会离开测试机器并发送到 GPU 主机，使用隧道时也是如此。默认禁止使用非回环明文 HTTP。`OPENPLAYTEST_ALLOW_INSECURE_HTTP=1` 可显式允许不安全的 HTTP，仅用于受信任的测试环境。
