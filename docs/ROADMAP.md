# OpenPlaytest Roadmap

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
- [x] FPS & Memory time-series telemetry + SVG threshold charts
- [x] Windows monitor / VDD preflight detection (`core/vdd.py` + `openplaytest doctor`)
- [x] Optional OpenAI-compatible VLM Visual Glitch Judge (`core/vlm_judge.py`) with pHash dedup
- [x] GitHub Actions CI pipeline (`.github/workflows/ci.yml`)
- [ ] Live cloud Colab L4/A100 benchmark running `Lumine 2 Server + Xvfb + Wine + DXVK`
- [ ] Reusable GitHub Action posting PR summary comments directly from `PATROL_REPORT.md`

## Phase 3 — Engine Ecosystem & Community Launch
- [ ] Verified Godot 4 & Unity sample projects running live in CI
- [ ] Unreal Engine 5 lightweight L2 adapter plugin
- [ ] Multi-client concurrency stress orchestrator (party/economy/race-condition testing)
- [ ] PyPI publish (`pip install openplaytest`) & v0.1.0 public launch
