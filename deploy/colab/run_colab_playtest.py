"""Run an OpenPlaytest configuration from a Colab Linux GPU runtime."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, default=Path("runs/colab"))
    parser.add_argument("--lumine2-url", help="Model endpoint reachable from this runtime")
    parser.add_argument(
        "--wrap-xvfb",
        action="store_true",
        help="Start Xvfb for a local runner when DISPLAY is unset",
    )
    args = parser.parse_args(argv)

    config = args.config.resolve()
    if not config.is_file():
        parser.error(f"Config file missing: {config}")
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    env = dict(os.environ, OPENPLAYTEST_OUTPUT_DIR=str(args.out.resolve()))
    if args.lumine2_url:
        env["OPENPLAYTEST_LUMINE2_URL"] = args.lumine2_url

    if nvidia_smi := shutil.which("nvidia-smi"):
        gpu = subprocess.run(
            [nvidia_smi, "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            check=False,
        )
        names = ", ".join(gpu.stdout.splitlines()) if gpu.returncode == 0 else ""
        print(f"GPU: {names or 'unavailable'}", flush=True)
    else:
        print("GPU: nvidia-smi unavailable; choose an L4 or T4 runtime for GPU jobs.", flush=True)

    command = [sys.executable, "-m", "openplaytest.cli", "run", str(config)]
    if args.wrap_xvfb and not env.get("DISPLAY"):
        xvfb_run = shutil.which("xvfb-run")
        if not xvfb_run:
            parser.error("Install xvfb and xauth in the runtime before using --wrap-xvfb")
        command = [xvfb_run, "-a", "-s", "-screen 0 1280x720x24", *command]
    return subprocess.run(command, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
