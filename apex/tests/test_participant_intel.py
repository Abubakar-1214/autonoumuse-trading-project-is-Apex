"""Layer 02 — participant intelligence tests: the clock and the no-identity rule.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Two properties are load-bearing. The first is time: a COT report describes Tuesday
but only exists publicly on Friday, and a system that confuses those two is trading
stale positioning while believing it is current. The second is restraint: no record
may name a participant, and every inferred statement must carry the explanations it
cannot rule out.
"""

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from participants import (  # noqa: E402
    BALANCED,
    CROWDED_LONG,
    LEGACY,
    LIMITS,
    TFF,
    consistency,
    coverage,
    divergence,
    first_usable_utc,
    headline,
    parse_reports,
    run,
    summarise,
    trend_weeks,
    usable,
)
from records import PARTICIPANT_HYPOTHESIS, validate  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
GOLD = json.loads((FIXTURES / "cftc_cot_gold.json").read_text(encoding="utf-8"))
EURFX = json.loads((FIXTURES / "cftc_cot_eurfx.json").read_text(encoding="utf-8"))

UTC = timezone.utc
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


class TestClock(unittest.TestCase):
    def test_release_is_friday_afternoon_new_york_in_winter(self):
        self.assertEqual(first_usable_utc("2026-12-14"), "2026-12-17T20:30:00+00:00")

    def test_release_moves_with_daylight_saving(self):
        self.assertEqual(first_usable_utc("2026-06-16"), "2026-06-19T19:30:00+00:00")

    def test_a_record_is_not_usable_before_its_release(self):
        record = {"first_usable_utc": "2026-12-17T20:30:00+00:00"}
        before = usable(record, datetime(2026, 12, 17, 20, 29, tzinfo=UTC))
        after = usable(record, datetime(2026, 12, 17, 20, 31, tzinfo=UTC))
        self.assertFalse(before["usable"])
        self.assertTrue(after["usable"])

    def test_every_summary_carries_both_clocks(self):
        report = run("GOLD", GOLD, LEGACY, NOW)
        for summary in report["categories"].values():
            self.assertEqual(summary["provider_event_time"], summary["report_date"])
            self.assertIn("first_usable_utc", summary)
            self.assertTrue(summary["usable_now"])


class TestParsing(unittest.TestCase):
    def test_legacy_categories_are_computed_from_long_and_short(self):
        reports = parse_reports(GOLD, LEGACY)
        latest = reports[-1]
        self.assertEqual(latest["categories"]["non_commercial"]["net"], 216801 - 49088)
        self.assertEqual(latest["categories"]["commercial"]["net"], 49912 - 239305)
        self.assertAlmostEqual(latest["categories"]["non_commercial"]["net_pct_oi"], 45.971, places=3)

    def test_tff_categories_exist_for_euro_fx(self):
        reports = parse_reports(EURFX, TFF)
        self.assertEqual(
            sorted(reports[-1]["categories"]),
            ["asset_manager", "dealer", "leveraged_money", "non_reportable", "other_reportable"],
        )

    def test_reports_are_ordered_oldest_to_newest(self):
        dates = [r["report_date"] for r in parse_reports(GOLD, LEGACY)]
        self.assertEqual(dates, sorted(dates))

    def test_an_unknown_family_is_refused(self):
        with self.assertRaises(ValueError):
            parse_reports(GOLD, "made_up")


class TestPositioning(unittest.TestCase):
    def test_percentile_sits_between_zero_and_one(self):
        summary = summarise(parse_reports(GOLD, LEGACY), "non_commercial")
        self.assertGreaterEqual(summary["percentile"], 0.0)
        self.assertLessEqual(summary["percentile"], 1.0)

    def test_weekly_change_is_measured_against_the_previous_report(self):
        reports = parse_reports(GOLD, LEGACY)
        summary = summarise(reports, "non_commercial")
        expected = reports[-1]["categories"]["non_commercial"]["net"] - reports[-2]["categories"]["non_commercial"]["net"]
        self.assertEqual(summary["change"]["contracts"], expected)

    def test_consistency_and_trend_are_computed_from_history(self):
        reports = parse_reports(GOLD, LEGACY)
        self.assertGreaterEqual(consistency(reports, "commercial"), 0.5)
        self.assertIn(trend_weeks(reports, "commercial")["direction"], (-1, 0, 1))

    def test_speculators_and_hedgers_are_on_opposite_sides_of_gold(self):
        reports = parse_reports(GOLD, LEGACY)
        result = divergence(reports, "non_commercial", "commercial")
        self.assertTrue(result["opposed"])
        self.assertGreater(abs(result["gap_pct_oi"]), 90)


