**English** | [简体中文](../zh-CN/guides/real-3d-mmo-case-study.md)

# Automated QA for a production 3D MMO sandbox

The field setup paired a Windows DX9/DX11 retail client with a local sandbox server and disposable accounts. A run had to answer three questions from one set of artifacts: did the game actually start, did the same defect recur, and could the player return to the world after losing the client? The v0.2.x work made those failures observable. The v0.3.0 workflow uses that evidence to reproduce defects against a candidate build and gate visual and multiplayer behavior.

Executable names, scene names, action names, and log examples below are anonymized. The TOML uses the actual OpenPlaytest schema and assumes a local `sandbox_qa` integration implementing the example contracts.

## Setup

The integration lived alongside the test harness. The production retail client binaries stayed intact. The runner plugin pointed the client at the local server, owned the process lifecycle and both log paths, and returned the PID of the process that owned the render window. The adapter plugin mapped sandbox operations to L2 actions and exposed the active scene through `get_state`. The capture plugin wrapped `ScreenCapturer` with the render PID and explicit window capture settings. Adapter and capture factories can accept the active `runner`, so they can use the same launch metadata.

```mermaid
flowchart LR
    P[Scripted patrol] --> R[Runner plugin]
    R --> C[Windows DX9/DX11 client]
    R --> S[Local sandbox server]
    C <-->|Game protocol| S
    P --> A[Adapter plugin]
    A -->|Actions and scene state| C
    P --> W[Capture plugin]
    W -->|Render PID and HWND| C
    W --> E[Run artifacts]
    C -->|Client log| B[Dual-side blackbox]
    S -->|Server log| B
    B -->|Findings and context| E
    E --> H[Agent brief and patch]
    H --> V[Candidate replay and visual diff]
```

Save the following as `openplaytest.toml` in the harness directory. Point the launch commands at your sandbox binaries. Expose `open_inventory` through your adapter and have it report `TownSquare` only once the character is playable. The capture factory should forward `backend`, `target_pid` and `allow_desktop_fallback` to its capturer. Install Pillow in the harness environment for the window-rectangle fallback.

```toml
project_name = "a production 3D MMO sandbox"

[runner]
backend = "windows_vdd"
cwd = "."
plugin = "sandbox_qa:make_runner"
client_cmd = ['.\sandbox\client.exe']
server_cmd = ['.\sandbox\server.exe']
client_log_path = "runs/client.log"
server_log_path = "runs/server.log"

[adapter]
level = "L2"
plugin = "sandbox_qa:make_adapter"
timeout_sec = 20.0

[capture]
backend = "printwindow"
plugin = "sandbox_qa:make_capturer"
allow_desktop_fallback = false

[blackbox]
correlation_window_sec = 5.0
client_error_patterns = ['(?i)\b(?:lua error|traceback|[a-z]*exception|[a-z]*error)\b']
server_error_patterns = ['(?i)\brpc ignored method_id=', '(?i)\b(?:error|fatal|deadlock|save failed)\b']
relogin_deadlock_check = true
expected_scene_pattern = '^TownSquare$'

[brain]
kind = "scripted"
script_steps = [
  { op = "wait_for_scene", scene = "TownSquare", timeout_sec = 15.0 },
  { op = "invoke", action = "open_inventory", label = "open_inventory" },
  { op = "snapshot", label = "inventory_hud" },
  { op = "restart_client_and_verify", label = "forced_relogin" },
]
```

Run these from the signed-in Windows session that will launch the client. `validate --load-plugins` imports and executes trusted plugin module code. The default `validate` checks the config statically. The patrol exercises the runtime integration. See the [plugin and Windows capture guide](headless-python-game-testing.md) and the [L2 adapter protocol](../PROTOCOL.md).

```powershell
openplaytest doctor
openplaytest validate --load-plugins .\openplaytest.toml
openplaytest run .\openplaytest.toml
```

## Sanitized Quantitative Validation Results (Cloud GPU Wine + DXVK + Xvfb)

The cloud run exercised a real 32.9 GB Windows 3D MMO client against a Go sandbox server. It ran on an Ubuntu Colab runtime with an NVIDIA Tesla T4 (15,360 MiB VRAM), Wine 11.23 WoW64, DXVK 3.2, a 1600×900 Xvfb display, and ffmpeg for replay encoding.

