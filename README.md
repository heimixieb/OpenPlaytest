# OpenPlaytest

**Playwright for Games** — an open-source, virtual-display & headless AI playtesting harness that combines **isolated display runners**, **progressive L0/L1/L2 Semantic UI Tree adapters**, a **dual-side client/server blackbox with a 30-second ring-buffer dashcam**, **multi-dimensional QA sentinels**, **MCP**, and native **Lumine 2** support.

> *"Lumine 2 gives AI the hands and eyes of a real player. OpenPlaytest gives it the isolated sandbox, blackbox recorder, and automated bug-triage brain of a veteran QA team."*

---

## Why OpenPlaytest?

| Existing Approach | What Breaks in Real Game Dev | How OpenPlaytest Solves It |
| :--- | :--- | :--- |
| UI macro / brittle scripts | Moving a button 5px breaks the suite | **Semantic UI Tree (L2)** + **Lumine 2 vision** |
| Engine-only MCP plugins | Requires source rebuild; only runs in foreground editor | **Windows VDD / Linux Xvfb+Wine+DXVK** headless runners + **L0 zero-code mode** |
| Raw AI players (Lumine 2 / VLM) | Hijacks your desktop; misses silent client/server errors & save deadlocks | **Dual-Side Blackbox** + **30s Ring-Buffer Dashcam** + **Release Guardrail** |
| Raw telemetry dumps | Drowns small teams in gigabytes of noise | **Fingerprint deduplication** + **interactive HTML bug report** |

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Brains["Pluggable Brains"]
        B1["Scripted Patrol\n(5-min CI regression)"]
        B2["MCP Server\n(Claude / Codex / Cursor)"]
        B3["Lumine 2 Driver\n(5Hz vision -> 30Hz input)"]
    end

    subgraph Core["OpenPlaytest Harness"]
        O["PatrolOrchestrator"]
        R["DisplayRunner\nWindows VDD / Linux Xvfb+Wine+DXVK"]
        C["Capture + 30s Ring-Buffer Dashcam"]
        I["InputDriver (Win32 / X11 / 30Hz)"]
        BB["Dual-Side Blackbox\nClient + Server Logs + Watchdog"]
        S["Sentinels\nStuck / Visual Glitch / Perf"]
        RP["HTML + Markdown + JSON Report"]
    end

    subgraph Game["Target Game (L0 / L1 / L2)"]
        GC["Game Client"]
        GS["Optional Sandbox Server"]
    end

    Brains --> O
    O --> R --> GC
    R --> GS
    O --> I --> GC
    GC --> C --> S --> BB
    GC --> BB
    GS --> BB
    BB --> RP
```

---

## 5-Minute Quickstart (Zero External Dependencies)

```bash
# 1. Clone and install in editable mode (Python 3.10+)
pip install -e .

# 2. Run the built-in buggy demo game end-to-end
openplaytest demo

# 3. Check your environment (display, xdotool, wine, ffmpeg, etc.)
openplaytest doctor

# 4. Run a custom config (L0 zero-code, L2 patrol, or Lumine 2 explore)
openplaytest run examples/configs/l2_demo_patrol.toml

# 5. Start the MCP server for Claude Code / Codex / Cursor (supports --config for logs, capture & input)
openplaytest mcp --host 127.0.0.1 --port 19731

# 6. Run a multi-client concurrency stress test (N synchronized clients)
openplaytest stress --demo --clients 3

# 7. Generate a GitHub PR summary & enforce a severity gate (P0/P1/P2/none)
openplaytest summarize runs --fail-on P0 --out runs/PR_SUMMARY.md
```

---

## GitHub Actions Integration

Drop the reusable Action into any workflow to run playtests, enforce release guardrails, upload HTML/Markdown/JSON reports, and upsert a clean summary comment on pull requests:

```yaml
- uses: heimixieb/OpenPlaytest@main
  with:
    mode: run
    config: examples/configs/l2_demo_patrol.toml
    fail-on: P0
    guardrail-dir: build/release
    post-pr-comment: "true"
```

---

## Progressive Onboarding (L0 -> L1 -> L2)

1. **L0 — Zero-Code Blackbox (5 minutes)**: Point OpenPlaytest at any game binary. No engine changes required. Gets isolated display, crash/log watch, visual/stuck sentinels, 30s dashcam, and Lumine 2 driving.
2. **L1 — Dual-Side Sandbox**: Add client + server log paths and restart commands in TOML to correlate client glitches with server errors and run kill/relogin save-deadlock checks.
3. **L2 — Semantic UI Tree**: Drop in our lightweight engine adapter (`adapters/godot4/`, `adapters/unity/`, `adapters/unreal5/`, or any TCP JSON-RPC client) for deterministic element clicking, entity/position inspection, and precision MCP control.

---

## Documentation

- [Architecture Blueprint](docs/ARCHITECTURE.md)
- [Semantic UI Tree & Lumine 2 Protocol Spec](docs/PROTOCOL.md)
- [Roadmap](docs/ROADMAP.md)

## Safety & Intended Use

OpenPlaytest is designed strictly for **game QA, automated playtesting, CI regression, and developer-owned or authorized sandboxes**. Do not use it to automate or violate the Terms of Service of live third-party online games.

## License

Apache-2.0 — see [LICENSE](LICENSE).
