# OpenPlaytest 协议规范

[English](../PROTOCOL.md) | **简体中文**

## 1. L2 语义 UI 树协议（`openplaytest-rpc/1.1`）

通过 **TCP 回环地址（`127.0.0.1:<port>`）**传输。消息采用 UTF-8 JSON，每条消息以换行符（`\n`）分隔。

引擎适配器需要同时满足以下构建与启用条件。

- **Godot 4**：Debug 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。
- **Unity**：Editor 或 Development 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。
- **Unreal Engine 5**：非 Shipping 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 或 `-OpenPlaytestAdapter` 二选一（Play In Editor 同样需要显式启用），以及非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。

手动启动游戏或编辑器时，由操作者在启动环境中设置这些变量。由 OpenPlaytest 启动游戏时，将变量写入 `[runner.env]`。OpenPlaytest 使用与游戏相同的令牌。三个引擎的监听器均绑定 `127.0.0.1`。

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
  "result": {"elements": []},
  "error": null
}
```

此 `dump_ui` 示例返回空 UI 树。`result` 的内容随方法而变化。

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

### 可选的连接状态和错误采集字段

能确定连接状态时，通过 `get_state.extra.net_connected` 或顶层 `net_connected` 返回布尔值。登录、换图等状态不明时省略该字段。只有确定当前会话断连才返回 `false`。开启 `blackbox.fail_on_disconnect` 后框架才会据此停止。

`drain_errors` 可在原有字段基础上携带聚合次数和累计丢失数。

```json
{
  "errors": [
    {"ts": 1620000005.2, "source": "client", "level": "ERROR", "message": "KeyError: journal",
     "stack": "  File \"menu.py\", line 83, in show", "first_ts": 1620000000.1, "count": 877,
     "samples": ["KeyError: red", "KeyError: blue"]}
  ],
  "dropped_error_count": 2
}
```

可选的 `samples` 最多保留同一签名下的三个字符串样本，不额外增加次数。整批事件与对应日志的时间跨度在配置窗口内时，框架按实际次数配对。跨度超过窗口的批次独立计数。

`ts` 为末次发生时间，使用 Unix 秒。`count` 是上一次读取后新增的次数，必须是正整数。建议在写入传输缓冲区前按签名计数，每个签名只保留有限样本。未聚合的事件可按来源提供连续递增的整数 `seq`，框架由相邻记录识别缺口。若首批已丢记录，可在首条保留事件上填入增量 `dropped_before`。`dropped_error_count` 是本轮累计丢失数，也可由 `get_state.extra` 上报。框架取累计上报数和推断缺失数中的较大值，避免重复计数。旧插件未提供这些字段时，框架无法自动识别上游丢失。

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

### 可选帧采集与时间倍率（1.1）

这两个可选方法扩展了 `openplaytest-rpc/1.1`。连接时通过 `ping` 发现能力，仅在
`supports("capture_frame")` 或 `supports("set_time_scale")` 为真时调用对应方法。
服务端可以向 `capabilities` 数组追加其中任意名称。Python `L2AdapterServer` 自动声明
已注册处理器对应的可选能力，显式传入能力列表时也会追加。未注册这两个处理器的服务端
沿用原有默认能力。

| 方法 | 参数 | 结果 |
| :--- | :--- | :--- |
| `capture_frame` | `{"max_width": 960, "format": "png"}` | `{"width": 960, "height": 540, "format": "png", "data_b64": "<Base64 PNG>"}` |
| `set_time_scale` | `{"scale": 2.0}` | `{"ok": true, "scale": 2.0}` |

`capture_frame` 采集已渲染的游戏视口。宽高为正整数像素值，必须与解码后的图像一致。
`data_b64` 为标准 Base64 编码的 PNG 字节。`max_width` 默认为 960，必须为正数。
引擎适配器将采集宽度限制在 960 像素以内，保持宽高比并进行整数取整，避免放大小图。
仅支持 `format="png"`，其他格式通过响应外层的 `error` 报错。
无头进程或视口不可用时返回常规 RPC 错误。Unity 在主线程的帧渲染结束后截图，包含叠加 UI。

通过 `ScreenCapturer(adapter=client)` 或 `set_adapter(client)` 关联适配器。
`prefer_in_game_capture=True` 为默认值，协商支持截图能力时优先尝试 RPC 截图。
PNG 分析使用内置零依赖 RGB/RGBA 解码器及现有图像统计函数。
成功帧包含 `meta["capture_source"] = "rpc_capture_frame"`。
能力缺失、结果为空或采集与解码过程中出现任何错误时，自动沿用现有操作系统截图路径。
显式传入的合成图像优先。设置 `prefer_in_game_capture=False` 可直接使用现有操作系统截图路径。

`set_time_scale` 接受有限数值 `scale`。引擎适配器将其限制在 `[0.1, 10.0]`，
并返回实际应用值。Unreal Engine 的世界设置可能进一步限制该值。
使用 `1.0` 恢复正常模拟速度。该方法调整引擎模拟时间，帧时间戳使用墙钟时间。

消息外层及协议版本兼容 1.0 和较早的 1.1 服务端。客户端仅依据声明的能力启用新方法，
协议版本及旧版的 7 项默认能力均不会隐式启用它们。能力缺失时，Python
`capture_frame()` 返回 `None`，`set_time_scale()` 返回
`{"ok": false, "supported": false}`，均无需发送对应 RPC。
1.0 客户端可忽略新增能力名称。

新增方法通过与现有方法相同的鉴权分派路径执行。

### 显式选择语义暴露对象的最佳实践（Opt-In Semantic Exposure Best Practice）

游戏团队应仅暴露交互式 UI 节点和明确选择加入的世界对象。
通过允许列表、组件、分组或元数据标记选择需要暴露语义的世界对象。
提供稳定标识、可操作角色、可见性、启用状态、边界以及执行测试动作所需的最少状态。
将遍历入口限定在已选对象，并限制深度和结果大小。
避免倾倒整个场景图，以减少消息体积和无关内部状态的暴露。
集成适配器时，将选定的语义暴露范围与已注册的动作处理器一同审查。

---

## 2. Lumine 2 原生桥接协议

`http://127.0.0.1:<port>` 仅用于本机回环演示。连接远程 GPU 主机时，须使用 `https://` 或经过身份验证的 SSH／VPN 隧道。远程运行时，截图和目标提示词会离开测试机器并发送到 GPU 主机，使用隧道时也是如此。默认禁止使用非回环明文 HTTP。`OPENPLAYTEST_ALLOW_INSECURE_HTTP=1` 可显式允许不安全的 HTTP，仅用于受信任的测试环境。

OpenPlaytest 的 `Lumine2Client` 直接调用官方 `LumineResearch/Lumine2` 服务端 API：

- `GET /health` 检查服务是否就绪及其推理模式。
- `POST /reset` 在新一轮运行前重置 SASH 情景记忆和滑动窗口帧记忆。
- `POST /v1/chat/completions` 发送兼容 OpenAI 的多模态请求，包含以 5 Hz 采集的最新一帧（Base64 编码的 PNG/JPEG）和目标提示词。

### 30 Hz 动作块映射（每步 200 ms）

模型每步返回一个覆盖 200 ms 的控制块，包含：

- 鼠标相对位移 `(dx, dy)` 和滚轮量 `wheel`。
- 6 个各为 33 ms 的键盘子区间（`key_chunks[0..5]`）。连续区间中都有的键保持按下，未列出的键则释放。

OpenPlaytest 将控制块解析为 `ActionChunk30Hz`，交给 `InputDriver.execute_chunk_30hz()`（Win32 或 Linux X11 `xdotool`）执行，同时写入 `RingBufferRecorder`。触发缺陷时，可以保留精确、可回放的输入轨迹。
