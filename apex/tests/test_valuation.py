"""Layer 03 — valuation tests: two models, and the horizon that keeps them honest.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The tests that matter here are the ones that keep a 16% valuation gap from being
mistaken for a trade: the horizon is fixed at one to three years, `is_stale` is
true when the valuation month is old, and a model that disagrees is reported rather
than averaged away.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from records import VALUATION_RANGE, validate  # noqa: E402
from valuation import (  # noqa: E402
    CHEAP,
    FAIR,
    LONG_RUN_MEAN,
    RELATIVE_PPP,
    RICH,
    UNAVAILABLE,
    ValuationSpec,
    align,
    long_run_mean,
    parse_periods,
    relative_ppp,
    run,
    verdict,
)

FIXTURES = ROOT / "tests" / "fixtures"
AS_OF = "2026-12-19"


def months(values, start_year=2016, start_month=1):
    rows = []
    year, month = start_year, start_month
    for value in values:
        rows.append((f"{year}-{month:02d}", value))
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return rows


class TestParsing(unittest.TestCase):
    def test_period_and_value_come_from_the_last_two_columns(self):
        text = "KEY,A,B,TIME_PERIOD,OBS_VALUE \nX,A,B,2025-01,100.5 \n"
        self.assertEqual(parse_periods(text), [("2025-01", 100.5)])

    def test_alignment_keeps_only_common_months(self):
        aligned = align(
            months([1.1, 1.2], 2025, 1),
            months([100.0, 101.0], 2025, 1),
            months([200.0], 2025, 1),
        )
        self.assertEqual([row[0] for row in aligned], ["2025-01"])


class TestRelativePpp(unittest.TestCase):
    def test_a_rate_that_kept_up_with_prices_has_no_gap(self):
        # Domestic prices doubled, foreign prices stayed flat: fair EURUSD doubles.
        fx = months([1.0] * 13, 2025, 1)
        domestic = months([100.0] * 12 + [200.0], 2025, 1)
        foreign = months([100.0] * 13, 2025, 1)
        spec = ValuationSpec(base_period="2025-01")
        model = relative_ppp(align(fx, domestic, foreign), spec)
        self.assertTrue(model["available"])
        self.assertAlmostEqual(model["implied_fair_value"], 2.0, places=4)
        self.assertAlmostEqual(model["gap_pct"], -50.0, places=2)

    def test_a_rate_above_its_price_path_is_rich(self):
        fx = months([1.0] * 12 + [1.2], 2025, 1)
        flat = months([100.0] * 13, 2025, 1)
        model = relative_ppp(align(fx, flat, flat), ValuationSpec(base_period="2025-01"))
        self.assertGreater(model["gap_pct"], 0)

    def test_no_overlap_is_unavailable_not_fair(self):
        model = relative_ppp([], ValuationSpec())
        self.assertFalse(model["available"])
        self.assertEqual(model["reason"], "no overlapping months")


class TestLongRunMean(unittest.TestCase):
    def test_above_the_mean_reads_positive(self):
        fx = months([1.0] * 11 + [1.5], 2025, 1)
        flat = months([100.0] * 12, 2025, 1)
        model = long_run_mean(align(fx, flat, flat), ValuationSpec())
        self.assertGreater(model["gap_pct"], 0)
        self.assertGreater(model["z_score"], 1.0)

    def test_short_history_is_unavailable(self):
        model = long_run_mean([("2025-01", 1.0, 1.0, 1.0)], ValuationSpec())
        self.assertFalse(model["available"])


class TestVerdict(unittest.TestCase):
    def test_a_large_gap_is_rich(self):
        result = verdict([{"available": True, "gap_pct": 8.0}], ValuationSpec())
        self.assertEqual(result["status"], RICH)

    def test_a_large_negative_gap_is_cheap(self):
        result = verdict([{"available": True, "gap_pct": -8.0}], ValuationSpec())
        self.assertEqual(result["status"], CHEAP)

    def test_a_small_gap_is_fair(self):
        result = verdict([{"available": True, "gap_pct": 1.0}], ValuationSpec())
        self.assertEqual(result["status"], FAIR)

    def test_disagreement_is_reported_not_averaged_into_agreement(self):
        result = verdict(
            [{"available": True, "gap_pct": 10.0}, {"available": True, "gap_pct": -10.0}],
            ValuationSpec(),
        )
        self.assertFalse(result["models_agree"])
        self.assertEqual(result["gap_range_pct"], [-10.0, 10.0])

    def test_no_models_is_unavailable(self):
        self.assertEqual(verdict([{"available": False}], ValuationSpec())["status"], UNAVAILABLE)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json

        us = json.loads((FIXTURES / "fred_cpi.json").read_text(encoding="utf-8"))
        cls.us_levels = sorted(
            (str(o["date"])[:7], float(o["value"]))
            for o in us["observations"]
            if o.get("value") not in (None, "")
        )
        cls.report = run(
            "EURUSD",
            parse_periods((FIXTURES / "ecb_eurusd_monthly.csv").read_text(encoding="utf-8")),
            parse_periods((FIXTURES / "ecb_hicp_index.csv").read_text(encoding="utf-8")),
            cls.us_levels,
            AS_OF,
        )

    def test_a_decade_of_overlapping_months(self):
        self.assertGreaterEqual(self.report["months"], 100)
        self.assertEqual(self.report["first_month"][:4], "2016")

    def test_both_models_answered(self):
        self.assertTrue(self.report["models"][RELATIVE_PPP]["available"])
        self.assertTrue(self.report["models"][LONG_RUN_MEAN]["available"])

    def test_the_real_verdict_is_rich_and_both_models_agree(self):
        self.assertEqual(self.report["verdict"]["status"], RICH)
        self.assertTrue(self.report["verdict"]["models_agree"])

    def test_the_two_models_disagree_on_size_which_is_the_point(self):
        ppp = self.report["models"][RELATIVE_PPP]["gap_pct"]
        mean = self.report["models"][LONG_RUN_MEAN]["gap_pct"]
        self.assertGreater(abs(ppp), abs(mean))
        self.assertGreater(abs(ppp - mean), 5.0)

    def test_the_horizon_is_attached_and_entry_is_refused(self):
        self.assertEqual(self.report["horizon_years"], [1, 3])
        self.assertTrue(self.report["not_an_entry_signal"])

    def test_a_stale_valuation_month_says_so(self):
        self.assertTrue(self.report["is_stale"])
        self.assertIn("days old", self.report["note"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.report, schema=VALUATION_RANGE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
