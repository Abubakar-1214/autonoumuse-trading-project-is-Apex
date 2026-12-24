"""Layer 01 — entitlement and cost governance tests.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Every test here is about refusal. A gate that allows by default is not a gate,
so the assertions check that unknown sources, unknown consumers, unknown uses,
expired grants and prohibited redistribution all come back denied — with a
reason a reviewer can act on.
"""

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "10_entitlement_cost"))

import apexpath

apexpath.bootstrap(ROOT)

from entitlement import (
    EntitlementRegistry,
    expiry_report,
    ledger_line,
    parse_simple_yaml,
    retention_candidates,
    spend_summary,
)

ENTITLEMENTS = """
# comment line
fred:
  granted: 2026-12-12
  expires: null            # public domain
  seats: null
  status: active

tradingview:
  granted: 2026-12-12
  expires: 2027-12-12      # annual
  seats: 1
  status: active

lapsed:
  granted: 2025-01-01
  expires: 2026-01-01
  seats: 1
  status: active

paused:
  granted: 2026-01-01
  expires: null
  seats: 1
  status: suspended

ccby:
  granted: 2026-01-01
  expires: null
  seats: null
  status: active
"""

CONSUMERS = {
    "research_engine": {
        "permitted_uses": ["internal_research", "model_training"],
        "can_redistribute": False,
    },
    "public_dashboard": {
        "permitted_uses": ["redistribution"],
        "can_redistribute": True,
    },
}

SOURCES = {
    "fred": {
        "source_id": "fred",
        "licence": "public_domain",
        "permitted_use": "internal_research",
        "redistribution": "prohibited",
    },
    "tradingview": {
        "source_id": "tradingview",
        "licence": "proprietary",
        "permitted_use": "internal_research",
        "redistribution": "prohibited",
    },
    "lapsed": {
        "source_id": "lapsed",
        "licence": "proprietary",
        "permitted_use": "internal_research",
        "redistribution": "prohibited",
    },
    "paused": {
        "source_id": "paused",
        "licence": "proprietary",
        "permitted_use": "internal_research",
        "redistribution": "prohibited",
    },
    "ccby": {
        "source_id": "ccby",
        "licence": "cc_by",
        "permitted_use": "redistribution",
        "redistribution": "allowed_with_attribution",
    },
}

TODAY = date(2026, 12, 13)


def registry():
    return EntitlementRegistry.load(ENTITLEMENTS, SOURCES, CONSUMERS)


class TestConfigParser(unittest.TestCase):
    def test_two_level_mapping(self):
        doc = parse_simple_yaml(ENTITLEMENTS)
        self.assertEqual(doc["fred"]["status"], "active")
        self.assertIsNone(doc["fred"]["expires"])
        self.assertEqual(doc["tradingview"]["seats"], 1)

    def test_inline_list(self):
        doc = parse_simple_yaml("a:\n  uses: [x, y, z]\n")
        self.assertEqual(doc["a"]["uses"], ["x", "y", "z"])

    def test_booleans(self):
        doc = parse_simple_yaml("a:\n  flag: true\n  other: false\n")
        self.assertIs(doc["a"]["flag"], True)
        self.assertIs(doc["a"]["other"], False)

    def test_comments_are_stripped_not_parsed(self):
        doc = parse_simple_yaml("a:\n  expires: null   # trailing note\n")
        self.assertIsNone(doc["a"]["expires"])


class TestDefaultDeny(unittest.TestCase):
    def test_unknown_source_is_denied(self):
        decision = registry().check("mystery", "research_engine", "internal_research", TODAY)
        self.assertFalse(decision.allowed)
        self.assertIn("unknown source", decision.reasons[0])

    def test_unknown_consumer_is_denied(self):
        decision = registry().check("fred", "stranger", "internal_research", TODAY)
        self.assertFalse(decision.allowed)
        self.assertIn("unknown consumer", decision.reasons[0])

    def test_use_the_consumer_never_asked_for_is_denied(self):
        decision = registry().check("fred", "research_engine", "redistribution", TODAY)
        self.assertFalse(decision.allowed)

    def test_granted_source_without_a_source_record_is_denied(self):
        entries = "ghost:\n  status: active\n  expires: null\n  granted: 2026-01-01\n  seats: 1\n"
        reg = EntitlementRegistry.load(entries, SOURCES, CONSUMERS)
        decision = reg.check("ghost", "research_engine", "internal_research", TODAY)
        self.assertFalse(decision.allowed)


