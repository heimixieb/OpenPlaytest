# TownSquare Unity sample

1. Create a Unity project with the Unity UI (uGUI) package. Copy `src/openplaytest/adapters/unity/OpenPlaytestAdapter.cs` and `examples/unity_sample/OpenPlaytestSampleScene.cs` into its `Assets` folder.
2. Create and save a scene named `TownSquare`. Add an active GameObject with both scripts. Add a Canvas and an EventSystem. Under the Canvas, add a legacy UI Text with the text `TownSquare Unity` and two legacy UI Buttons named `BagButton` and `BuggyButton`. Set the button labels to `Open Bag` and `Trigger Fault`, and position the controls so all three are visible.
3. In the sample component's Inspector, assign the adapter, title Text, and both Button references. Add `TownSquare` as the first included scene in Build Settings or Build Profiles, then make a standalone Development Build. The config expects the Windows executable at `examples/unity_sample/build/TownSquare.exe` relative to the repository root. For another location or platform, update `runner.client_cmd`.
4. Run the patrol from the repository root with the Unity Editor out of Play Mode so the player can bind port `19731`. Unity needs `OPENPLAYTEST_ADAPTER_ENABLED=1`, which the sample config sets for the player. Export a fresh token in your shell and set `token` under `[adapter]` in a private copy of `examples/configs/unity_sample.toml` to the exact same value. The harness uses the TOML value and Unity reads `OPENPLAYTEST_ADAPTER_TOKEN`. Keep the private copy out of version control.

```powershell
$env:OPENPLAYTEST_ADAPTER_ENABLED = '1'
$env:OPENPLAYTEST_ADAPTER_TOKEN = python -c 'import secrets; print(secrets.token_urlsafe(32))'
# After setting the matching token in the private TOML:
openplaytest run examples/configs/unity_sample.local.toml
```

The patrol clicks `BagButton`, calls `open_bag`, and reloads the scene through `reset_scene`. Click `Trigger Fault` separately to send a simulated error to the adapter.
