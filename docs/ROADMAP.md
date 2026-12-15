# OpenPlaytest Roadmap

**English** | [简体中文](zh-CN/ROADMAP.md)

## Phase 1 — Core Harness & End-to-End Demo (Completed ✅)
- [x] Repository foundation, frozen contracts (`types.py`, `config.py`), zero-dependency core
- [x] Cross-platform Runners (`local`, `windows_vdd`, `linux_xvfb_wine`), 30s Ring-Buffer Dashcam, 30Hz Input Driver
- [x] Dual-Side Blackbox (client+server log correlation, dedup, watchdog), Stuck/Visual/Perf Sentinels
- [x] Self-contained interactive HTML Dashboard Report (Dark/Light themes, SVG telemetry charts, Lightbox, Dual-Side logs)
- [x] Pluggable Brains: Scripted Patrol, stdio MCP Server (7 tools), Lumine 2 HTTP bridge
- [x] Progressive L0/L2 adapters + Godot 4 & Unity plugin templates + Release Guardrail
- [x] Runnable `openplaytest demo` catching intentional client/server/visual/stuck/perf bugs end-to-end

## Phase 2 — Real-World 3D & Cloud GPU Hardening (Completed ✅)
- [x] Pure-Python zero-dependency PNG encoding & optional `ffmpeg` MP4 dashcam clip export
- [x] Inline HTML5 Dashcam video player for exported MP4 clips
- [x] Deterministic repro trace replay with `openplaytest replay`
- [x] FPS & Memory time-series telemetry + SVG threshold charts
- [x] Windows monitor / VDD preflight detection (`core/vdd.py` + `openplaytest doctor`)
- [x] Optional OpenAI-compatible VLM Visual Glitch Judge (`core/vlm_judge.py`) with pHash dedup
- [x] GitHub Actions CI pipeline (`.github/workflows/ci.yml`)
- [x] Reusable GitHub Action (`action.yml`) + `openplaytest summarize` posting PR summary comments & enforcing severity gates
- [x] Optional VLM Visual Glitch Judge wired into `PlaytestConfig` (`[vlm_judge]` / `OPENPLAYTEST_VLM_*`) and `PatrolOrchestrator`
- [x] Colab GPU notebook, benchmark harness, and live Colab T4 + Xvfb verification ([`deploy/colab/BENCHMARK.md`](../deploy/colab/BENCHMARK.md))

## Phase 3 — Engine Ecosystem & Community Launch (Completed)
- [x] Unreal Engine 5 lightweight L2 adapter plugin (`adapters/unreal5/`, compiled out of `UE_BUILD_SHIPPING`)
- [x] Multi-client concurrency stress orchestrator (`MultiClientOrchestrator`, interactive HTML dashboard, `openplaytest stress`, and PR summary support)
- [x] Regression diffing and HTML dashboard with `openplaytest diff`
- [x] Engine project scaffolding and config validation with `openplaytest init` and `openplaytest validate`
- [x] Full 8-method `openplaytest-rpc/1.0` parity & `OPENPLAYTEST_ADAPTER_PORT` across Godot 4, Unity, and Unreal Engine 5
- [x] Godot 4 headless sample project running live in CI (`godot4-e2e`) + Unity sample controller & configs
- [x] PyPI Trusted Publishing & GitHub Release automation (`.github/workflows/release.yml` + CI wheel verification)
- [x] First PyPI publish (`pip install openplaytest`) & `v0.1.0` public launch

## Phase 4 — Real-World 3D MMO Hardening & Plugin Ecosystem (v0.2.0)

- [x] Detect isolated or non-interactive Windows desktops in `openplaytest doctor` and advise using the interactive desktop for DirectX GUI clients.
- [x] Capture a Win32 game window with PrintWindow and target the render process with `capture.target_pid`.
- [x] Surface early client and server exits with process exit codes and recent log lines for crash triage.
- [x] Report display startup failures in Xvfb + Wine runs and clean up the runner processes after failed startup.
- [x] Verify restart/relogin against `blackbox.expected_scene_pattern` to catch clients that reconnect without reaching the expected scene.
- [x] Name scripted steps in reports with `label` and include action names in default invoke labels.
- [x] Load custom runner, adapter, and capture factories through TOML plugin settings and Python entry points.
- [x] Include the full [Apache-2.0 license](../LICENSE) text.
- [x] Provide a [runnable Lumine 2 integration walkthrough](guides/lumine2-integration.md) for the standalone mock-server and GPU demo delivered with the release.
- [x] Publish [Godot 4](guides/godot4-automated-testing.md), [Unity](guides/unity-ai-playtesting-mcp.md), [UE5](guides/unreal5-automated-qa.md), and [headless Python](guides/headless-python-game-testing.md) guides.

## Phase 4.1 — Production Stability & Out-of-the-Box Wheel Polish (`v0.2.1`)

- [x] Bundle the demo in the wheel as `openplaytest.demos.buggy_demo` and smoke-test `openplaytest demo` and `openplaytest stress --demo` in an isolated CI virtual environment.
- [x] Inject `runner` into plugin factories and add `runner.cwd` to `sys.path` for plugin imports.
- [x] Refresh `target_pid` after restart and handle DX9 capture with a window-bounded `ImageGrab` fallback for `PrintWindow`. Keep full-desktop fallback disabled by default (`allow_desktop_fallback=false`).
- [x] Summarize startup crashes on a single line and normalize UUIDs and hex values in fingerprints.
- [x] Add timeout and error checks to `verify_relogin`.
- [x] Add `openplaytest validate --load-plugins` for opt-in plugin runtime checks.

