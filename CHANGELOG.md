# Changelog

All notable changes to **OpenPlaytest** will be documented in this file.

## [Unreleased]

## [0.6.0] - 2026-12-15

### Added

- Add resumable JSON-backed patrol batches, per-step checkpoints, build and configuration checks, exclusive resume locks and offline HTML, Markdown and JSON overviews.
- Aggregate final rounds by fingerprint. Keep previous interruptions visible and separate from CI thresholds. The reusable Action accepts `loop` and `until-minutes` and uploads available evidence after a failed gate.
- Add [`openplaytest measure`](docs/guides/long-patrol.md#measure-checkpoint-writes-and-clip-storage) for offline checkpoint write benchmarks and per-batch clip storage totals.
- Persist semantic snapshot trees for offline comparison, omitting plugin metadata and editable control text.

### Changed

- Bound live batch checkpoint writes to the last 32 attempts. Resume and CI verify earlier pages by SHA-256. Finished batches keep the original single-manifest format.
- Publish the Apache-2.0 SPDX expression and license file in distribution metadata. Source builds require setuptools 77.0.3 or newer.
- Warn in summaries and diffs when legacy quarantine names match across projects and suites. Existing gate decisions are preserved.

### Fixed

- Reject contradictory or incomplete outcomes, enforce scoped step quarantine and exclude checkpoints and aborted attempts from trends. Finalize reports after process cleanup.
- Fix triage regeneration with step data, role-specific agent overrides, configuration validation and missed runner exits. Keep zero mandatory dependencies.

## [0.5.0] - 2026-12-14

### Added

- [Long patrols](docs/guides/long-patrol.md) with CLI overrides, local exports, repeated runs, atomic step checkpoints, build digests and optional Wine or Colab diagnostics.
- Scripted cleanup, action coverage checks, session disconnect signals and error loss reporting. Existing L2 integrations can omit the new fields.
- Opt-in raw marker checks for undecodable script files in release scans.

### Changed

- Correlate Python tracebacks across polls and sources, preserve root causes, filter known noise, and reuse an isolated regex process. Client logs also detect uppercase ERROR and CRITICAL.
- Share dashcam evidence within an action and bound clip counts. Preserve occurrence totals, trigger steps and build metadata across reports.
- Fix standalone import of the CI summary module.

## [0.4.1] - 2026-12-08

### Security

- **Shared Path, Image & Network Safety (`core/path_safety.py`)**: Enforces root-containment symlink checks, magic-byte & byte-capped image/file reads, loopback/HTTPS remote URL guards, and safe `GITHUB_OUTPUT` encoding across CLI, triage, diff reports, LLM/Lumine 2 clients, and local web workbenches.
- **Cross-Engine Adapter & Protocol Parity**: Enforces loopback-only client/peer checks, bounded frame/connection/pre-auth budgets, idle reaping, constant-time token comparison, 128-byte ID and 4 MiB final reply limits, and dynamic capability negotiation across Python, Godot 4, Unity, and Unreal Engine 5 adapters.
- **Local Web API & Frontend Hardening**: Eliminates `innerHTML` XSS sinks in `inspector_web.html`, enforces strict POST `Origin` + `X-OpenPlaytest-Token` CSRF protection and bounded payloads/concurrency in `local_http.py` / `inspector.py` / `recorder.py`, and pins all GitHub Actions in CI/Release workflows to verified commit SHAs with minimal `contents: read` permissions and Godot archive checksum verification.

### Fixed

- **CLI, Config, Guardrail & 4-State Gate**: Enforces canonical 4-state `RunStatus` priority so flaky quarantine never masks `ABORTED`/`INCONCLUSIVE`, rejects empty/corrupt JSON in `ci_summary`, validates config types/bounds strictly, keeps plugin imports isolated from `sys.path`, and adds streaming/zero-coverage checks to `guardrail`.
- **Brains, Runtime, Multi-Client & Analysis**: Isolates `replay(dry_run=True)` from real OS drivers, hardens Win32/X11 window targeting and `allow_desktop_fallback=False`, adds Job Object / process-group cleanup, fixes linear-time blackbox log parsing & monotonic retention, verifies actual executed steps in `repro_verify`, fails visual gates on zero pairs/missing snapshots, and enforces dual char + UTF-8 byte budgets in issue exports.
- **Offline HTML Reports & Interactive Web Workbenches**: Unifies theme/language persistence (`openplaytest-theme`/`openplaytest-lang`), fixes 320px narrow-screen overflow, `.toast` path wrapping, `QUARANTINED` badge wrapping, `.rate-fill` block rendering, clipboard feedback, keyboard accessibility, and shared Base64 snapshot mirroring across Patrol, Diff, Stress, Trend, Inspector, and Recorder UIs.
- **Demos, Docs & Tests**: Aligns `buggy_demo` / `visual_demo` RGB buffers and actions, updates all 25 bilingual EN/ZH docs for adapter activation/privacy/protocol accuracy, and hardens all 31 test suites against timing, port-race, and boundary regressions.

## [0.4.0] - 2026-12-08

### Security

- **Security & Parity** — Keeps runtime plugin loading opt-in during config validation, documents the trust boundary for plugin code, and retains release guardrail coverage for QA adapters. Updates the Python, Godot 4, Unity, and Unreal Engine 5 adapter parity guidance to distinguish shared protocol behavior from engine-specific capabilities.

### Changed

- `RunStatus` reports `PASS`, `FAIL`, `INCONCLUSIVE`, or `ABORTED`.
- `AgentBrain` supports an `allowed_actions` allowlist and defaults to `send_screenshot=False` for LLM requests.
- **Real-World Scale Hardening** — Bounds client and server log context through `max_context_lines` and enforces a strict byte budget for agent briefs and GitHub issue exports. The 32.9 GB MMO workload with 2,268 startup log lines and 64 findings brought `report.html` from 28.84 MB to under 1.2 MB and Markdown exports from 11.12 MB to under 60 KB.
- **Real-World Scale Hardening** — Reduces `diff_report.html` from 29.28 MB to under 1.5 MB for three 1600×900 snapshots. The Pillow C fast path brings a single 1600×900 visual diff from 2.42 s to under 0.06 s. Long patrols emit live step progress and a 20-second heartbeat.
- **Protocol & Core Upgrades** — Extends capability-aware adapter integration for semantic UI data and in-game frame capture. `prefer_in_game_capture` allows a configured harness to prefer adapter-supplied frames for visual evidence.
- **Documentation & CI** — Expands the [English](docs/guides/real-3d-mmo-case-study.md) and [简体中文](docs/zh-CN/guides/real-3d-mmo-case-study.md) MMO case studies with sanitized Tesla T4 patrol measurements, evidence size and timing comparisons, and reusable JSON and TOML examples. Long-running CI patrols now show step progress between final reports and provide a periodic heartbeat during quiet steps.

### Added

- MCP supports stateless `server/discover` in `2026-07-28` and the legacy protocol flow, with 11 tools.
- `openplaytest-rpc/1.1` adds optional `capture_frame` and `set_time_scale` capabilities.
- **QA Moat Features: Visual Diff v2 and UI Tree Diff** — Adds SSIM for structural image comparison alongside pixel-level metrics, and semantic UI tree comparisons for inspecting changes in adapter-provided UI data.
- **QA Moat Features: Invariant Sentinel** — Declares expected game-state properties in `[[sentinels.invariants]]` and surfaces violations as patrol findings.
- **QA Moat Features: Trend Dashboard and Flaky Quarantine** — Tracks results across runs and supports quarantining known flaky findings in regression workflows.
- **QA Moat Features: Python Fluent SDK** — Adds a fluent Python API for authoring patrols, a pytest fixture for test-suite integration, and Python starter scaffolding through `openplaytest init --engine python`.

## [0.3.0] - 2026-12-08

### Added

- **Visual Snapshot Diff (`core/visual_diff.py`, `openplaytest diff --max-visual-diff --ignore-region`)**: Zero-dependency pure-Python PNG decoder/encoder (with optional Pillow fast path), `changed_pct` / RMSE / dynamic HUD `ignore_regions` masking, crimson diff heatmap generation (`visual_diffs/*_diff.png`), CI visual regression gate, and interactive **Before / After Split Slider**, **Diff Heatmap**, and **Side-by-Side** comparison views inside `diff_report.html`.
- **No-GPU Autonomous Exploration Brain (`brains/agent.py`, `brain.kind = "agent"`)**: Shares a new zero-dependency stdlib OpenAI-compatible client (`core/llm_client.py`) with `core/vlm_judge.py`. Explores games at 0.2–0.5 Hz via `get_state` + `dump_ui` + optional keyframes, maintains visited memory, enforces `max_llm_calls` budgets, and blocks dangerous keywords (`delete`, `logout`, `purchase`, `pay`, `充值`, `注销`) by default.
- **Playwright-Grade Scripted Patrol v2 (`brains/scripted.py`)**: Auto-Wait (`wait_for_scene`, `wait_for_element`, `wait_for_panel`, `wait_for_state` with dot-path comparators), declarative assertions (`assert_scene`, `assert_element_visible`, `assert_no_errors`), step-level `retries` / `retry_delay_sec` / `timeout_sec` / `continue_on_error`, and cross-client `signal` / `wait_signal` primitives.
- **Developer Probe & Recorder Tooling (`openplaytest inspect`, `openplaytest record`)**: Live terminal semantic UI tree inspection, filtering, TOML locator snippet generation, live `invoke_action` testing, repro-trace-to-TOML extraction (`--from-repro`), and zero-dependency local Web UIs (`--web`) for both visual inspection and click-to-record authoring.
- **Coding-Agent Repair Loop (`openplaytest export`, `playtest_export_agent_brief`, `openplaytest repro-verify`)**: Export deduplicated findings with ordered reproduction steps, client stacks, ±5s correlated server logs, and verification commands as `agent-brief` or `github-issue` Markdown (CLI + 8th MCP tool); replay recorded traces against candidate builds to produce explicit `VERIFIED_FIXED` / `STILL_REPRODUCING` / `INCONCLUSIVE` verdicts.
- **Multi-Role Cooperative Stress (`core/sync.py`, `MultiClientOrchestrator v2`, `openplaytest stress --coop-demo`)**: Process-local `SyncCoordinator` (`signal` / `wait_signal` + `{signals.<name>.<key>}` payload templating), heterogeneous `[[multi_client.roles]]` supporting both scripted and `agent` roles, shared-room actions in `buggy_demo.py`, and Role Matrix + Cross-Client Sync Signal Timeline in `stress_report.html`.
- **Opt-In Pluggable LLM Defect Triage (`core/triage.py`, `openplaytest triage`, `[triage]`)**: Default-off (`enabled = false`) defect triage producing structured suspected root causes and fix suggestions strictly badged `AI Hypothesis — Requires Developer Verification` in JSON, Markdown, and collapsible `report.html` cards.
- **`openplaytest-rpc/1.1` Capability Negotiation**: `ping` returns `protocol_version: "1.1"` and `capabilities: [...]` across Python, Godot 4, Unity, and Unreal Engine 5 adapters with `L2AdapterClient.supports(...)` and 100% backward compatibility with `1.0` servers.
- **Zero-Dep 2D Visual Demo (`openplaytest demo --visual`, `openplaytest.demos.visual_demo`)**: Bundled `tkinter` 2D TownSquare RPG demo showing live AI clicks, visual grey-screen glitches, wall-stuck states, and FPS/memory HUD over `openplaytest-rpc/1.1` (with automatic `--headless` fallback).
- **Modular Report Asset Architecture (`core/report_assets/`)**: Extracted shared Observatory Dark/Light tokens, CSS, JS, and Web UI assets out of `report.py` / `stress_report.py` / `diff_report.py` into `package-data` while preserving 100% offline single-file HTML outputs.
- **Documentation & Showcase Media**: Embedded end-to-end showcase animation (`docs/assets/showcase.gif`), added bilingual [Real 3D MMO QA Case Study](docs/guides/real-3d-mmo-case-study.md), and published all four Simplified Chinese engine guides (`docs/zh-CN/guides/*.md`) with mutual EN/ZH links.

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
