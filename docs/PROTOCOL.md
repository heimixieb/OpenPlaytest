# OpenPlaytest Protocol Specifications

**English** | [简体中文](zh-CN/PROTOCOL.md)

## 1. L2 Semantic UI Tree Protocol (`openplaytest-rpc/1.1`)

Transport: **TCP loopback (`127.0.0.1:<port>`)**, newline-delimited UTF-8 JSON (`\n` per message).

For engine adapters, the build and activation requirements are cumulative:

- **Godot 4** requires a Debug build, `OPENPLAYTEST_ADAPTER_ENABLED=1`, and a non-empty `OPENPLAYTEST_ADAPTER_TOKEN`.
- **Unity** requires the Editor or a Development build, `OPENPLAYTEST_ADAPTER_ENABLED=1`, and a non-empty `OPENPLAYTEST_ADAPTER_TOKEN`.
- **Unreal Engine 5** requires a non-Shipping build, either `OPENPLAYTEST_ADAPTER_ENABLED=1` or `-OpenPlaytestAdapter` (including Play In Editor), and a non-empty `OPENPLAYTEST_ADAPTER_TOKEN`.

For a manually launched game or editor, the operator provides these variables in the launch environment. For a game started by OpenPlaytest, set them in `[runner.env]`. OpenPlaytest must use the same token as the game. All three listeners bind to `127.0.0.1`.

### Request Envelope
```json
{
  "id": "req-0001",
  "token": "<shared-ephemeral-token>",
  "method": "dump_ui",
  "params": {}
}
```

### Response Envelope
```json
{
  "id": "req-0001",
  "ok": true,
  "result": {"elements": []},
  "error": null
}
```

This `dump_ui` example shows an empty UI tree. The contents of `result` vary by method.

### Standard Methods (8 Minimal Primitives)

| Method | Params | Result |
| :--- | :--- | :--- |
| `ping` | `{}` | `pong`, `protocol_version`, `capabilities`, `pid`, `engine`, and `ts` |
| `get_state` | `{}` | `GameStateSnapshot` dict (`scene`, `position`, `fps`, `memory_mb`, `active_panels`, `extra`) |
| `dump_ui` | `{"max_depth": 6}` | `{"elements": [UIElement, ...]}` |
| `invoke_action` | `{"action": "click", "target_id": "btn_bag"}` | `{"ok": true, "detail": "..."}` |
| `drain_errors` | `{}` | `{"errors": [LogEvent, ...]}` |
| `get_frame_stats` | `{}` | Optional synthetic/render frame stats for headless testing |
| `reload_or_relogin` | `{}` | Optional soft relogin trigger |
| `shutdown` | `{}` | Graceful test-client exit |

### Optional connection and error coverage fields

Use `get_state.extra.net_connected` or a top-level `net_connected` boolean when the connection is known. Omit it during ambiguous transitions. Set it to `false` only for a disconnected session. The runner must enable `blackbox.fail_on_disconnect` to stop on this signal.

`drain_errors` can return event counts and a cumulative loss counter alongside its usual fields.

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

Optional `samples` holds up to three strings for one signature. Samples add no occurrences. A batch can pair with matching log entries up to its count when their full time range fits the configured window. Longer batches keep their own count.

`ts` is the last occurrence in Unix seconds. `count` is a positive delta since the previous drain. Keep a bounded set of samples per signature and accumulate counts before the transport buffer can overflow. For unaggregated streams, an optional increasing integer `seq` per source detects gaps between received records. Set `dropped_before` to a nonnegative delta on the first retained event if the initial gap is known. Report `dropped_error_count` as a cumulative counter for this run, optionally in `get_state.extra`. The framework takes the larger of reported and inferred losses to avoid counting the same gap twice. Integrations reporting none of these fields cannot detect upstream loss automatically.

### Capability Negotiation

The client sends `ping` with empty parameters when connecting. A 1.1 server returns
the following fields in `result`:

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

The example lists all seven standard capability names. Servers can advertise a subset
or custom method names. An explicit `[]` advertises zero capabilities. Clients can use
`supports(method)` to check the advertised list.

The request and response envelopes are identical in 1.0 and 1.1. A 1.0 client can
continue to use `pong` and ignore the new fields. When a legacy server omits
`capabilities`, the Python client treats it as 1.0, assumes the seven standard
capabilities, and sets `capabilities_negotiated` to `False`. The inferred list may
include optional methods that the legacy server does not implement.

### Optional Frame Capture and Time Scale (1.1)

