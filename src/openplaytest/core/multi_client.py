"""Run concurrent playtest clients and combine their patrol results."""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, time
from typing import TYPE_CHECKING, Any

from openplaytest.config import PlaytestConfig
from openplaytest.core.runner import LocalProcessRunner
from openplaytest.types import BrainDriver, Finding, PatrolResult, Severity, StepResult

if TYPE_CHECKING:
    from openplaytest.brains.base import PatrolContext

_PLACEHOLDER = re.compile(r"\{(client_id|port|token|client_log|server_log|output_dir)\}")
_SEVERITY_RANK = {severity: rank for rank, severity in enumerate(Severity)}


@dataclass(slots=True)
class MultiClientConfig:
    clients: int = 3
    stagger_sec: float = 0.0
    sync_barrier: bool = True
    barrier_timeout_sec: float = 30.0
    base_port: int = 0
    shared_server: bool = True
    stop_on_p0: bool = False


@dataclass(slots=True)
class ClientSlotResult:
    client_id: int
    port: int
    ok: bool
    elapsed_sec: float
    p0_count: int
    p1_count: int
    findings_count: int
    steps_passed: int
    steps_total: int
    output_dir: str
    error: str = ""
    patrol_result: PatrolResult | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(replace(self, patrol_result=None))
        if self.patrol_result is not None:
            data["patrol_result"] = self.patrol_result.to_dict()
        return data


@dataclass(slots=True)
class StressResult:
    run_id: str
    project_name: str
    ok: bool
    clients_total: int
    clients_passed: int
    started_ts: float
    finished_ts: float
    output_dir: str
    slots: list[ClientSlotResult]
    aggregated_findings: list[Finding]
    report_paths: dict[str, str]

    @property
    def elapsed_sec(self) -> float:
        return max(0.0, self.finished_ts - self.started_ts)

    @property
    def p0_count(self) -> int:
        return sum(finding.severity == Severity.P0 for finding in self.aggregated_findings)

    @property
    def p1_count(self) -> int:
        return sum(finding.severity == Severity.P1 for finding in self.aggregated_findings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "project_name": self.project_name,
            "ok": self.ok,
            "clients_total": self.clients_total,
            "clients_passed": self.clients_passed,
            "started_ts": self.started_ts,
            "finished_ts": self.finished_ts,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "output_dir": self.output_dir,
            "slots": [slot.to_dict() for slot in self.slots],
            "aggregated_findings": [finding.to_dict() for finding in self.aggregated_findings],
            "p0_count": self.p0_count,
            "p1_count": self.p1_count,
            "report_paths": dict(self.report_paths),
        }


class _BarrierBrain:
    def __init__(self, inner_brain: BrainDriver, barrier: threading.Barrier) -> None:
        self.inner_brain = inner_brain
        self.barrier = barrier
        self.name = inner_brain.name
        self.entered = False

    def run(self, context: PatrolContext) -> list[StepResult]:
        self.entered = True
        try:
            self.barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return self.inner_brain.run(context)


def _expand(template: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda match: values.get(match[1], match[0]), template)


def _allocate_ports(clients: int, base_port: int) -> list[int]:
    if base_port:
        return list(range(base_port, base_port + clients))
    with ExitStack() as stack:
        ports = []
        for _ in range(clients):
            listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            listener.bind(("127.0.0.1", 0))
            ports.append(listener.getsockname()[1])
        return ports


def _aggregate_findings(slots: list[ClientSlotResult]) -> list[Finding]:
    findings: dict[str, Finding] = {}
    client_ids: dict[str, set[int]] = {}
    for slot in slots:
        if slot.patrol_result is None:
            continue
        for finding in slot.patrol_result.findings:
            key = finding.fingerprint
            client_ids.setdefault(key, set()).add(slot.client_id)
            current = findings.get(key)
            if current is None:
                findings[key] = replace(finding, meta=dict(finding.meta))
                continue
            worst = min((current, finding), key=lambda item: _SEVERITY_RANK[item.severity])
            findings[key] = replace(
                worst,
                count=current.count + finding.count,
                first_seen_ts=min(current.first_seen_ts, finding.first_seen_ts),
                last_seen_ts=max(current.last_seen_ts, finding.last_seen_ts),
                meta=dict(worst.meta),
            )
    for key, finding in findings.items():
        finding.meta["client_ids"] = sorted(client_ids[key])
    return list(findings.values())