| Measurement | Observed result |
| --- | --- |
| Full patrol | 590.81 s across 21 steps. Login to the playable 3D world took 202.06 s. The patrol moved in four directions, interacted with an entity, collected a 67.7 KB live UI tree dump, and probed six UI panels. |
| Kill-and-relogin deadlock check | **PASS** in 168.98 s. The client returned to the playable 3D world after being forcibly terminated. |
| Frame telemetry | 21 frames sampled. FPS was 8.20 minimum, 73.61 average, and 90.29 maximum. A low-FPS drop automatically triggered Dashcam, which produced a 1600×900 keyframe and a 401 KB `replay.mp4`. |
| Frame integrity | All 21 sampled frames (100%) showed rendered 3D content. Pixel standard deviation ranged from 35 to 67, with zero black or blank false frames on Xvfb. |
| Defects caught | Six distinct client/server exception classes were detected. Examples include `KeyError`, `TypeError`, `ImportError`, `AttributeError`, and ignored server RPCs. |

On Windows, the DX9 client crashed during startup on the isolated service desktop and initialized successfully on a signed-in interactive desktop. The separate Wine run initialized and captured rendered frames on Xvfb. The frame integrity figures apply to that Xvfb run.

### v0.4.0 Scale Hardening Before/After Table

| Measurement | Before | After v0.4.0 hardening |
| --- | --- | --- |
| `report.html` with 2,268 startup log lines and 64 findings | 28.84 MB | < 1.2 MB |
| `agent_brief.md` / `github_issue.md` | 11.12 MB, about 170× GitHub's 64 KB limit | < 60 KB with a strict output budget |
| `diff_report.html` with three 1600×900 snapshots | 29.28 MB | < 1.5 MB |
| Single-image 1600×900 visual diff | 2.42 s | < 0.06 s using the Pillow C fast path |
| Progress during the roughly 10-minute run | 0 lines, risking a CI inactivity timeout | Live step updates plus a heartbeat every 20 s |

### Sanitized patrol summary and configuration

This static JSON excerpt summarizes the observed run for sharing. Field names are illustrative and game-specific data is omitted.

```json
{
  "duration_sec": 590.81,
  "steps": 21,
  "login_to_world_sec": 202.06,
  "ui_tree_dump_kb": 67.7,
  "ui_panel_probes": 6,
  "kill_and_relogin": {"status": "PASS", "duration_sec": 168.98},
  "frames_sampled": 21,
  "fps": {"min": 8.20, "avg": 73.61, "max": 90.29},
  "frame_integrity": {"rendered": 21, "black_or_blank": 0, "pixel_std_dev_min": 35, "pixel_std_dev_max": 67},
  "dashcam": {"trigger": "low_fps", "keyframe_size_px": [1600, 900], "video": "replay.mp4", "video_kb": 401},
  "distinct_defect_classes": 6
}
```

Merge these v0.4.0 settings into the corresponding tables in your harness config. Set the invariant's state path and expected value to match your adapter. The example assumes that `get_state().extra.world_ready` is true throughout the gameplay phase being monitored. The context limit bounds the log excerpt, and the capture preference uses in-game frames when the adapter provides them.

```toml
[blackbox]
max_context_lines = 20

[capture]
prefer_in_game_capture = true

[[sentinels.invariants]]
name = "world_ready"
path = "extra.world_ready"
equals = true
```

## 1. Startup crash on an isolated desktop

The first symptom was an adapter connection timeout. The runner's child process had actually exited during GUI startup with NTSTATUS `0xC000041D` (`STATUS_FATAL_USER_CALLBACK_EXCEPTION`). Launching the same client from a service put window creation and DirectX initialization on an isolated desktop. The same launch on the signed-in interactive desktop got through initialization. The status describes an exception escaping a user-mode callback and identifies the failure class. The launch environment explained why it happened in this run.

In v0.2.0, `openplaytest doctor` started querying the current thread's desktop with `GetThreadDesktop` and inspecting its name. An isolated desktop warning is actionable before the game starts. Launch the patrol in the signed-in user's interactive `Default` desktop. A virtual display driver supplies a monitor on that desktop.

