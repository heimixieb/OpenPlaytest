# Changelog

All notable changes to **OpenPlaytest** will be documented in this file.

## [Unreleased]

## [0.2.1] - 2026-12-08

### Added

- Bundled demo game moved into the wheel package (`openplaytest.demos.buggy_demo`, with a compatibility shim at `examples/demo_game/buggy_demo.py`) so PyPI installs run `openplaytest demo`, `openplaytest stress --demo`, and two-step `openplaytest mcp` out of the box from any working directory.
- Isolated-venv wheel installation smoke test in CI and Release workflows verifying `openplaytest demo` and `openplaytest stress --demo` outside the repository tree.
- `openplaytest validate --load-plugins` flag to separate default static config validation from opt-in runtime plugin import checks, plus explicit plugin trust-boundary guidance in `SECURITY.md`.
- `CaptureConfig.allow_desktop_fallback` (default `False`) and `ScreenCapturer.rebind_target(...)` to keep target-window captures scoped to the game window across restarts.
- Support & Verification Matrix and explicit Non-Goals in bilingual `README.md` / `README.zh-CN.md`, plus `v0.3.0+` roadmap milestones.

### Fixed

- Plugin factories (`adapter.plugin` and `capture.plugin`) now receive the active `runner` instance via signature introspection, and `runner.cwd` is added to `sys.path` before resolving local `module:attr` plugins.
- `Watchdog.verify_relogin` now refreshes `capturer.target_pid` (and clears cached `hwnd`) after `runner.restart_client()`, passes the remaining deadline to `adapter.connect()`, and fails fast when `adapter.reload_or_relogin()` returns `{"ok": False, ...}`.
- Startup crash findings keep `sample_message` and `StepResult.detail` to a concise single line (keeping 20-line log tails inside `client_context` / `server_context`), and `normalize_fingerprint` normalizes UUIDs and long hex session IDs to prevent `openplaytest diff` fingerprint drift.
- Windows `PrintWindow` capture disables silent full-desktop fallback by default when a target window is specified and falls back to window-rect `ImageGrab` when a legacy DX9 window returns an all-black buffer.
- CLI summaries clarify non-P0 runs as `passed (no P0; N P1 findings)`, and `diff_summary.md` renders paths inside inline code backticks without backslash/underscore escaping.
- PyPI README images and documentation links use absolute GitHub URLs, and the package includes GitHub's canonical Apache-2.0 `LICENSE` text.

## [0.2.0] - 2026-12-08

### Added

- Custom runner, adapter, and capture plugins via TOML/JSON (`runner.plugin`, `adapter.plugin`, `capture.plugin`) supporting importable `pkg.mod:Class` factories and Python `entry_points`.
- Windows `PrintWindow` (`PW_RENDERFULLCONTENT`) capture targeting a specific game window by PID/HWND/title, plus a `64×36` downsampling fast path for pure-Python frame statistics and pHash.
- Windows isolated-desktop diagnostics (`GetThreadDesktop`) in `openplaytest doctor` warning when running GUI game tests outside the interactive `Default` desktop.
- Startup crash diagnostics (`exit_codes()` / `crash_diagnostics()`) automatically recording a `Severity.P0` / `CRASH_OR_HANG` finding with exit codes (including Windows NTSTATUS hex codes like `0xC000041D`) and recent log tails instead of swallowing crashes as adapter timeouts.
- Scripted step labels (`label` / `name`, defaulting `invoke` to `invoke:<action>`) and automatic `screenshot_path` passthrough to `StepResult`.
- Standalone Lumine 2 integration demo (`examples/lumine2_integration/run_lumine2_demo.py`) with a local zero-dep mock server, optional live GPU `--lumine2-url` mode, and recorded 30 Hz action chunks.
- Full official Apache-2.0 license text, live `EN / 中文` language switching across all three interactive HTML dashboards, bilingual README/docs onboarding, and integration guides for Lumine 2, headless Python testing, Godot 4, Unity MCP, and Unreal Engine 5 QA.

### Fixed

- `PATROL_REPORT.md` no longer escapes quotes into HTML entities (`&quot;`) while HTML reports retain full XSS escaping.
- `Watchdog.verify_relogin` calls `adapter.reload_or_relogin()` when available and supports `blackbox.expected_scene_pattern` regex assertions after reconnection.
- Quickstart docs clearly separate PyPI commands from cloned-repo examples and explain starting the L2 adapter before `openplaytest mcp`.

## [0.1.0] - 2026-12-08

### Added

- `openplaytest init` scaffolds engine projects with optional GitHub Actions setup. `openplaytest validate` reports config diagnostics as text or JSON.
- `openplaytest diff` compares patrol or stress runs, applies a regression gate, and produces HTML, Markdown, and JSON reports with GitHub Actions integration.
- `openplaytest replay` replays recorded Dashcam actions, with dry-run support and optional L2 adapter dispatch. HTML reports play exported MP4 clips inline.
- Colab GPU notebook and benchmark harness with probe-only mode. CI smoke coverage for the new CLI commands and Colab files.

### Fixed

- Mouse movement replay accepts `dx`/`dy` and falls back to `x`/`y` for older traces.

## [0.1.0-alpha.2] - 2026-12-08

