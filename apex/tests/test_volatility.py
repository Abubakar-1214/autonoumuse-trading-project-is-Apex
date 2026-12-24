"""Tests for 04_rates/06_volatility.

Synthetic series for the arithmetic, then the real MT5 daily captures.
"""

import json
import math
import statistics
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "06_volatility"))

from records import VOL_STATE, validate  # noqa: E402
from volatility import (  # noqa: E402
    CALM,
    CONTRACTING,
    EXPANDING,
    STRESSED,
    VolSpec,
    annualised,
    closes,
    detect_jumps,
    expansion,
    log_returns,
    regime,
    vol_state,
)

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def bars_from(changes, start=100.0, day_step=1):
    """Levels from percentage changes, shaped like MT5 bars."""
    rows = [{"time": f"2025-01-{1:02d}T00:00:00Z", "close": start}]
    level = start
    for index, change in enumerate(changes, start=1):
        level *= 1 + change / 100.0
        rows.append({"time": f"2025-{1 + (index // 28):02d}-{1 + (index % 28):02d}T00:00:00Z", "close": level})
    return rows


class TestReturns(unittest.TestCase):
    def test_closes_keep_dates_and_drop_missing(self):
        bars = [{"time": "2025-01-01T00:00:00Z", "close": 10.0}, {"time": "2025-01-02T00:00:00Z"}]
        self.assertEqual(closes(bars), [("2025-01-01", 10.0)])

    def test_log_return_of_a_fifty_percent_gain_is_log_one_point_five(self):
        rows = [("2025-01-01", 100.0), ("2025-01-02", 150.0)]
        self.assertAlmostEqual(log_returns(rows)[0][1], math.log(1.5), places=9)


class TestAnnualised(unittest.TestCase):
    def test_a_flat_series_has_zero_vol(self):
        self.assertEqual(annualised([0.0] * 10), 0.0)

    def test_annualisation_scales_by_root_trading_days(self):
        daily = [0.01, -0.01] * 6
        expected = statistics.stdev(daily) * math.sqrt(252) * 100.0
        self.assertAlmostEqual(annualised(daily), expected, places=2)

    def test_too_few_points_is_none(self):
        self.assertIsNone(annualised([0.01, 0.02]))


class TestRegime(unittest.TestCase):
    def test_a_top_decile_reading_is_stressed(self):
        history = [float(value) for value in range(1, 21)]
        self.assertEqual(regime(20.0, history), STRESSED)

    def test_a_bottom_reading_is_calm(self):
        history = [float(value) for value in range(1, 21)]
        self.assertEqual(regime(1.0, history), CALM)

    def test_nothing_to_compare_means_no_regime(self):
        self.assertIsNone(regime(10.0, []))


class TestExpansion(unittest.TestCase):
    def test_short_vol_above_long_by_quarter_is_expanding(self):
        self.assertEqual(expansion(12.0, 9.0)["label"], EXPANDING)

    def test_short_vol_well_under_long_is_contracting(self):
        self.assertEqual(expansion(6.0, 9.0)["label"], CONTRACTING)


class TestJumps(unittest.TestCase):
    def test_a_single_outlier_is_found_and_its_variance_share_reported(self):
        changes = [0.1, -0.1, 0.2, -0.2] * 40 + [4.0]
        result = detect_jumps(log_returns(closes(bars_from(changes))), VolSpec(local_window=21))
        self.assertEqual(result["count"], 1)
        self.assertGreater(result["share_of_variance"], 0.2)
        self.assertEqual(result["biggest"][0]["return_pct"], round((math.exp(math.log(1.04)) - 1) * 100, 3))

    def test_a_calm_series_produces_no_jumps(self):
        result = detect_jumps(log_returns(closes(bars_from([0.1, -0.1] * 60))), VolSpec(local_window=21))
        self.assertEqual(result["count"], 0)

    def test_the_test_is_local_so_one_outlier_does_not_hide_the_next(self):
        changes = [0.1, -0.1] * 30 + [5.0] + [0.1, -0.1] * 30 + [5.0]
        result = detect_jumps(log_returns(closes(bars_from(changes))), VolSpec(local_window=21))
        self.assertEqual(result["count"], 2)


class TestVolState(unittest.TestCase):
    def test_a_short_capture_is_reported_not_guessed(self):
        state = vol_state("EURUSD", bars_from([0.1, -0.1] * 5), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("returns", state["reason"])

    def test_implied_is_declared_unavailable_not_imputed(self):
        state = vol_state("EURUSD", bars_from([0.1, -0.1] * 80), AS_OF)
        self.assertFalse(state["implied"]["available"])
        self.assertIn("approved source", state["implied"]["reason"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(name):
            document = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
            return document["bars"]

        cls.eurusd = vol_state("EURUSD", bars("mt5_eurusd_d1_long"), AS_OF)
        cls.gold = vol_state("XAUUSD", bars("mt5_xauusd_d1"), AS_OF)

    def test_both_instruments_have_enough_history(self):
        self.assertTrue(self.eurusd["available"])
        self.assertTrue(self.gold["available"])
        self.assertGreater(self.eurusd["observations"], 1000)

    def test_gold_is_the_more_volatile_instrument(self):
        self.assertGreater(self.gold["realized"]["long"], self.eurusd["realized"]["long"])
        self.assertGreater(self.gold["jumps"]["share_of_variance"], self.eurusd["jumps"]["share_of_variance"])

    def test_jump_shares_are_fractions_not_percentages(self):
        for state in (self.eurusd, self.gold):
            self.assertGreaterEqual(state["jumps"]["share_of_variance"], 0.0)
            self.assertLess(state["jumps"]["share_of_variance"], 1.0)

    def test_the_long_window_vol_is_smoother_than_the_short_one(self):
        for state in (self.eurusd, self.gold):
            ratio = state["expansion"]["ratio"]
            self.assertGreater(ratio, 0.3)
            self.assertLess(ratio, 3.0)

    def test_no_forecast_is_claimed(self):
        self.assertIn("forecast nahi", self.eurusd["limits"]["forecast"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.eurusd, schema=VOL_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