The startup path consults the runner's `crash_diagnostics()` or `exit_codes()` when launch or adapter connection fails. An observed process exit becomes a P0 `CRASH_OR_HANG` finding. v0.2.1 keeps the failing stage and Windows exit code on one line in `sample_message` and `StepResult.detail`, with up to 20 lines from each configured log in `client_context` and `server_context`. The custom runner should expose the child exit code and either supply those tails or let the orchestrator read them from the configured paths. This lets the v0.3.0 export retain the server startup context even when the client dies before it can write a useful trace.

## 2. Window-scoped capture across DX9 restarts

The render PID changed on restart, and the original HWND could no longer identify the current client window. A generic desktop fallback in that interval could put unrelated windows in the report. Run the capturer with `backend = "printwindow"` and `CaptureConfig.allow_desktop_fallback = false`. Return the **render** PID as `client_pid` from the runner's restart method. From v0.2.1, the watchdog calls `rebind_target(target_pid)` when available, clearing the old HWND so the next frame resolves the new window. An explicit window backend also keeps capture scoped while the PID is unavailable.

A legacy DX9 window could return success from `PrintWindow` with an all-black RGB buffer. v0.2.1 detects that buffer and automatically tries Pillow `ImageGrab` on the window rectangle. That fallback samples visible screen pixels within the bounds, so overlapping windows can still contaminate the frame. Keep the game visible and unobstructed on the QA display. Check the named snapshot before using it as a baseline. An unavailable fallback can leave a black frame, and failed grabs can produce a synthetic placeholder.

## 3. Correlating a UI exception with a server RPC

Opening an inventory panel surfaced a Lua/Python UI exception. The server log showed that it ignored an unregistered RPC invoked by the same interaction. The following excerpts illustrate the timing and the volatile values retained in the evidence.

```text
12:40:17.182 server rpc ignored method_id=701 session=9ef0d724c6164562
12:40:17.401 client Lua error: inventory response missing request=1f036dc2-5b28-4dd4-9c65-2ec3eaf0bd7a
```

`DualSideBlackbox` retains context lines from both sides and attaches the lines available within ±5 seconds of the finding. Tailed files are timestamped at poll time, while adapter events can carry their own timestamps. Flush both logs promptly and poll around the triggering step. Nearby events provide a lead. The raw RPC method and request/session identifiers let an engineer confirm the pairing when concurrent calls share the same time window.

v0.2.1 extends `normalize_fingerprint` to replace UUIDs and long hexadecimal session IDs with stable tokens before hashing the normalized message with its source and category. The same defect with fresh IDs then keeps its identity in `openplaytest diff`. The raw sample and contextual logs still retain the original values. Collect baseline and candidate with the same OpenPlaytest version and logging format so the comparison uses the same normalization rules.

## 4. Forced kill and relogin after a save deadlock

A graceful logout exercised a cleanup path that an abrupt client exit could skip. For this scenario, implement `runner.restart_client()` to force-stop the render client and relaunch it with the same sandbox character while keeping the server and its save state alive. Drive the character through an operation that dirties its save before the restart. The failure under test is a stale character session that accepts a connection yet never finishes entering the world.

`restart_client_and_verify` invokes `Watchdog.verify_relogin`. v0.2.1 starts a monotonic deadline from `adapter.timeout_sec` before the restart and passes only the remaining time to `adapter.connect()`. It fails immediately if `reload_or_relogin()` returns `{"ok": false, "error": "..."}`. After a successful relogin request it polls `get_state().scene`; the anchored `expected_scene_pattern` in the example requires the playable scene. An empty scene, a character-select scene, or a mismatched map therefore fails the scenario. Keep plugin calls bounded as well. The watchdog's deadline cannot interrupt a blocking plugin method.

## 5. From field evidence to v0.3.0 regression gates

### Export the finding and replay it

