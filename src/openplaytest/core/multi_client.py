"""Run concurrent playtest clients and combine their patrol results."""

from __future__ import annotations

import inspect
import json
import re
import secrets
import socket
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep, time
from typing import TYPE_CHECKING, Any

from openplaytest.config import PlaytestConfig
from openplaytest.core.runner import LocalProcessRunner
from openplaytest.core.sync import SyncCoordinator
from openplaytest.types import BrainDriver, Finding, PatrolResult, Severity, StepResult

if TYPE_CHECKING:
    from openplaytest.brains.base import PatrolContext

_PLACEHOLDER = re.compile(
    r"\{(client_id|port|token|client_log|server_log|output_dir|role|shared_room_file)\}"
)
_SEVERITY_RANK = {severity: rank for rank, severity in enumerate(Severity)}


def _integer_parameter(value: Any, name: str) -> int:
    """Accept integral numeric config values without truncating fractional values."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


@dataclass(slots=True)
class RoleSpec:
    name: str = "default"
    count: int = 1
    brain_kind: str = ""
    script_steps: list[dict[str, Any]] | None = None
    agent: dict[str, Any] = field(default_factory=dict)
    client_cmd: list[str] | None = None


@dataclass(slots=True)
class MultiClientConfig:
    clients: int = 3
    stagger_sec: float = 0.0
    sync_barrier: bool = True
    barrier_timeout_sec: float = 30.0
    base_port: int = 0
    shared_server: bool = True
    stop_on_p0: bool = False
    roles: list[dict[str, Any] | RoleSpec] = field(default_factory=list)
    best_effort_barrier: bool = False
    port_bind_retries: int = 3
    startup_settle_sec: float = 0.1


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
    role: str = "default"
    brain_name: str = ""
    barrier_failed: bool = False
    barrier_error: str = ""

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
    sync_events: list[dict[str, Any]] = field(default_factory=list)
    barrier_failed: bool = False
    barrier_errors: list[str] = field(default_factory=list)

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
            "sync_events": list(self.sync_events),
            "barrier_failed": self.barrier_failed,
            "barrier_errors": list(self.barrier_errors),
        }


class _SyncContext:
    """Expose slot metadata on contexts created without synchronization fields."""

    def __init__(self, context: PatrolContext, metadata: dict[str, Any]) -> None:
        self._context = context
        self.__dict__.update(metadata)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._context, name)


class _BarrierBrain:
    def __init__(
        self,
        inner_brain: BrainDriver,
        barrier: threading.Barrier | None,
        metadata: dict[str, Any],
        best_effort_barrier: bool = False,
    ) -> None:
        self.inner_brain = inner_brain
        self.barrier = barrier
        self.metadata = metadata
        self.name = inner_brain.name
        self.entered = False
        self.best_effort_barrier = best_effort_barrier
        self.barrier_failed = False
        self.barrier_error = ""
        self.cancel_event = metadata.get("cancel_event")
        self.stop_event = self.cancel_event

    def run(self, context: PatrolContext) -> list[StepResult]:
        self.entered = True
        if self.barrier is not None:
            try:
                self.barrier.wait()
            except threading.BrokenBarrierError:
                self.barrier_failed = True
                self.barrier_error = "Start barrier timed out or was broken"
                if not self.best_effort_barrier:
                    raise RuntimeError(self.barrier_error) from None
        if self.cancel_event is not None and self.cancel_event.is_set():
            return []
        try:
            for key, value in self.metadata.items():
                setattr(context, key, value)
        except AttributeError:
            return self.inner_brain.run(_SyncContext(context, self.metadata))
        return self.inner_brain.run(context)


def _expand(template: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda match: values.get(match[1], match[0]), template)


def _allocate_ports(
    clients: int, base_port: int, claimed_ports: set[int] | None = None
) -> list[int]:
    clients = _integer_parameter(clients, "clients")
    base_port = _integer_parameter(base_port, "base_port")
    if base_port:
        return list(range(base_port, base_port + clients))
    with ExitStack() as stack:
        ports = []
        claimed = claimed_ports if claimed_ports is not None else set()
        for _ in range(clients):
            for _attempt in range(128):
                listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
                if port not in claimed:
                    claimed.add(port)
                    ports.append(port)
                    break
            else:
                raise RuntimeError("Could not allocate an unclaimed local port")
        return ports


def _tail_log(path: str, limit: int = 8192) -> str:
    try:
        with Path(path).open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - limit))
            return stream.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _runner_exit_detail(runner: LocalProcessRunner, startup: Any, log_path: str) -> str:
    """Collect return codes from runner-managed process handles and its log tail."""
    codes = []
    pending = [(runner, 0)]
    seen: set[int] = set()
    while pending:
        value, depth = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        poll = getattr(value, "poll", None)
        if callable(poll):
            code = poll()
            if code is not None:
                codes.append(code)
        elif depth < 4:
            if isinstance(value, dict):
                children = value.values()
            elif isinstance(value, (list, tuple)):
                children = value
            else:
                children = list(getattr(value, "__dict__", {}).values())
                slots = getattr(type(value), "__slots__", ())
                if isinstance(slots, str):
                    slots = (slots,)
                children.extend(getattr(value, name, None) for name in slots)
            pending.extend((child, depth + 1) for child in children)
    if isinstance(startup, dict):
        codes.extend(startup[key] for key in ("returncode", "return_code", "exit_code")
                     if startup.get(key) is not None)
    detail = f"return_codes={codes}"
    tail = _tail_log(log_path)
    return f"{detail}; log tail: {tail}" if tail else detail


def _cancellation_kwargs(factory: Any, stop: threading.Event) -> dict[str, Any]:
    parameters = inspect.signature(factory).parameters
    return {name: stop for name in ("cancel_event", "stop_event") if name in parameters}


def _port_conflict(detail: str) -> bool:
    return any(marker in detail.lower() for marker in (
        "address already in use", "eaddrinuse", "errno 98", "errno 48", "winerror 10048",
        "only one usage of each socket address",
    ))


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
        "| Client | Role | Port | Status | Steps passed | Findings | Error |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for slot in result.slots:
        status = "PASS" if slot.ok else "FAIL"
        error = " ".join(slot.error.splitlines()).replace("|", r"\|")
        role = " ".join(slot.role.splitlines()).replace("|", r"\|")
        lines.append(
            f"| {slot.client_id} | {role} | {slot.port} | {status} | "
            f"{slot.steps_passed}/{slot.steps_total} | {slot.findings_count} | {error} |"
        )
    if result.aggregated_findings:
        lines.extend(["", "## Aggregated findings", ""])
        for finding in result.aggregated_findings:
            clients = ", ".join(map(str, finding.meta["client_ids"]))
            lines.append(
                f"- **{finding.severity.value}** {finding.title} "
                f"({finding.count} occurrences, clients {clients})"
            )
    if result.sync_events:
        lines.extend(["", "## Sync Signal Timeline", ""])
        for event in result.sync_events:
            payload = json.dumps(event["payload"], ensure_ascii=False)
            lines.append(
                f"- +{event['elapsed_sec']:.3f}s **{event['name']}** "
                f"({event['sender']}, {event['role']}) {payload}"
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
        for name in ("clients", "base_port", "port_bind_retries"):
            setattr(self.multi_cfg, name, _integer_parameter(getattr(self.multi_cfg, name), name))
        if not 0 <= self.multi_cfg.base_port <= 65535:
            raise ValueError("base_port must be between 0 and 65535")
        if (isinstance(self.multi_cfg.port_bind_retries, bool)
                or not isinstance(self.multi_cfg.port_bind_retries, int)
                or self.multi_cfg.port_bind_retries < 0):
            raise ValueError("port_bind_retries must be a nonnegative integer")
        if not 0 <= self.multi_cfg.startup_settle_sec <= 5:
            raise ValueError("startup_settle_sec must be between 0 and 5")
        self._port_lock = threading.Lock()
        self._claimed_ports: set[int] = set()
        if not self.multi_cfg.roles:
            self._validate_client_count(self.multi_cfg.clients)

    def _validate_client_count(self, clients: int) -> None:
        if clients < 1:
            raise ValueError("clients must be at least 1")
        if self.multi_cfg.base_port and self.multi_cfg.base_port + clients > 65536:
            raise ValueError("client ports must be at most 65535")

    def run(self) -> StressResult:
        cfg = self.multi_cfg
        role_specs = [role if isinstance(role, RoleSpec) else RoleSpec(**role) for role in cfg.roles]
        role_specs = [replace(role, count=_integer_parameter(role.count, "role.count"))
                      for role in role_specs]
        if not role_specs:
            role_specs = [RoleSpec(count=cfg.clients)]
        if any(role.count < 0 for role in role_specs):
            raise ValueError("role counts must be nonnegative")
        clients = sum(role.count for role in role_specs)
        self._validate_client_count(clients)
        slot_roles = [role for role in role_specs for _ in range(role.count)]
        coordinator = SyncCoordinator()
        started_ts = time()
        run_id = datetime.fromtimestamp(started_ts, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        self._claimed_ports = set()
        ports = _allocate_ports(clients, cfg.base_port, self._claimed_ports)
        output_dir = (Path(self.base_config.report.output_dir) / run_id).resolve()
        logs_dir = output_dir / "logs"
        logs_dir.mkdir(parents=True)
        server_log = str(logs_dir / "server.log")
        shared_room_file = str(output_dir / "shared-room.json")
        slots = []
        tokens: set[str] = set()
        slot_tokens = []
        for client_id, (port, role) in enumerate(zip(ports, slot_roles, strict=True)):
            client_dir = output_dir / f"client-{client_id}"
            client_dir.mkdir()
            token = secrets.token_urlsafe(18)
            while token in tokens:
                token = secrets.token_urlsafe(18)
            tokens.add(token)
            slot_tokens.append(token)
            slots.append(
                ClientSlotResult(
                    client_id, port, False, 0.0, 0, 0, 0, 0, 0, str(client_dir), role=role.name
                )
            )

        barrier = None
        if cfg.sync_barrier and clients > 1:
            barrier = threading.Barrier(clients, timeout=cfg.barrier_timeout_sec)
        stop = threading.Event()
        runner_cfg = self.base_config.runner
        shared_server = None
        if cfg.shared_server and runner_cfg.server_cmd:
            shared_values = {
                "server_log": server_log,
                "output_dir": str(output_dir),
                "shared_room_file": shared_room_file,
            }
            shared_server = LocalProcessRunner(
                replace(
                    runner_cfg,
                    backend="local",
                    client_cmd=[],
                    server_cmd=[_expand(arg, shared_values) for arg in runner_cfg.server_cmd],
                    server_log_path=server_log,
                    env={key: _expand(value, shared_values) for key, value in runner_cfg.env.items()},
                )
            )

        try:
            if shared_server is not None:
                try:
                    startup = shared_server.start()
                    if isinstance(startup, dict) and startup.get("ok") is False:
                        raise RuntimeError(startup.get("detail") or "Runner failed to start")
                    sleep(cfg.startup_settle_sec)
                    if not shared_server.is_alive():
                        raise RuntimeError(
                            "Shared server exited during startup: "
                            + _runner_exit_detail(shared_server, startup, server_log)
                        )
                except Exception as exc:
                    for slot in slots:
                        slot.error = f"Shared server failed to start: {exc}"
            if not slots[0].error:
                with ThreadPoolExecutor(max_workers=clients) as executor:
                    futures = [
                        executor.submit(
                            self._run_slot,
                            slot,
                            role,
                            token,
                            server_log,
                            shared_room_file,
                            barrier,
                            coordinator,
                            stop,
                        )
                        for slot, role, token in zip(slots, slot_roles, slot_tokens, strict=True)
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
            ok=clients_passed == clients,
            clients_total=clients,
            clients_passed=clients_passed,
            started_ts=started_ts,
            finished_ts=time(),
            output_dir=str(output_dir),
            slots=slots,
            aggregated_findings=_aggregate_findings(slots),
            report_paths={},
            sync_events=coordinator.events(),
            barrier_failed=any(slot.barrier_failed for slot in slots),
            barrier_errors=[f"client-{slot.client_id}: {slot.barrier_error}"
                            for slot in slots if slot.barrier_failed],
        )
        _write_reports(result, output_dir)
        return result

    def _run_slot(
        self,
        slot: ClientSlotResult,
        role: RoleSpec,
        token: str,
        server_log: str,
        shared_room_file: str,
        barrier: threading.Barrier | None,
        coordinator: SyncCoordinator,
        stop: threading.Event,
    ) -> None:
        started = monotonic()
        cfg = self.multi_cfg
        if not cfg.shared_server:
            server_log = str(Path(slot.output_dir) / "server.log")
        try:
            for attempt in range(cfg.port_bind_retries + 1):
                slot.error = ""
                brain_entered = False
                if not cfg.base_port:
                    try:
                        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                            probe.bind(("127.0.0.1", slot.port))
                    except OSError as exc:
                        slot.error = str(exc)
                if not slot.error:
                    brain_entered = self._run_slot_attempt(
                        slot, role, token, server_log, shared_room_file,
                        barrier, coordinator, stop,
                    )
                detail = slot.error
                if not slot.ok:
                    detail += "\n" + _tail_log(server_log)
                    detail += "\n" + _tail_log(
                        str(Path(server_log).with_name(f"client-{slot.client_id}.log"))
                    )
                if not _port_conflict(detail):
                    break
                slot.ok = False
                slot.error = detail.strip()
                if (cfg.base_port or attempt == cfg.port_bind_retries
                        or slot.barrier_failed or stop.is_set() or brain_entered):
                    break
                with self._port_lock:
                    slot.port = _allocate_ports(1, 0, self._claimed_ports)[0]
                slot.patrol_result = None
        except Exception as exc:
            slot.ok = False
            slot.error = str(exc) or type(exc).__name__
        finally:
            slot.elapsed_sec = monotonic() - started
            if barrier is not None and not slot.ok:
                barrier.abort()

    def _run_slot_attempt(
        self,
        slot: ClientSlotResult,
        role: RoleSpec,
        token: str,
        server_log: str,
        shared_room_file: str,
        barrier: threading.Barrier | None,
        coordinator: SyncCoordinator,
        stop: threading.Event,
    ) -> bool:
        cfg = self.multi_cfg
        base = self.base_config
        started = monotonic()
        barrier_brain = None
        try:
            if stop.wait(slot.client_id * cfg.stagger_sec):
                slot.error = "Skipped after another client reported a P0 finding"
                return False

            client_log = str(Path(server_log).with_name(f"client-{slot.client_id}.log"))
            values = {
                "client_id": str(slot.client_id),
                "port": str(slot.port),
                "token": token,
                "client_log": client_log,
                "server_log": server_log,
                "output_dir": slot.output_dir,
                "role": slot.role,
                "shared_room_file": shared_room_file,
            }
            client_cmd = base.runner.client_cmd if role.client_cmd is None else role.client_cmd
            brain_overrides: dict[str, Any] = {"kind": role.brain_kind or base.brain.kind}
            if role.script_steps is not None:
                brain_overrides["script_steps"] = role.script_steps
            if brain_overrides["kind"] not in ("agent", "scripted", "lumine2"):
                raise ValueError("Unsupported stress brain. Use openplaytest mcp for MCP sessions.")
            config = replace(
                base,
                brain=replace(base.brain, **brain_overrides),
                agent=replace(base.agent, **role.agent),
                runner=replace(
                    base.runner,
                    client_cmd=[_expand(arg, values) for arg in client_cmd],
                    server_cmd=[] if cfg.shared_server else [
                        _expand(arg, values) for arg in base.runner.server_cmd
                    ],
                    env={key: _expand(value, values) for key, value in base.runner.env.items()},
                    client_log_path=client_log,
                    server_log_path=server_log,
                ),
                adapter=replace(base.adapter, host="127.0.0.1", port=slot.port, token=token),
                report=replace(base.report, output_dir=slot.output_dir),
            )
            if hasattr(base.runner, "_config_dir"):
                config.runner._config_dir = base.runner._config_dir
            from openplaytest.brains.base import PatrolOrchestrator
            from openplaytest.brains.lumine2 import Lumine2Brain
            from openplaytest.brains.scripted import ScriptedPatrolBrain

            brain: BrainDriver
            if config.brain.kind == "agent":
                from openplaytest.brains.agent import AgentBrain

                brain = AgentBrain(**_cancellation_kwargs(AgentBrain, stop))
            elif config.brain.kind == "lumine2":
                brain = Lumine2Brain(**_cancellation_kwargs(Lumine2Brain, stop))
            else:
                brain = ScriptedPatrolBrain(**_cancellation_kwargs(ScriptedPatrolBrain, stop))
            slot.brain_name = brain.name
            metadata = {
                "sync_coordinator": coordinator,
                "role_name": slot.role,
                "client_label": f"client-{slot.client_id}",
                "cancel_event": stop,
                "stop_event": stop,
            }
            for key in ("cancel_event", "stop_event"):
                try:
                    setattr(brain, key, stop)
                except AttributeError:
                    pass
            barrier_brain = _BarrierBrain(brain, barrier, metadata, cfg.best_effort_barrier)
            orchestrator = PatrolOrchestrator(
                config, brain=barrier_brain,
                **_cancellation_kwargs(PatrolOrchestrator, stop),
            )
            for key, value in metadata.items():
                try:
                    setattr(orchestrator, key, value)
                except AttributeError:
                    pass
            patrol = orchestrator.run()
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
            if barrier_brain is not None and barrier_brain.barrier_failed:
                slot.barrier_failed = True
                slot.barrier_error = barrier_brain.barrier_error
                slot.error = "; ".join(filter(None, (slot.error, slot.barrier_error)))
                if not cfg.best_effort_barrier:
                    slot.ok = False
        return barrier_brain is not None and barrier_brain.entered


def build_demo_stress_config(
    output_dir: str | Path = "runs/stress", clients: int = 3
) -> tuple[PlaytestConfig, MultiClientConfig]:
    """Build a short, deterministic L2 patrol for the bundled demo game."""
    output_dir = Path(output_dir).resolve()
    config = PlaytestConfig.from_dict(
        {
            "project_name": "TownSquare Demo",
            "runner": {
                "cwd": str(output_dir),
                "client_cmd": [
                    sys.executable,
                    "-m",
                    "openplaytest.demos.buggy_demo",
                    "--port",
                    "{port}",
                    "--client-log",
                    "{client_log}",
                    "--server-log",
                    "{server_log}",
                ],
                "env": {
                    "OPENPLAYTEST_ADAPTER_TOKEN": "{token}",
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


def build_coop_demo_stress_config(
    output_dir: str | Path = "runs/coop-stress",
) -> tuple[PlaytestConfig, MultiClientConfig]:
    """Build a two-role patrol that creates, joins, and trades in a shared room."""
    base, multi = build_demo_stress_config(output_dir, clients=2)
    config = replace(
        base,
        project_name="TownSquare Cooperative Demo",
        runner=replace(
            base.runner,
            client_cmd=[*base.runner.client_cmd, "--shared-room-file", "{shared_room_file}"],
        ),
        brain=replace(base.brain, script_steps=[]),
    )
    room = {"room_id": "{signals.room_ready.room_id}"}
    multi.roles = [
        RoleSpec(
            name="host",
            script_steps=[
                {"op": "invoke", "action": "create_room"},
                {
                    "op": "signal",
                    "name": "room_ready",
                    "payload": {"room_id": "{last_result.room_id}"},
                },
                {"op": "wait_signal", "name": "trade_done"},
            ],
        ),
        RoleSpec(
            name="guest",
            script_steps=[
                {"op": "wait_signal", "name": "room_ready"},
                {"op": "invoke", "action": "join_room", "params": room},
                {"op": "invoke", "action": "trade_item", "params": {"item": "sword", **room}},
                {"op": "signal", "name": "trade_done", "from_last_data": {"trades": "trades"}},
            ],
        ),
    ]
    return config, multi
