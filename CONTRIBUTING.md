# Contributing to OpenPlaytest

Thank you for helping build **OpenPlaytest** (*Playwright for Games*)!

## Development Setup

OpenPlaytest's core has **zero mandatory runtime dependencies** and supports **Python 3.10+**.

```bash
git clone https://github.com/<your-org>/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e ".[dev]"
```

## Local Quality Gate

Before opening a Pull Request, please ensure all checks pass:

```bash
# 1. Lint
ruff check src tests examples deploy

# 2. Full unit + integration test suite
python -m unittest discover -s tests -v

# 3. End-to-end demo & HTML dashboard generation
python -m openplaytest.cli demo --out runs

# 4. Environment check
python -m openplaytest.cli doctor
```

## Architecture Boundaries

- **Core must stay zero-dependency**: Optional packages (`Pillow`, `mss`, `mcp`, `httpx`, `ffmpeg`) must always be lazily imported with clean stdlib fallbacks.
- **Zero proprietary game assets**: Never commit commercial game binaries, private RPC tables, or copyrighted scripts. Keep all adapters generic (`L0`, Godot 4, Unity, Unreal, Pygame, etc.).
- **HTML Dashboard UI (`src/openplaytest/core/report.py`)**: Keep the report single-file, self-contained, accessible, XSS-safe (`html.escape`), and visually verified in both Dark and Light themes.

## Adding a New Engine Adapter (L2)

See [docs/PROTOCOL.md](docs/PROTOCOL.md) for the 8 minimal JSON-RPC primitives (`ping`, `get_state`, `dump_ui`, `invoke_action`, `drain_errors`, etc.). Place new engine templates under `src/openplaytest/adapters/<engine>/` with a `README.md` and release-build guard (`#if DEVELOPMENT_BUILD` / `OS.has_feature("debug")`).
