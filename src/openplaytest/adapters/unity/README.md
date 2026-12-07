# Unity L2 adapter

1. Copy `OpenPlaytestAdapter.cs` into a Unity project with the Unity UI (uGUI) package. Add the component to one active GameObject in the test scene.
2. Set `OPENPLAYTEST_ADAPTER_TOKEN` to a per-run token in both process environments.
3. Enter Play Mode or start a Development Build. Set the OpenPlaytest adapter level to `L2`, with host `127.0.0.1` and port `19731`.

The TCP listener and RPC handlers compile in the editor and Development Builds. Keep the template out of release packaging. `shutdown` exits Play Mode or quits the player.

`dump_ui` walks uGUI canvases and reports hierarchy-based IDs, labels, and screen bounds. `click` submits an active, interactable `Button`. Register game-specific actions with `RegisterAction`. Extend `ActionParameters` with serializable fields for those actions. Callbacks and UI traversal run on Unity's main thread. The template reports scene, frame rate and allocated memory. Add game-specific position and panel state if a patrol needs them.

`drain_errors` retrieves and clears queued Unity errors, assertions, and exceptions observed after the component starts.
