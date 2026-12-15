"""Command-line entry point for OpenPlaytest."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import inspect
import json
import math
import os
import platform
import re
import secrets
import shutil
import socket
import sys
import tempfile
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from time import monotonic

from openplaytest import __version__
from openplaytest.adapters import L2AdapterClient, build_adapter
from openplaytest.config import BlackboxConfig, PlaytestConfig, load_config
from openplaytest.types import PatrolResult, RunStatus, normalize_run_status


def _summary_status(status: str | None, *, ok: bool, p1_count: int) -> str:
    canonical = normalize_run_status(status, ok=ok)
    if canonical == RunStatus.PASS:
        return f"passed (no P0; {p1_count} P1 findings)" if p1_count else "passed"
    if canonical == RunStatus.FAIL:
        return "FAILED"
    return canonical


def _print_summary(result: PatrolResult) -> None:
    status = _summary_status(result.status, ok=result.ok, p1_count=result.p1_count)
    if status == "passed" and result.findings and not result.p0_count:
        status = f"passed (no P0; {len(result.findings)} findings)"
    rows = [
        ("Run", result.run_id),
        ("Status", status),
        ("Elapsed", f"{result.elapsed_sec:.2f}s"),
        ("Steps", f"{sum(step.ok for step in result.steps)}/{len(result.steps)} passed"),
        ("Unique findings", str(len(result.findings))),
        ("P0 / P1", f"{result.p0_count} / {result.p1_count}"),
    ]
    for label, value in rows:
        print(f"{label:<17} {value}")
    for step in result.steps:
        if step.name in {"build_preflight", "log_coverage", "action_coverage"} and not step.ok:
            print(f"{step.name:<17} {' '.join(step.detail.split())[:320]}")
    for name, path in sorted(result.report_paths.items()):
        print(f"{name:<17} {path}")


def _run_config(args: argparse.Namespace) -> PlaytestConfig:
    """Apply CLI values after environment overrides, then reuse schema validation."""
    config = load_config(args.config_path)
    raw = asdict(config)
    for assignment in args.overrides:
        key, sep, value = assignment.partition("=")
        parts = key.split(".")
        if not sep or not all(p.strip() and p == p.strip() for p in parts):
            raise ValueError("--set expects section.key=value")
        if len(parts) == 1 and key != "project_name":
            raise ValueError("--set expects section.key=value")
        target = raw
        for part in parts[:-1]:
            target = target.setdefault(part, {})
            if not isinstance(target, dict):
                raise ValueError(f"Cannot descend into {key}")
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = value
        if isinstance(target.get(parts[-1]), str) or key.startswith(
            ("runner.env.", "runner.build_files.", "runner.build_meta.", "runner.expected_sha256.")
        ):
            parsed = parsed if isinstance(parsed, str) else value
        target[parts[-1]] = parsed
    if args.output_dir is not None:
        raw["report"]["output_dir"] = str(args.output_dir)
    if args.skip_relogin:
        raw["blackbox"]["relogin_deadlock_check"] = False
    for assignment in args.env:
        key, sep, value = assignment.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or "\0" in value:
            raise ValueError("--env expects NAME=value")
        if not isinstance(raw["runner"]["env"], dict):
            raise ValueError("runner.env must map names to strings")
        raw["runner"]["env"][key] = value
        if key in ("DISPLAY", "WINEPREFIX") and raw["runner"]["backend"] == "linux_xvfb_wine":
            raw["runner"]["display" if key == "DISPLAY" else "wine_prefix"] = value
    cfg = PlaytestConfig.from_dict(raw)
    cfg.runner._config_dir = Path(args.config_path).absolute().parent
    return cfg


def _run(args: argparse.Namespace) -> int:
    from openplaytest.brains.base import PatrolOrchestrator
    from openplaytest.core.exporter import EXPORT_FORMATS, export_run

    config = _run_config(args)
    formats = dict.fromkeys(fmt.strip() for group in args.export for fmt in group.split(","))
    if any(fmt not in EXPORT_FORMATS for fmt in formats):
        raise ValueError("--export expects agent-brief, github-issue or both")
    if formats and not config.report.generate_json:
        raise ValueError("--export requires report.generate_json")
    if args.loop is not None and args.loop < 1:
        raise ValueError("--loop requires a positive run count")
    minutes = args.until_minutes
    if minutes is not None and (not math.isfinite(minutes) or minutes <= 0):
        raise ValueError("--until-minutes requires a positive finite duration")
    if args.resume and (args.loop is not None or minutes is not None):
        raise ValueError("--resume uses the original limits, omit --loop and --until-minutes")
    if args.resume and not config.report.generate_json:
        raise ValueError("--resume requires report.generate_json")
    if config.brain.kind == "mcp":
        raise ValueError("Use openplaytest mcp --config for an MCP session")
    if config.report.generate_json and (args.resume or args.loop or minutes):
        from openplaytest.core.batch import run_batch

        return run_batch(
            config, config_path=args.config_path, resume=args.resume, quiet=args.quiet,
            limit=None if args.loop == sys.maxsize else args.loop,
            seconds=minutes * 60 if minutes else None, formats=list(formats),
            print_result=_print_summary,
        )
    deadline = monotonic() + minutes * 60 if minutes else None
    limit = args.loop if args.loop is not None else (None if minutes else 1)
    completed = 0
    while True:
        if completed and (config.runner.client_cmd or config.runner.server_cmd):
            config.blackbox.skip_existing_logs = True
        result = PatrolOrchestrator(config, quiet=args.quiet).run()
        for fmt in formats:
            out = Path(result.output_dir) / (fmt.replace("-", "_") + ".md")
            export_run(result.output_dir, fmt=fmt, out_path=out, config_hint=str(args.config_path))
            result.report_paths[fmt] = str(out)
        _print_summary(result)
        if not result.ok:
            return 1
        completed += 1
        if (limit and completed >= limit) or (deadline and monotonic() >= deadline):
            return 0


def _measure(args: argparse.Namespace) -> int:
    from openplaytest.core.batch_metrics import measure_clips, measure_writes

    if args.metric == "writes":
        result = {
            "python": platform.python_version(),
            "system": platform.system(),
            "writes": [measure_writes(args.directory, n, args.samples) for n in args.rounds],
        }
    else:
        result = measure_clips(args.manifest)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def _init(args: argparse.Namespace) -> int:
    from openplaytest.scaffold import init_project

    result = init_project(
        args.engine,
        args.dir,
        project_name=args.project_name,
        with_ci=args.with_ci,
        force=args.force,
    )
    for status in ("created", "overwritten", "skipped"):
        for path in result[status]:
            print(f"{status.capitalize():<17} {path}")
    print("Next steps")
    for step in result["next_steps"]:
        print(f"  - {step}")
    return 0


def _validate(args: argparse.Namespace) -> int:
    from openplaytest.scaffold import validate_config_file

    result = validate_config_file(args.config_path, load_plugins=args.load_plugins)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"Config            {result['path']}")
        print(f"Status            {'passed' if result['ok'] else 'failed'}")
        for key, value in result["summary"].items():
            if value is not None:
                label = key.replace("_", " ").capitalize()
                print(f"{label:<17} {value}")
        for warning in result["warnings"]:
            print(f"Warning           {warning}")
        for error in result["errors"]:
            print(f"Error             {error}")
    return 0 if result["ok"] else 1


def _demo(args: argparse.Namespace) -> int:
    from openplaytest.brains.base import PatrolOrchestrator

    output_dir = args.out.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="openplaytest-demo-logs-") as temp_log_dir:
        logs = Path(temp_log_dir)
        client_log, server_log = logs / "client.log", logs / "server.log"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        token = secrets.token_urlsafe(24)
        demo_module = "openplaytest.demos.visual_demo" if getattr(args, "visual", False) else "openplaytest.demos.buggy_demo"
        step_pause = 0.65 if getattr(args, "visual", False) else 0.2
        cfg = PlaytestConfig.from_dict(
            {
                "project_name": "TownSquare Visual Demo" if getattr(args, "visual", False) else "TownSquare Demo",
                "runner": {
                    "cwd": str(output_dir),
                    "client_cmd": [
                        sys.executable,
                        "-m",
                        demo_module,
                        "--port",
                        str(port),
                        "--client-log",
                        str(client_log),
                        "--server-log",
                        str(server_log),
                    ],
                    "env": {
                        "OPENPLAYTEST_ADAPTER_TOKEN": token,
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
                        {"op": "wait", "seconds": step_pause},
                        {"op": "snapshot", "label": "town_start"},
                        {"op": "invoke", "action": "open_bag"},
                        {"op": "wait", "seconds": step_pause},
                        {"op": "invoke", "action": "open_buggy_panel"},
                        {"op": "snapshot", "label": "after_buggy_panel"},
                        {"op": "invoke", "action": "send_unknown_rpc"},
                        {"op": "wait", "seconds": step_pause},
                        {"op": "invoke", "action": "reset_scene"},
                        {"op": "invoke", "action": "walk_into_wall"},
                        {"op": "move_keys", "keys": ["w"], "seconds": 1.4},
                        {"op": "invoke", "action": "leak_memory"},
                        {"op": "wait", "seconds": step_pause},
                    ],
                },
                "report": {"output_dir": str(output_dir)},
            }
        )
        result = PatrolOrchestrator(cfg, quiet=getattr(args, "quiet", False)).run()
        run_logs_dir = Path(result.output_dir) / "logs"
        run_logs_dir.mkdir(parents=True, exist_ok=True)
        for src in (client_log, server_log):
            if src.is_file():
                shutil.copy2(src, run_logs_dir / src.name)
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
    desktop = vdd.get("desktop") or {}
    if platform.system() == "Windows" or desktop.get("name"):
        if desktop.get("is_interactive_default"):
            print(f"{'Desktop':<12} {desktop.get('name') or 'Default'} (interactive)")
        else:
            warning = desktop.get("warning") or "isolated desktop; DX9/DX11 GUI clients will crash"
            print(f"{'Desktop':<12} {desktop.get('name') or '(unknown)'} (WARNING: {warning})")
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
    from openplaytest.scaffold import INSECURE_DEFAULT_TOKENS

    env_token = os.environ.get("OPENPLAYTEST_ADAPTER_TOKEN", "").strip()
    if env_token and env_token.lower() in INSECURE_DEFAULT_TOKENS:
        print(
            "Warning      OPENPLAYTEST_ADAPTER_TOKEN uses a known placeholder token; "
            "generate a unique per-run token."
        )
    if _args.wine or _args.colab:
        from openplaytest.core.cloud_doctor import cloud_checks

        for label, detail, required, ok in cloud_checks(colab=_args.colab):
            state = "OK" if ok else "MISSING" if required else "CHECK"
            print(f"{label:<12} [{state}] {detail}")
            supported &= ok or not required
    return 0 if supported else 1


def _mcp(args: argparse.Namespace) -> int:
    from openplaytest.brains.mcp_server import PlaytestMCPServer
    from openplaytest.core.blackbox import DualSideBlackbox
    from openplaytest.core.capture import build_capturer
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

    with ExitStack() as cleanup:
        runner = None
        if cfg is not None and (cfg.runner.client_cmd or cfg.runner.server_cmd or cfg.runner.plugin):
            runner = build_runner(cfg.runner, full_config=cfg)
            cleanup.callback(runner.stop)
        adapter = (
            build_adapter(cfg.adapter, full_config=cfg, runner=runner)
            if cfg is not None and getattr(cfg.adapter, "plugin", "")
            else L2AdapterClient(host, port, token)
        )
        cleanup.callback(adapter.close)
        if not adapter.connect():
            print(f"Could not connect to the adapter on {host}:{port}", file=sys.stderr)
            return 1

        blackbox = DualSideBlackbox(
            cfg.blackbox if cfg is not None else BlackboxConfig(),
            client_log_path=client_log or None,
            server_log_path=server_log or None,
        )
        input_driver = build_input_driver(backend=input_backend, display=display)
        capturer = build_capturer(
            getattr(cfg, "capture", None),
            display=display,
            resolution=resolution,
            full_config=cfg,
            runner=runner,
        )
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
    return 0


def _export(args: argparse.Namespace) -> int:
    from openplaytest.core.exporter import export_run

    markdown, out = export_run(
        args.target,
        fmt=args.format,
        finding_fingerprint=args.finding,
        out_path=args.out,
        config_hint=args.config,
        max_findings=args.max_findings,
        max_context_lines=args.max_context_lines,
        max_chars=args.max_chars,
    )
    if out is None:
        print(markdown, end="")
    else:
        print(f"Exported          {out}")
    return 0


def _diff(args: argparse.Namespace) -> int:
    from openplaytest.ci_summary import append_github_output, append_github_step_summary
    from openplaytest.core.diff import compare_runs, render_diff_markdown, write_diff_bundle
    from openplaytest.core.trend import load_quarantine

    quarantine_steps = load_quarantine(args.quarantine) if getattr(args, "quarantine", None) else None
    diff = compare_runs(
        args.baseline,
        args.candidate,
        fail_on_new=args.fail_on_new,
        max_visual_diff_pct=args.max_visual_diff,
        min_ssim=getattr(args, "min_ssim", None),
        include_keyframes=getattr(args, "include_keyframes", False),
        ignore_regions=args.ignore_region or None,
        heatmap_dir=(args.out / "visual_diffs") if args.out is not None else None,
        quarantine_steps=quarantine_steps,
    )
    paths = {}
    if args.out is not None:
        paths = write_diff_bundle(
            diff,
            args.out,
            title=args.title,
            embed_max_width=getattr(args, "embed_max_width", 960),
            external_assets=getattr(args, "external_assets", False),
        )
        for key, label in (("html", "HTML"), ("markdown", "Summary"), ("json", "JSON")):
            print(f"{label:<17} {paths[key]}")
    for warning in getattr(diff, "warnings", []) or []:
        print(f"Warning           {warning}", file=sys.stderr)
    if args.out is None or args.append_step_summary:
        markdown = render_diff_markdown(diff, title=args.title)
        if args.out is None:
            print(markdown)
        if args.append_step_summary:
            append_github_step_summary(markdown)
    outputs = {
        "passed": str(diff.passed).lower(),
        "new-findings": len(diff.new_findings),
        "fixed-findings": len(diff.fixed_findings),
    }
    if args.out is not None:
        outputs.update({"diff-html": paths["html"], "diff-summary": paths["markdown"], "diff-json": paths["json"]})
    append_github_output(outputs)
    print(f"Gate              {diff.verdict}")
    return 0 if diff.passed else 1


def _inspect(args: argparse.Namespace) -> int:
    from openplaytest.core.inspector import InspectorWebServer, format_ui_tree, inspect_snapshot
    from openplaytest.types import UIElement

    adapter = L2AdapterClient(args.host, args.port, args.token)
    try:
        if not adapter.connect():
            print(f"Could not connect to the adapter on {args.host}:{args.port}", file=sys.stderr)
            return 1
        if args.web:
            server = InspectorWebServer(adapter, host="127.0.0.1", port=args.web_port)
            server.start()
            print(f"Inspector Web UI  {server.url}", flush=True)
            try:
                server.serve_forever()
            finally:
                server.stop()
            return 0

        invoke_params = json.loads(args.params) if args.params else {}
        if not isinstance(invoke_params, dict):
            raise ValueError("--params must decode to a JSON object")
        snapshot = inspect_snapshot(
            adapter,
            filter_keyword=args.filter,
            role=args.role,
            visible_only=args.visible_only,
            max_depth=args.max_depth,
            invoke_action=args.invoke,
            invoke_params=invoke_params,
        )
        if args.json:
            print(json.dumps(snapshot, indent=2, ensure_ascii=False))
            return 0
        state = snapshot["state"]
        print(f"Scene             {state.get('scene') or '—'}")
        print(
            f"Protocol          v{snapshot.get('protocol_version', '1.0')} "
            f"({len(snapshot.get('capabilities', []))} capabilities)"
        )
        print(f"Elements          {snapshot['matched_elements']}/{snapshot['total_elements']}")
        elements = [UIElement.from_dict(node) for node in snapshot["filtered_elements"]]
        tree = format_ui_tree(elements, color=args.color)
        if tree:
            print(tree)
        if args.invoke and snapshot.get("invoke_result") is not None:
            print(f"Invoke result     {json.dumps(snapshot['invoke_result'], ensure_ascii=False)}")
        if args.locators and snapshot.get("locators"):
            print("\n# Suggested TOML locators")
            for target, snippets in snapshot["locators"].items():
                print(f"# --- {target} ---")
                print(snippets["click_element"])
        return 0
    finally:
        adapter.close()


def _record(args: argparse.Namespace) -> int:
    from openplaytest.core.recorder import (
        LiveRecorderSession,
        RecorderWebServer,
        record_from_repro,
    )

    if args.from_repro is not None:
        _, steps, source = record_from_repro(
            args.from_repro,
            out_path=args.out,
            project_name=args.project_name,
            port=args.port,
        )
        print(f"Source            {source}")
        print(f"Steps             {len(steps)}")
        print(f"Saved             {args.out}")
        return 0

    adapter = L2AdapterClient(args.host, args.port, args.token)
    try:
        if not adapter.connect():
            print(f"Could not connect to the adapter on {args.host}:{args.port}", file=sys.stderr)
            return 1
        session = LiveRecorderSession(
            adapter,
            project_name=args.project_name,
            host=args.host,
            port=args.port,
            out_path=args.out,
        )
        if args.web:
            server = RecorderWebServer(session, host="127.0.0.1", port=args.web_port)
            server.start()
            print(f"Recorder Web UI   {server.url}", flush=True)
            try:
                server.serve_forever()
            finally:
                server.stop()
            return 0

        status = session.poll_state()
        print(f"Connected         {args.host}:{args.port} (scene={status['state'].get('scene') or '—'})")
        print("Commands: click <target> | invoke <action> [json] | snap [label] | wait <sec> | assert_scene | undo | save | quit")
        while True:
            try:
                raw = input("record> ").strip()
            except EOFError:
                break
            if not raw:
                continue
            parts = raw.split(maxsplit=2)
            cmd = parts[0].lower()
            if cmd in {"quit", "exit", "q"}:
                break
            if cmd == "save":
                saved = session.save()
                print(f"Saved ({len(session.steps)} steps): {saved}")
            elif cmd == "undo":
                res = session.undo()
                print(f"Undo -> {len(res['steps'])} step(s)")
            elif cmd == "click" and len(parts) >= 2:
                res = session.record_action({"op": "click_element", "target": parts[1]})
                print(f"click_element -> ok={res['ok']} ({len(res['steps'])} steps)")
            elif cmd == "invoke" and len(parts) >= 2:
                params = json.loads(parts[2]) if len(parts) >= 3 else {}
                res = session.record_action({"op": "invoke", "action": parts[1], "params": params})
                print(f"invoke -> ok={res['ok']} ({len(res['steps'])} steps)")
            elif cmd in {"snap", "snapshot"}:
                payload = {"op": "snapshot"}
                if len(parts) >= 2:
                    payload["label"] = parts[1]
                res = session.record_action(payload)
                print(f"snapshot -> {len(res['steps'])} steps")
            elif cmd == "wait":
                sec = float(parts[1]) if len(parts) >= 2 else 1.0
                res = session.record_action({"op": "wait", "seconds": sec})
                print(f"wait {sec}s -> {len(res['steps'])} steps")
            elif cmd == "assert_scene":
                res = session.record_action({"op": "assert_scene"})
                print(f"assert_scene -> {len(res['steps'])} steps")
            else:
                print(f"Unknown command: {raw}")
        saved = session.save()
        print(f"Saved             {saved} ({len(session.steps)} steps)")
        return 0
    finally:
        adapter.close()


def _replay(args: argparse.Namespace) -> int:
    from openplaytest.core.replay import replay_repro_trace

    adapter = None
    try:
        if args.port is not None and not args.dry_run:
            host = args.host or "127.0.0.1"
            adapter = L2AdapterClient(host, args.port, args.token)
            if not adapter.connect():
                print(f"Could not connect to the adapter on {host}:{args.port}", file=sys.stderr)
                return 1
        result = replay_repro_trace(
            args.target,
            adapter=adapter,
            input_backend=args.input_backend,
            display=args.display,
            speed=args.speed,
            max_delay_sec=args.max_delay,
            dry_run=args.dry_run,
        )
    finally:
        if adapter is not None:
            adapter.close()

    rows = [
        ("Source", result.source_path),
        ("Actions", result.total_actions),
        ("Executed", result.executed),
        ("Skipped", result.skipped),
        ("Errors", len(result.errors)),
        ("Elapsed", f"{result.elapsed_sec:.2f}s"),
    ]
    for label, value in rows:
        print(f"{label:<17} {value}")
    for error in result.errors:
        print(f"  - {error}")
    return 0 if result.ok else 1


def _stress(args: argparse.Namespace) -> int:
    if args.coop_demo and (args.demo or args.config_path is not None or args.clients is not None):
        raise ValueError("--coop-demo cannot be combined with --demo, a config path, or --clients")
    if args.demo and args.config_path is not None:
        raise ValueError("--demo cannot be combined with a config path")
    if args.clients is not None and args.clients < 1:
        raise ValueError("--clients must be at least 1")
    if args.stagger is not None and (not math.isfinite(args.stagger) or args.stagger < 0):
        raise ValueError("--stagger must be a finite, non-negative number")
    if args.base_port is not None and not 0 <= args.base_port <= 65535:
        raise ValueError("--base-port must be between 0 and 65535")

    from openplaytest.core.multi_client import (
        MultiClientConfig,
        MultiClientOrchestrator,
        build_coop_demo_stress_config,
        build_demo_stress_config,
    )

    if args.coop_demo:
        base_cfg, multi_cfg = build_coop_demo_stress_config(
            output_dir=args.out or Path("runs/coop-stress")
        )
    elif args.demo or args.config_path is None:
        base_cfg, multi_cfg = build_demo_stress_config(
            output_dir=args.out or Path("runs/stress"),
            clients=args.clients or 3,
        )
    else:
        base_cfg = load_config(args.config_path)
        multi_cfg = MultiClientConfig(**base_cfg.multi_client)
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
    status = _summary_status(getattr(result, "status", None), ok=result.ok, p1_count=result.p1_count)
    rows = [
        ("Run", result.run_id),
        ("Status", status),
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

    result = scan_release_tree(
        args.target_dir,
        allow_empty=args.allow_empty,
        binary_fallback=args.binary_fallback,
        max_line_bytes=args.max_line_bytes,
        max_findings=args.max_findings,
    )
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    return 0 if result.ok else 1


def _repro_verify(args: argparse.Namespace) -> int:
    from openplaytest.core.repro_verify import (
        STATUS_STILL_REPRODUCING,
        STATUS_VERIFIED_FIXED,
        verify_reproduction,
    )

    result = verify_reproduction(
        args.baseline,
        args.config,
        finding_fingerprint=args.finding,
        out_dir=args.out,
    )
    rows = [
        ("Verdict", result.status),
        ("Finding", f"[{result.finding_severity}] {result.finding_title} ({result.finding_fingerprint})"),
        ("Steps replayed", result.steps_replayed),
        ("Elapsed", f"{result.elapsed_sec:.2f}s"),
        ("Detail", result.detail),
    ]
    for label, value in rows:
        print(f"{label:<17} {value}")
    for name, path in sorted(result.report_paths.items()):
        print(f"{name:<17} {path}")
    if result.status == STATUS_VERIFIED_FIXED:
        return 0
    if result.status == STATUS_STILL_REPRODUCING:
        return 1
    return 2


def _trend(args: argparse.Namespace) -> int:
    from openplaytest.core.trend import (
        collect_trend,
        export_quarantine,
        render_trend_markdown,
    )
    from openplaytest.core.trend_report import generate_trend_html

    report = collect_trend(
        args.runs_dir, last=args.last, flaky_threshold=args.flaky_threshold
    )
    quarantined: set[str] = set()
    quarantine_out: Path | None = None
    if args.export_quarantine is not None:
        quarantine_out = export_quarantine(report, args.export_quarantine)
        quarantined = {
            s.name for s in report.flaky_steps if 0.0 <= s.fail_rate <= 0.8
        }
        print(f"Quarantine        {quarantine_out}")

    markdown = render_trend_markdown(report)
    if args.out is not None:
        out_path = args.out
        if out_path.suffix.lower() == ".html":
            out_dir = out_path.parent
            html_path = out_path
        else:
            out_dir = out_path
            html_path = out_dir / "trend_report.html"
        out_dir.mkdir(parents=True, exist_ok=True)
        generate_trend_html(
            report, html_path, title=args.title, quarantined_steps=quarantined
        )
        json_path = out_dir / "trend_result.json"
        md_path = out_dir / "trend_summary.md"
        json_path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        md_path.write_text(markdown + "\n", encoding="utf-8")
        print(f"HTML              {html_path}")
        print(f"Summary           {md_path}")
        print(f"JSON              {json_path}")
    else:
        print(markdown)
    print(f"Runs analyzed     {report.runs_analyzed}")
    print(f"Flaky steps       {len(report.flaky_steps)}")
    return 0


def _triage(args: argparse.Namespace) -> int:
    from openplaytest.config import TriageConfig
    from openplaytest.core.triage import triage_run

    cfg = TriageConfig(
        enabled=True,
        base_url=args.base_url,
        model=args.model,
        api_key=args.api_key,
        max_calls=args.max_calls,
        send_screenshot=args.send_screenshot,
    )
    payload = triage_run(
        args.target,
        cfg=cfg,
        out_dir=args.out,
        update_report=getattr(args, "update_report", False),
    )
    print(f"Disclaimer        {payload['disclaimer']}")
    succeeded = sum(1 for item in payload["items"] if not item.get("error"))
    print(
        f"Triaged           {succeeded}/{len(payload['items'])} finding(s)"
        + (f" (skipped {payload.get('skipped', 0)})" if payload.get("skipped") else "")
    )
    if payload.get("error"):
        print(f"Error             {payload['error']}", file=sys.stderr)
    for name, path in sorted((payload.get("report_paths") or {}).items()):
        print(f"{name:<17} {path}")
    return 0 if payload.get("ok", True) else 1


def main(argv: list[str] | None = None) -> int:
    from openplaytest.core.exporter import EXPORT_FORMATS
    from openplaytest.scaffold import SUPPORTED_ENGINES

    parser = argparse.ArgumentParser(prog="openplaytest", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="Run the synthetic L2 patrol")
    demo.add_argument("--out", type=Path, default=Path("runs"))
    demo.add_argument(
        "--visual",
        action="store_true",
        help="Launch the zero-dependency tkinter 2D visual TownSquare window",
    )
    demo.add_argument("--quiet", action="store_true", help="Suppress live step progress output")
    demo.set_defaults(handler=_demo)

    run = commands.add_parser("run", help="Run a patrol from a TOML or JSON config")
    run.add_argument("config_path", type=Path)
    run.add_argument("--quiet", action="store_true", help="Suppress live step progress output")
    run.add_argument("--output-dir", type=Path, help="Root for per-run artifact directories")
    run.add_argument("--set", dest="overrides", action="append", default=[], metavar="KEY=VALUE",
                     help="Override a dotted key with a JSON value or bare string (repeatable)")
    run.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                     help="Set a runner environment variable (repeatable)")
    run.add_argument("--skip-relogin", action="store_true", help="Skip the automatic relogin check")
    run.add_argument("--export", action="append", default=[], metavar="FORMATS",
                     help="Write agent-brief and/or github-issue (comma separated)")
    run.add_argument("--loop", nargs="?", const=sys.maxsize, type=int, metavar="N",
                     help="Run up to N patrols, or continuously until interrupted or unsuccessful")
    run.add_argument("--until-minutes", type=float, help="Stop starting patrols after this many minutes")
    run.add_argument("--resume", type=Path, help="Resume an interrupted batch from its manifest")
    run.set_defaults(handler=_run)

    measure = commands.add_parser("measure", help="Measure batch writes or clip storage offline")
    metrics = measure.add_subparsers(dest="metric", required=True)
    writes = metrics.add_parser("writes", help="Benchmark synthetic batch checkpoints")
    writes.add_argument("--rounds", type=int, nargs="+", default=[100, 1000, 10000],
                        help="Synthetic attempt counts (default 100 1000 10000)")
    writes.add_argument("--samples", type=int, default=11, help="Writes per method (default 11)")
    writes.add_argument("--directory", type=Path, default=Path("."),
                        help="Existing directory for temporary files (default current directory)")
    clips = metrics.add_parser("clips", help="Count local clip bytes in an existing batch")
    clips.add_argument("manifest", type=Path, help="Path to batch-<id>.json")
    measure.set_defaults(handler=_measure)

    init = commands.add_parser("init", help="Create an engine-specific starter project")
    init.add_argument("--engine", required=True, choices=SUPPORTED_ENGINES)
    init.add_argument("--dir", type=Path, default=Path("."))
    init.add_argument("--project-name", default=None)
    init.add_argument("--with-ci", action="store_true")
    init.add_argument("--force", action="store_true")
    init.set_defaults(handler=_init)

    validate = commands.add_parser("validate", help="Validate a TOML or JSON config")
    validate.add_argument("config_path", type=Path)
    validate.add_argument("--json", action="store_true")
    validate.add_argument(
        "--load-plugins",
        action="store_true",
        help="Import and verify configured plugins at runtime (only use with trusted configs)",
    )
    validate.set_defaults(handler=_validate)

    doctor = commands.add_parser("doctor", help="Show environment and optional dependencies")
    doctor.add_argument("--wine", action="store_true", help="Check Linux display, Wine, Vulkan and capture")
    doctor.add_argument("--colab", action="store_true", help="Also check NVIDIA GPU access")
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
    guardrail.add_argument("--allow-empty", action="store_true", help="Allow zero text files scanned")
    guardrail.add_argument("--max-line-bytes", type=int, default=1024 * 1024)
    guardrail.add_argument("--max-findings", type=int, default=500)
    guardrail.add_argument("--binary-fallback", action="store_true",
                           help="Scan undecodable text artifacts for raw markers (cannot inspect encrypted contents)")
    guardrail.set_defaults(handler=_guardrail)

    from openplaytest.ci_summary import add_summary_arguments, summarize_command

    summarize = commands.add_parser(
        "summarize", help="Generate a GitHub PR summary and evaluate the quality gate"
    )
    add_summary_arguments(summarize)
    summarize.set_defaults(handler=summarize_command)

    export = commands.add_parser("export", help="Export a patrol run as Markdown")
    export.add_argument("target", type=Path, help="Path to patrol_result.json or a runs directory")
    export.add_argument("--format", choices=EXPORT_FORMATS, default="agent-brief")
    export.add_argument("--finding", default=None, help="Optional finding fingerprint to export")
    export.add_argument("--out", type=Path, default=None, help="Optional output Markdown file")
    export.add_argument(
        "--config", default="openplaytest.toml", help="Config path hint for verification command"
    )
    export.add_argument(
        "--max-findings", type=int, default=10, help="Maximum findings to include in export"
    )
    export.add_argument(
        "--max-context-lines",
        type=int,
        default=30,
        help="Maximum log context lines per side in export",
    )
    export.add_argument(
        "--max-chars",
        type=int,
        default=None,
        help="Maximum character budget (defaults: 60000 github-issue, 80000 agent-brief)",
    )
    export.set_defaults(handler=_export)

    diff = commands.add_parser("diff", help="Compare two runs and evaluate a regression gate")
    diff.add_argument(
        "baseline", type=Path, help="Baseline patrol_result.json, stress_result.json, or runs dir"
    )
    diff.add_argument(
        "candidate", type=Path, help="Candidate patrol_result.json, stress_result.json, or runs dir"
    )
    diff.add_argument(
        "--fail-on-new", default="P0", help="Fail on new findings at or above P0, P1, P2, or none"
    )
    diff.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory for diff_report.html, diff_summary.md, diff_result.json",
    )
    diff.add_argument("--title", default="OpenPlaytest Regression Diff")
    diff.add_argument(
        "--max-visual-diff",
        type=float,
        default=None,
        help="Optional visual regression threshold (max allowed changed pixel percentage)",
    )
    diff.add_argument(
        "--min-ssim",
        type=float,
        default=None,
        help="Optional minimum perceptual SSIM score (0.0..1.0) required to pass",
    )
    diff.add_argument(
        "--include-keyframes",
        action="store_true",
        help="Include finding clip keyframes when comparing visual snapshots",
    )
    diff.add_argument(
        "--embed-max-width",
        type=int,
        default=960,
        help="Max image width when embedding snapshots inside diff_report.html (0 disables resize)",
    )
    diff.add_argument(
        "--external-assets",
        action="store_true",
        help="Reference snapshot files relative to diff_report.html instead of base64 embedding",
    )
    diff.add_argument(
        "--quarantine",
        type=Path,
        default=None,
        help="Optional flaky_quarantine.json path to annotate known flaky steps",
    )
    diff.add_argument(
        "--ignore-region",
        action="append",
        default=[],
        help="Dynamic HUD ignore box as x,y,w,h (pixels or 0..1 normalized); repeatable",
    )
    diff.add_argument("--append-step-summary", action="store_true")
    diff.set_defaults(handler=_diff)

    inspect_cmd = commands.add_parser("inspect", help="Inspect a live L2 game's semantic UI tree")
    inspect_cmd.add_argument("--host", default="127.0.0.1")
    inspect_cmd.add_argument("--port", type=int, default=19731)
    inspect_cmd.add_argument("--token", default="")
    inspect_cmd.add_argument("--filter", default="", help="Substring filter for id/name/text/role")
    inspect_cmd.add_argument("--role", default="", help="Filter by UI role (e.g. button, panel)")
    inspect_cmd.add_argument("--visible-only", action="store_true")
    inspect_cmd.add_argument("--max-depth", type=int, default=6)
    inspect_cmd.add_argument("--invoke", default=None, help="Optional action to invoke live")
    inspect_cmd.add_argument("--params", default="{}", help="JSON params for --invoke")
    inspect_cmd.add_argument("--locators", action="store_true", help="Print TOML locator snippets")
    inspect_cmd.add_argument("--color", action="store_true", help="Enable ANSI color output")
    inspect_cmd.add_argument("--json", action="store_true")
    inspect_cmd.add_argument("--web", action="store_true", help="Launch local zero-dep Web probe UI")
    inspect_cmd.add_argument("--web-port", type=int, default=0, help="Local Web UI port (0 = auto)")
    inspect_cmd.set_defaults(handler=_inspect)

    record_cmd = commands.add_parser(
        "record", help="Record or extract a runnable openplaytest.toml script"
    )
    record_cmd.add_argument(
        "--from-repro",
        type=Path,
        default=None,
        help="Extract script steps from a repro.jsonl file or run directory",
    )
    record_cmd.add_argument("--out", type=Path, default=Path("openplaytest.toml"))
    record_cmd.add_argument("--project-name", default="Recorded Playtest")
    record_cmd.add_argument("--host", default="127.0.0.1")
    record_cmd.add_argument("--port", type=int, default=19731)
    record_cmd.add_argument("--token", default="")
    record_cmd.add_argument("--web", action="store_true", help="Launch local Web click recorder UI")
    record_cmd.add_argument("--web-port", type=int, default=0, help="Local Web UI port (0 = auto)")
    record_cmd.set_defaults(handler=_record)

    replay = commands.add_parser("replay", help="Replay actions from a reproduction trace")
    replay.add_argument("target", type=Path, help="Path to repro.jsonl or clip/runs directory")
    replay.add_argument("--speed", type=float, default=1.0)
    replay.add_argument("--max-delay", type=float, default=2.0)
    replay.add_argument("--input-backend", default="dry_run")
    replay.add_argument("--display", default=":99")
    replay.add_argument("--dry-run", action="store_true")
    replay.add_argument("--host", default=None)
    replay.add_argument("--port", type=int, default=None)
    replay.add_argument("--token", default="")
    replay.set_defaults(handler=_replay)

    stress = commands.add_parser(
        "stress", help="Run a multi-client concurrency stress patrol"
    )
    stress.add_argument("config_path", nargs="?", type=Path, default=None)
    stress.add_argument("--demo", action="store_true", help="Run against the bundled demo game")
    stress.add_argument(
        "--coop-demo",
        action="store_true",
        help="Run the 2-role cooperative room/trade demo (host + guest)",
    )
    stress.add_argument("--clients", type=int, default=None, help="Number of concurrent clients")
    stress.add_argument("--out", type=Path, default=None, help="Output directory")
    stress.add_argument("--stagger", type=float, default=None, help="Launch stagger in seconds")
    stress.add_argument("--no-barrier", action="store_true", help="Disable start sync barrier")
    stress.add_argument("--base-port", type=int, default=None, help="Fixed starting loopback port")
    stress.set_defaults(handler=_stress)

    repro_verify = commands.add_parser(
        "repro-verify",
        help="Replay a recorded defect trace and verify whether it is fixed or still reproducing",
    )
    repro_verify.add_argument(
        "baseline", type=Path, help="Baseline patrol_result.json or runs directory"
    )
    repro_verify.add_argument(
        "--config", type=Path, required=True, help="Patrol config to run against the candidate build"
    )
    repro_verify.add_argument("--finding", default=None, help="Target finding fingerprint")
    repro_verify.add_argument("--out", type=Path, default=None, help="Output directory")
    repro_verify.set_defaults(handler=_repro_verify)

    triage = commands.add_parser(
        "triage",
        help="Run pluggable LLM defect triage (outputs AI Hypotheses requiring verification)",
    )
    triage.add_argument("target", type=Path, help="Patrol run directory or patrol_result.json")
    triage.add_argument("--out", type=Path, default=None, help="Optional output directory")
    triage.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    triage.add_argument("--model", default="gpt-4o-mini")
    triage.add_argument("--api-key", default="")
    triage.add_argument("--max-calls", type=int, default=10)
    triage.add_argument("--send-screenshot", action="store_true")
    triage.add_argument(
        "--update-report",
        action="store_true",
        help="Update the original patrol_result.json and re-render report.html in place on success",
    )
    triage.set_defaults(handler=_triage)

    trend = commands.add_parser(
        "trend",
        help="Aggregate historical patrol runs into a cross-build trend dashboard and flaky quarantine list",
    )
    trend.add_argument("runs_dir", type=Path, help="Directory containing historical patrol runs")
    trend.add_argument("--last", type=int, default=30, help="Number of recent runs to include")
    trend.add_argument("--out", type=Path, default=None, help="Output directory or HTML file path")
    trend.add_argument("--title", default="OpenPlaytest Cross-Build Trend")
    trend.add_argument(
        "--export-quarantine",
        type=Path,
        default=None,
        help="Optional output path for flaky_quarantine.json",
    )
    trend.add_argument(
        "--flaky-threshold",
        type=float,
        default=0.0,
        help="Minimum fail rate (0.0..1.0) for flaky step reporting",
    )
    trend.set_defaults(handler=_trend)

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
