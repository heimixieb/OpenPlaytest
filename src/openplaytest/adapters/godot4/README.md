# Godot 4 L2 adapter

1. Copy `openplaytest_adapter.gd` into the test project and add it under **Project Settings → Globals → Autoload** as `OpenPlaytestAdapter`.
2. Set `OPENPLAYTEST_ADAPTER_TOKEN` to a per-run token in the game and OpenPlaytest environments.
3. Run the debug game and set the OpenPlaytest adapter level to `L2`, with host `127.0.0.1` and port `19731`.

The autoload enables the listener in debug builds or when `OPENPLAYTEST_ADAPTER_ENABLED=1` is set. Keep the autoload and override out of production exports. `shutdown` exits the running game.

`dump_ui` walks the current scene's `Control` nodes. Add string metadata `openplaytest_id` to controls that need stable IDs. Semantic clicks emit a visible, enabled `BaseButton`'s `pressed` signal. Register project-specific actions with `register_action(name, callback)`. A callback receives the protocol parameter dictionary and returns a dictionary containing `ok` and `detail`.

Call `OpenPlaytestAdapter.record_error(message, stack)` from project error hooks on the main thread. `drain_errors` retrieves and clears those entries. The state template reports the current scene, FPS and Godot static memory. Populate position and active panels from the game if the patrol uses them.
