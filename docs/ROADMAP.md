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

## Phase 2 — Real-World 3D & Cloud GPU Hardening (In Progress)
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
- [ ] Live cloud Colab L4/A100 benchmark running `Lumine 2 Server + Xvfb + Wine + DXVK`

## Phase 3 — Engine Ecosystem & Community Launch (In Progress)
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

## Phase 5 — Visual Regression, No-GPU Exploration & Multi-Agent Playtesting (`v0.3.0+`)

- [ ] **Visual Snapshot Diff** — Highlight pixel differences between baseline and candidate screenshots and add a side-by-side comparison slider to `diff_report.html`.
- [ ] **Lightweight No-GPU LLM/VLM Exploration Brain** — Add an `agent` brain that explores using the L2 UI tree and keyframes without requiring a GPU.
- [ ] **Multi-Agent Cooperative Playtesting** — Use multiple AI players to test party, trade, combat, and reconnect flows together.
- [ ] **Playwright-grade DX** — Add auto-wait and declarative assertions (`wait_for_scene`, `wait_for_element`, `assert_no_errors`), plus `openplaytest inspect`, `openplaytest record`, and `openplaytest export --format agent-brief`.
- [ ] Negotiate `openplaytest-rpc` capabilities via `capabilities` in the `ping` response.
- [ ] Split the report templates currently in `core/report.py`.
- [ ] Publish Chinese engine integration guides.
- [ ] Produce a 30–60 second showcase video or GIF using footage from a real rendered game.