These optional methods extend `openplaytest-rpc/1.1`. Discover them through `ping`
and call them only when `supports("capture_frame")` or `supports("set_time_scale")`
is true. A server may append either name to its `capabilities` array. Python
`L2AdapterServer` automatically advertises each registered optional handler,
including when an explicit capability list is supplied. Its existing default
capabilities remain the same for servers without these handlers.

| Method | Params | Result |
| :--- | :--- | :--- |
| `capture_frame` | `{"max_width": 960, "format": "png"}` | `{"width": 960, "height": 540, "format": "png", "data_b64": "<base64 PNG>"}` |
| `set_time_scale` | `{"scale": 2.0}` | `{"ok": true, "scale": 2.0}` |

`capture_frame` captures the rendered game viewport. Width and height are positive
pixel dimensions matching the decoded image. `data_b64` contains standard Base64
PNG bytes. `max_width` defaults to 960 and must be positive. Engine adapters cap
capture width at 960 pixels, preserve aspect ratio with integer rounding, and
avoid upscaling. They support `format="png"` and report other formats through the
response envelope's `error`. A headless process or unavailable viewport returns a
regular RPC error. Unity captures on the main thread after the rendered frame,
including overlay UI.

Pass an adapter to `ScreenCapturer(adapter=client)` or call `set_adapter(client)`.
With `prefer_in_game_capture=True` (the default), supported RPC capture is tried
before OS capture. PNG analysis uses the built-in zero-dependency RGB/RGBA decoder
and existing image statistics. Successful frames carry
`meta["capture_source"] = "rpc_capture_frame"`. Unsupported capture, a missing
result, or any capture/decode error follows the existing OS capture path.
Explicit synthetic input takes precedence. Set `prefer_in_game_capture=False`
to select the existing OS capture path directly.

`set_time_scale` accepts a finite numeric `scale`. Engine adapters clamp it to
`[0.1, 10.0]` and return the applied value. Unreal Engine can further constrain
that value through world settings. Use `1.0` to restore normal simulation speed.
This controls engine simulation time. Frame timestamps use wall-clock time.

The wire envelopes and version remain compatible with 1.0 and older 1.1 servers.
Neither new capability is inferred from the protocol version or the legacy
seven-capability fallback. When absent, Python `capture_frame()` returns `None`
and `set_time_scale()` returns `{"ok": false, "supported": false}` without sending
the optional RPC. A 1.0 client can ignore the added capability names.

The new methods use the same authenticated dispatch as the existing methods.

### Opt-In Semantic Exposure Best Practice

Game teams should expose only interactive UI nodes and explicitly opted-in world
objects. Use an allowlist, component, group, or metadata flag to choose world
objects for semantic exposure. Include stable identifiers, actionable roles,
visibility, enabled state, bounds, and the minimal state needed for test actions.
Keep traversal rooted in these selected objects and apply depth and size limits.
Avoid dumping the entire scene graph, which increases payload size and exposes
irrelevant internal state. Review the selected semantic surface alongside the
registered action handlers when integrating the adapter.

---

## 2. Lumine 2 Native Bridge Protocol

Use `http://127.0.0.1:<port>` for local loopback demos. For a remote GPU host, require `https://` or an authenticated SSH or VPN tunnel. In a remote run, screenshots and goal prompts leave the test machine and reach the GPU host, including through a tunnel. Non-loopback plain HTTP is blocked by default. `OPENPLAYTEST_ALLOW_INSECURE_HTTP=1` explicitly opts into insecure HTTP and belongs only in a trusted test environment.

OpenPlaytest's `Lumine2Client` speaks the official `LumineResearch/Lumine2` server API directly:

- `GET /health` — check server readiness and reasoning mode
- `POST /reset` — reset SASH episodic & sliding frame memory before a new run
- `POST /v1/chat/completions` — OpenAI-compatible multimodal request sending the latest 5Hz frame (base64 PNG/JPEG) + goal prompt

### 30Hz Action Chunk Mapping (200ms Step)

Each model step returns a 200ms control block containing:
- Relative mouse motion `(dx, dy)` and `wheel`
- Six 33ms keyboard sub-intervals (`key_chunks[0..5]`): keys held across consecutive chunks remain pressed; omitted keys are released.

OpenPlaytest parses this into `ActionChunk30Hz`, feeds it to `InputDriver.execute_chunk_30hz()` (Win32 or Linux X11 `xdotool`), and simultaneously logs it into `RingBufferRecorder` so any triggered bug preserves an exact replayable input trace.
