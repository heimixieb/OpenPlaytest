# Unreal Engine 5 L2 adapter

1. Create a blank C++ plugin named `OpenPlaytestAdapter` in the test project. Keep its generated `.uplugin` descriptor with an `OpenPlaytestAdapter` runtime module loaded at `Default`. Replace the generated module files under `Source/OpenPlaytestAdapter/` with `OpenPlaytestAdapter.Build.cs` at the module root, `OpenPlaytestAdapter.h` in `Public/`, and `OpenPlaytestAdapter.cpp` in `Private/`.
2. Set `OPENPLAYTEST_ADAPTER_TOKEN` to a nonempty per-run token in both process environments. Start Play In Editor, or start a Development Build with `OPENPLAYTEST_ADAPTER_ENABLED=1` or `-OpenPlaytestAdapter`.
3. Set the OpenPlaytest adapter level to `L2`, with host `127.0.0.1` and port `19731`. Set `OPENPLAYTEST_ADAPTER_PORT` in the game environment and use the same port in OpenPlaytest to override the default. Use one game instance per listening port.

The game instance subsystem starts automatically. The listener, RPC handlers and log hook compile out of Shipping builds. Keep the plugin out of production packaging. `reload_or_relogin` reopens the current map, and `shutdown` exits the play session or test process.

`dump_ui` walks viewport UMG widgets and their widget trees. Use the reported object-path IDs as `target_id` values for visible, enabled `UButton` widgets. Bounds are viewport pixels. `get_state` reports the first player pawn's position, visible top-level UMG panels, frame rate and process physical memory. `drain_errors` retrieves and clears buffered Unreal warnings, errors and fatal log entries.

Register game-specific actions from the game thread. Add `OpenPlaytestAdapter` to the calling module's dependencies and include `OpenPlaytestAdapter.h`. The callback receives the entire RPC parameter object and runs on the game thread.

```cpp
if (auto* Adapter = GetGameInstance()->GetSubsystem<UOpenPlaytestAdapterSubsystem>())
{
    Adapter->RegisterAction(TEXT("reset_fixture"), FOpenPlaytestActionHandler::CreateLambda(
        [](const FJsonObject&) -> FOpenPlaytestActionResult
        {
            // Reset the playtest fixture here.
            return {true, TEXT("Fixture reset")};
        }));
}
```
