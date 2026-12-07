"""Command-line entry point for OpenPlaytest."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import inspect
import json
import os
import platform
import secrets
import shutil
import socket
import sys
import tempfile
from dataclasses import asdict, is_dataclass
from pathlib import Path

from openplaytest.adapters import L2AdapterClient
from openplaytest.config import PlaytestConfig, load_config
from openplaytest.types import PatrolResult


def _print_summary(result: PatrolResult) -> None:
    rows = [
        ("Run", result.run_id),
        ("Status", "passed" if result.ok else "findings or failed steps"),
        ("Elapsed", f"{result.elapsed_sec:.2f}s"),
        ("Steps", f"{sum(step.ok for step in result.steps)}/{len(result.steps)} passed"),
        ("Unique findings", str(len(result.findings))),
        ("P0 / P1", f"{result.p0_count} / {result.p1_count}"),
    ]
    for label, value in rows:
        print(f"{label:<17} {value}")
    for name, path in sorted(result.report_paths.items()):
        print(f"{name:<17} {path}")


def _run(args: argparse.Namespace) -> int:
    from openplaytest.brains.base import PatrolOrchestrator

    result = PatrolOrchestrator(load_config(args.config_path)).run()
    _print_summary(result)
    return 0 if result.ok else 1


def _demo(args: argparse.Namespace) -> int:
    from openplaytest.brains.base import PatrolOrchestrator

    root = Path(__file__).resolve().parents[2]
    output_dir = args.out.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    logs = Path(tempfile.mkdtemp(prefix="demo-logs-", dir=output_dir))
    client_log, server_log = logs / "client.log", logs / "server.log"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    token = secrets.token_urlsafe(24)
    cfg = PlaytestConfig.from_dict(
        {
            "project_name": "TownSquare Demo",
            "runner": {
                "cwd": str(root),
                "client_cmd": [
                    sys.executable,
                    "-m",
                    "examples.demo_game.buggy_demo",
                    "--port",
                    str(port),
                    "--client-log",
                    str(client_log),
                    "--server-log",
                    str(server_log),
                ],
                "env": {
                    "OPENPLAYTEST_ADAPTER_TOKEN": token,
                    "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)]),
                },
                "client_log_path": str(client_log),
                "server_log_path": str(server_log),
            },
            "adapter": {"level": "L2", "port": port, "token": token},
            "blackbox": {
                "capture_hz": 5.0,
                "client_error_patterns": [r"\bAttributeError\b"],
                "relogin_deadlock_check": False,
            },
            "sentinels": {"stuck_seconds": 1.0},
            "brain": {
                "script_steps": [
                    {"op": "wait", "seconds": 0.2},
                    {"op": "invoke", "action": "open_buggy_panel"},
                    {"op": "invoke", "action": "send_unknown_rpc"},
                    {"op": "wait", "seconds": 0.2},
                    {"op": "invoke", "action": "reset_scene"},
                    {"op": "invoke", "action": "walk_into_wall"},
                    {"op": "move_keys", "keys": ["w"], "seconds": 1.4},
                    {"op": "invoke", "action": "leak_memory"},
                    {"op": "wait", "seconds": 0.2},
                ],
            },
            "report": {"output_dir": str(output_dir)},
        }
    )
    result = PatrolOrchestrator(cfg).run()
    _print_summary(result)
    return 0


def _doctor(_args: argparse.Namespace) -> int:
    supported = sys.version_info >= (3, 10)
    version_status = "supported" if supported else "requires Python 3.10+"
    print(f"{'Python':<12} {platform.python_version()} ({version_status})")
    print(f"{'OS':<12} {platform.system()} {platform.release()}")
    print(f"{'DISPLAY':<12} {os.environ.get('DISPLAY') or '(unset)'}")
    for name in ("PIL", "mss", "mcp", "httpx"):
        status = "available" if importlib.util.find_spec(name) else "missing (optional)"
        print(f"{name:<12} {status}")
    for name in ("ffmpeg", "xdotool", "Xvfb", "wine", "scrot"):
        print(f"{name:<12} {shutil.which(name) or 'missing (optional)'}")
    from openplaytest.core.vdd import check_vdd_readiness

    vdd = check_vdd_readiness()
    monitors = vdd.get("monitors") or []
    print(f"{'Monitors':<12} {len(monitors)} detected")
    for monitor in monitors:
        flags = []
        if monitor.get("primary"):
            flags.append("primary")
        if monitor.get("is_virtual"):
            flags.append("virtual")
        tag = f" ({', '.join(flags)})" if flags else ""
        print(
            f"  - {monitor.get('name')} {monitor.get('width')}x{monitor.get('height')} "
            f"@ ({monitor.get('x')},{monitor.get('y')}){tag}"
        )
    for hint in vdd.get("hints") or []:
        print(f"Hint         {hint}")
    return 0 if supported else 1


def _mcp(args: argparse.Namespace) -> int:
    from openplaytest.brains.mcp_server import PlaytestMCPServer

    adapter = L2AdapterClient(args.host, args.port, args.token)
    if not adapter.connect():
        print(f"Could not connect to the adapter on {args.host}:{args.port}", file=sys.stderr)
        return 1
    try:
        server = PlaytestMCPServer(adapter)
        serve = getattr(server, "run_stdio", None) or server.serve_stdio
        if inspect.iscoroutinefunction(serve):
            asyncio.run(serve())
        else:
            serve()
    finally:
        adapter.close()
    return 0


def _guardrail(args: argparse.Namespace) -> int:
    from openplaytest.guardrail import scan_release_tree

    result = scan_release_tree(args.target_dir)
    if isinstance(result, dict):
        payload = result
    elif hasattr(result, "to_dict"):
        payload = result.to_dict()
    elif is_dataclass(result) and not isinstance(result, type):
        payload = asdict(result)
    else:
        payload = {"violations": result}
    print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    clean = payload.get("ok", payload.get("clean"))
    if clean is None:
        clean = getattr(result, "ok", getattr(result, "clean", None))
    if clean is None:
        clean = not (payload.get("violations") or payload.get("findings"))
    return 0 if clean else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="openplaytest", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="Run the synthetic L2 patrol")
    demo.add_argument("--out", type=Path, default=Path("runs"))
    demo.set_defaults(handler=_demo)

    run = commands.add_parser("run", help="Run a patrol from a TOML or JSON config")
    run.add_argument("config_path", type=Path)
    run.set_defaults(handler=_run)

    doctor = commands.add_parser("doctor", help="Show environment and optional dependencies")
    doctor.set_defaults(handler=_doctor)

    mcp = commands.add_parser("mcp", help="Serve adapter tools over MCP stdio")
    mcp.add_argument("--host", default="127.0.0.1")
    mcp.add_argument("--port", type=int, default=19731)
    mcp.add_argument("--token", default="")
    mcp.set_defaults(handler=_mcp)

    guardrail = commands.add_parser("guardrail", help="Scan a release tree")
    guardrail.add_argument("target_dir", type=Path)
    guardrail.set_defaults(handler=_guardrail)

    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"openplaytest: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
