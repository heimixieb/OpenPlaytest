# Changelog

All notable changes to **OpenPlaytest** will be documented in this file.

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
