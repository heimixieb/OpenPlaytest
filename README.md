# OpenPlaytest — Local-first, Evidence-driven Game QA Harness

[CI](https://github.com/heimixieb/OpenPlaytest/actions/workflows/ci.yml) · [Releases](https://github.com/heimixieb/OpenPlaytest/releases) · [PyPI](https://pypi.org/project/openplaytest/) · Python 3.10+ · [Apache-2.0](https://github.com/heimixieb/OpenPlaytest/blob/main/LICENSE) · [Colab GPU Notebook](https://github.com/heimixieb/OpenPlaytest/blob/main/deploy/colab/OpenPlaytest_Colab_GPU.ipynb)

**English** | [简体中文](https://github.com/heimixieb/OpenPlaytest/blob/main/README.zh-CN.md)

**Local-first, Evidence-driven Game QA Harness**  
*Every Playtest Becomes Reproducible Evidence.*  
*Playwright for Games*

**Evidence loop:** Run → Capture → Correlate → Reproduce → Verify  
**Coding Agent loop:** `openplaytest run` → `openplaytest export --format agent-brief` → `openplaytest repro-verify`

![OpenPlaytest End-to-End Showcase](https://raw.githubusercontent.com/heimixieb/OpenPlaytest/main/docs/assets/showcase.gif)

Optional **Lumine 2** integration adds a high-frequency (5 Hz vision → 30 Hz input) embodied vision agent when GPU compute is available.

## 60-Second Quickstart

TOML configs require Python 3.11+. On Python 3.10, supply a JSON config with the same fields and run `openplaytest run openplaytest.json`.

With `uvx` available, run the headless demo and open its HTML report under `runs/`. The demo intentionally produces findings and runs without a GPU.

```bash
uvx openplaytest demo
```

For a persistent CLI install, use `pip install openplaytest`. To connect Claude Code, Cursor, or Codex over stdio, configure `uvx openplaytest mcp` as the launch command and supply the running adapter's connection settings as shown in the MCP walkthrough below.

<details>
<summary><strong>30-Second AI Agent Setup Prompt</strong></summary>

```text
Integrate OpenPlaytest into this game repository. Inspect the engine, dev launch
command, and CI workflow. Choose the smallest viable integration and scaffold
openplaytest.toml with openplaytest init for a supported engine, or use a
blackbox config. Add one deterministic smoke scenario with a game assertion.
For an L2 adapter, enable it only in dev/test builds, bind to loopback, and
load the adapter token from the environment. Keep remote LLM screenshot uploads
disabled by default. Capture local screenshots as patrol evidence.

Validate the config, then run openplaytest run openplaytest.toml.
Use openplaytest export <run-dir> --format agent-brief to collect evidence.
After fixing a reproduced failure, recheck it with:
openplaytest repro-verify <run-dir> --config openplaytest.toml
Report the RunStatus, artifact paths, and any steps needing manual verification.
```

</details>

## v0.6.0 · Resumable patrol batches

Install this release and measure checkpoint writes on your machine. This benchmark uses temporary files and needs no game or GPU.

```shell
python -m pip install --upgrade "openplaytest==0.6.0"
openplaytest measure writes --rounds 32 33 --samples 3
```

From a [source checkout](https://github.com/heimixieb/OpenPlaytest/tree/v0.6.0), try two offline rounds using the sample configuration and log.

```shell
openplaytest run examples/configs/long_patrol.toml --loop 2
openplaytest summarize runs/long-patrol --fail-on P0
```

The first line prints the batch manifest. Open the matching HTML file for recurring findings and per-round evidence. After an interruption, use `openplaytest run game.toml --resume <manifest-path>` with your original configuration. It skips completed rounds and restarts the unfinished round. Final failures and inconclusive runs are terminal. When a directory contains multiple batches, pass the manifest to `summarize`.

Keep the entire output directory, including any `.history` folder, until the batch has finished. [Recovery and CI gates](https://github.com/heimixieb/OpenPlaytest/blob/v0.6.0/docs/guides/long-patrol.md#resume-a-batch) · [Measure checkpoint writes and clip storage](https://github.com/heimixieb/OpenPlaytest/blob/v0.6.0/docs/guides/long-patrol.md#measure-checkpoint-writes-and-clip-storage)

### What's New in v0.5.0

- Verify installed build digests before startup. Compare baseline and candidate versions in regression reports.
- Group Python tracebacks across logs and adapters, filter known noise, and share clips within an action.
- Preserve progress with atomic checkpoints. Report missing events, failed action coverage and session disconnects.
- Run repeated patrols with CLI overrides and local exports. Try the [offline example and setup guide](https://github.com/heimixieb/OpenPlaytest/blob/v0.6.0/docs/guides/long-patrol.md).

### Highlights from v0.4.0

- Four `RunStatus` outcomes (`PASS`, `FAIL`, `INCONCLUSIVE`, `ABORTED`), bounded client/server blackbox evidence, and token-budgeted exports.
- `AgentBrain` action allowlist (`allowed_actions`) and `send_screenshot = false` by default. Local evidence capture can still save screenshots to run artifacts. Set `send_screenshot = true` to include screenshots in requests to the configured LLM endpoint, where a remote endpoint receives the images.
- MCP `2026-07-28` stateless `server/discover` alongside the legacy protocol flow (11 tools). `openplaytest-rpc/1.1` adds optional `capture_frame` and `set_time_scale` capabilities.
- Visual Diff v2 combines the Pillow fast path, L2 SSIM, and L3 Semantic UI Tree Diff.
- Business Invariant Sentinel, `openplaytest trend` for tracking results, and `flaky_quarantine.json` for quarantining flaky findings.
- Python Fluent SDK, a `pytest` fixture, and `openplaytest init --engine python`.

## Why OpenPlaytest?

- **Playwright-Grade Scripted DX & Live Tooling** — Auto-Wait (`wait_for_scene`, `wait_for_element`, `wait_for_panel`, `wait_for_state`), declarative assertions (`assert_no_errors`), step retries, live UI tree inspection (`openplaytest inspect --web`), and click-to-record script authoring (`openplaytest record --web` / `--from-repro`).
- **Visual Snapshot Diff** — Zero-dependency pure-Python PNG pixel diffing (optional Pillow fast path) with dynamic HUD `--ignore-region` masks, crimson heatmaps, `--max-visual-diff` CI gate, and interactive Before/After split slider in `diff_report.html`.
- **No-GPU `agent` Brain & Coding-Agent Repair Loop** — Autonomous 0.2–0.5 Hz exploration over OpenAI-compatible APIs (with an action allowlist), one-click `openplaytest export --format agent-brief` (CLI + MCP), automated `openplaytest repro-verify`, and opt-in LLM triage strictly badged as unverified AI hypotheses.
- **Dual-Side Blackbox, Multi-Role Cooperative Stress & 30s Dashcam** — Correlate client/server logs within ±5 s, coordinate heterogeneous multi-player roles (`host` + `guest`) via `SyncCoordinator` (`signal`/`wait_signal`), and export 30 s replay clips from 20 s of buffered pre-fault evidence and 10 s of post-fault recording.

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Brains["Pluggable Brains"]
        B1["Scripted Patrol v2\n(Auto-Wait + Assertions + Signals)"]
        B2["AgentBrain (No-GPU)\n(OpenAI-Compatible LLM/VLM)"]
        B3["MCP Server (11 Tools)\n(Claude / Codex / Cursor)"]
        B4["Optional Lumine 2 Driver\n(5Hz vision -> 30Hz input)"]
    end

    subgraph Core["OpenPlaytest Harness"]
        O["PatrolOrchestrator"]
        R["DisplayRunner\nWindows VDD / Linux Xvfb+Wine+DXVK"]
        C["Capture + Dashcam (20s before, 10s after)"]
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

## Installation & Workflow Examples

### A. Installed via PyPI (`pip install openplaytest`)

Use Python 3.11+ for the TOML workflow below. On Python 3.10, write the equivalent config as `my-game/openplaytest.json` and run `openplaytest validate my-game/openplaytest.json`.

```bash
pip install openplaytest
openplaytest doctor
openplaytest init --engine godot4 --dir my-game --with-ci
openplaytest validate my-game/openplaytest.toml
```

`openplaytest validate` performs static **Config Validation** by default. Add `--json` for machine-readable diagnostics. For a **Plugin Runtime Check**, use `openplaytest validate --load-plugins my-game/openplaytest.toml` only with trusted configs and plugins. See the [Security Policy](https://github.com/heimixieb/OpenPlaytest/blob/main/SECURITY.md).

The wheel bundles both the headless demo (`openplaytest.demos.buggy_demo`) and the zero-dependency `tkinter` 2D visual demo (`openplaytest.demos.visual_demo`), so you can try the workflows below after installation:

```bash
openplaytest demo                       # Headless synthetic L2 patrol (CI-ready)
openplaytest demo --visual              # Zero-dep tkinter 2D visual TownSquare window
openplaytest demo --out runs-candidate
openplaytest diff runs runs-candidate --fail-on-new P0 --max-visual-diff 1.5 --out runs/diff
openplaytest export runs --format agent-brief --out bug_brief.md
openplaytest replay runs --dry-run
openplaytest record --from-repro runs --out recorded_patrol.toml
openplaytest stress --coop-demo         # 2-role cooperative room/trade stress demo
```

Inspect or click-record any live L2 game in a browser (zero dependencies):

```bash
openplaytest inspect --port 19731 --web
openplaytest record --port 19731 --out openplaytest.toml --web
```

Verify a bug fix or run opt-in LLM triage (explicitly tagged as unverified AI hypotheses):

```bash
openplaytest repro-verify runs --config openplaytest.toml
openplaytest triage runs --base-url http://127.0.0.1:11434/v1 --model qwen2.5:7b
```

Open `runs/diff/diff_report.html` to inspect new/fixed findings and drag the Visual Snapshot Diff slider. Pass a specific `repro.jsonl` to replay that clip. The demo intentionally produces findings.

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

After checking out your repository, set `config` to your patrol file. The example runs twice using the offline fixture in this repository. Set `guardrail-dir` to your staged release directory only after your build has populated it. PR comments require `pull-requests: write`. Pin the Action to a reviewed commit SHA.

```yaml
- uses: heimixieb/OpenPlaytest@1c9a6004cbf8efd63c9cfaf5257361e86a8c8601
  with:
    mode: run
    config: examples/configs/long_patrol.toml
    loop: "2"
    fail-on: P0
    post-pr-comment: "false"
```

---

## Progressive Onboarding (L0 -> L1 -> L2)

1. **L0 — Zero-Code Blackbox (5 minutes)**: Point OpenPlaytest at any game binary. No engine changes required. Gets platform-specific display support, crash/log watch, visual/stuck sentinels, 30s dashcam, and optional Lumine 2 driving.
2. **L1 — Dual-Side Sandbox**: Add client + server log paths and restart commands in TOML to correlate client glitches with server errors and run kill/relogin save-deadlock checks.
3. **L2 — Semantic UI Tree**: Drop in our lightweight engine adapter (`adapters/godot4/`, `adapters/unity/`, `adapters/unreal5/`, or any TCP JSON-RPC client) for deterministic element clicking, entity/position inspection, and precision MCP control.

---

## Support & Verification Matrix

| Target | Verification tier | Coverage |
| :--- | :--- | :--- |
| Godot 4.3 Headless E2E | **CI Verified** | The `godot4-e2e` job runs the headless sample against its L2 adapter. |
| Headless Visual Demo | **CI Verified** | Exercises the headless visual path. |
| Python 3.10–3.13 | **CI Verified** | Python CI matrix. Use JSON configs on Python 3.10. |
| Tkinter GUI Demo | **Manually Verified** | Requires Tkinter and an interactive graphical session. |
| Real 3D MMO on Windows | **Manually Verified** | Uses the interactive desktop. GPU-rendered windows can produce unusable `PrintWindow` frames. Window-bounded `ImageGrab` requires the window to be visible. Full-desktop capture fallback is disabled by default (`allow_desktop_fallback=false`). |
| Real 3D MMO on Colab T4 with Wine + DXVK | **Manually Verified** | Verified with Xvfb on Colab T4. |
| Unity L2 adapter | **Contract Verified / Template** | Static protocol contract coverage. Unity editor builds are outside CI coverage. |
| Unreal Engine 5 L2 adapter | **Contract Verified / Template** | Static protocol contract and Release Guardrail coverage. UE5 editor builds are outside CI coverage. |

### Display and input isolation

- **Linux Xvfb** runs the game on an isolated virtual X display and directs X11 input to that display.
- **Windows VDD** provides a virtual monitor inside the current interactive desktop. `Win32InputDriver` sends global desktop input, so the game must have foreground focus when input is sent. Focus changes can route input to another window on that desktop.

---

## Guides & Integration Walkthroughs

- [Long patrols, build checks and failure reports](https://github.com/heimixieb/OpenPlaytest/blob/v0.6.0/docs/guides/long-patrol.md) · [Offline example](https://github.com/heimixieb/OpenPlaytest/blob/v0.6.0/examples/configs/long_patrol.toml)
- [Real 3D MMO Automated QA Case Study (Field Report)](https://github.com/heimixieb/OpenPlaytest/blob/main/docs/guides/real-3d-mmo-case-study.md)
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
