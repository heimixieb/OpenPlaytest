# TownSquare Godot 4.3 sample

Install Godot 4.3 as `godot4` on PATH and install OpenPlaytest. From the repository root, stage the adapter autoload before launching the sample. Run the same copy step in CI and keep the staged copy out of release inputs.

PowerShell

```powershell
New-Item -ItemType Directory -Force examples/godot4_sample/addons/openplaytest | Out-Null; Copy-Item src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/openplaytest_adapter.gd
```

POSIX shell

```sh
mkdir -p examples/godot4_sample/addons/openplaytest && cp src/openplaytest/adapters/godot4/openplaytest_adapter.gd examples/godot4_sample/addons/openplaytest/openplaytest_adapter.gd
```

Run the headless patrol from the repository root.

```sh
openplaytest run examples/configs/godot4_sample.toml
```

The patrol opens the bag through `btn_bag` and reloads the sample scene. Invoke a semantic click on `btn_buggy` to record the simulated error separately.
