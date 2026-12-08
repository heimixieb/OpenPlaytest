# Automated Game Testing for Godot 4 (Headless CI & Semantic UI Tree)

**English** | [简体中文](../zh-CN/guides/godot4-automated-testing.md)

Run deterministic UI patrols against a Godot 4 project through the L2 semantic adapter. The bundled TownSquare sample runs with Godot 4.3 available as `godot4` on PATH. Use Python 3.11+ for TOML.

## Run the Godot 4 headless sample

Clone the repository and run these commands from its root.

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e .
```

The adapter listens on `127.0.0.1` only when all three conditions are met: the game is a Debug build, `OPENPLAYTEST_ADAPTER_ENABLED=1`, and `OPENPLAYTEST_ADAPTER_TOKEN` is non-empty. Before running the sample, set those environment variables in its `[runner.env]` table and set the same token under `[adapter]`. For a manually launched game, export the variables in its launch environment and configure OpenPlaytest with the same token.

Stage the adapter where the sample project's Autoload expects it.

```sh
mkdir -p examples/godot4_sample/addons/openplaytest
cp src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/
openplaytest run examples/configs/godot4_sample.toml
```

On PowerShell, use these commands for the same step.

```powershell
New-Item -ItemType Directory -Force examples/godot4_sample/addons/openplaytest | Out-Null
Copy-Item src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/
openplaytest run examples/configs/godot4_sample.toml
```

The config starts Godot with `--headless`, connects to its L2 adapter, reads the current state and UI tree, clicks `btn_bag`, and resets the scene. It disables visual-glitch detection for the headless sample. Inspect the HTML report under `runs/godot4-sample/`. See the [sample project instructions](../../examples/godot4_sample/README.md).

## Scaffold your Godot project and its CI workflow

From an existing Godot project's root, run the following.

```bash
python -m pip install openplaytest
openplaytest init --engine godot4 --with-ci
openplaytest validate openplaytest.toml
```

In **Project Settings → Globals → Autoload**, register `addons/openplaytest/openplaytest_adapter.gd` as `OpenPlaytestAdapter`. In `openplaytest.toml`, set the command to `["godot4", "--headless", "--path", "."]` under `[runner]`. Use the Debug build and set `OPENPLAYTEST_ADAPTER_ENABLED = "1"` and a non-empty `OPENPLAYTEST_ADAPTER_TOKEN` under `[runner.env]` for the launched game. Set `token` to the same value under `[adapter]`. Leave the port at `19731` or configure the same override on both sides.

Add `openplaytest_id` string metadata to the relevant `Control` nodes in Godot. For a visible, enabled button with the ID `btn_bag`, use these steps in the existing `[brain]` table.

```toml
script_steps = [
    { op = "wait_ready" },
    { op = "dump_ui" },
    { op = "click_element", target = "btn_bag" },
    { op = "assert_no_p0" },
]
```

Run `openplaytest run openplaytest.toml` from the game project. In the generated `.github/workflows/openplaytest.yml`, install Godot and prepare any assets before enabling the workflow's playtest steps. Set the guardrail step's positional argument to the directory where your workflow stages production inputs, such as `openplaytest guardrail build/release`. Exclude the QA autoload from production exports. See the [adapter template instructions](../../src/openplaytest/adapters/godot4/README.md).

## Inspect and record patrols (v0.3.0+)

Use the capabilities advertised during `openplaytest-rpc/1.1` negotiation to choose supported adapter operations. For scripted patrols, use `wait_for_*` steps such as `wait_for_element` to wait for UI conditions and `assert_*` steps such as `assert_element_visible` to check the result. Use `openplaytest inspect` to see live game state and the semantic UI tree when choosing selectors. Use `openplaytest record` to record interactions as scripted steps. Both commands offer a local browser UI with `--web`.
