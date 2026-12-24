"""Tests for 05_positioning/06_seasonality.

Synthetic series where the effect is planted, then the real daily bars where — honestly —
nothing survives.
"""

import json
import math
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "06_seasonality"))

from records import SEASONAL_STATE, validate  # noqa: E402
from seasonality import (  # noqa: E402
    BELOW_COST,
    IN_SAMPLE,
    INSIGNIFICANT,
    PERSISTENT,
    SeasonalitySpec,
    bucket_of,
    bucket_stats,
    daily_returns,
    seasonality_state,
    two_sided_p,
    walk_forward,
    z_score,
)

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def bars_from_returns(returns, start=date(2024, 1, 1), level=100.0):
    bars = [{"time": start.isoformat() + "T00:00:00Z", "close": level}]
    for offset, change in enumerate(returns, start=1):
        level *= math.exp(change)
        bars.append(
            {"time": (start + timedelta(days=offset)).isoformat() + "T00:00:00Z", "close": level}
        )
    return bars


def weekday_effect(days=420, effect=0.003, noise=0.0005):
    """Wednesday par planted effect, baqi din chhoti alternating noise."""
    returns = []
    for offset in range(days):
        day = date(2024, 1, 1) + timedelta(days=offset + 1)
        wiggle = noise if offset % 2 == 0 else -noise
        returns.append(effect + wiggle if day.weekday() == 2 else wiggle)
    return returns


class TestReturns(unittest.TestCase):
    def test_log_return_of_a_doubling_is_log_two(self):
        bars = [
            {"time": "2024-01-01T00:00:00Z", "close": 100.0},
            {"time": "2024-01-02T00:00:00Z", "close": 200.0},
        ]
        self.assertAlmostEqual(daily_returns(bars)[0][1], math.log(2.0), places=9)

    def test_bars_without_close_are_skipped(self):
        bars = [
            {"time": "2024-01-01T00:00:00Z", "close": 100.0},
            {"time": "2024-01-02T00:00:00Z"},
            {"time": "2024-01-03T00:00:00Z", "close": 110.0},
        ]
        self.assertEqual(len(daily_returns(bars)), 1)


class TestBuckets(unittest.TestCase):
    def test_weekday_bucket_is_the_day_name(self):
        self.assertEqual(bucket_of("2026-12-19", "weekday"), "Sat")

    def test_month_and_quarter_buckets(self):
        self.assertEqual(bucket_of("2026-12-19", "month"), "M12")
        self.assertEqual(bucket_of("2026-12-19", "quarter"), "Q4")

    def test_month_end_bucket_splits_the_tail(self):
        self.assertEqual(bucket_of("2026-12-30", "month_end"), "last_3_days")
        self.assertEqual(bucket_of("2026-12-10", "month_end"), "rest")

    def test_an_unknown_family_gives_no_bucket(self):
        self.assertIsNone(bucket_of("2026-12-19", "session"))


class TestStatistics(unittest.TestCase):
    def test_z_of_a_constant_series_is_undefined(self):
        self.assertIsNone(z_score([0.001, 0.001, 0.001]))

    def test_p_value_of_zero_z_is_one(self):
        self.assertAlmostEqual(two_sided_p(0.0), 1.0, places=6)

    def test_a_large_z_has_a_tiny_p(self):
        self.assertLess(two_sided_p(4.0), 0.001)


class TestDetection(unittest.TestCase):
    def test_a_planted_weekday_effect_is_found_and_survives_the_filters(self):
        state = seasonality_state("EURUSD", bars_from_returns(weekday_effect()), AS_OF)
        edges = [edge for edge in state["edges_found"] if edge["bucket"] == "Wed"]
        self.assertEqual(len(edges), 1)
        self.assertGreater(edges[0]["mean_bp"], 20)

    def test_pure_noise_produces_no_edge(self):
        returns = [0.0005 if index % 2 == 0 else -0.0005 for index in range(420)]
        state = seasonality_state("EURUSD", bars_from_returns(returns), AS_OF)
        self.assertEqual(state["edges_found"], [])

    def test_the_threshold_is_corrected_for_the_number_of_tests(self):
        state = seasonality_state("EURUSD", bars_from_returns(weekday_effect()), AS_OF)
        self.assertAlmostEqual(
            state["corrected_threshold"], round(0.05 / state["tests"], 6), places=6
        )

    def test_every_bucket_gets_a_verdict(self):
        state = seasonality_state("EURUSD", bars_from_returns(weekday_effect()), AS_OF)
        for row in state["patterns"]:
            self.assertIn(row["verdict"], (PERSISTENT, IN_SAMPLE, INSIGNIFICANT, BELOW_COST))

    def test_a_small_effect_below_cost_is_not_an_edge(self):
        state = seasonality_state(
            "EURUSD", bars_from_returns(weekday_effect(effect=0.00001)), AS_OF
        )
        self.assertEqual(state["edges_found"], [])

    def test_short_history_is_reported_not_tested(self):
        state = seasonality_state("EURUSD", bars_from_returns([0.001] * 20), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("returns", state["reason"])


class TestWalkForward(unittest.TestCase):
    def test_a_series_that_only_works_in_the_first_half_is_flagged(self):
        returns = [("2024-01-02", 0.01)] * 10 + [("2024-06-03", -0.01)] * 10
        halves = walk_forward({"Tue": {}}, returns, "weekday", SeasonalitySpec())
        self.assertFalse(halves["Tue"]["same_sign"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(name):
            document = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
            return document["bars"]

        cls.eurusd = seasonality_state("EURUSD", bars("mt5_eurusd_d1_long"), AS_OF)
        cls.gold = seasonality_state("XAUUSD", bars("mt5_xauusd_d1"), AS_OF)

    def test_both_instruments_have_enough_history_to_test(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertGreater(state["observations"], 1000)

    def test_no_calendar_edge_survives_the_filters_on_this_capture(self):
        self.assertEqual(self.eurusd["edges_found"], [])
        self.assertEqual(self.gold["edges_found"], [])

    def test_the_best_looking_pattern_is_still_reported_with_its_p_value(self):
        gold_patterns = sorted(
            [row for row in self.gold["patterns"] if row["p"] is not None],
            key=lambda row: row["p"],
        )
        best = gold_patterns[0]
        self.assertLess(best["p"], 0.2)
        self.assertNotEqual(best["verdict"], PERSISTENT)

    def test_the_record_explains_why_nothing_was_accepted(self):
        self.assertIn("Bonferroni", self.eurusd["limits"]["multiple_testing"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.eurusd, schema=SEASONAL_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
