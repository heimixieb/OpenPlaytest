# Long patrols and actionable failure reports

Run this offline fixture from the repository root. It uses a synthetic frame and a fixed log. No game process or GPU is needed. Use Python 3.11+ for TOML, or JSON on Python 3.10.

```shell
openplaytest validate examples/configs/long_patrol.toml
openplaytest run examples/configs/long_patrol.toml --loop 2 --export agent-brief,github-issue
```

The empty `runner.client_cmd` warning is intentional. Open `runs/long-patrol/<run_id>/report.html`. Each patrol should pass three steps and ignore two noisy lines. Four occurrences produce two P1 findings sharing one clip. The first points to `journal.py` and the second groups three missing textures. P1 findings alone do not fail a patrol. CI can set a separate threshold.

## Verify the actual installation

Merge the settings below into your existing configuration. Resolve relative build paths against `runner.cwd` and keep generated logs, reports and caches outside the measured tree.

```toml
[runner]
cwd = "/content/game"
build_meta = { revision = "candidate-12", runtime = "wine" }
build_files = { server = "bin/server", scripts = "client/scripts" }
# Pin the digest from a known good installation.
# expected_sha256 = { scripts = "<64 hexadecimal characters>" }
```

Run once with only `build_files` to record the installed digests. Pin `build_meta["sha256.scripts"]` from a trusted build in `expected_sha256.scripts`. A mismatch, missing input or linked entry prevents startup. See the `build_preflight` step for details. Directory hashes use a top-down walk with sorted directory and file names. For each file the digest receives its UTF-8 relative POSIX path, a zero byte and its raw SHA-256 digest. Empty directories do not change the hash.

A runner plugin may return public `build_meta` labels from `start()`, including GPU and Wine versions. Plugin labels take priority. The `sha256.*` namespace is reserved for measured digests. Never supply credentials, account information, environment dumps or raw command output. Compare completed patrols with `openplaytest diff <baseline> <candidate> --out runs/diff`.

## Filter and correlate failures

```toml
[blackbox]
client_ignore_patterns = ['^STEP context ', '^ERROR: optional audio backend unavailable$']
server_ignore_patterns = ['^ERROR: known probe failed$']
normalize_resource_paths = true
cross_source_window_sec = 1.0
skip_existing_logs = true
max_dashcam_clips_per_run = 15
dashcam_dedupe_window_sec = 3.0
```

- Ignore patterns apply to log files and adapter events on the specified side. Context remains available and ignored events are counted. Recognized P0 events bypass suppression. Test narrow rules against representative logs. Each patrol reuses an isolated regex process. Timeouts retain completed matches and discard the worker.
- Python tracebacks can span polls. An identifiable exception type and last frame form a signature. A pair of file and adapter observations inside the time window counts once. Inspect `meta.sources` and `meta.paired_events`. Set the window to zero to disable pairing. Events without a usable frame fall back to message grouping.
- Optional resource grouping masks values after `path=`, `file=` and `asset=`. Inspect up to three distinct samples in `meta.samples`. Leave it off for separate asset tracking.
- Failures in the same step and action can share evidence inside the clip window. At the clip limit, findings and available reproduction actions are retained. Zero clips disables automatic recording. A zero window disables sharing. Standard P6 frames are stored as PNG.
- Enable `skip_existing_logs` for append-only logs. This marks existing log ends before startup. With a client or server command configured, the CLI skips prior logs from the second iteration onward. Keep the default off for static fixtures.

## Recovery and coverage

```toml
[report]
checkpoint_after_step = true

[brain]
kind = "scripted"
min_successful_actions = 1
after_each_step = { op = "invoke", action = "dismiss_modals" }
script_steps = [
  { op = "invoke", action = "probe", label = "Journal", continue_on_error = true },
  { op = "get_state", teardown = {} }
]
```

