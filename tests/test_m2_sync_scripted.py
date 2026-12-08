from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from openplaytest.brains.scripted import ScriptedPatrolBrain
from openplaytest.core.sync import SyncCoordinator, SyncEvent
from openplaytest.types import Severity


def make_context(steps, *, coordinator=None, role="leader"):
    adapter = Mock()
    adapter.invoke_action.return_value = {"ok": True}
    return SimpleNamespace(
        config=SimpleNamespace(brain=SimpleNamespace(script_steps=steps)),
        adapter=adapter,
        recorder=Mock(),
        blackbox=Mock(),
        capture_and_check=Mock(return_value=(None, None)),
        drain_logs=Mock(),
        sync_coordinator=coordinator,
        client_label=f"client-{role}",
        role_name=role,
    )


def test_sync_event_defaults_and_legacy_wait_select_latest_signal():
    legacy_event = SyncEvent("ready", {}, "client", "leader", 100.0, 0.5)
    assert legacy_event.to_dict() == {
        "name": "ready",
        "payload": {},
        "sender": "client",
        "role": "leader",
        "ts": 100.0,
        "elapsed_sec": 0.5,
        "seq": 0,
        "round_id": "",
    }
    coordinator = SyncCoordinator()
    coordinator.emit("ready", {"value": 1})
    coordinator.emit("other")
    latest = coordinator.emit("ready", {"value": 2})

    assert coordinator.wait("ready", timeout_sec=0) == latest
    assert coordinator.wait("ready", timeout_sec=0) == latest
    assert coordinator.get("ready") == latest
    assert [event["seq"] for event in coordinator.events()] == [1, 2, 3]


def test_repeated_signal_isolated_by_round_consumption_and_sequence():
    coordinator = SyncCoordinator()
    first = coordinator.emit("ready", round_id="r1")
    second = coordinator.emit("ready", round_id="r2")

    assert coordinator.wait("ready", 0, round_id="r1", after_seq=first.seq) is None
    assert coordinator.wait("ready", 0, round_id="r1", consume=True) == first
    assert coordinator.wait("ready", 0, round_id="r1") is None
    assert coordinator.wait("ready", 0, round_id="r2", after_seq=first.seq) == second

    fresh = coordinator.emit("ready", round_id="r1")
    assert coordinator.wait("ready", 0, round_id="r1", after_seq=first.seq, consume=True) == fresh
    assert coordinator.received_count("ready", round_id="r1") == 0
    assert coordinator.received_count("ready", round_id="r1", include_consumed=True) == 2
    assert coordinator.received_count("ready", after_seq=first.seq, include_consumed=True) == 2


def test_barrier_timeout_preserves_partial_matches_and_success_consumes_batch():
    coordinator = SyncCoordinator()
    coordinator.emit("ready", round_id="old")
    first = coordinator.emit("ready", sender="a", round_id="r1")
    second = coordinator.emit("ready", sender="b", round_id="r1")

    assert coordinator.wait_many("ready", 0, round_id="r1", count=3, consume=True) is None
    assert coordinator.received_count("ready", round_id="r1") == 2

    third = coordinator.emit("ready", sender="c", round_id="r1")
    assert coordinator.wait_many("ready", 0, round_id="r1", count=3) == [first, second, third]
    assert coordinator.wait("ready", 0, round_id="r1", count=3, consume=True) == third
    assert coordinator.wait("ready", 0, round_id="r1") is None
    assert coordinator.received_count("ready", round_id="old") == 1


class BarrierCountTests(TestCase):
    def test_barrier_requires_positive_integer_count(self):
        coordinator = SyncCoordinator()
        for count in (0, -1, 1.5, True):
            with self.subTest(count=count):
                with self.assertRaisesRegex(ValueError, "count must be an integer >= 1"):
                    coordinator.wait("ready", 0, count=count)


def test_three_scripted_clients_pass_shared_barrier():
    coordinator = SyncCoordinator()
    roles = ("leader", "scout", "support")

    def run_client(role):
        context = make_context(
            [
                {"op": "signal", "name": "ready", "round_id": "r1", "payload": {"role": role}},
                {
                    "op": "wait_signal",
                    "name": "ready",
                    "round_id": "r1",
                    "count": 3,
                    "timeout_sec": 5,
                },
            ],
            coordinator=coordinator,
            role=role,
        )
        return ScriptedPatrolBrain().run(context)

    with ThreadPoolExecutor(max_workers=3) as executor:
        client_results = list(executor.map(run_client, roles))

    assert {sent.data["sender"] for sent, _ in client_results} == {
        f"client-{role}" for role in roles
    }
    for sent, received in client_results:
        assert sent.ok and received.ok
        assert received.data["seq"] == 3
        assert received.data["round_id"] == "r1"
        assert received.data["payload"]["role"] in roles