Use a saved failing run and a candidate config pointed at the patched build. Keep the action names and fixture compatible with the recorded trace. The agent brief packages the finding fingerprint, available repro actions, client context, correlated server lines, and evidence paths. If the log finding lacks replayable actions, preserve the triggering scripted sequence with the handoff and capture a replayable reproduction before relying on automated verification. Review exported paths, logs, and screenshots for sensitive content before sharing the brief.

```powershell
$baseline = Read-Host 'Failing run directory or patrol_result.json'
$fingerprint = Read-Host 'Finding fingerprint from the run'
openplaytest export $baseline --format agent-brief --finding $fingerprint --config .\candidate.toml --out .\agent-brief.md
openplaytest repro-verify $baseline --config .\candidate.toml --finding $fingerprint --out .\runs\verify
```

The equivalent MCP call is `playtest_export_agent_brief` with `run_dir`, `finding`, and `format = "agent-brief"`. Re-verification reports `STILL_REPRODUCING` when the target finding recurs and `VERIFIED_FIXED` when the replay completes without the match. Missing replay steps or a startup failure before replay can yield `INCONCLUSIVE`. Check the candidate steps and scene as part of patch review, especially if the patch changes error wording.

### Keep a visual baseline for the HUD

Run the full patrol against the patched client to produce the same named `inventory_hud` snapshot. Use the same resolution, UI scale, and scene state. This example gates new P1-or-higher findings and a changed-pixel budget of 0.5%. It masks only a 96×24-pixel clock at the given top-left coordinates. Adjust the rectangle to the actual snapshot and inspect the diff heatmap if the gate fails.

```powershell
openplaytest run .\candidate.toml
$candidate = Read-Host 'Candidate run directory or patrol_result.json'
openplaytest diff $baseline $candidate --fail-on-new P1 --max-visual-diff 0.5 --ignore-region '16,16,96,24' --out .\runs\diff
```

### Exercise room membership and trade with two clients

Copy the sandbox config to `coop.toml`, disable `blackbox.relogin_deadlock_check` for this scenario, and append these tables. Give the clients separate accounts, windows, and adapter instances. The stress runner assigns each slot its own loopback adapter port and token, and launches one shared server from `runner.server_cmd`. The sandbox server command should be independently launchable, and the per-client runner should attach to that server. Implement the example actions and expose the authoritative room ID and committed transaction count in each adapter's `get_state().extra`. Use a fresh room for each run so a successful trade should produce exactly one commit.

```toml
[multi_client]
shared_server = true
sync_barrier = true
barrier_timeout_sec = 30.0

[[multi_client.roles]]
name = "host"
count = 1
script_steps = [
  { op = "invoke", action = "create_room" },
  { op = "signal", name = "room_ready", from_last_data = { room_id = "room_id" } },
  { op = "wait_signal", name = "trade_done", timeout_sec = 20.0 },
  { op = "wait_for_state", path = "extra.room_id", equals = "{signals.room_ready.room_id}", timeout_sec = 5.0 },
  { op = "wait_for_state", path = "extra.committed_trades", equals = 1, timeout_sec = 5.0 },
]

[[multi_client.roles]]
name = "guest"
count = 1
script_steps = [
  { op = "wait_signal", name = "room_ready", timeout_sec = 20.0 },
  { op = "invoke", action = "join_room", params = { room_id = "{signals.room_ready.room_id}" } },
  { op = "wait_for_state", path = "extra.room_id", equals = "{signals.room_ready.room_id}", timeout_sec = 5.0 },
  { op = "invoke", action = "trade_item", params = { room_id = "{signals.room_ready.room_id}", item = "test_item" } },
  { op = "wait_for_state", path = "extra.committed_trades", equals = 1, timeout_sec = 5.0 },
  { op = "signal", name = "trade_done" },
]
```

```powershell
openplaytest stress .\coop.toml --out .\runs\coop
```

`SyncCoordinator` carries the host's actual room ID to the guest and lets the host observe the trade after the guest sees the commit. The state assertions give the signals meaning. Both clients must observe the same room and a single committed trade. For inventory conservation, have the adapter expose committed item balances and add assertions on the sender's debit and recipient's credit. The stress report's per-role steps and signal history distinguish a dropped handoff from a game-state failure. To exercise the built-in two-role coordination fixture, use `openplaytest stress --coop-demo`.
