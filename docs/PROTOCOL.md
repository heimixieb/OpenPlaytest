# OpenPlaytest Protocol Specifications

**English** | [简体中文](zh-CN/PROTOCOL.md)

## 1. L2 Semantic UI Tree Protocol (`openplaytest-rpc/1.1`)

Transport: **TCP loopback (`127.0.0.1:<port>`)**, newline-delimited UTF-8 JSON (`\n` per message).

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
  "result": { ... },
  "error": null
}
```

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

---

## 2. Lumine 2 Native Bridge Protocol

OpenPlaytest's `Lumine2Client` speaks the official `LumineResearch/Lumine2` server API directly:

- `GET /health` — check server readiness and reasoning mode
- `POST /reset` — reset SASH episodic & sliding frame memory before a new run
- `POST /v1/chat/completions` — OpenAI-compatible multimodal request sending the latest 5Hz frame (base64 PNG/JPEG) + goal prompt

### 30Hz Action Chunk Mapping (200ms Step)

Each model step returns a 200ms control block containing:
- Relative mouse motion `(dx, dy)` and `wheel`
- Six 33ms keyboard sub-intervals (`key_chunks[0..5]`): keys held across consecutive chunks remain pressed; omitted keys are released.

OpenPlaytest parses this into `ActionChunk30Hz`, feeds it to `InputDriver.execute_chunk_30hz()` (Win32 or Linux X11 `xdotool`), and simultaneously logs it into `RingBufferRecorder` so any triggered bug preserves an exact replayable input trace.