def test_wait_signal_timeout_reports_filtered_count_and_client_role():
    coordinator = SyncCoordinator()
    coordinator.emit("ready", round_id="old")
    stale = coordinator.emit("ready", round_id="r2")
    coordinator.emit("ready", round_id="r2")
    context = make_context(
        [
            {
                "op": "wait_signal",
                "name": "ready",
                "round_id": "r2",
                "after_seq": stale.seq,
                "count": 3,
                "timeout_sec": 0,
            }
        ],
        coordinator=coordinator,
        role="scout",
    )

    (outcome,) = ScriptedPatrolBrain().run(context)
    assert not outcome.ok
    for detail in ("signal 'ready'", "round_id='r2'", "received/expected=1/3", "role='scout'"):
        assert detail in outcome.detail


def test_auto_wait_tracks_sequence_per_signal_and_client():
    coordinator = SyncCoordinator()
    first = coordinator.emit("ready", round_id="r1")
    second = coordinator.emit("ready", round_id="r2")
    wait = {"op": "wait_signal", "name": "ready", "after_seq": "auto", "timeout_sec": 0}
    brain = ScriptedPatrolBrain()
    leader = brain.run(
        make_context([dict(wait, round_id="r1"), wait, wait], coordinator=coordinator)
    )
    scout = brain.run(make_context([wait], coordinator=coordinator, role="scout"))

    assert [outcome.data["seq"] for outcome in leader[:2]] == [first.seq, second.seq]
    assert not leader[2].ok
    assert "received/expected=0/1" in leader[2].detail
    assert scout[0].ok and scout[0].data["seq"] == second.seq


def test_signal_and_last_result_templates_support_list_indices():
    coordinator = SyncCoordinator()
    coordinator.emit("party", {"members": [{"name": "Ada"}, "Lin"], "rounds": ["r1"]})
    assert coordinator.resolve_templates("{signals.party.members.0}") == {"name": "Ada"}
    missing = "{signals.party.members.9.name}"
    assert coordinator.resolve_templates(missing) == missing
    context = make_context(
        [
            {"op": "wait_signal", "name": "party", "timeout_sec": 0},
            {
                "op": "signal",
                "name": "ready",
                "round_id": "{last_result.payload.rounds.0}",
                "payload": {
                    "member": "{signals.party.members.0}",
                    "label": "Hi {signals.party.members.0.name}",
                },
                "from_last_data": {"second": "payload.members.1"},
            },
            {
                "op": "wait_signal",
                "name": "ready",
                "round_id": "{signals.party.rounds.0}",
                "consume": True,
                "timeout_sec": 0,
            },
        ],
        coordinator=coordinator,
    )

    received, sent, matched = ScriptedPatrolBrain().run(context)
    assert received.ok and sent.ok and matched.ok
    assert sent.data["round_id"] == "r1"
    assert matched.data["seq"] == sent.data["seq"]
    assert matched.data["payload"] == {"member": {"name": "Ada"}, "label": "Hi Ada", "second": "Lin"}
    assert coordinator.received_count("ready", round_id="r1") == 0


def test_click_element_filters_by_role_for_duplicate_text():
    context = make_context([{"op": "click_element", "text": "Start", "role": "button"}])
    shared = dict(name="", text="Start", visible=True, enabled=True, children=[])
    context.adapter.dump_ui.return_value = [
        SimpleNamespace(id="caption", role="label", **shared),
        SimpleNamespace(id="submit", role="button", **shared),
    ]

    (outcome,) = ScriptedPatrolBrain().run(context)
    assert outcome.ok
    context.adapter.invoke_action.assert_called_once_with("click", {"target_id": "submit"})


def test_assert_no_errors_normalizes_severity():
    context = make_context([{"op": "assert_no_errors", "max_severity": " p1 "}])
    context.blackbox.findings.side_effect = [
        [SimpleNamespace(severity=Severity.P2, title="minor")],
        [SimpleNamespace(severity=Severity.P1, title="major")],
    ]
    brain = ScriptedPatrolBrain()

    (passed,) = brain.run(context)
    (failed,) = brain.run(context)
    assert passed.ok
    assert not failed.ok
    assert "at P1 or higher: major" in failed.detail


def test_continue_on_error_marks_soft_failure_and_runs_following_step():
    context = make_context(
        [
            {"op": "assert_scene", "scene": "lobby", "continue_on_error": True},
            {"op": "invoke", "action": "continue"},
        ]
    )
    context.adapter.get_state.return_value = SimpleNamespace(scene="title")

    soft, clean = ScriptedPatrolBrain().run(context)
    assert soft.ok and clean.ok
    assert soft.data["continued_on_error"] is True
    assert soft.data["soft_failed"] is True
    assert getattr(soft, "meta", soft.data)["soft_failed"] is True
    if hasattr(soft, "soft_failed"):
        assert soft.soft_failed is True
    assert soft.detail.startswith("Soft failure:")
    assert "soft_failed" not in clean.data
    context.adapter.invoke_action.assert_called_once_with("continue", {})