class TestGrantState(unittest.TestCase):
    def test_active_grant_allows_the_permitted_use(self):
        decision = registry().check("fred", "research_engine", "internal_research", TODAY)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reasons, [])

    def test_expired_grant_is_denied_with_the_date(self):
        decision = registry().check("lapsed", "research_engine", "internal_research", TODAY)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("expired on 2026-01-01" in r for r in decision.reasons))

    def test_suspended_grant_is_denied_with_the_status(self):
        decision = registry().check("paused", "research_engine", "internal_research", TODAY)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("suspended" in r for r in decision.reasons))

    def test_use_outside_the_source_licence_is_denied(self):
        decision = registry().check("fred", "research_engine", "model_training", TODAY)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("permits 'internal_research' only" in r for r in decision.reasons))


class TestRedistribution(unittest.TestCase):
    def test_prohibited_source_cannot_be_redistributed(self):
        decision = registry().check("fred", "public_dashboard", "redistribution", TODAY)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("prohibited" in r for r in decision.reasons))

    def test_attribution_source_reaches_a_redistribution_point(self):
        decision = registry().check("ccby", "public_dashboard", "redistribution", TODAY)
        self.assertTrue(decision.allowed, decision.reasons)

    def test_non_redistribution_consumer_is_refused_even_when_the_source_allows(self):
        decision = registry().check("ccby", "research_engine", "redistribution", TODAY)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("not a redistribution point" in r for r in decision.reasons))


class TestMatrixAndExpiry(unittest.TestCase):
    def test_matrix_covers_every_grant_and_consumer_use(self):
        rows = registry().access_matrix(today=TODAY)
        self.assertEqual(len(rows), len(registry().grants) * 3)
        self.assertTrue(all("decision" in row for row in rows))

    def test_expiring_soon_finds_a_grant_inside_the_window(self):
        alerts = registry().expiring_soon(date(2027, 12, 5), within_days=14)
        self.assertTrue(any(a["source_id"] == "tradingview" for a in alerts))

    def test_expired_grant_is_reported_as_expired(self):
        alerts = registry().expiring_soon(date(2027, 12, 20), within_days=14)
        tv = next(a for a in alerts if a["source_id"] == "tradingview")
        self.assertEqual(tv["severity"], "expired")

    def test_grant_without_expiry_is_never_alerted(self):
        alerts = registry().expiring_soon(TODAY)
        self.assertFalse(any(a["source_id"] == "fred" for a in alerts))

    def test_expiry_report_has_an_as_of(self):
        self.assertEqual(expiry_report(registry(), TODAY)["as_of"], TODAY.isoformat())


class TestRetention(unittest.TestCase):
    OBJECTS = [
        {"path": "a.json", "received_at": "2026-12-01T10:00:00Z"},
        {"path": "b.json", "received_at": "2026-12-12T10:00:00Z"},
    ]

    def test_no_limit_means_no_candidates(self):
        result = retention_candidates(self.OBJECTS, {"source_id": "x"}, TODAY)
        self.assertIsNone(result["retention_days"])
        self.assertEqual(result["candidates"], [])

    def test_limit_marks_only_the_old_objects(self):
        result = retention_candidates(
            self.OBJECTS, {"source_id": "x", "retention_days": 7}, TODAY
        )
        self.assertEqual([c["path"] for c in result["candidates"]], ["a.json"])


class TestSpend(unittest.TestCase):
    def test_no_invoice_data_is_stated_not_guessed(self):
        summary = spend_summary([])
        self.assertFalse(summary["data_available"])
        self.assertEqual(summary["total"], 0)

    def test_totals_and_variance(self):
        summary = spend_summary(
            [{"vendor": "tv", "amount": 100}, {"vendor": "tv", "amount": 50}], budget=200
        )
        self.assertEqual(summary["total"], 150)
        self.assertEqual(summary["by_vendor"]["tv"], 150)
        self.assertEqual(summary["variance"], 50)
        self.assertFalse(summary["over_budget"])

    def test_over_budget_is_flagged(self):
        summary = spend_summary([{"vendor": "tv", "amount": 300}], budget=200)
        self.assertTrue(summary["over_budget"])


class TestLedger(unittest.TestCase):
    def test_ledger_line_records_the_reasons(self):
        decision = registry().check("fred", "public_dashboard", "redistribution", TODAY)
        line = ledger_line(decision)
        self.assertFalse(line["allowed"])
        self.assertEqual(line["source_id"], "fred")
        self.assertTrue(line["reasons"])
        self.assertIn("at", line)


if __name__ == "__main__":
    unittest.main()