def _write_reports(result: StressResult, output_dir: Path) -> None:
    from openplaytest.core.stress_report import write_stress_html

    json_path = output_dir / "stress_result.json"
    markdown_path = output_dir / "STRESS_REPORT.md"
    html_path = output_dir / "stress_report.html"
    result.report_paths = {
        "json": str(json_path),
        "markdown": str(markdown_path),
        "html": str(html_path),
    }
    json_path.write_text(json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8")

    status = "PASS" if result.ok else "FAIL"
    lines = [
        f"# {result.project_name} stress report",
        "",
        f"**{status}** · {result.clients_passed}/{result.clients_total} clients passed "
        f"in {result.elapsed_sec:.3f}s · {result.p0_count} P0 · {result.p1_count} P1",
        "",
        "| Client | Port | Status | Steps passed | Findings | Error |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for slot in result.slots:
        status = "PASS" if slot.ok else "FAIL"
        error = " ".join(slot.error.splitlines()).replace("|", r"\|")
        lines.append(
            f"| {slot.client_id} | {slot.port} | {status} | {slot.steps_passed}/{slot.steps_total} "
            f"| {slot.findings_count} | {error} |"
        )
    if result.aggregated_findings:
        lines.extend(["", "## Aggregated findings", ""])
        for finding in result.aggregated_findings:
            clients = ", ".join(map(str, finding.meta["client_ids"]))
            lines.append(
                f"- **{finding.severity.value}** {finding.title} "
                f"({finding.count} occurrences, clients {clients})"
            )
    markdown_text = "\n".join(lines) + "\n"
    markdown_path.write_text(markdown_text, encoding="utf-8")
    write_stress_html(result, output_dir, markdown_text)


class MultiClientOrchestrator:
    def __init__(
        self, base_config: PlaytestConfig, multi_cfg: MultiClientConfig | None = None
    ) -> None:
        self.base_config = base_config
        self.multi_cfg = replace(multi_cfg) if multi_cfg is not None else MultiClientConfig()
        if self.multi_cfg.clients < 1:
            raise ValueError("clients must be at least 1")
        if not 0 <= self.multi_cfg.base_port <= 65535:
            raise ValueError("base_port must be between 0 and 65535")
        if self.multi_cfg.base_port and self.multi_cfg.base_port + self.multi_cfg.clients > 65536:
            raise ValueError("client ports must be at most 65535")

    def run(self) -> StressResult:
        cfg = self.multi_cfg
        started_ts = time()
        run_id = datetime.fromtimestamp(started_ts, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        ports = _allocate_ports(cfg.clients, cfg.base_port)
        output_dir = (Path(self.base_config.report.output_dir) / run_id).resolve()
        logs_dir = output_dir / "logs"
        logs_dir.mkdir(parents=True)
        server_log = str(logs_dir / "server.log")
        slots = []
        tokens: set[str] = set()
        slot_tokens = []
        for client_id, port in enumerate(ports):
            client_dir = output_dir / f"client-{client_id}"
            client_dir.mkdir()
            token = secrets.token_urlsafe(18)
            while token in tokens:
                token = secrets.token_urlsafe(18)
            tokens.add(token)
            slot_tokens.append(token)
            slots.append(ClientSlotResult(client_id, port, False, 0.0, 0, 0, 0, 0, 0, str(client_dir)))

        barrier = None
        if cfg.sync_barrier and cfg.clients > 1:
            barrier = threading.Barrier(cfg.clients, timeout=cfg.barrier_timeout_sec)
        stop = threading.Event()
        runner_cfg = self.base_config.runner
        shared_server = None
        if cfg.shared_server and runner_cfg.server_cmd:
            shared_values = {"server_log": server_log, "output_dir": str(output_dir)}
            shared_server = LocalProcessRunner(
                replace(
                    runner_cfg,
                    backend="local",
                    client_cmd=[],
                    server_log_path=server_log,
                    env={key: _expand(value, shared_values) for key, value in runner_cfg.env.items()},
                )
            )

        try:
            if shared_server is not None:
                try:
                    startup = shared_server.start()
                    if startup.get("ok") is False:
                        raise RuntimeError(startup.get("detail") or "Runner failed to start")
                except Exception as exc:
                    for slot in slots:
                        slot.error = f"Shared server failed to start: {exc}"
            if not slots[0].error:
                with ThreadPoolExecutor(max_workers=cfg.clients) as executor:
                    futures = [
                        executor.submit(self._run_slot, slot, token, server_log, barrier, stop)
                        for slot, token in zip(slots, slot_tokens, strict=True)
                    ]
                    for future in futures:
                        future.result()
        finally:
            if shared_server is not None:
                shared_server.stop()

        clients_passed = sum(slot.ok for slot in slots)
        result = StressResult(
            run_id=run_id,
            project_name=self.base_config.project_name,
            ok=clients_passed == cfg.clients,
            clients_total=cfg.clients,
            clients_passed=clients_passed,
            started_ts=started_ts,
            finished_ts=time(),
            output_dir=str(output_dir),
            slots=slots,
            aggregated_findings=_aggregate_findings(slots),
            report_paths={},
        )
        _write_reports(result, output_dir)
        return result

    def _run_slot(
        self,
        slot: ClientSlotResult,
        token: str,
        server_log: str,
        barrier: threading.Barrier | None,
        stop: threading.Event,
    ) -> None:
        cfg = self.multi_cfg
        base = self.base_config
        started = monotonic()
        barrier_brain = None
        try:
            if stop.wait(slot.client_id * cfg.stagger_sec):
                slot.error = "Skipped after another client reported a P0 finding"
                return

            client_log = str(Path(server_log).with_name(f"client-{slot.client_id}.log"))
            values = {
                "client_id": str(slot.client_id),
                "port": str(slot.port),
                "token": token,
                "client_log": client_log,
                "server_log": server_log,
                "output_dir": slot.output_dir,
            }
            config = replace(
                base,
                runner=replace(
                    base.runner,
                    client_cmd=[_expand(arg, values) for arg in base.runner.client_cmd],
                    server_cmd=[] if cfg.shared_server else list(base.runner.server_cmd),
                    env={key: _expand(value, values) for key, value in base.runner.env.items()},
                    client_log_path=client_log,
                    server_log_path=server_log,
                ),
                adapter=replace(base.adapter, host="127.0.0.1", port=slot.port, token=token),
                report=replace(base.report, output_dir=slot.output_dir),
            )
            from openplaytest.brains.base import PatrolOrchestrator
            from openplaytest.brains.lumine2 import Lumine2Brain
            from openplaytest.brains.scripted import ScriptedPatrolBrain

            if barrier is not None:
                brain = Lumine2Brain() if config.brain.kind == "lumine2" else ScriptedPatrolBrain()
                barrier_brain = _BarrierBrain(brain, barrier)
            patrol = PatrolOrchestrator(config, brain=barrier_brain).run()
            slot.patrol_result = patrol
            slot.ok = patrol.ok
            slot.p0_count = patrol.p0_count
            slot.p1_count = patrol.p1_count
            slot.findings_count = len(patrol.findings)
            slot.steps_passed = sum(step.ok for step in patrol.steps)
            slot.steps_total = len(patrol.steps)
            slot.error = next((step.detail for step in patrol.steps if not step.ok), "")
            if cfg.stop_on_p0 and slot.p0_count:
                stop.set()
        except Exception as exc:
            slot.error = str(exc) or type(exc).__name__
        finally:
            slot.elapsed_sec = monotonic() - started
            if barrier is not None and (barrier_brain is None or not barrier_brain.entered):
                barrier.abort()


def build_demo_stress_config(
    output_dir: str | Path = "runs/stress", clients: int = 3
) -> tuple[PlaytestConfig, MultiClientConfig]:
    """Build a short, deterministic L2 patrol for the bundled demo game."""
    root = Path(__file__).resolve().parents[3]
    config = PlaytestConfig.from_dict(
        {
            "project_name": "TownSquare Demo",
            "runner": {
                "cwd": str(root),
                "client_cmd": [
                    sys.executable,
                    "-m",
                    "examples.demo_game.buggy_demo",
                    "--port",
                    "{port}",
                    "--client-log",
                    "{client_log}",
                    "--server-log",
                    "{server_log}",
                ],
                "env": {
                    "OPENPLAYTEST_ADAPTER_TOKEN": "{token}",
                    "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)]),
                },
            },
            "adapter": {"level": "L2"},
            "blackbox": {
                "client_error_patterns": [r"\bAttributeError\b"],
                "relogin_deadlock_check": False,
            },
            "brain": {
                "script_steps": [
                    {"op": "get_state"},
                    {"op": "invoke", "action": "open_buggy_panel"},
                    {"op": "invoke", "action": "reset_scene"},
                ],
            },
            "report": {"output_dir": str(output_dir)},
        }
    )
    return config, MultiClientConfig(clients=clients)
