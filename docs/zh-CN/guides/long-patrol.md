# 长时间巡检与错误排查

从仓库根目录运行以下离线示例。它读取一份固定日志，使用合成画面，无需启动游戏或 GPU。TOML 需要 Python 3.11 及以上版本，Python 3.10 可用 JSON 配置。

```shell
openplaytest validate examples/configs/long_patrol.toml
openplaytest run examples/configs/long_patrol.toml --loop 2 --export agent-brief,github-issue
```

示例故意不启动客户端，校验时会提示 `runner.client_cmd is empty`。在 `runs/long-patrol/<run_id>/` 打开 `report.html`。预期每轮 3 步通过，过滤 2 条噪声，4 次错误归为 2 个 P1。展开第一个问题能看到 `journal.py` 的异常行，第二个问题包含 3 个缺失资源。它们共享同一份证据。默认判定允许存在 P1，CI 可以单独设置阻断级别。

## 在启动前核对构建

把下面的选项合并到现有配置，路径指向游戏**实际加载**的文件。相对路径从 `runner.cwd` 解析。保持被测目录只读，让日志、缓存和报告写到目录外。

```toml
[runner]
cwd = "/content/game"
build_meta = { revision = "candidate-12", runtime = "wine" }
build_files = { server = "bin/server", scripts = "client/scripts" }
# 首轮确认版本后，把可信构建的摘要写入 expected_sha256。
# expected_sha256 = { scripts = "<64 位十六进制 SHA-256>" }
```

首次只设 `build_files` 会记录实际摘要。把可信基线的 `build_meta["sha256.scripts"]` 填入 `expected_sha256.scripts` 后，摘要不符、路径缺失或遇到链接都会阻止启动。报告中的 `build_preflight` 步骤会给出原因。目录按排序后的子目录和文件名遍历，对每个文件依次写入 UTF-8 相对路径、零字节和文件 SHA-256 原始字节，再对整个序列取 SHA-256。空目录不计入摘要。

Runner 插件还可在 `start()` 返回的 `build_meta` 中提供版本、GPU 和 Wine 等公开信息。相同标签以插件为准，`sha256.*` 留给框架。不要传令牌、用户信息、完整环境变量或命令输出。用 `openplaytest diff <基线目录> <候选目录> --out runs/diff` 对照两轮的构建信息。比较前先确认两轮均已结束。

## 让日志指向根因

```toml
[blackbox]
client_ignore_patterns = ['^STEP context ', '^ERROR: optional audio backend unavailable$']
server_ignore_patterns = ['^ERROR: known probe failed$']
normalize_resource_paths = true
cross_source_window_sec = 1.0
skip_existing_logs = true
max_dashcam_clips_per_run = 15
dashcam_dedupe_window_sec = 3.0
```

- 忽略规则按客户端和服务端分别匹配日志及插件事件，保留原始上下文和过滤统计。已识别为 P0 的事件不会被忽略。先用小样本核对规则，避免宽泛匹配。正则在每轮复用的隔离进程中运行，超时会保留已完成的结果并重建进程。
- Python Traceback 可跨轮询拼接。相同异常类型与末帧位置使用相同指纹。文件和适配器在时间窗内各观测到一次时只计一次，`meta.sources` 保留来源，`meta.paired_events` 记录配对次数。时间窗设为 0 可关闭配对。没有可识别末帧时按消息归组。
- 可选路径归组仅替换 `path=`、`file=` 和 `asset=` 的值。`meta.samples` 最多保留 3 条独立样本。需要逐个追踪资源时关闭此项。
- 同一步、同一操作在窗口内的多个问题共享证据。达到录像上限仍记录问题和可用的复现动作。上限为 0 会关闭自动录像，窗口为 0 会关闭共享。标准 P6 关键帧压缩为 PNG。
- `skip_existing_logs` 默认关闭。打开后，启动前标记现有日志末尾，适合追加写入的日志。配置了客户端或服务端命令时，CLI 从循环第二轮开始自动跳过旧日志。对离线历史文件保留默认设置。

## 中断、断连与覆盖率

```toml
[report]
checkpoint_after_step = true

[brain]
kind = "scripted"
min_successful_actions = 1
after_each_step = { op = "invoke", action = "dismiss_modals" }
script_steps = [
  { op = "invoke", action = "probe", label = "Journal", continue_on_error = true },
  { op = "get_state", teardown = {} }
]
```

每个已完成步骤用同目录临时文件原子替换 `patrol_result.json`。中间文件为 `partial=true`、`INCONCLUSIVE`，正常收尾后变成 `partial=false` 并生成最终报告。中间文件用于查看进度，不会恢复游戏进程。Lumine 2 的探索循环整体算一个步骤。自定义 Brain 可调用 `context.on_step(step)` 逐步上报。

`after_each_step` 调用游戏插件实现的清理动作，单步 `teardown` 可覆盖它，`{}` 表示跳过。清理失败会保留原错误并补充清理失败原因。最低成功操作数默认 0。开启后会排除拦截和软失败，未达标时报告 `action_coverage`。出现采集缺口、正则超时或收尾仍有积压时，`log_coverage` 会说明原因。没有硬失败或取消时，这些情况标为 `INCONCLUSIVE`。

若游戏能准确区分登录、换图和掉线，在已有 `[blackbox]` 中设置 `fail_on_disconnect = true`。插件可返回 `extra.net_connected = false`，也可提供只匹配**当前会话**的 `server_disconnect_patterns`。框架在下一次状态检查时停止后续脚本，无法中断已经阻塞的插件调用。共享服务端不要匹配所有玩家的断连行。数据契约见 [L2 协议](../PROTOCOL.md)。

## 命令行与云端

```shell
openplaytest run game.toml --output-dir runs/night --set runner.plugin_options.client_root=/content/game --env DISPLAY=:99 --skip-relogin --until-minutes 60 --export agent-brief,github-issue
openplaytest doctor --wine
openplaytest doctor --colab
openplaytest guardrail build/release --binary-fallback
```

`--set` 可重复，值优先按 JSON 解析，普通文本直接作为字符串。命令行覆盖环境变量和配置文件。`--env` 只传给 Runner，避免在命令行放密钥。`--skip-relogin` 仅关闭自动重登，脚本中显式写出的重登动作仍执行。`--export` 要求启用 JSON，只写本地草稿。

`--loop N` 最多跑 N 轮，不带 N 时持续到手动中止或本轮未通过。`--until-minutes` 控制新一轮的启动截止时间，正在运行的一轮可以完成。每轮独立启动、清理和输出。

`doctor --wine` 检查 Linux、当前显示连接、Wine 版本和可选依赖，`--colab` 还要求 NVIDIA GPU 可访问。请在目标容器中执行。DLL 和驱动清单只说明文件存在，实际渲染仍需游戏验证。

发行扫描默认严格。`--binary-fallback` 仅用于预期是文本、实际无法解码或含二进制控制字符的文件，分块匹配内置标记并记录 `binary_scanned_files`。不能解密或证明字节码内部没有测试逻辑。额外正则无法验证时仍会失败。
