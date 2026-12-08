# Unity AI Playtesting with MCP (Claude Code, Codex & Cursor)

**English** | [简体中文](../zh-CN/guides/unity-ai-playtesting-mcp.md)

Connect an AI client to a Unity test scene through OpenPlaytest's stdio MCP server. The Unity L2 adapter exposes scene state and a semantic tree for uGUI, including button IDs and screen bounds. Use Python 3.11+ for the generated TOML config.

## Install the Unity L2 adapter

From an existing Unity project's root, run:

```bash
python -m pip install openplaytest
openplaytest init --engine unity
openplaytest validate openplaytest.toml
```

The scaffold writes `OpenPlaytestAdapter.cs` under `Assets/Plugins/OpenPlaytest/`. Make sure the project has Unity UI (uGUI), add the component to one active GameObject, and add a Canvas with a visible, interactable Button. An EventSystem lets the adapter submit events to the button. For a complete TownSquare fixture, follow the [Unity sample instructions](../../examples/unity_sample/README.md).

## Start the game, then start MCP

1. Set `OPENPLAYTEST_ADAPTER_TOKEN` in the environment that launches the Unity Editor or Development Build. For this local example, use `dev-openplaytest-token`, which matches the generated TOML config. Enter Play Mode or start the Development Build and keep it running. The adapter defaults to loopback port `19731`.
2. Configure Claude Code, Codex, or Cursor to launch the following command over stdio from the Unity project root. If your client uses another working directory, pass the absolute path to the config. The adapter connection is opened when the MCP process starts.

   ```bash
   openplaytest mcp --config openplaytest.toml
   ```

   ```json
   {
     "command": "openplaytest",
     "args": ["mcp", "--config", "openplaytest.toml"]
   }
   ```

Ask the client to call `playtest_get_state` and `playtest_dump_ui`. Inspect the reported button ID and ask the client to invoke the semantic `click` action for that ID. If MCP reports a connection failure, check that the scene is playing, the adapter GameObject is active, and the ports and tokens match. If you change `OPENPLAYTEST_ADAPTER_PORT` in the Unity process, update `adapter.port` in the TOML.

## Scan Unity release inputs

The adapter RPC listener is compiled for the Unity Editor and Development Builds. Exclude the QA component and its source from production packaging. Run this command after staging production inputs, substituting the actual staging directory.

```bash
openplaytest guardrail build/release
```

The command scans text files for known adapter markers and returns exit code 1 if it finds a violation. Review any flagged files before packaging. See the [Unity adapter instructions](../../src/openplaytest/adapters/unity/README.md) for registering game-specific actions.
