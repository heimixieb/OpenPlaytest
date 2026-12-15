# OpenPlaytest Architecture Blueprint

**English** | [简体中文](zh-CN/ARCHITECTURE.md)

## 1. Design Goals

OpenPlaytest solves four chronic bottlenecks in game QA automation:

1. **Platform-specific display and input**: Windows VDD provides a virtual monitor on the interactive desktop. Win32 input still goes to the foreground window, with HWND and PID checks for the target game. Linux Xvfb provides an isolated X11 display server for the game and its X11 input, including when the game runs through Wine.
2. **Progressive adoption (L0 -> L1 -> L2)**: Developers get value in 5 minutes with zero game code edits (L0), add server log & relogin deadlock correlation (L1), and optionally drop in a tiny Semantic UI Tree adapter (L2).
3. **Dual-side root-cause attribution**: Correlate visual anomalies, client script exceptions, and sandbox server logs on one timeline. The Dashcam ring buffer retains 20 seconds of pre-fault evidence. At a fault it records another 10 seconds for a total 30-second export window.
4. **Unified Pluggable Brains**: Drive the exact same harness with deterministic **Scripted Patrols** (fast CI gate), an **MCP Server** (let coding agents fix a bug and immediately verify live in-game), or **Lumine 2** (autonomous real-time player exploration from scratch).

---

## 2. Module Boundaries

| Layer | Module | Responsibility |
| :--- | :--- | :--- |
| Contracts | `openplaytest.types`, `openplaytest.config` | Frozen dataclasses, enums, Protocols, TOML/JSON loader |
| Runner | `core.runner` | Game client/server lifecycle and display setup (local, Windows VDD virtual monitor, Linux Xvfb display with Wine and optional DXVK) |
| Capture | `core.capture` | Frame capture, perceptual hashing (pHash), uniform-frame stats, Dashcam with a 20-second pre-fault buffer and 10 seconds of post-fault recording |
| Input | `core.input` | Cross-platform Win32 / Linux X11 input driver & 30Hz (`6x33ms`) action chunk executor |
| Blackbox | `core.blackbox` | Client+server log tailing, error fingerprinting/dedup, ±5s timeline correlation, Watchdog |
| Sentinels | `core.sentinels` | Stuck detector, visual glitch detector (black/white/gray/magenta/tofu), FPS/memory perf detector |
| Reporting | `core.report`, `ci_summary` | Self-contained interactive HTML report, Markdown summary, JSON machine output, PR summary & severity gate |
| Stress | `core.multi_client` | Concurrent multi-client stress orchestrator with start barriers, isolated ports/tokens/logs, and cross-client finding aggregation |
| Brains | `brains.{base,scripted,mcp_server,lumine2}` | PatrolOrchestrator, ScriptedPatrolBrain, stdio MCP Server, Lumine 2 OpenAI-protocol bridge |
| Adapters | `adapters.{protocol,l0_blackbox,godot4,unity,unreal5}` | L0 zero-code adapter, L2 Semantic UI Tree JSON-RPC v1 codec, Godot 4, Unity & Unreal Engine 5 templates |
| Guardrail | `openplaytest.guardrail` | Release build scanner blocking playtest hook leakage into shipping artifacts |

---

## 3. Dual-Mode QA Workflow (Why Scripted + Lumine 2 Belong Together)

- **Fast Regression Gate (5 min, every PR/fix)**: Run `ScriptedPatrolBrain` or `MCP` via `L2` to deterministically verify login, core HUD/panels, gameplay actions, and kill/relogin save integrity.
- **Overnight Chaos Exploration (1–3 hours, before release)**: Run `Lumine2Brain` against the sandbox to play from scratch like a real human—hitting unscripted edge cases while `DualSideBlackbox` + `Sentinels` + `RingBufferRecorder` capture every silent exception, dropped RPC, stuck wall, or memory leak automatically.

## 4. Durable patrol batches

The CLI delegates JSON-backed loops to `core.batch`. A single writer holds a local OS lock. Before launch it writes an attempt ID, then replaces the per-run JSON checkpoint and records progress after each completed step. Cleanup and requested human-readable reports precede publication of the final patrol JSON. A crash between that commit and the manifest update can be reconciled without repeating the round.

The complete `openplaytest.batch/1` manifest stores a configuration digest, measured build metadata, limits, elapsed active time and an ordered attempt history. A round can have several interrupted attempts but only one final result. `core.batch_report` checks the per-run files, groups occurrences by fingerprint and applies the CI gate to each final round. The HTML report uses local relative links. Keep the run directories beside the manifest. No service or database is required.

After 32 attempts, `core.batch_store` switches the live checkpoint to `openplaytest.batch/2`. Each sealed page in `batch-<id>.history/` contains 32 earlier attempts, the batch ID and the previous page's SHA-256 digest. The writer publishes each page before atomically replacing the manifest with its digest, the archived count and up to 32 recent attempts. Readers follow only the referenced pages, check the hashes and ordering, and validate the full attempt sequence before using the evidence. A clean exit publishes a complete v1 snapshot before removing referenced pages. A hard stop can leave an unreferenced page. No directory scan is needed to decide which attempts count.