## Phase 5 — Visual Regression, No-GPU Exploration & Multi-Agent Playtesting (`v0.3.0`, Completed ✅)

- [x] **Visual Snapshot Diff** — Highlight pixel differences between baseline and candidate screenshots (`core/visual_diff.py` pure-Python + optional Pillow fast path, `--ignore-region`, `--max-visual-diff`) and add interactive Before/After split slider, diff heatmap, and side-by-side comparison views to `diff_report.html`.
- [x] **Lightweight No-GPU LLM/VLM Exploration Brain** — Add `AgentBrain` (`brain.kind = "agent"`) sharing a zero-dep OpenAI-compatible client (`core/llm_client.py`), exploring via L2 UI tree + keyframes with visited memory and safety blocklist.
- [x] **Multi-Agent & Multi-Role Cooperative Playtesting** — Add `SyncCoordinator` (`signal`/`wait_signal` + payload templating), heterogeneous `[[multi_client.roles]]`, `openplaytest stress --coop-demo`, and Role/Sync Timeline in `stress_report.html`.
- [x] **Playwright-grade DX** — Add auto-wait and declarative assertions (`wait_for_scene`, `wait_for_element`, `wait_for_panel`, `wait_for_state`, `assert_scene`, `assert_element_visible`, `assert_no_errors`, retries), `openplaytest inspect [--web]`, `openplaytest record [--from-repro|--web]`, `openplaytest export --format agent-brief|github-issue` (+ MCP `playtest_export_agent_brief`), `openplaytest repro-verify`, and opt-in `openplaytest triage`.
- [x] Negotiate `openplaytest-rpc/1.1` capabilities via `capabilities` in the `ping` response across Python, Godot 4, Unity, and Unreal Engine 5.
- [x] Split report templates out of `core/report.py` / `stress_report.py` / `diff_report.py` into `core/report_assets/`.
- [x] Publish bilingual [Real 3D MMO QA Case Study](guides/real-3d-mmo-case-study.md) and all four Chinese engine integration guides.
- [x] Bundle a zero-dep `tkinter` 2D visual demo (`openplaytest demo --visual`) and produce the end-to-end showcase animation (`docs/assets/showcase.gif`).

## Phase 6 — Battle-Hardened Evidence Harness, Security Parity & Closed-Loop QA (`v0.4.0`, Completed ✅)

- [x] Ship four-state `RunStatus` (`PASS`, `FAIL`, `INCONCLUSIVE`, `ABORTED`), bounded client/server blackbox evidence, and token-budgeted exports.
- [x] Enforce loopback binding, explicit enablement, and a non-empty token across Godot 4, Unity, and Unreal Engine 5. Generate random tokens in `openplaytest init` and align Inspector and Recorder web request and save protections. For each Unity run, export a fresh `OPENPLAYTEST_ADAPTER_TOKEN` to Unity and OpenPlaytest as described in the [Unity guide](guides/unity-ai-playtesting-mcp.md).
- [x] Add the `AgentBrain` action allowlist (`allowed_actions`) and default to `send_screenshot = false`.
- [x] Support MCP `2026-07-28` stateless `server/discover` and the legacy protocol flow with 11 tools. Add optional `capture_frame` and `set_time_scale` to `openplaytest-rpc/1.1`.
- [x] Ship Visual Diff v2 with the Pillow fast path, L2 SSIM, and L3 Semantic UI Tree Diff.
- [x] Add Business Invariant Sentinel, `openplaytest trend`, and `flaky_quarantine.json`.
- [x] Ship the Python Fluent SDK, `pytest` fixture, and `openplaytest init --engine python`.
- [x] Document the evidence loop and the Coding Agent run/export/repro-verify workflow. Add the 60-second `uvx` quickstart and 30-second AI Agent Setup Prompt. Publish the platform isolation boundaries and three-tier verification matrix.

## Phase 7 — Reliable patrols (v0.5.0–v0.6.0)

- [x] Add build digests, correlated error evidence, coverage diagnostics and step checkpoints.
- [x] Add [batch recovery](guides/long-patrol.md#resume-a-batch), cross-round reports and CI checks for incomplete evidence.
- [x] Bound live checkpoint writes and [benchmark 10,000 synthetic attempts](guides/long-patrol.md#measure-checkpoint-writes-and-clip-storage). Provide a read-only clip storage measurement tool.
- [ ] Measure multi-hour clip storage and end-to-end checkpoint overhead in representative game projects.
- [ ] Verify unexpected host restarts on real GPU runners and publish operating limits.

## Phase 8 — Future Ecosystem & Cloud Runners

- [ ] Self-hosted Windows/GPU CI runners for Unity/UE5 editor builds and live Lumine 2 + Wine + DXVK benchmarks.
- [ ] Live Colab L4/A100 benchmark running Lumine 2 Server with Xvfb + Wine + DXVK.
- [ ] Community adapter packages (Cocos Creator, Bevy, Love2D, HTML5/WebGL canvas).
