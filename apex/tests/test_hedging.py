"""Tests for 05_positioning/03_corporate_hedging."""

import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "03_corporate_hedging"))

from hedging import (  # noqa: E402
    STALE,
    USABLE,
    HedgingSpec,
    calendar_month,
    hedging_state,
    hedging_windows,
    parse_bop,
    seasonal_profile,
    staleness_days,
)
from records import HEDGING_STATE, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"

CSV = (
    "KEY,FREQ,ADJUSTMENT,TIME_PERIOD,OBS_VALUE \n"
    "BPS.M.N.I9.T.B.GS, M,N,2024-01,1000.0 \n"
    "BPS.M.N.I9.T.B.GS, M,N,2024-02,2000.0 \n"
)


class TestParsing(unittest.TestCase):
    def test_rows_are_read_without_the_header(self):
        self.assertEqual(parse_bop(CSV), [("2024-01", 1000.0), ("2024-02", 2000.0)])

    def test_empty_text_has_no_rows(self):
        self.assertEqual(parse_bop(""), [])

    def test_the_calendar_month_is_parsed(self):
        self.assertEqual(calendar_month("2024-07"), 7)
        self.assertIsNone(calendar_month("bad"))


class TestProfile(unittest.TestCase):
    def test_the_same_calendar_month_is_pooled_across_years(self):
        rows = [("2023-06", 100.0), ("2024-06", 300.0), ("2024-07", 10.0)]
        profile = {row["month"]: row for row in seasonal_profile(rows)}
        self.assertEqual(profile[6]["observations"], 2)
        self.assertAlmostEqual(profile[6]["mean_eur_mn"], 200.0)


class TestWindows(unittest.TestCase):
    def test_the_largest_months_become_windows(self):
        profile = [
            {"month": month, "observations": 3, "mean_eur_mn": value, "stdev_eur_mn": 1.0}
            for month, value in [(1, 10.0), (2, 500.0), (3, 20.0), (4, 800.0)]
        ]
        windows = hedging_windows(profile, HedgingSpec(window_fraction=0.5))
        self.assertEqual(sorted(row["month"] for row in windows), [2, 4])

    def test_no_profile_means_no_windows(self):
        self.assertEqual(hedging_windows([], HedgingSpec()), [])


class TestStaleness(unittest.TestCase):
    def test_the_gap_is_measured_from_the_last_month(self):
        self.assertEqual(staleness_days("2026-11", "2026-12-20"), 49)

    def test_a_bad_period_gives_no_gap(self):
        self.assertIsNone(staleness_days("bad", AS_OF))


class TestState(unittest.TestCase):
    def test_no_rows_is_unavailable(self):
        self.assertFalse(hedging_state(AS_OF, [])["available"])

    def test_one_year_is_not_enough_for_a_seasonal_profile(self):
        rows = [("2024-01", 1.0), ("2024-06", 2.0)]
        state = hedging_state(AS_OF, rows)
        self.assertFalse(state["available"])
        self.assertIn("year", state["reason"])

    def test_a_fresh_capture_is_usable(self):
        rows = [(f"2025-{month:02d}", 100.0 + month) for month in range(1, 13)]
        rows += [(f"2026-{month:02d}", 110.0 + month) for month in range(1, 13)]
        state = hedging_state("2026-12-20", rows)
        self.assertEqual(state["verdict"], USABLE)

    def test_direction_is_only_a_low_confidence_hypothesis(self):
        rows = [(f"2025-{month:02d}", 100.0) for month in range(1, 13)]
        rows += [(f"2026-{month:02d}", 200.0) for month in range(1, 13)]
        state = hedging_state("2026-12-20", rows)
        self.assertEqual(state["direction"]["confidence"], "low")
        self.assertIn("hedge ratios", state["direction"]["why_low"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = parse_bop((FIXTURES / "ecb_bop_gs.csv").read_text(encoding="utf-8"))
        cls.state = hedging_state(AS_OF, rows)

    def test_the_capture_is_parsed_into_a_full_profile(self):
        self.assertTrue(self.state["available"])
        self.assertEqual(len(self.state["profile"]), 12)
        self.assertGreaterEqual(self.state["years"], 2)

    def test_an_old_capture_is_flagged_rather_than_used(self):
        self.assertEqual(self.state["verdict"], STALE)
        self.assertGreater(self.state["staleness_days"], 90)

    def test_hedging_windows_are_published_with_their_observations(self):
        self.assertTrue(self.state["windows"])
        for window in self.state["windows"]:
            self.assertGreaterEqual(window["observations"], 2)

    def test_the_record_says_it_is_aggregate_only(self):
        self.assertIn("company-level", self.state["limits"]["aggregate_only"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=HEDGING_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
