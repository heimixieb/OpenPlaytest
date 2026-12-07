# Security & Responsible Use Policy

## Intended Use

**OpenPlaytest** is strictly intended for:
- Game developers and QA engineers testing their own games or authorized sandboxes
- Automated CI/CD regression pipelines and local/cloud playtest harnesses
- Academic and open-source game AI research

OpenPlaytest must **not** be used to automate, bot, cheat, or violate the Terms of Service of live third-party multiplayer games.

## Guardrails

- **Loopback + Ephemeral Token**: L2 Semantic UI Tree adapters bind only to `127.0.0.1` and authenticate requests with an ephemeral token.
- **Release Guardrail**: Run `openplaytest guardrail <shipping_build_dir>` in CI to verify no debug hooks or playtest adapters leak into production releases.
- **OS-Level Input Isolation**: When running OS-level input drivers (such as Lumine 2 on Windows), always run inside a dedicated Virtual Display, VM, or headless Linux container (`Xvfb + Wine + DXVK`).

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories instead of opening a public issue.
