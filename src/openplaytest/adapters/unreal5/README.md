# Unreal Engine 5 L2 adapter

1. Create a blank C++ plugin named `OpenPlaytestAdapter` in the test project. Keep its generated `.uplugin` descriptor with an `OpenPlaytestAdapter` runtime module loaded at `Default`. Replace the generated module files under `Source/OpenPlaytestAdapter/` with `OpenPlaytestAdapter.Build.cs` at the module root, `OpenPlaytestAdapter.h` in `Public/`, and `OpenPlaytestAdapter.cpp` in `Private/`.
2. Set `OPENPLAYTEST_ADAPTER_TOKEN` to the same non-empty per-run token in both process environments. Set `OPENPLAYTEST_ADAPTER_ENABLED=1` in the game environment or launch with `-OpenPlaytestAdapter`. These conditions also apply to Play In Editor.
3. Enter Play In Editor or start a non-Shipping build. Set the OpenPlaytest adapter level to `L2` and use host `127.0.0.1`.

The game instance subsystem starts the loopback listener only in a non-Shipping build. It requires a non-empty `OPENPLAYTEST_ADAPTER_TOKEN` and either `OPENPLAYTEST_ADAPTER_ENABLED=1` or `-OpenPlaytestAdapter`. `reload_or_relogin` reopens the current map, and `shutdown` exits the play session or test process.

The default port is `19731` when `OPENPLAYTEST_ADAPTER_PORT` is unset or empty. For an override, set a decimal port from 1 to 65535 in the game environment and use the same port in OpenPlaytest. An invalid override prevents the listener from starting. Use one game instance per listening port.

`dump_ui` walks viewport UMG widgets and their widget trees. Use the reported object-path IDs as `target_id` values for visible, enabled `UButton` widgets. Bounds are viewport pixels. `get_state` reports the first player pawn's position, visible top-level UMG panels, frame rate and process physical memory. `drain_errors` retrieves a bounded batch of buffered Unreal warnings, errors and fatal log entries.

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
