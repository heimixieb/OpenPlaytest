# OpenPlaytest — Engine-Independent AI Game Testing & Headless QA Automation

[![CI](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml/badge.svg)](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heimixieb/OpenPlaytest?include_prereleases)](https://github.com/heimixieb/OpenPlaytest/releases)
[![PyPI](https://img.shields.io/pypi/v/openplaytest)](https://pypi.org/project/openplaytest/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://github.com/heimixieb/OpenPlaytest/blob/main/LICENSE)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/heimixieb/OpenPlaytest/blob/main/deploy/colab/OpenPlaytest_Colab_GPU.ipynb)

**English** | [简体中文](https://github.com/heimixieb/OpenPlaytest/blob/main/README.zh-CN.md)

**OpenPlaytest is an open-source, engine-independent automated QA harness for games. Start on Day 1 without a GPU.** The built-in demo, scripted CI regression, and MCP control through the semantic UI tree run without a GPU. A target game may still have its own rendering requirements.

Optional **Lumine 2** integration adds a high-level vision agent that observes and interacts with your game.

## Why OpenPlaytest?

- **Scripted CI Regression and MCP Control** — Run repeatable test flows in CI or use MCP to inspect game state and drive test builds through an L2 adapter.
- **Dual-Side Blackbox and 30s Ring-Buffer Dashcam** — Correlate client and server logs and retain the footage leading up to a failure.
- **Multi-Client Stress** — Exercise concurrent sessions in the same sandbox and group findings across clients.
- **Regression Diff** — Compare baseline and candidate runs, review new and fixed findings, and gate CI on new regressions.

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Brains["Pluggable Brains"]
        B1["Scripted Patrol\n(5-min CI regression)"]
        B2["MCP Server\n(Claude / Codex / Cursor)"]
        B3["Optional Lumine 2 Driver\n(5Hz vision -> 30Hz input)"]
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

![Playtest Run Dashboard](https://raw.githubusercontent.com/heimixieb/OpenPlaytest/main/docs/assets/patrol-report.png)

</details>

<details>
<summary><strong>2. Multi-Client Concurrency Stress Dashboard</strong> — Synchronized N-client slot matrix, latency comparison &amp; cross-client bug deduplication</summary>

![Multi-Client Stress Dashboard](https://raw.githubusercontent.com/heimixieb/OpenPlaytest/main/docs/assets/stress-dashboard.png)

</details>

<details>
<summary><strong>3. Regression Diff Dashboard</strong> — Baseline vs Candidate new/fixed/persisting findings, telemetry deltas &amp; CI regression gate</summary>

![Regression Diff Dashboard](https://raw.githubusercontent.com/heimixieb/OpenPlaytest/main/docs/assets/regression-diff.png)

</details>

---

## Quickstart

### A. Installed via PyPI (`pip install openplaytest`)

```bash
pip install openplaytest
openplaytest doctor
openplaytest init --engine godot4 --dir my-game --with-ci
openplaytest validate my-game/openplaytest.toml
```

Use Python 3.11+ for TOML configs or JSON on Python 3.10. `openplaytest validate` performs static **Config Validation** by default. Add `--json` for machine-readable diagnostics. For a **Plugin Runtime Check**, use `openplaytest validate --load-plugins my-game/openplaytest.toml` only with trusted configs and plugins. See the [Security Policy](https://github.com/heimixieb/OpenPlaytest/blob/main/SECURITY.md).

The v0.2.1 wheel bundles `openplaytest.demos.buggy_demo`, so `openplaytest demo` and `openplaytest stress --demo` work immediately after installation. Run the demo twice to compare reports, then replay the recorded actions in dry-run mode.

```bash
openplaytest demo
openplaytest demo --out runs-candidate
openplaytest diff runs runs-candidate --fail-on-new P0 --out runs/diff
openplaytest replay runs --dry-run
openplaytest stress --demo --clients 3
```

Open `runs/diff/diff_report.html` to inspect new and fixed findings. Pass a specific `repro.jsonl` to replay that clip. The demo intentionally produces findings.

### B. From a cloned repository (`git clone`)

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e .
openplaytest run examples/configs/l2_demo_patrol.toml
```

Run the standalone Lumine 2 mock-server integration demo from the same directory (no GPU required, or pass `--lumine2-url` for a live GPU server):

```bash
python examples/lumine2_integration/run_lumine2_demo.py
```

For custom game launch, state bridge, or frame capture, configure `runner.plugin`, `adapter.plugin`, or `capture.plugin` in your TOML and make the corresponding Python modules importable in the OpenPlaytest environment. Follow the [headless Python guide](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/guides/headless-python-game-testing.md) for the wiring.

### Connect an AI client with `openplaytest mcp`

`openplaytest mcp` connects to a running game's L2 adapter at `127.0.0.1:19731` by default and serves MCP over stdio. Use a Godot, Unity, or UE5 test build with its L2 adapter, or try the demo bundled with the PyPI install in two steps.

1. After installing from PyPI, start the demo in a terminal and wait for `TownSquare listening on 127.0.0.1:19731`. Keep that terminal open.

   ```bash
   python -m openplaytest.demos.buggy_demo --port 19731 --token local-demo-token
   ```

2. After the listener is ready, configure your MCP client to start the command below over stdio. Match the game adapter's port and token. For an engine project, `--config openplaytest.toml` can also load connection settings, log paths, and capture settings.

   ```bash
   openplaytest mcp --host 127.0.0.1 --port 19731 --token local-demo-token
   ```

### Colab GPU benchmark

Open the [Colab GPU notebook](https://github.com/heimixieb/OpenPlaytest/blob/main/deploy/colab/OpenPlaytest_Colab_GPU.ipynb) in Google Colab, select a GPU runtime, and follow the notebook cells. From a clone, use this command to write a runtime probe as JSON.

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

1. **L0 — Zero-Code Blackbox (5 minutes)**: Point OpenPlaytest at any game binary. No engine changes required. Gets isolated display, crash/log watch, visual/stuck sentinels, 30s dashcam, and optional Lumine 2 driving.
2. **L1 — Dual-Side Sandbox**: Add client + server log paths and restart commands in TOML to correlate client glitches with server errors and run kill/relogin save-deadlock checks.
3. **L2 — Semantic UI Tree**: Drop in our lightweight engine adapter (`adapters/godot4/`, `adapters/unity/`, `adapters/unreal5/`, or any TCP JSON-RPC client) for deterministic element clicking, entity/position inspection, and precision MCP control.

---

## Support & Verification Matrix

| Target | Verification tier | Coverage and requirements |
| :--- | :--- | :--- |
| Built-in Demo, Multi-Client Stress, Diff, Replay, and Guardrail | **CI Verified** | Linux (`ubuntu-latest`) CI across Python 3.10–3.12 including isolated wheel installation smoke test; Windows manually verified. |
| Godot 4.3 Headless L2 E2E | **CI Verified** | The `godot4-e2e` job exercises the L2 adapter against the headless sample project. |
| Windows PrintWindow / VDD & Real 3D MMO Sandbox | **Manually Verified** | Requires the interactive `Default` desktop. GPU-rendered windows, especially DX9 clients, may return blank or unusable `PrintWindow` frames. The `ImageGrab` fallback can capture the window bounding box when the window is visible. The privacy default `allow_desktop_fallback=false` disables full-desktop fallback. |
| Linux Xvfb + Wine + DXVK | **Manually Verified** | Benchmarked on Colab T4 + Xvfb. Install the system Xvfb, Wine, and DXVK packages for this runner. |
| Unity L2 Adapter (`OpenPlaytestAdapter.cs`) | **Template / Best-Effort** | Full 8-method protocol template and sample controller. Headless execution is still pending in CI. |
| Unreal Engine 5 L2 Adapter (`UOpenPlaytestAdapterSubsystem`) | **Template / Best-Effort** | Full C++ subsystem template. CI tests the Release Guardrail. A UE5 editor build is still pending in CI. |

---

## Guides & Integration Walkthroughs

- [Lumine 2 integration and automated QA for autonomous game agents](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/guides/lumine2-integration.md)
- [Headless AI game testing with Python, Windows VDD, PrintWindow, and Xvfb + Wine](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/guides/headless-python-game-testing.md)
- [Godot 4 automated game testing with headless CI and a semantic UI tree](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/guides/godot4-automated-testing.md)
- [Unity AI playtesting with MCP for Claude Code, Codex, and Cursor](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/guides/unity-ai-playtesting-mcp.md)
- [Unreal Engine 5 automated QA and release guardrail](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/guides/unreal5-automated-qa.md)
- [Standalone Lumine 2 integration demo README](https://github.com/heimixieb/OpenPlaytest/blob/main/examples/lumine2_integration/README.md)

## Documentation

- [Architecture Blueprint](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/ARCHITECTURE.md)
- [Semantic UI Tree & Lumine 2 Protocol Spec](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/PROTOCOL.md)
- [Roadmap](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/ROADMAP.md)
- [Colab GPU Benchmark](https://github.com/heimixieb/OpenPlaytest/blob/main/deploy/colab/BENCHMARK.md)
- [Contributing Guide](https://github.com/heimixieb/OpenPlaytest/blob/main/CONTRIBUTING.md)
- [Security Policy](https://github.com/heimixieb/OpenPlaytest/blob/main/SECURITY.md)
- [中文文档](https://github.com/heimixieb/OpenPlaytest/blob/main/README.zh-CN.md)

## Safety & Non-Goals

OpenPlaytest is an automated QA harness for developer-owned and authorized test environments. Its scope is game QA, automated playtesting, and CI regression within those environments.

OpenPlaytest is not a game cheat or bot, an anti-cheat bypass tool, or a standalone AI gamer for live third-party servers.

## License

Apache-2.0 — see [LICENSE](https://github.com/heimixieb/OpenPlaytest/blob/main/LICENSE).