class TestHypotheses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = run("GOLD", GOLD, LEGACY, NOW)

    def test_hypotheses_separate_observation_from_inference(self):
        for hypothesis in self.report["hypotheses"]:
            self.assertIn("net", hypothesis["observed"])
            self.assertIn("statement", hypothesis["inferred"])
            self.assertNotEqual(
                hypothesis["observed"]["net_pct_oi"], hypothesis["inferred"]["statement"]
            )

    def test_no_hypothesis_names_a_participant(self):
        forbidden = ("bank", "goldman", "jpmorgan", "citadel", "hedge fund named")
        for hypothesis in self.report["hypotheses"]:
            text = json.dumps(hypothesis).lower()
            for word in forbidden:
                self.assertNotIn(word, text)

    def test_every_hypothesis_can_be_closed(self):
        for hypothesis in self.report["hypotheses"]:
            self.assertTrue(hypothesis["closes_if"])
            self.assertEqual(hypothesis["state"], "open")

    def test_every_hypothesis_lists_alternatives(self):
        for hypothesis in self.report["hypotheses"]:
            self.assertGreaterEqual(len(hypothesis["alternatives"]), 3)

    def test_confidence_never_claims_certainty(self):
        for hypothesis in self.report["hypotheses"]:
            self.assertLess(hypothesis["confidence"], 1.0)
            self.assertGreater(hypothesis["confidence"], 0.0)

    def test_hypotheses_satisfy_the_record_schema(self):
        for hypothesis in self.report["hypotheses"]:
            validate(dict(hypothesis, schema=PARTICIPANT_HYPOTHESIS, schema_version=1))


class TestHonesty(unittest.TestCase):
    def test_limits_travel_with_the_report(self):
        report = run("GOLD", GOLD, LEGACY, NOW)
        self.assertEqual(report["limits"], LIMITS)
        self.assertIn("spot", report["limits"]["scope"])

    def test_coverage_names_what_this_source_cannot_see(self):
        result = coverage(run("GOLD", GOLD, LEGACY, NOW))
        self.assertIn("central_banks", result["not_observable"])
        self.assertIn("retail_spot", result["not_observable"])
        self.assertIn("dealer", result["not_observable"]["missing_categories"])

    def test_headline_propagates_the_usable_time(self):
        report = run("GOLD", GOLD, LEGACY, NOW)
        self.assertIn("usable from", headline(report))


class TestRealCaptures(unittest.TestCase):
    def test_gold_capture_parses(self):
        report = run("GOLD", GOLD, LEGACY, NOW)
        self.assertEqual(report["reports"], 26)
        self.assertEqual(report["latest_report"], "2026-12-14")

    def test_euro_fx_capture_parses(self):
        report = run("EURO FX", EURFX, TFF, NOW)
        self.assertEqual(report["reports"], 17)
        self.assertGreaterEqual(len(report["hypotheses"]), 3)

    def test_gold_speculators_are_long_but_not_at_a_high_percentile(self):
        summary = run("GOLD", GOLD, LEGACY, NOW)["categories"]["non_commercial"]
        self.assertGreater(summary["net_pct_oi"], 40)
        self.assertNotEqual(summary["label"], CROWDED_LONG)

    def test_balanced_is_the_default_label(self):
        report = run("GOLD", GOLD, LEGACY, NOW)
        self.assertGreaterEqual(sum(1 for s in report["categories"].values() if s["label"] == BALANCED), 1)


if __name__ == "__main__":
    unittest.main()
