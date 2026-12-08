# Godot 4 L2 adapter

1. Copy `openplaytest_adapter.gd` into the test project and add it under **Project Settings → Globals → Autoload** as `OpenPlaytestAdapter`.
2. Set `OPENPLAYTEST_ADAPTER_ENABLED=1` in the game environment and set `OPENPLAYTEST_ADAPTER_TOKEN` to the same non-empty per-run token in both process environments.
3. Run the Debug game. Set the OpenPlaytest adapter level to `L2` and use host `127.0.0.1`.

The autoload starts the loopback listener only in a Debug build with `OPENPLAYTEST_ADAPTER_ENABLED=1` and a non-empty `OPENPLAYTEST_ADAPTER_TOKEN`. `shutdown` exits the running game.

The default port is `19731` when `OPENPLAYTEST_ADAPTER_PORT` is unset or empty. For an override, set a decimal port from 1 to 65535 in the game environment and use the same port in OpenPlaytest. An invalid override prevents the listener from starting.

`dump_ui` walks the current scene's `Control` nodes. Add string metadata `openplaytest_id` to controls that need stable IDs. Semantic clicks emit a visible, enabled `BaseButton`'s `pressed` signal. Register project-specific actions with `register_action(name, callback)`. A callback receives the protocol parameter dictionary and returns a dictionary containing `ok` and `detail`.

Call `OpenPlaytestAdapter.record_error(message, stack)` from project error hooks on the main thread. `drain_errors` retrieves a bounded batch of those entries. The state template reports the current scene, FPS and Godot static memory. Populate position and active panels from the game if the patrol uses them.