### Added
- **Reusable GitHub Action & PR Summary Gate**: Root `action.yml`, `openplaytest.ci_summary`, and `openplaytest summarize` CLI generating idempotent PR summary comments (`<!-- openplaytest-pr-summary -->`), `$GITHUB_STEP_SUMMARY` output, and configurable `--fail-on P0|P1|P2|none` gates.
- **Unreal Engine 5 L2 Adapter**: Lightweight `UOpenPlaytestAdapterSubsystem` (`src/openplaytest/adapters/unreal5/`) implementing all 8 `openplaytest-rpc/1.0` methods, UMG widget tree inspection, custom action delegates, and `#if !UE_BUILD_SHIPPING` compile-out guards, plus corresponding `guardrail.py` detection rules.
- **Multi-Client Concurrency Stress Orchestrator & Interactive HTML Dashboard**: `MultiClientOrchestrator`, `MultiClientConfig`, self-contained `stress_report.html` (Dark/Light Observatory theme, SVG latency & findings charts, slot matrix with per-client report links, search/severity/client filters), `openplaytest stress`, `ci_summary` support for `stress_result.json`, and `examples/configs/multi_client_stress.toml`.
- **Engine Adapter Parity & Live Godot 4 CI Sample**: Upgraded Godot 4 and Unity adapters to full 8-method `openplaytest-rpc/1.0` parity (`get_frame_stats`, `reload_or_relogin`, `OPENPLAYTEST_ADAPTER_PORT`), added runnable headless Godot 4.3 sample (`examples/godot4_sample/`) wired into CI (`godot4-e2e`), plus Unity sample scene controller (`examples/unity_sample/`).
- **PyPI Trusted Publishing & Release Workflow**: Added `.github/workflows/release.yml` (sdist/wheel build, `twine check`, wheel asset verification, PyPI OIDC Trusted Publishing, and automatic GitHub Release upload) plus CI wheel verification.
- **VLM Visual Judge & CLI Polish**: Wired `[vlm_judge]` config section and `OPENPLAYTEST_VLM_*` environment overrides into `PatrolOrchestrator`, added `openplaytest --version`, PEP 561 `py.typed`, `[project.urls]`, and `package-data` bundling for engine adapter templates.

### Fixed
- **CI Guardrail Check**: Updated `.github/workflows/ci.yml` to verify both clean release pass (exit 0) and Godot 4 adapter violation detection (exit 1) instead of failing on the adapter template directory.
- **Linux Xvfb+Wine Input Backend**: Fixed `PatrolOrchestrator._build_context` mapping `"linux_xvfb_wine"` to `"x11"` and accepted `"xdotool"` alias in `build_input_driver`.
- **Dashcam MP4 Report Link**: Propagated `bundle["video"]` into `finding.meta["video"]` in `PatrolContext.capture_and_check` so generated `replay.mp4` clips appear in HTML reports.
- **MCP CLI Wiring**: Updated `openplaytest mcp` to wire `DualSideBlackbox`, `ScreenCapturer`, `InputDriver`, and optional `DisplayRunner` via `--config` / CLI flags.

## [0.1.0-alpha.1] - 2026-12-07

### Added
- **Isolated Display Runners**: `LocalProcessRunner`, `WindowsVDDRunner`, and `LinuxXvfbWineRunner` (with POSIX→Wine `Z:\` translation, `WINEPATH`, and `Xvfb` support), plus Windows monitor / VDD preflight checks (`core/vdd.py`) integrated into `openplaytest doctor`.
- **Zero-Dependency Media & 30s Ring-Buffer Dashcam**: Pure-Python stdlib PNG encoder (`encode_rgb_to_png`), perceptual hashing (`pHash`), rolling frame + action timeline buffer, and clip bundle export (`keyframe.png`, `repro.jsonl`, `clip_manifest.json`, optional `ffmpeg` `replay.mp4`).
- **30Hz Input & Lumine 2 Native Bridge**: `ActionChunk30Hz` parser (JSON + structured text), `DryRunInputDriver`, `Win32InputDriver`, `X11InputDriver`, and `Lumine2Client` / `Lumine2Brain` speaking `/health`, `/reset`, and `/v1/chat/completions`.
- **Dual-Side Blackbox & Watchdog**: Incremental client + server log tailing, normalized error fingerprint deduplication, ±5s timeline correlation, and kill/relogin deadlock checks.
- **Multi-Dimensional QA Sentinels**: `StuckSentinel`, `VisualGlitchSentinel` (black/white/blank-gray/magenta/tofu glyphs), `PerfSentinel` (FPS & memory leak time-series telemetry), and optional OpenAI-compatible `VLMVisualJudge` with pHash deduplication.
- **Interactive HTML Dashboard Report**: Self-contained single-file developer UI with Dark/Light theme switcher, inline SVG FPS & Memory timeline charts, step Gantt bars, live search + severity/category filters, PNG thumbnail lightbox, side-by-side highlighted client/server logs, compact repro action timeline, and clean empty state.
- **Pluggable Brains & Progressive Adapters**: `ScriptedPatrolBrain`, stdio JSON-RPC 2.0 `PlaytestMCPServer` (7 tools), `L0BlackboxAdapter`, `L2AdapterClient`/`L2AdapterServer`, plus Godot 4 and Unity adapter templates.
- **Release Guardrail, Demo & CI**: `openplaytest guardrail`, built-in `buggy_demo.py` (`openplaytest demo`), Docker & Colab templates, and GitHub Actions Python 3.10–3.12 CI workflow.
