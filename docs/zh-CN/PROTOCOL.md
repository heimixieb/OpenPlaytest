# OpenPlaytest 协议规范

[English](../PROTOCOL.md) | **简体中文**

## 1. L2 语义 UI 树协议（`openplaytest-rpc/1.0`）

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
| `ping` | `{}` | `{"pong": true, "pid": 1234, "engine": "godot4", "ts": 1730000000.0}` |
| `get_state` | `{}` | `GameStateSnapshot` 字典（`scene`、`position`、`fps`、`memory_mb`、`active_panels`、`extra`） |
| `dump_ui` | `{"max_depth": 6}` | `{"elements": [UIElement, ...]}` |
| `invoke_action` | `{"action": "click", "target_id": "btn_bag"}` | `{"ok": true, "detail": "..."}` |
| `drain_errors` | `{}` | `{"errors": [LogEvent, ...]}` |
| `get_frame_stats` | `{}` | 可选，提供用于无头测试的合成帧或渲染帧统计 |
| `reload_or_relogin` | `{}` | 可选，触发无需重启客户端的重新登录 |
| `shutdown` | `{}` | 正常退出测试客户端 |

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
