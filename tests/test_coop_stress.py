from __future__ import annotations

import json
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from openplaytest.brains import agent
from openplaytest.brains.base import PatrolContext
from openplaytest.brains.scripted import ScriptedPatrolBrain
from openplaytest.core.multi_client import (
    MultiClientOrchestrator,
    RoleSpec,
    build_coop_demo_stress_config,
)
from openplaytest.core.sync import SyncCoordinator
from openplaytest.types import StepResult


def test_sync_coordinator_emit_wakes_waiting_thread() -> None:
    coordinator = SyncCoordinator()
    entered_wait = Event()
    condition_wait = coordinator._condition.wait

    def signal_and_wait(timeout: float | None = None) -> bool:
        # emit() must acquire this same condition before it can publish the event.
        entered_wait.set()
        return condition_wait(timeout)

    received = []
    with patch.object(coordinator._condition, "wait", side_effect=signal_and_wait):
        thread = Thread(target=lambda: received.append(coordinator.wait("party")), daemon=True)
        thread.start()
        assert entered_wait.wait(timeout=3.0)
        event = coordinator.emit("party", {"id": 17})
        thread.join(timeout=3.0)
        assert not thread.is_alive()

    assert received == [event]


def test_sync_coordinator_reads_pre_emitted_event_and_resolves_templates() -> None:
    coordinator = SyncCoordinator()
    event = coordinator.emit(
        "party", {"id": 17, "room": {"ready": True}}, sender="client-0", role="host"
    )
    assert coordinator.get("party") == event
    assert coordinator.wait("party", timeout_sec=0.0) == event
    assert coordinator.wait("missing", timeout_sec=0.01) is None
    assert coordinator.events() == [event.to_dict()]
    assert coordinator.resolve_templates(
        {
            "raw": "{signals.party.id}",
            "nested": ["{signals.party.room.ready}", "room-{signals.party.id}"],
            "unknown": "{signals.party.room.missing} {signals.missing.id}",
        }
    ) == {
        "raw": 17,
        "nested": [True, "room-17"],
        "unknown": "{signals.party.room.missing} {signals.missing.id}",
    }


def test_scripted_sync_wait_timeout_returns_failure() -> None:
    steps = [
        {"op": "signal", "name": "ready", "payload": {"count": 3}},
        {"op": "wait_signal", "signal": "ready", "timeout_sec": 0.0},
        {"op": "wait_signal", "name": "missing", "timeout_sec": 0.01},
    ]
    context = SimpleNamespace(
        config=SimpleNamespace(brain=SimpleNamespace(script_steps=steps)),
        sync_coordinator=SyncCoordinator(),
        recorder=Mock(),
        role_name="host",
        client_label="client-0",
    )
    emitted, received, timed_out = ScriptedPatrolBrain().run(context)
    assert emitted.ok and emitted.name == "signal:ready"
    assert received.ok and received.name == "wait_signal:ready"
    assert received.data["signal"] == "ready"
    assert received.data["payload"] == {"count": 3}
    assert received.data["sender"] == "client-0"
    assert received.data["role"] == "host"
    assert received.data["seq"] == 1
    assert not timed_out.ok
    assert "Timed out waiting for signal 'missing' after 0.01s" in timed_out.detail


def test_cooperative_demo_stress(tmp_path: Path) -> None:
    config, multi = build_coop_demo_stress_config(tmp_path)
    result = MultiClientOrchestrator(config, multi).run()
    assert result.ok, [(slot.role, slot.error) for slot in result.slots]
    assert [(slot.role, slot.ok) for slot in result.slots] == [("host", True), ("guest", True)]
    assert [(event["name"], event["role"]) for event in result.sync_events] == [
        ("room_ready", "host"),
        ("trade_done", "guest"),
    ]
    assert result.sync_events[0]["payload"] == {"room_id": "room-101"}
    assert result.sync_events[1]["payload"] == {"trades": ["sword"]}
    report = json.loads(Path(result.report_paths["json"]).read_text(encoding="utf-8"))
    assert report["sync_events"] == result.sync_events
    assert [slot["role"] for slot in report["slots"]] == ["host", "guest"]
    markdown = Path(result.report_paths["markdown"]).read_text(encoding="utf-8")
    assert "| Client | Role |" in markdown
    assert "## Sync Signal Timeline" in markdown


def test_heterogeneous_roles_share_coordinator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = Mock(return_value={"decision": "acknowledge"})

    class AgentBrainWithMockTransport:
        name = "agent"

        def run(self, context: PatrolContext) -> list[StepResult]:
            coordinator = context.sync_coordinator
            ready = coordinator.wait("script_ready", timeout_sec=5.0)
            if ready is None:
                return [StepResult("agent", False, 0.0, "Script did not signal")]
            reply = transport(ready.payload)
            coordinator.emit(
                "agent_done", reply, sender=context.client_label, role=context.role_name
            )
            return [StepResult("agent", True, 0.0)]

    monkeypatch.setattr(agent, "AgentBrain", AgentBrainWithMockTransport)
    config, multi = build_coop_demo_stress_config(tmp_path)
    multi.clients = 99
    multi.sync_barrier = False
    multi.roles = [
        {"name": "observer", "brain_kind": "agent"},
        RoleSpec(
            name="driver",
            brain_kind="scripted",
            script_steps=[
                {"op": "signal", "name": "script_ready", "payload": {"request": "observe"}},
                {"op": "wait_signal", "name": "agent_done", "timeout_sec": 5.0},
            ],
        ),
    ]

    result = MultiClientOrchestrator(config, multi).run()

    assert result.ok, [(slot.role, slot.error) for slot in result.slots]
    assert result.clients_total == 2
    assert [(slot.role, slot.brain_name) for slot in result.slots] == [
        ("observer", "agent"),
        ("driver", "scripted"),
    ]
    transport.assert_called_once_with({"request": "observe"})
    assert [(event["name"], event["role"]) for event in result.sync_events] == [
        ("script_ready", "driver"),
        ("agent_done", "observer"),
    ]