Each completed step atomically replaces `patrol_result.json` via a sibling temporary file. A checkpoint has `partial=true` and status `INCONCLUSIVE`. Normal finalization generates the reports and sets `partial=false`. Checkpoints show progress. They cannot restore a running game session. The Lumine 2 exploration loop counts as one step. Custom brains can call `context.on_step(step)` as they make progress.

Implement cleanup actions in the game plugin. Override the default with a per-step `teardown`, or use `{}` to skip it. A cleanup error supplements the original failure. The minimum successful action count defaults to zero. When enabled, it excludes blocked and soft-failed actions. Missing the target generates an `action_coverage` diagnostic. Missing events, regex timeouts and remaining unread bytes produce `log_coverage` diagnostics. Both result in `INCONCLUSIVE` unless a failure or cancellation takes precedence.

Enable `fail_on_disconnect = true` in `[blackbox]` only when an adapter can distinguish unexpected disconnections from login and scene transitions. Use `extra.net_connected = false` or narrowly scoped `server_disconnect_patterns` for the specific session. The patrol stops on the next state check. A blocking plugin call must return first. Never use a global disconnection pattern on a shared server. See the [L2 protocol](../PROTOCOL.md).

## CLI and cloud diagnostics

```shell
openplaytest run game.toml --output-dir runs/night --set runner.plugin_options.client_root=/content/game --env DISPLAY=:99 --skip-relogin --until-minutes 60 --export agent-brief,github-issue
openplaytest doctor --wine
openplaytest doctor --colab
openplaytest guardrail build/release --binary-fallback
```

Repeat `--set` for dotted keys. Values parse as JSON first, falling back to text. CLI flags override environment defaults and configuration. `--env` passes values to the runner. Keep secrets off the command line. `--skip-relogin` disables the automatic check only. Explicit scripted relogins still run. `--export` requires JSON and writes local drafts.

`--loop N` starts at most N separate patrols. Omit N to continue until interrupted or a run is unsuccessful. `--until-minutes` limits when a new patrol can start. A running patrol can finish. Each has its own startup, artifact directory and cleanup.

Run `doctor --wine` inside the target runtime to check Linux, display connectivity, Wine and optional tools. `--colab` additionally requires access to an NVIDIA GPU. DLL and manifest presence cannot confirm successful rendering.

Release scans are strict by default. Use `--binary-fallback` only for expected text files that fail decoding or contain binary controls. It searches bounded chunks for built-in markers and records `binary_scanned_files`. It cannot decrypt code or verify the absence of encrypted test hooks. Unverifiable extra regular expressions still fail the scan.

## Resume a batch

With JSON reporting enabled, `--loop` and `--until-minutes` automatically save checkpoints and print a manifest path before starting the first round. A plain single run keeps its existing output layout. Disabling JSON leaves loop execution available without recovery.

```shell
openplaytest run game.toml --loop 100 --output-dir runs/night
# After interruption, use the actual path printed by the first command.
openplaytest run game.toml --resume runs/night/batch-<id>.json
openplaytest summarize runs/night/batch-<id>.json --fail-on P1 --out runs/night/CI.md
```

Replace `<id>` before running the commands. For an eight-hour budget use `--until-minutes 480`. With both limits set, the first limit reached stops new rounds. The current round may finish. Time spent offline is excluded. A hard kill can lose elapsed time since the last saved checkpoint. An unbounded loop has no normal completion until a limit is specified at creation.

