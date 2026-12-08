# OpenPlaytest Protocol Specifications

**English** | [简体中文](zh-CN/PROTOCOL.md)

## 1. L2 Semantic UI Tree Protocol (`openplaytest-rpc/1.0`)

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
| `ping` | `{}` | `{"pong": true, "pid": 1234, "engine": "godot4", "ts": 1730000000.0}` |
| `get_state` | `{}` | `GameStateSnapshot` dict (`scene`, `position`, `fps`, `memory_mb`, `active_panels`, `extra`) |
| `dump_ui` | `{"max_depth": 6}` | `{"elements": [UIElement, ...]}` |
| `invoke_action` | `{"action": "click", "target_id": "btn_bag"}` | `{"ok": true, "detail": "..."}` |
| `drain_errors` | `{}` | `{"errors": [LogEvent, ...]}` |
| `get_frame_stats` | `{}` | Optional synthetic/render frame stats for headless testing |
| `reload_or_relogin` | `{}` | Optional soft relogin trigger |
| `shutdown` | `{}` | Graceful test-client exit |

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
