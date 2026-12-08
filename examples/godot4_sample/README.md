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

The engine needs `OPENPLAYTEST_ADAPTER_ENABLED=1`, which the sample config
sets for the launched process. For an authenticated run, export a fresh token
in the shell and set `token` under `[adapter]` in a private copy of
`examples/configs/godot4_sample.toml` to the exact same value. The harness
uses the TOML value and Godot reads `OPENPLAYTEST_ADAPTER_TOKEN`. Keep the
private copy out of version control.

```sh
export OPENPLAYTEST_ADAPTER_ENABLED=1
export OPENPLAYTEST_ADAPTER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
# After setting the matching token in the private TOML:
openplaytest run examples/configs/godot4_sample.local.toml
```

In PowerShell, use `$env:OPENPLAYTEST_ADAPTER_ENABLED = '1'` and
`$env:OPENPLAYTEST_ADAPTER_TOKEN = python -c 'import secrets; print(secrets.token_urlsafe(32))'`.
Run the patrol from the repository root.

The patrol opens the bag through `btn_bag` and reloads the sample scene. Invoke a semantic click on `btn_buggy` to record the simulated error separately.
