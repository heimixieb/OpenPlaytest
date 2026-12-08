# Changelog

All notable changes to **OpenPlaytest** will be documented in this file.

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
