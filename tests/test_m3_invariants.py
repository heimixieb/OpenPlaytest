import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from openplaytest.config import InvariantRule, SentinelConfig, load_config, tomllib
from openplaytest.core.sentinels import SentinelEngine
from openplaytest.types import FindingCategory, GameStateSnapshot, Severity


@pytest.mark.parametrize(
    ("op", "expected_statuses"),
    [
        ("gt", ("violated", "violated", "passed")),
        ("gte", ("violated", "passed", "passed")),
        ("lt", ("passed", "violated", "violated")),
        ("lte", ("passed", "passed", "violated")),
        ("eq", ("violated", "passed", "violated")),
        ("ne", ("passed", "violated", "passed")),
        ("gte_field", ("violated", "passed", "passed")),
        ("lte_field", ("passed", "passed", "violated")),
        ("unchanged_across_relogin", ("violated", "passed", "violated")),
    ],
)
@pytest.mark.parametrize("actual", [9, 10, 11], ids=["below", "equal", "above"])
def test_invariant_operator_boundaries(op, expected_statuses, actual):
    name = "Value invariant"
    operand = {"other_field": "extra.limit"} if op.endswith("_field") else {"value": 10}
    if op == "unchanged_across_relogin":
        operand = {}
    rule = InvariantRule(name, "extra.value", op, **operand)
    engine = SentinelEngine(SentinelConfig(invariants=[rule]))
    snapshot = GameStateSnapshot(ts=2, extra={"value": actual, "limit": 10})
    if op == "unchanged_across_relogin":
        engine.capture_relogin_baseline(GameStateSnapshot(ts=1, extra={"value": 10}))
        findings = engine.verify_relogin_invariants(snapshot)
    else:
        findings = engine.observe(state=snapshot)

    status = expected_statuses[actual - 9]
    telemetry = engine.telemetry_summary()
    assert telemetry["invariant_rule_status"] == {name: status}
    assert telemetry["unevaluable_rules"] == {}
    if status == "violated":
        finding, = findings
        assert finding.category == FindingCategory.INVARIANT_VIOLATION
        assert finding.title == f"Invariant violated: {name}"
        assert "extra.value" in finding.sample_message
    else:
        assert findings == []


