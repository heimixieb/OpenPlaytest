# Unity L2 adapter

1. Copy `OpenPlaytestAdapter.cs` into a Unity project with the Unity UI (uGUI) package. Add the component to one active GameObject in the test scene.
2. Set `OPENPLAYTEST_ADAPTER_ENABLED=1` in the game environment and set `OPENPLAYTEST_ADAPTER_TOKEN` to the same non-empty per-run token in both process environments.
3. Enter Play Mode or start a Development Build. Set the OpenPlaytest adapter level to `L2` and use host `127.0.0.1`.

The listener starts only in the Unity Editor or a Development Build with `OPENPLAYTEST_ADAPTER_ENABLED=1` and a non-empty `OPENPLAYTEST_ADAPTER_TOKEN`. `shutdown` exits Play Mode or quits the player.

The default port is `19731` when `OPENPLAYTEST_ADAPTER_PORT` is unset or empty. For an override, set a decimal port from 1 to 65535 in the game environment and use the same port in OpenPlaytest. An invalid override prevents the listener from starting.

`dump_ui` walks uGUI canvases and reports hierarchy-based IDs, labels, and screen bounds. `click` submits an active, interactable `Button`. Register game-specific actions with `RegisterAction`. Extend `ActionParameters` with serializable fields for those actions. Callbacks and UI traversal run on Unity's main thread. The template reports scene, frame rate and allocated memory. Add game-specific position and panel state if a patrol needs them.

`drain_errors` retrieves a bounded batch of queued Unity errors, assertions, and exceptions observed after the component starts.
