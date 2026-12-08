# Security Policy

**English** | [简体中文](docs/zh-CN/SECURITY.md)

## Supported Versions

Security fixes are applied to the latest `main` branch and the newest release tag.

## Security Model & Guardrails

OpenPlaytest is designed strictly for **developer-owned game QA, CI regression pipelines, and authorized local/sandbox environments**:

- **Loopback-only RPC**: All L2 engine adapters (`godot4`, `unity`, `unreal5`) bind exclusively to `127.0.0.1` (never `0.0.0.0`) and require a per-run shared secret (`OPENPLAYTEST_ADAPTER_TOKEN`).
- **Compile-out Shipping Protection**: Adapters are gated behind debug/non-shipping flags (`#if !UE_BUILD_SHIPPING`, `DEVELOPMENT_BUILD`, `OS.is_debug_build()`) and require an explicit opt-in environment variable (`OPENPLAYTEST_ADAPTER_ENABLED=1`).
- **Release Guardrail (`openplaytest guardrail`)**: Built-in static scanner to block accidental inclusion of test adapters, debug ports, or harness tokens in release/shipping artifacts before distribution.
- **No Anti-Cheat Bypass or Unauthorized Automation**: OpenPlaytest must never be used to automate, scrape, or violate the Terms of Service of third-party live online games.

### Plugin Dynamic Import Trust Boundary

`runner.plugin`, `adapter.plugin`, and `capture.plugin` point to Python modules that OpenPlaytest dynamically imports and executes. `openplaytest validate --load-plugins` also triggers those imports and executes module code. That code runs with the full privileges of the current Python process.

Only load plugins from trusted sources. For untrusted pull request configs, use plain `openplaytest validate` for static validation without `--load-plugins`.

## Reporting a Vulnerability

If you discover a security vulnerability (for example, an accidental network exposure in an adapter template, command injection in a runner, or a Release Guardrail bypass):

1. **Do not** open a public GitHub issue with exploit details.
2. Report it privately using GitHub Security Advisories: `https://github.com/heimixieb/OpenPlaytest/security/advisories/new`.
3. Include affected files, reproduction steps, and potential impact.

We aim to acknowledge reports within 72 hours and publish a fix promptly once verified.
