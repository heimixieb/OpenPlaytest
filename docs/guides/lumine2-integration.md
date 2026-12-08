# Lumine 2 Integration with OpenPlaytest — Automated QA for Autonomous Game Agents

**English** | [简体中文](../zh-CN/LUMINE2_GUIDE.md)

Lumine 2 explores a game through screenshots and mouse and keyboard actions. OpenPlaytest records those actions alongside client and server errors, so a QA team can see what the agent was doing when a regression occurred.

## Run the 30-second mock-server demo

Use Python 3.11+ and start from the repository root. The standalone demo requires a v0.2.0 checkout containing `examples/lumine2_integration/`. It uses a local mock server and needs no GPU or model download.

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e .
python examples/lumine2_integration/run_lumine2_demo.py
```

Open the HTML report for the demo run and inspect the action timeline and client/server findings. See the [standalone demo README](../../examples/lumine2_integration/README.md) for its options and example output.

If your checkout predates the standalone demo, the existing exploration config can exercise the dry-run path from the same directory. It generates empty action chunks and skips model requests.

```bash
openplaytest run examples/configs/lumine2_explore.toml
```

## Point the demo at a real Lumine 2 GPU server

Start your GPU server and wait for its `GET /health` endpoint to report readiness. The `http://127.0.0.1:8000` example is for a local loopback demo. Pass the local server root URL to the standalone demo. The bridge appends `/reset` and `/v1/chat/completions` itself.

```bash
python examples/lumine2_integration/run_lumine2_demo.py --lumine2-url http://127.0.0.1:8000
```

For a remote GPU host, require `https://` or an authenticated SSH or VPN tunnel. In a remote run, screenshots and goal prompts leave the test machine and reach the GPU host, including through a tunnel. Non-loopback plain HTTP is blocked by default. `OPENPLAYTEST_ALLOW_INSECURE_HTTP=1` explicitly opts into insecure HTTP and belongs only in a trusted test environment.

For an actual game patrol, use [the exploration config](../../examples/configs/lumine2_explore.toml) as a starting point. Set `runner.client_cmd`, choose the display and input setup for your test build, set `brain.lumine2_dry_run = false`, and set `brain.lumine2_base_url` (or `OPENPLAYTEST_LUMINE2_URL`) to the GPU server. Start with a focused goal such as reaching the first quest dialog.

## Trace 5 Hz vision to 30 Hz input

At the default target of 5 Hz, the bridge sends a recent frame and the current goal for each model step. Each response describes about 200 ms of input, including mouse movement, scrolling, and six keyboard sub-intervals of roughly 33 ms each. OpenPlaytest records each `lumine2_chunk` before dispatching it through the input driver. When a finding exports a Dashcam clip, the chunk records in `repro.jsonl` show which inputs preceded it. Actual inference cadence depends on server latency.

## Correlate the Dual-Side Blackbox logs

Set `runner.client_log_path` and `runner.server_log_path` to capture test-client and sandbox-server output. Use a separate log file per side and per run. When a client freezes after a save, check the matching time window for a server-side RPC error or save failure, then use the Dashcam timeline to recover the actions that led to it.

Read the [architecture](../ARCHITECTURE.md) and [Lumine 2 bridge protocol](../PROTOCOL.md#2-lumine-2-native-bridge-protocol) for the data flow and HTTP payloads.