- Resume from the same working directory and configuration directory. Repeat any behavioral overrides, including `--set`, `--env` and `--skip-relogin`. Do not repeat the limits. The manifest directory and saved export formats are reused. Only one process may own a batch. The empty lock file may remain after exit.
- Configure `runner.build_files` for binaries and assets that must stay identical. Unlisted files are not measured. A changed digest, public build label or configuration fingerprint requires a new batch. Credentials can be rotated. Keep public project names and build labels free of sensitive data.
- Ctrl+C returns 130. A hard stop can leave a RUNNING attempt or a partial checkpoint. Resume reconciles the latest committed result before starting a new attempt. It never replays a completed round. The interrupted round starts at step one with a fresh run ID. Prepare resettable test accounts and game state. External side effects and save files are not rolled back.
- FAIL and final INCONCLUSIVE stop the batch. Resolve the cause and start a new batch. Missing or malformed completed evidence also blocks resume. If a time budget expires with an incomplete round, start a new batch.
- Snapshot JSON includes UI labels and structure. Review logs, screenshots and labels before sharing. Keep the entire output directory together. The manifest is the recovery input. Its sibling `.html`, `.md` and `.summary.json` files are derived views. Counts in the overview include occurrences, while each fingerprint appears once. Prior interrupted attempts are shown separately. A live or unfinished batch never passes.
- `summarize` reads each final result again. It returns 0 on success, 1 on gate failure and 2 for unreadable input. The threshold applies to every completed round, including early rounds. Batch failures cannot be quarantined. In the reusable Action, set `loop` or `until-minutes` under `with` in run mode. The Action uploads available evidence after a failed gate when enabled. Use a dedicated output directory per batch and review its contents before sharing.

## Migrate name-only step quarantine lists

For individual patrols, `summarize` and `diff` display a `Legacy quarantine` warning in the terminal and report when `--quarantine` contains names that still match across all projects and suites. In mixed files, names with project and suite details retain their scope. Batch summaries reject quarantine lists.

Use a distinct `project_name` for each project. Collect fresh results and export to a new file.

```shell
openplaytest trend runs/night --last 100 --export-quarantine scoped.json
```

Review the `project`, `suite`, `name` and failure rates in `details` before switching CI to the new file.

## Measure checkpoint writes and clip storage

Keep `batch-<id>.history/` beside the manifest if present. After 32 attempts (including retries), the live manifest retains only the latest attempts and points to earlier pages. Use `summarize` or `openplaytest.core.batch.load_batch(path)` to read all attempts. A missing or damaged referenced page blocks recovery and CI. Restore the original directory before retrying. A clean shutdown writes the complete v1 manifest, including after Ctrl+C if the final write succeeds. Older readers can use this complete manifest.

Select an existing directory on the target volume. Both commands print JSON. Replace `<id>` with the printed batch ID.

```shell
openplaytest measure writes --directory runs --rounds 100 1000 10000 --samples 11
openplaytest measure clips runs/night/batch-<id>.json
```

`writes` uses a temporary directory inside an existing directory. It alternates full and paged writes of identical synthetic progress, including flush, file sync and replacement. It checks both reads and compares the final manifest byte for byte. One Windows run with Python 3.15.0 gave these steady-state medians.

| Attempts | Full write | Live checkpoint | Full median | Live median |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 19,547 B | 1,422 B | 2.720 ms | 2.353 ms |
| 1,000 | 191,451 B | 2,194 B | 4.300 ms | 2.145 ms |
| 10,000 | 1,919,455 B | 3,742 B | 23.121 ms | 1.745 ms |

A page rollover costs an extra atomic write every 32 attempts. The 10,000-attempt sample had 312 history pages totaling 1,210,015 bytes. Creating the entire history at once took 806 ms and publishing the full snapshot with cleanup took 194 ms. Regular runs spread page creation across the batch. These measurements cover manifest I/O only. Per-run checkpoints, evidence checks, report generation and gameplay have separate costs. Results vary with filesystem and workload.

`clips` reads the manifest and per-run evidence, then totals logical file sizes in each attempt's `clips/<label>/` once, even when multiple findings share a clip. It reports video, keyframes, replay actions, metadata, other files and the subset from interrupted attempts. Leftover encoder staging files count as other files. Links are rejected. The hourly rate uses saved active time. For capacity planning, measure after a representative multi-hour session with your actual capture settings and check the video count. A short synthetic run can produce only keyframes and replay data. Reports, logs, filesystem overhead and other directories are excluded.
