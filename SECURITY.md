# Security Policy

**English** | [简体中文](docs/zh-CN/SECURITY.md)

## Supported Versions

Security fixes are applied to the latest `main` branch and the newest release tag.

## Security Model & Guardrails

OpenPlaytest is designed strictly for **developer-owned game QA, CI regression pipelines, and authorized local/sandbox environments**:

- **Loopback-only RPC with explicit opt-in**. All three L2 engine adapters (Godot 4, Unity, and Unreal Engine 5) bind exclusively to `127.0.0.1`. Each requires both a non-empty `OPENPLAYTEST_ADAPTER_TOKEN` and `OPENPLAYTEST_ADAPTER_ENABLED=1`. `openplaytest init` generates random adapter tokens with `secrets.token_urlsafe(24)`.
- **Shipping-build protection**. Adapters are gated behind debug or non-shipping checks (`#if !UE_BUILD_SHIPPING`, `DEVELOPMENT_BUILD`, `OS.is_debug_build()`).
- **Release Guardrail (`openplaytest guardrail`)**: Built-in static scanner to block accidental inclusion of test adapters, debug ports, or harness tokens in release/shipping artifacts before distribution.
- **No Anti-Cheat Bypass or Unauthorized Automation**: OpenPlaytest must never be used to automate, scrape, or violate the Terms of Service of third-party live online games.

### Local web tools

`InspectorWebServer` and `RecorderWebServer` share loopback Host and Origin validation and a 1 MiB request-body limit. Their save endpoints restrict writes to the configured save sandbox.

### AgentBrain data and actions

`AgentBrain` defaults to `send_screenshot = false` and supports an `allowed_actions` allowlist. Treat `forbidden_keywords` as an auxiliary guard. It provides no sandboxing.

### Plugin Dynamic Import Trust Boundary

`runner.plugin`, `adapter.plugin`, and `capture.plugin` point to Python modules that OpenPlaytest dynamically imports and executes. `openplaytest validate --load-plugins` also triggers those imports and executes module code. That code runs with the full privileges of the current Python process.

Only load plugins from trusted sources. For untrusted pull request configs, use plain `openplaytest validate` for static validation without `--load-plugins`.

## Reporting a Vulnerability

If you discover a security vulnerability (for example, an accidental network exposure in an adapter template, command injection in a runner, or a Release Guardrail bypass):

1. **Do not** open a public GitHub issue with exploit details.
2. Report it privately using GitHub Security Advisories: `https://github.com/heimixieb/OpenPlaytest/security/advisories/new`.
3. Include affected files, reproduction steps, and potential impact.

We aim to acknowledge reports within 72 hours and publish a fix promptly once verified.
