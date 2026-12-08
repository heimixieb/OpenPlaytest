# Google Colab GPU Verification & Benchmark

**English** | [简体中文](../../docs/zh-CN/BENCHMARK.md)

Verified live on **Google Colab** using [`OpenPlaytest_Colab_GPU.ipynb`](OpenPlaytest_Colab_GPU.ipynb) (`1-click Run All`).

## Verified Run (2026-12-08)

| Field | Verified Value |
| :--- | :--- |
| **Cloud Runtime** | Google Colab Python 3 Google Compute Engine Backend (GPU) |
| **GPU** | NVIDIA Tesla T4 (`15360 MiB` VRAM, Driver `580.82.07`) |
| **Python** | `3.13.16` |
| **Installed Headless Stack** | `xvfb-run` (`/usr/bin/xvfb-run`), `xdotool` (`/usr/bin/xdotool`), `ffmpeg` (`/usr/bin/ffmpeg`), `xauth` |
| **Config** | `examples/configs/l2_demo_patrol.toml` (`--wrap-xvfb`, `1280x720x24`) |
| **Run ID** | `20261208T020221458770Z`
| **git_commit** | Recorded in `colab_benchmark.json` for every run |
| **Wall-Clock Duration** | `5.20 s` (Patrol runtime: `4.55 s`) |
| **Steps Executed** | `9 / 9` (`100%`) |
| **Unique Findings** | `6` (`P0: 0 · P1: 3 · P2: 3`, `10` raw events) |
| **Frames Sampled** | `16` frames (`min 9.5 · avg 53.7 · max 60.0 FPS`; memory `180 MB` → `820 MB`) |
| **Gate & Report** | `openplaytest summarize runs/colab --fail-on P0` exit `0`; `report.html` rendered inline in Colab |

## Notes for L4 / A100 + Lumine 2 + Wine + DXVK

- Select **L4 GPU** or **A100 GPU** in Colab *Change runtime type* when quota is available.
- Set `INSTALL_WINE = True` in Cell 1 for Windows binaries under Wine + DXVK.
- Set `LUMINE2_URL` in Cell 3 to a reachable Lumine 2 HTTP server endpoint (`--lumine2-url`) to drive 3D games at 5Hz vision → 30Hz input.
