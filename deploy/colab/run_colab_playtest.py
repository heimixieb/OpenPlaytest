"""Run an OpenPlaytest configuration from a Colab Linux GPU runtime."""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def _probe_gpu() -> list[dict[str, str]]:
    try:
        probe = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [
        {"name": row[0], "memory_total": row[1], "driver_version": row[2]}
        for row in csv.reader(probe.stdout.splitlines(), skipinitialspace=True)
        if len(row) == 3
    ]


def _load_patrol_summary(out: Path) -> object:
    direct = out / "patrol_result.json"
    if direct.is_file():
        path = direct
    else:
        matches = [p for p in out.rglob("patrol_result.json") if p.is_file()] if out.is_dir() else []
        path = max(matches, key=lambda p: (p.stat().st_mtime_ns, p.as_posix()), default=None)
        if path is None:
            return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Could not read patrol summary at {path}: {exc}", file=sys.stderr)
        return None



def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, nargs="?")
    parser.add_argument("--out", type=Path, default=Path("runs/colab"))
    parser.add_argument("--lumine2-url", help="Model endpoint reachable from this runtime")
    parser.add_argument(
        "--wrap-xvfb",
        action="store_true",
        help="Start Xvfb for a local runner when DISPLAY is unset",
    )
    parser.add_argument("--probe-only", action="store_true", help="Report the GPU and runtime tools")
    parser.add_argument("--benchmark-json", type=Path, help="Write the benchmark report to this path")
    args = parser.parse_args(argv)

    config = args.config.resolve() if args.config is not None else None
    if not args.probe_only:
        if config is None:
            parser.error("config is required unless --probe-only is used")
        if not config.is_file():
            parser.error(f"Config file missing: {config}")

    timestamp = datetime.now(timezone.utc).isoformat()
    run_dir = args.out / ("run_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    run_dir.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    gpu = _probe_gpu()
    tools = {
        name: shutil.which(name) for name in ("xvfb-run", "wine", "ffmpeg", "xdotool", "scrot")
    }
    python_version = platform.python_version()
    gpu_details = ", ".join(
        f"{device['name']} ({device['memory_total']}, driver {device['driver_version']})"
        for device in gpu
    )
    print(f"GPU: {gpu_details or 'unavailable'}", flush=True)
    if args.probe_only:
        print(f"Python: {python_version}")
        for name, executable in tools.items():
            print(f"{name}: {executable or 'unavailable'}")
        returncode = 0
    else:
        os.environ.setdefault("PYTHONUNBUFFERED", "1")
        env = dict(os.environ, OPENPLAYTEST_OUTPUT_DIR=str(run_dir.resolve()))
        if args.lumine2_url:
            env["OPENPLAYTEST_LUMINE2_URL"] = args.lumine2_url

        command = [sys.executable, "-m", "openplaytest.cli", "run", str(config)]
        if args.wrap_xvfb and not env.get("DISPLAY"):
            xvfb_run = tools["xvfb-run"]
            if not xvfb_run:
                parser.error("Install xvfb and xauth in the runtime before using --wrap-xvfb")
            command = [xvfb_run, "-a", "-s", "-screen 0 1280x720x24", *command]
        started = time.perf_counter()
        try:
            returncode = subprocess.run(command, env=env, check=False).returncode
        except OSError as exc:
            print(f"Could not launch OpenPlaytest: {exc}", file=sys.stderr)
            returncode = 1

    wall_elapsed_sec = time.perf_counter() - started
    if not args.probe_only and returncode == 0 and _load_patrol_summary(run_dir) is None:
        print(f"Playtest completed without patrol_result.json in {run_dir}", file=sys.stderr)
        returncode = 1
    if args.benchmark_json is not None:
        report = {
            "timestamp": timestamp,
            "gpu": gpu,
            "tools": tools,
            "python_version": python_version,
            "config": str(config) if config is not None else None,
            "run_dir": str(run_dir),
            "git_commit": _git_commit(),
            "returncode": returncode,
            "wall_elapsed_sec": wall_elapsed_sec,
            "patrol_summary": None if args.probe_only else _load_patrol_summary(run_dir),
        }
        args.benchmark_json.parent.mkdir(parents=True, exist_ok=True)
        args.benchmark_json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return returncode


if __name__ == "__main__":
    raise SystemExit(main())
