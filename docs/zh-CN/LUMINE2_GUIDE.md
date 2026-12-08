# 在 OpenPlaytest 中接入 Lumine 2：为自主游戏智能体提供自动化 QA

[English](../guides/lumine2-integration.md) | **简体中文**

Lumine 2 通过游戏截图判断下一步，再用键盘和鼠标探索游戏。OpenPlaytest 把智能体的操作与客户端、服务端错误放进同一条时间线，方便 QA 团队回查回归发生前的行为。

## 运行 30 秒模拟服务演示

使用 Python 3.11 或更高版本，从仓库根目录运行。独立演示需要已包含 `examples/lumine2_integration/` 的 v0.2.0 源码。演示使用本地模拟服务，无需 GPU 或下载模型。

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e .
python examples/lumine2_integration/run_lumine2_demo.py
```

打开本次演示生成的 HTML 报告，查看操作时间线和客户端、服务端的缺陷记录。参数及输出示例见[独立演示说明](../../examples/lumine2_integration/README.md)。

如果当前源码尚未包含独立演示，可在同一目录用已有的探索配置跑通干跑流程。干跑会生成空动作块，并跳过模型请求。

```bash
openplaytest run examples/configs/lumine2_explore.toml
```

## 连接真实的 Lumine 2 GPU 服务

启动 GPU 服务，等 `GET /health` 返回就绪状态。下方 `http://127.0.0.1:8000` 仅用于本机回环演示。将本地服务根地址传给独立演示。桥接模块会自动拼接 `/reset` 和 `/v1/chat/completions`。

```bash
python examples/lumine2_integration/run_lumine2_demo.py --lumine2-url http://127.0.0.1:8000
```

连接远程 GPU 主机时，须使用 `https://` 或经过身份验证的 SSH／VPN 隧道。远程运行时，截图和目标提示词会离开测试机器并发送到 GPU 主机，使用隧道时也是如此。默认禁止使用非回环明文 HTTP。`OPENPLAYTEST_ALLOW_INSECURE_HTTP=1` 可显式允许不安全的 HTTP，仅用于受信任的测试环境。

要巡检真实游戏，可从[探索配置示例](../../examples/configs/lumine2_explore.toml)入手。设置 `runner.client_cmd`，为测试构建选择显示和输入环境，将 `brain.lumine2_dry_run` 设为 `false`，再通过 `brain.lumine2_base_url` 或 `OPENPLAYTEST_LUMINE2_URL` 指向 GPU 服务。先给智能体一个明确的目标，例如走到首个任务对话框。

## 从 5 Hz 画面采样追踪到 30 Hz 输入

默认目标频率为 5 Hz。每次推理会发送近期截图和当前目标，模型返回约 200 毫秒的操作，包括鼠标移动、滚轮，以及六段约 33 毫秒的键盘输入。OpenPlaytest 先记录 `lumine2_chunk`，再交给输入驱动执行。缺陷触发录制片段导出时，可在 `repro.jsonl` 中查看缺陷发生前的动作块。实际推理频率取决于服务响应时间。

## 用双端黑匣子关联日志

通过 `runner.client_log_path` 和 `runner.server_log_path` 分别采集测试客户端和沙箱服务端的输出。每次巡检为两端各用一个独立日志文件。遇到保存后客户端卡死时，先在同一时间窗口查找服务端的 RPC 错误或保存失败，再从录制时间线回溯触发问题的输入。

数据流和 HTTP 请求格式见[架构说明](ARCHITECTURE.md)和 [Lumine 2 桥接协议](PROTOCOL.md)。
