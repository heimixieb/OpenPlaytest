# Lumine 2 + OpenPlaytest

Run from the repository root with Python 3.10 or newer. The local run starts a
loopback mock and the headless TownSquare game. It needs no GPU or package
installation.

在仓库根目录使用 Python 3.10 或更高版本运行。本地模式会启动回环地址上的
模拟服务和无界面的 TownSquare 游戏，无需 GPU 或安装依赖。

```sh
python examples/lumine2_integration/run_lumine2_demo.py
```

To use a running `LumineResearch/Lumine2` GPU server, pass its base URL.
Replace `<gpu-host>` with the server's hostname or IP address.

要连接已启动的 `LumineResearch/Lumine2` GPU 服务，请传入服务根地址，
将 `<gpu-host>` 替换为服务器的主机名或 IP 地址。

```sh
python examples/lumine2_integration/run_lumine2_demo.py --lumine2-url http://<gpu-host>:8000 --steps 150
```

Both modes send synthetic game frames to Lumine 2 and apply returned WASD and
menu keys through TownSquare's adapter. The demo triggers a broken Journal, a
server RPC error, and a wall collision to exercise the Dual-Side Blackbox and
sentinels. Each run writes `report.html`, `PATROL_REPORT.md`, and
`patrol_result.json` under `runs/lumine2-demo/<run-id>/`. Use `--out` to
choose another output directory.

两种模式都会向 Lumine 2 发送合成游戏帧，并通过 TownSquare 的适配器执行
模型返回的 WASD 和菜单按键。示例会触发日志面板故障、服务端 RPC 错误和撞墙，
用于展示双端黑盒与哨兵。每次运行都会在 `runs/lumine2-demo/<run-id>/` 下生成
`report.html`、`PATROL_REPORT.md` 和 `patrol_result.json`，可通过 `--out`
指定其他输出目录。