class TestInvariantSentinel(unittest.TestCase):
    @unittest.skipIf(tomllib is None, "TOML loading requires Python 3.11+")
    def test_load_toml_invariant_rules(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "playtest.toml"
            path.write_text(
                """
[[sentinels.invariants]]
name = "Nonnegative gold"
field = "extra.gold"
op = "gte"
value = 0

[[sentinels.invariants]]
name = "HP cap"
field = "extra.hp"
op = "lte_field"
other_field = "extra.max_hp"
severity = "P2"
""",
                encoding="utf-8",
            )
            config = load_config(path)

        findings = SentinelEngine(config.sentinels).observe(
            state=GameStateSnapshot(ts=1.0, extra={"gold": -1, "hp": 101, "max_hp": 100})
        )
        self.assertEqual(
            [(finding.title, finding.severity) for finding in findings],
            [
                ("Invariant violated: Nonnegative gold", Severity.P1),
                ("Invariant violated: HP cap", Severity.P2),
            ],
        )

    def test_gold_violation_is_deduplicated_per_rule(self):
        rule = InvariantRule("Nonnegative gold", "extra.gold", "gte", value=0)
        engine = SentinelEngine(SentinelConfig(invariants=[rule]))

        finding, = engine.observe(state=GameStateSnapshot(ts=1.0, extra={"gold": -3}))
        self.assertEqual(finding.category, FindingCategory.INVARIANT_VIOLATION)
        self.assertEqual(finding.source, "sentinel")
        self.assertEqual(finding.first_seen_ts, 1.0)
        self.assertIn("extra.gold=-3", finding.sample_message)
        self.assertEqual(
            engine.observe(state=GameStateSnapshot(ts=2.0, extra={"gold": -5})), []
        )

    def test_comparison_uses_both_fields_from_snapshot(self):
        rule = InvariantRule("HP cap", "extra.hp", "lte_field", other_field="extra.max_hp")
        engine = SentinelEngine(SentinelConfig(invariants=[rule]))

        self.assertEqual(
            engine.observe(state=GameStateSnapshot(ts=1.0, extra={"hp": 100, "max_hp": 100})),
            [],
        )
        finding, = engine.observe(
            state=GameStateSnapshot(ts=2.0, extra={"hp": 100, "max_hp": 90})
        )
        self.assertIn("extra.hp=100", finding.sample_message)
        self.assertIn("extra.max_hp=90", finding.sample_message)

    def test_relogin_detects_gold_rollback_and_in_place_inventory_loss(self):
        rules = [
            InvariantRule("Gold persisted", "extra.gold", "unchanged_across_relogin"),
            InvariantRule("Inventory persisted", "extra.inventory", "unchanged_across_relogin"),
        ]
        engine = SentinelEngine(SentinelConfig(invariants=rules))
        extra = {"gold": 100, "inventory": [{"id": "potion", "count": 3}]}
        engine.capture_relogin_baseline(GameStateSnapshot(ts=1.0, extra=extra))
        extra["gold"] = 80
        extra["inventory"].clear()
        after = GameStateSnapshot(ts=2.0, extra=extra)

        self.assertEqual(engine.observe(state=after), [])
        self.assertEqual(engine.verify_relogin_invariants(None), [])
        findings = engine.verify_relogin_invariants(after)
        self.assertEqual(
            [finding.title for finding in findings],
            ["Invariant violated: Gold persisted", "Invariant violated: Inventory persisted"],
        )
        self.assertIn("100", findings[0].sample_message)
        self.assertIn("80", findings[0].sample_message)
        self.assertIn("potion", findings[1].sample_message)
        self.assertEqual(engine.verify_relogin_invariants(after), [])

    def test_missing_fields_are_safe(self):
        rules = [
            InvariantRule("Unknown root", "unknown", "eq", value=1),
            InvariantRule("Nested index", "extra.inventory.3.count", "gte", value=1),
            InvariantRule("HP cap", "extra.hp", "lte_field", other_field="extra.max_hp"),
            InvariantRule("Gold persisted", "extra.gold", "unchanged_across_relogin"),
        ]
        engine = SentinelEngine(SentinelConfig(invariants=rules))
        partial = GameStateSnapshot(ts=1.0, extra={"hp": 10, "inventory": []})

        self.assertEqual(engine.observe(state=partial), [])
        engine.capture_relogin_baseline(partial)
        self.assertEqual(engine.verify_relogin_invariants(partial), [])
        telemetry = engine.telemetry_summary()
        self.assertEqual(telemetry["invariant_rule_status"], {
            rule.name: "unevaluable" for rule in rules
        })
        self.assertEqual(telemetry["unevaluable_rules"], {
            "Unknown root": "Missing field: unknown",
            "Nested index": "Missing field: extra.inventory.3.count",
            "HP cap": "Missing comparison field: extra.max_hp",
            "Gold persisted": "Missing baseline field: extra.gold",
        })

        relogin = SentinelEngine(SentinelConfig(invariants=[rules[-1]]))
        relogin.capture_relogin_baseline(GameStateSnapshot(ts=2.0, extra={"gold": 10}))
        self.assertEqual(relogin.verify_relogin_invariants(partial), [])
        telemetry = relogin.telemetry_summary()
        self.assertEqual(telemetry["invariant_rule_status"], {"Gold persisted": "unevaluable"})
        self.assertEqual(telemetry["unevaluable_rules"], {
            "Gold persisted": "Missing relogin field: extra.gold",
        })

    def test_clean_snapshot_and_relogin_produce_no_findings(self):
        rules = [
            InvariantRule("Gold", "extra.gold", "gte", value=0),
            InvariantRule("Inventory count", "extra.inventory.0.count", "gt", value=0),
            InvariantRule("HP cap", "extra.hp", "lte_field", other_field="extra.max_hp"),
            InvariantRule("HP floor", "extra.hp", "gte_field", other_field="extra.min_hp"),
            InvariantRule("Scene", "scene", "eq", value="town"),
            InvariantRule("FPS", "fps", "ne", value=0),
            InvariantRule("Memory", "memory_mb", "lt", value=512),
            InvariantRule("Panel count marker", "active_panels", "eq", value=["inventory"]),
            InvariantRule("Max HP", "extra.max_hp", "lte", value=100),
            InvariantRule("Inventory persisted", "extra.inventory", "unchanged_across_relogin"),
        ]
        engine = SentinelEngine(SentinelConfig(invariants=rules))
        state = GameStateSnapshot(
            ts=1.0,
            scene="town",
            fps=60,
            memory_mb=256,
            active_panels=["inventory"],
            extra={
                "gold": 0, "hp": 100, "max_hp": 100, "min_hp": 0,
                "inventory": [{"id": "potion", "count": 3}],
            },
        )

        self.assertEqual(engine.observe(state=state), [])
        engine.capture_relogin_baseline(state)
        self.assertEqual(engine.verify_relogin_invariants(state), [])
