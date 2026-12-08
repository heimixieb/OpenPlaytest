# OpenPlaytest 协议规范

[English](../PROTOCOL.md) | **简体中文**

## 1. L2 语义 UI 树协议（`openplaytest-rpc/1.1`）

通过 **TCP 回环地址（`127.0.0.1:<port>`）**传输。消息采用 UTF-8 JSON，每条消息以换行符（`\n`）分隔。

### 请求格式

```json
{
  "id": "req-0001",
  "token": "<shared-ephemeral-token>",
  "method": "dump_ui",
  "params": {}
}
```

### 响应格式

```json
{
  "id": "req-0001",
  "ok": true,
  "result": { ... },
  "error": null
}
```

### 标准方法（8 个基本操作）

| 方法 | 参数 | 结果 |
| :--- | :--- | :--- |
| `ping` | `{}` | `pong`、`protocol_version`、`capabilities`、`pid`、`engine` 和 `ts` |
| `get_state` | `{}` | `GameStateSnapshot` 字典（`scene`、`position`、`fps`、`memory_mb`、`active_panels`、`extra`） |
| `dump_ui` | `{"max_depth": 6}` | `{"elements": [UIElement, ...]}` |
| `invoke_action` | `{"action": "click", "target_id": "btn_bag"}` | `{"ok": true, "detail": "..."}` |
| `drain_errors` | `{}` | `{"errors": [LogEvent, ...]}` |
| `get_frame_stats` | `{}` | 可选，提供用于无头测试的合成帧或渲染帧统计 |
| `reload_or_relogin` | `{}` | 可选，触发无需重启客户端的重新登录 |
| `shutdown` | `{}` | 正常退出测试客户端 |

### 能力协商

客户端连接时发送参数为空对象的 `ping` 请求。1.1 服务端在 `result` 中返回以下字段。

```json
{
  "pong": true,
  "protocol_version": "1.1",
  "capabilities": [
    "get_state", "dump_ui", "invoke_action", "drain_errors",
    "get_frame_stats", "reload_or_relogin", "shutdown"
  ],
  "pid": 1234,
  "engine": "godot4",
  "ts": 1730000000.0
}
```

示例列出了全部 7 个标准能力名称。服务端可以声明其中一部分，也可以声明自定义方法名。
显式返回 `[]` 表示未声明任何能力。客户端可以通过 `supports(method)` 查询声明的能力。

1.0 和 1.1 的请求与响应外层格式一致。1.0 客户端可以继续读取 `pong`，并忽略新增字段。
旧服务端省略 `capabilities` 时，Python 客户端按 1.0 处理，默认推定支持上述 7 个标准能力，
并将 `capabilities_negotiated` 设为 `False`。推定列表可能包含旧服务端未实现的可选方法。

---

## 2. Lumine 2 原生桥接协议

OpenPlaytest 的 `Lumine2Client` 直接调用官方 `LumineResearch/Lumine2` 服务端 API：

- `GET /health` 检查服务是否就绪及其推理模式。
- `POST /reset` 在新一轮运行前重置 SASH 情景记忆和滑动窗口帧记忆。
- `POST /v1/chat/completions` 发送兼容 OpenAI 的多模态请求，包含以 5 Hz 采集的最新一帧（Base64 编码的 PNG/JPEG）和目标提示词。

### 30 Hz 动作块映射（每步 200 ms）

模型每步返回一个覆盖 200 ms 的控制块，包含：

- 鼠标相对位移 `(dx, dy)` 和滚轮量 `wheel`。
- 6 个各为 33 ms 的键盘子区间（`key_chunks[0..5]`）。连续区间中都有的键保持按下，未列出的键则释放。

OpenPlaytest 将控制块解析为 `ActionChunk30Hz`，交给 `InputDriver.execute_chunk_30hz()`（Win32 或 Linux X11 `xdotool`）执行，同时写入 `RingBufferRecorder`。触发缺陷时，可以保留精确、可回放的输入轨迹。
