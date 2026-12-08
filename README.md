# OpenPlaytest

[![CI](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml/badge.svg)](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heimixieb/OpenPlaytest?include_prereleases)](https://github.com/heimixieb/OpenPlaytest/releases)
[![PyPI](https://img.shields.io/pypi/v/openplaytest)](https://pypi.org/project/openplaytest/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/heimixieb/OpenPlaytest/blob/main/deploy/colab/OpenPlaytest_Colab_GPU.ipynb)

**English** | [简体中文](README.zh-CN.md)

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

## Interactive Dashboards (Zero-Dependency Single-File HTML)

Every run emits self-contained HTML dashboards with inline SVG telemetry charts, Dashcam video/keyframe lightboxes, and one-click Markdown export. All three dashboards support Observatory Dark/Light themes and built-in `EN / 中文` live language switching:

<details open>
<summary><strong>1. Playtest Run Dashboard</strong> — FPS/Memory telemetry, Step Gantt trace, Dual-Side client/server logs &amp; inline Dashcam video</summary>

![Playtest Run Dashboard](docs/assets/patrol-report.png)

</details>

<details>
<summary><strong>2. Multi-Client Concurrency Stress Dashboard</strong> — Synchronized N-client slot matrix, latency comparison &amp; cross-client bug deduplication</summary>

![Multi-Client Stress Dashboard](docs/assets/stress-dashboard.png)

</details>

<details>
<summary><strong>3. Regression Diff Dashboard</strong> — Baseline vs Candidate new/fixed/persisting findings, telemetry deltas &amp; CI regression gate</summary>

![Regression Diff Dashboard](docs/assets/regression-diff.png)

</details>

---

## 5-Minute Quickstart (Zero External Dependencies)

```bash
# 1. Install from PyPI (or from source in editable mode; Python 3.10+)
pip install openplaytest
# git clone https://github.com/heimixieb/OpenPlaytest.git && cd OpenPlaytest && pip install -e .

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

### Scaffold and validate a project

```bash
openplaytest init --engine godot4 --dir my-game --with-ci
openplaytest validate my-game/openplaytest.toml
```

Use Python 3.11+ for TOML configs or JSON on Python 3.10. Add `--json` to `validate` for machine-readable diagnostics.

### Compare runs and replay a clip

```bash
openplaytest demo --out runs-candidate
openplaytest diff runs runs-candidate --fail-on-new P0 --out runs/diff
openplaytest replay runs --dry-run
```

Open `runs/diff/diff_report.html` to inspect new and fixed findings. Pass a specific `repro.jsonl` to replay a particular clip.

### Colab GPU benchmark

Open the [Colab GPU notebook](deploy/colab/OpenPlaytest_Colab_GPU.ipynb) in Google Colab, select a GPU runtime, and follow the notebook cells. To probe the runtime and write a benchmark JSON file, run:

```bash
python deploy/colab/run_colab_playtest.py --probe-only --benchmark-json runs/colab_probe.json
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
- [Colab GPU Benchmark](deploy/colab/BENCHMARK.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Security Policy](SECURITY.md)
- [中文文档](README.zh-CN.md)

## Safety & Intended Use

OpenPlaytest is designed strictly for **game QA, automated playtesting, CI regression, and developer-owned or authorized sandboxes**. Do not use it to automate or violate the Terms of Service of live third-party online games.

## License

Apache-2.0 — see [LICENSE](LICENSE).
