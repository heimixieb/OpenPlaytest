# OpenPlaytest Architecture Blueprint

**English** | [简体中文](zh-CN/ARCHITECTURE.md)

## 1. Design Goals

OpenPlaytest solves four chronic bottlenecks in game QA automation:

1. **Zero desktop hijacking**: Run real 3D game clients in a Windows Virtual Display Driver (VDD) or Linux headless `Xvfb + Wine + DXVK` environment (local, Docker, or Google Colab GPU).
2. **Progressive adoption (L0 -> L1 -> L2)**: Developers get value in 5 minutes with zero game code edits (L0), add server log & relogin deadlock correlation (L1), and optionally drop in a tiny Semantic UI Tree adapter (L2).
3. **Dual-side root-cause attribution**: Correlate visual anomalies, client script exceptions, and sandbox server logs on one unified timeline, then clip the last 20s+10s from an in-memory **30-second Ring-Buffer Dashcam** when a bug fires.
4. **Unified Pluggable Brains**: Drive the exact same harness with deterministic **Scripted Patrols** (fast CI gate), an **MCP Server** (let coding agents fix a bug and immediately verify live in-game), or **Lumine 2** (autonomous real-time player exploration from scratch).

---

## 2. Module Boundaries

| Layer | Module | Responsibility |
| :--- | :--- | :--- |
| Contracts | `openplaytest.types`, `openplaytest.config` | Frozen dataclasses, enums, Protocols, TOML/JSON loader |
| Runner | `core.runner` | Isolated display + game client/server lifecycle (Local, Windows VDD, Linux Xvfb+Wine+DXVK) |
| Capture | `core.capture` | Frame capture, perceptual hashing (pHash), uniform-frame stats, 30s Ring-Buffer Dashcam |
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
