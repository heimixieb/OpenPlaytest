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

from openplaytest import __version__
from openplaytest.adapters import L2AdapterClient
from openplaytest.config import BlackboxConfig, PlaytestConfig, load_config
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
    from openplaytest.core.blackbox import DualSideBlackbox
    from openplaytest.core.capture import ScreenCapturer
    from openplaytest.core.input import build_input_driver
    from openplaytest.core.runner import build_runner

    cfg = load_config(args.config) if args.config else None
    host = args.host if args.host is not None else (cfg.adapter.host if cfg else "127.0.0.1")
    port = args.port if args.port is not None else (cfg.adapter.port if cfg else 19731)
    token = args.token if args.token is not None else (cfg.adapter.token if cfg else "")
    client_log = args.client_log or (cfg.runner.client_log_path if cfg else "")
    server_log = args.server_log or (cfg.runner.server_log_path if cfg else "")
    display = args.display or (cfg.runner.display if cfg else ":99")
    resolution = args.resolution or (cfg.runner.resolution if cfg else "1280x720")

    input_backend = args.input_backend
    if input_backend is None:
        input_backend = (
            {"windows_vdd": "win32", "linux_xvfb_wine": "x11"}.get(cfg.runner.backend, "dry_run")
            if cfg is not None
            else "dry_run"
        )

    adapter = L2AdapterClient(host, port, token)
    if not adapter.connect():
        print(f"Could not connect to the adapter on {host}:{port}", file=sys.stderr)
        return 1

    blackbox = DualSideBlackbox(
        cfg.blackbox if cfg is not None else BlackboxConfig(),
        client_log_path=client_log or None,
        server_log_path=server_log or None,
    )
    input_driver = build_input_driver(backend=input_backend, display=display)
    capturer = ScreenCapturer(display=display, resolution=resolution)
    runner = (
        build_runner(cfg.runner)
        if cfg is not None and (cfg.runner.client_cmd or cfg.runner.server_cmd)
        else None
    )
    try:
        server = PlaytestMCPServer(
            adapter,
            blackbox=blackbox,
            input_driver=input_driver,
            capturer=capturer,
            runner=runner,
        )
        serve = getattr(server, "run_stdio", None) or server.serve_stdio
        if inspect.iscoroutinefunction(serve):
            asyncio.run(serve())
        else:
            serve()
    finally:
        adapter.close()
    return 0


def _summarize(args: argparse.Namespace) -> int:
    from openplaytest.ci_summary import (
        append_github_step_summary,
        evaluate_gate,
        load_patrol_result_json,
        render_pr_summary,
    )

    data, result_path = load_patrol_result_json(args.target)
    passed, verdict = evaluate_gate(data, args.fail_on)
    markdown = render_pr_summary(data, title=args.title, fail_on=args.fail_on)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown + "\n", encoding="utf-8")
        print(f"Summary           {args.out}")
    else:
        print(markdown)
    if args.append_step_summary:
        append_github_step_summary(markdown)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as handle:
            handle.write(f"passed={str(passed).lower()}\n")
            handle.write(f"result-json={result_path}\n")
            if args.out is not None:
                handle.write(f"summary-file={args.out}\n")
    print(f"Gate              {verdict}")
    return 0 if passed else 1


def _load_multi_client_section(config_path: Path) -> dict[str, object]:
    text = config_path.read_text(encoding="utf-8")
    if config_path.suffix.lower() == ".json":
        raw = json.loads(text)
    elif config_path.suffix.lower() == ".toml":
        try:
            import tomllib
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Reading .toml requires Python 3.11+ (or use .json on Python 3.10)."
            ) from exc
        raw = tomllib.loads(text)
    else:
        return {}
    section = raw.get("multi_client", {})
    return dict(section) if isinstance(section, dict) else {}


def _stress(args: argparse.Namespace) -> int:
    from openplaytest.core.multi_client import (
        MultiClientConfig,
        MultiClientOrchestrator,
        build_demo_stress_config,
    )

    if args.demo or args.config_path is None:
        base_cfg, multi_cfg = build_demo_stress_config(
            output_dir=args.out or Path("runs/stress"),
            clients=args.clients or 3,
        )
    else:
        base_cfg = load_config(args.config_path)
        section = _load_multi_client_section(args.config_path)
        multi_cfg = MultiClientConfig(**section)  # type: ignore[arg-type]
        if args.clients is not None:
            multi_cfg.clients = args.clients
        if args.out is not None:
            base_cfg.report.output_dir = str(args.out)

    if args.stagger is not None:
        multi_cfg.stagger_sec = args.stagger
    if args.no_barrier:
        multi_cfg.sync_barrier = False
    if args.base_port is not None:
        multi_cfg.base_port = args.base_port

    result = MultiClientOrchestrator(base_cfg, multi_cfg).run()
    rows = [
        ("Run", result.run_id),
        ("Status", "passed" if result.ok else "findings or failed clients"),
        ("Elapsed", f"{result.elapsed_sec:.2f}s"),
        ("Clients", f"{result.clients_passed}/{result.clients_total} passed"),
        ("Aggregated", str(len(result.aggregated_findings))),
        ("P0 / P1", f"{result.p0_count} / {result.p1_count}"),
    ]
    for label, value in rows:
        print(f"{label:<17} {value}")
    for name, path in sorted(result.report_paths.items()):
        print(f"{name:<17} {path}")
    return 0 if result.ok else 1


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
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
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
    mcp.add_argument("--config", type=Path, default=None, help="Optional TOML/JSON config")
    mcp.add_argument("--host", default=None)
    mcp.add_argument("--port", type=int, default=None)
    mcp.add_argument("--token", default=None)
    mcp.add_argument("--client-log", default="")
    mcp.add_argument("--server-log", default="")
    mcp.add_argument("--input-backend", default=None)
    mcp.add_argument("--display", default="")
    mcp.add_argument("--resolution", default="")
    mcp.set_defaults(handler=_mcp)

    guardrail = commands.add_parser("guardrail", help="Scan a release tree")
    guardrail.add_argument("target_dir", type=Path)
    guardrail.set_defaults(handler=_guardrail)

    summarize = commands.add_parser(
        "summarize", help="Generate a GitHub PR summary and evaluate the quality gate"
    )
    summarize.add_argument("target", type=Path, help="Path to patrol_result.json or a runs dir")
    summarize.add_argument("--fail-on", default="P0", help="Threshold: P0, P1, P2, or none")
    summarize.add_argument("--out", type=Path, default=None, help="Optional output Markdown file")
    summarize.add_argument("--title", default="OpenPlaytest Report")
    summarize.add_argument("--append-step-summary", action="store_true")
    summarize.set_defaults(handler=_summarize)

    stress = commands.add_parser(
        "stress", help="Run a multi-client concurrency stress patrol"
    )
    stress.add_argument("config_path", nargs="?", type=Path, default=None)
    stress.add_argument("--demo", action="store_true", help="Run against the bundled demo game")
    stress.add_argument("--clients", type=int, default=None, help="Number of concurrent clients")
    stress.add_argument("--out", type=Path, default=None, help="Output directory")
    stress.add_argument("--stagger", type=float, default=None, help="Launch stagger in seconds")
    stress.add_argument("--no-barrier", action="store_true", help="Disable start sync barrier")
    stress.add_argument("--base-port", type=int, default=None, help="Fixed starting loopback port")
    stress.set_defaults(handler=_stress)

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
