# Unreal Engine 5 Automated QA & Release Guardrail

**English** | [简体中文](../zh-CN/guides/unreal5-automated-qa.md)

Use the Unreal Engine 5 L2 adapter to inspect UMG widget trees, invoke game actions, and collect errors from test builds. Use Python 3.11+ for the generated TOML config.

## Scaffold and compile the test plugin

From your Unreal project root, run:

```bash
python -m pip install openplaytest
openplaytest init --engine unreal5
openplaytest validate openplaytest.toml
```

The scaffold stages the module source and a README under `Plugins/OpenPlaytestAdapter/`. Use Unreal's plugin wizard to generate a blank C++ runtime plugin named `OpenPlaytestAdapter`. If the scaffold directory is already present, first stage your generated module files outside it so the wizard can create the plugin. Retain the generated `.uplugin` descriptor with its runtime module loaded at `Default`. Use the scaffold module's `OpenPlaytestAdapter.Build.cs` in `Source/OpenPlaytestAdapter/`, put `OpenPlaytestAdapter.h` in that module's `Public/` directory, and put `OpenPlaytestAdapter.cpp` in `Private/`. Rebuild the project. See the [adapter module instructions](../../src/openplaytest/adapters/unreal5/README.md).

## Run an automated patrol

`UOpenPlaytestAdapterSubsystem` starts with the game instance. The listener requires a non-Shipping build, a non-empty `OPENPLAYTEST_ADAPTER_TOKEN`, and either `OPENPLAYTEST_ADAPTER_ENABLED=1` or `-OpenPlaytestAdapter`. These requirements also apply to Play In Editor (PIE). When starting Unreal manually, export the variables in the editor or game's launch environment and pass the flag on its command line if using that option. The listener binds to `127.0.0.1`. Use one test game per listening port.

Keep the generated `[adapter]` level at `L2`. Set `runner.client_cmd` to the path and arguments of the standalone Development Build. OpenPlaytest passes `[runner.env]` to the standalone game. To use `-OpenPlaytestAdapter` instead of the enable variable, add the flag to `runner.client_cmd`. Generate a fresh token for the run and replace both token placeholders in the generated config with that value.

```toml
[runner.env]
OPENPLAYTEST_ADAPTER_ENABLED = "1"
OPENPLAYTEST_ADAPTER_TOKEN = "<per-run-token>"
OPENPLAYTEST_ADAPTER_PORT = "19732"

[adapter]
level = "L2"
host = "127.0.0.1"
port = 19732
token = "<per-run-token>"

[brain]
kind = "scripted"
script_steps = [
    { op = "wait_ready" },
    { op = "get_state" },
    { op = "dump_ui" },
    { op = "assert_no_p0" },
]
```

The default port is `19731`. This example overrides it with `19732` in both the game environment and OpenPlaytest. Run from the Unreal project root:

```bash
openplaytest run openplaytest.toml
```

Open the HTML report and use the semantic UI tree from the `dump_ui` step to choose a visible, enabled UMG button. Add a `click_element` step whose `target` is the reported object-path ID. See the [L2 adapter protocol](../PROTOCOL.md) for the state and UI payloads.

## Inspect and record patrols (v0.3.0+)

Use the capabilities advertised during `openplaytest-rpc/1.1` negotiation to choose supported adapter operations. For scripted patrols, use `wait_for_*` steps such as `wait_for_element` to wait for UI conditions and `assert_*` steps such as `assert_element_visible` to check the result. Use `openplaytest inspect` to see live game state and the semantic UI tree when choosing selectors. Use `openplaytest record` to record interactions as scripted steps. Both commands offer a local browser UI with `--web`.

## Enforce the release guardrail

The listener, RPC handlers, and log hook compile out when `UE_BUILD_SHIPPING` is `1`. Exclude the test plugin from production packaging and run the guardrail against the staged release inputs. Replace the path below with your staging directory.

```bash
openplaytest guardrail build/release
```

The CLI returns exit code 1 if staged text files contain adapter markers such as `UOpenPlaytestAdapterSubsystem` or `OpenPlaytestAdapter.h`. Use the file paths and line numbers in its JSON output to find leaked QA inputs.
