# Contributing to OpenPlaytest

**English** | [简体中文](docs/zh-CN/CONTRIBUTING.md)

Thank you for your interest in contributing to **OpenPlaytest**! We welcome bug reports, engine adapters, sentinel improvements, documentation fixes, and pull requests.

## Development Setup

OpenPlaytest has a **zero-dependency Python 3.10+ core**. Development tooling (`pytest`, `ruff`) is installed via the `dev` extra:

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e ".[dev]"
```

## Verification Checklist Before Opening a PR

Run these checks locally before pushing:

```bash
# 1. Lint & style (Ruff)
ruff check src tests examples deploy

# 2. Full test suite (pytest & stdlib unittest)
python -m pytest -v
python -m unittest discover -s tests -v

# 3. End-to-end synthetic demo & multi-client stress smoke
openplaytest demo --out runs/local-demo
openplaytest stress --demo --clients 2 --out runs/local-stress

# 4. Release guardrail check
openplaytest guardrail src/openplaytest/adapters/godot4   # expected exit 1 (adapter detected)
```

If you modify any interactive HTML dashboard (`core/report.py`, `core/stress_report.py`, `core/diff_report.py`), visually verify the generated HTML in a real browser across both **Dark** and **Light** themes and include screenshots in your PR.

## Architecture & Core Principles

1. **Zero mandatory third-party dependencies in core**: Optional integrations (`pillow`, `mss`, `mcp`, `httpx`, `imageio`) must degrade gracefully when absent.
2. **Engine adapters must remain shipping-safe**: Every L2 adapter template (`godot4`, `unity`, `unreal5`) must bind strictly to `127.0.0.1`, require a shared token, compile out of release/shipping builds, and have matching detection rules in `src/openplaytest/guardrail.py`.
3. **Protocol parity**: New engine adapters should implement all 8 `openplaytest-rpc/1.0` methods documented in [docs/PROTOCOL.md](docs/PROTOCOL.md).
4. **Intended use**: Contributions must stay focused on automated game QA, CI regression testing, and developer-owned or authorized sandboxes.

## Pull Request Process

- Keep PRs focused and well-scoped with unit/integration tests for new behavior.
- Update `CHANGELOG.md` under `## [Unreleased]` for user-visible features or fixes.
- Use the repository PR template when submitting your change.
