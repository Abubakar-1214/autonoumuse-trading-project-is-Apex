"""Tests for 06_forecasting/02_market_regime.

Sab se ahem test: labels **online** hon — naya data aane se purane labels na badlein.
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "06_forecasting" / "02_market_regime"))

from market_regime import (  # noqa: E402
    CALM,
    NORMAL,
    RANGE,
    STRESSED,
    TREND,
    TRANSITION,
    RegimeSpec,
    closes,
    efficiency_ratio,
    market_regime_state,
    quantile,
    regime_series,
    rolling_vol,
    transitions,
    trend_label,
    vol_label,
)
from records import REGIME_STATE, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"


def bars_from(prices):
    return [
        {"time": f"2026-01-{(index % 28) + 1:02d}T00:00:00Z", "close": value}
        for index, value in enumerate(prices)
    ]


def trending_prices(count=120, step=1.0):
    return [100.0 + index * step for index in range(count)]


def oscillating_prices(count=120, amplitude=1.0):
    return [100.0 + (amplitude if index % 2 == 0 else -amplitude) for index in range(count)]


class TestFeatures(unittest.TestCase):
    def test_a_straight_line_has_an_efficiency_ratio_of_one(self):
        self.assertAlmostEqual(efficiency_ratio(trending_prices(), 20), 1.0, places=3)

    def test_back_and_forth_price_has_a_low_efficiency_ratio(self):
        self.assertLess(efficiency_ratio(oscillating_prices(), 20), 0.1)

    def test_a_flat_series_has_no_vol(self):
        self.assertAlmostEqual(rolling_vol([100.0] * 30, 20), 0.0, places=6)

    def test_too_few_prices_mean_no_vol(self):
        self.assertIsNone(rolling_vol([100.0, 101.0], 20))


class TestLabels(unittest.TestCase):
    def test_efficiency_ratio_maps_to_trend_and_range(self):
        self.assertEqual(trend_label(0.9, RegimeSpec()), TREND)
        self.assertEqual(trend_label(0.05, RegimeSpec()), RANGE)
        self.assertEqual(trend_label(0.25, RegimeSpec()), TRANSITION)

    def test_vol_is_ranked_against_its_own_history(self):
        history = [float(value) for value in range(1, 101)]
        self.assertEqual(vol_label(1.0, history, RegimeSpec()), CALM)
        self.assertEqual(vol_label(100.0, history, RegimeSpec()), STRESSED)
        self.assertEqual(vol_label(50.0, history, RegimeSpec()), NORMAL)

    def test_a_short_vol_history_yields_no_vol_label(self):
        self.assertIsNone(vol_label(10.0, [1.0, 2.0], RegimeSpec()))

    def test_quantile_interpolates(self):
        self.assertAlmostEqual(quantile([0.0, 10.0], 0.5), 5.0)


class TestOnline(unittest.TestCase):
    def test_past_labels_do_not_change_when_new_data_arrives(self):
        spec = RegimeSpec(min_bars=50)
        prices = trending_prices(160) + oscillating_prices(40)
        short = regime_series([(f"2026-01-{index:02d}", value) for index, value in enumerate(prices[:140])], spec)
        long = regime_series([(f"2026-01-{index:02d}", value) for index, value in enumerate(prices)], spec)
        self.assertEqual(
            [(row["date"], row["trend"]) for row in short],
            [(row["date"], row["trend"]) for row in long[: len(short)]],
        )

    def test_the_last_label_uses_only_the_last_bar(self):
        spec = RegimeSpec(min_bars=50)
        prices = trending_prices(160)
        series = regime_series([(f"2026-01-{index:02d}", value) for index, value in enumerate(prices)], spec)
        self.assertEqual(series[-1]["date"], "2026-01-159")


class TestTransitions(unittest.TestCase):
    def test_a_flip_is_counted_once(self):
        series = [{"trend": TREND}, {"trend": TREND}, {"trend": RANGE}, {"trend": RANGE}]
        result = transitions(series, RegimeSpec())
        self.assertEqual(result["count"], 1)
        self.assertAlmostEqual(result["flip_rate"], 0.25, places=3)

    def test_a_recent_flip_raises_the_alert(self):
        series = [{"trend": TREND}, {"trend": TREND}, {"trend": RANGE}]
        self.assertTrue(transitions(series, RegimeSpec(transition_lookback=2))["transition_alert"])

    def test_no_change_means_no_alert(self):
        series = [{"trend": TREND}] * 10
        result = transitions(series, RegimeSpec())
        self.assertFalse(result["transition_alert"])
        self.assertIsNone(result["last_change_bars_ago"])


class TestState(unittest.TestCase):
    def test_short_history_is_unavailable(self):
        state = market_regime_state("EURUSD", bars_from(trending_prices(60)), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("bars", state["reason"])

    def test_bands_are_published_with_the_regime(self):
        state = market_regime_state("EURUSD", bars_from(trending_prices(400)), AS_OF)
        self.assertTrue(state["available"])
        self.assertIn("trend_er", state["bands"])
        self.assertIn("absolute thresholds nahi", state["bands"]["note"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.eurusd = market_regime_state("EURUSD", bars("mt5_eurusd_d1_long"), AS_OF)
        cls.gold = market_regime_state("XAUUSD", bars("mt5_xauusd_d1"), AS_OF)

    def test_both_pairs_get_a_regime(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertIn(state["trend"], (TREND, RANGE, TRANSITION))
            self.assertIn(state["vol_regime"], (CALM, NORMAL, STRESSED))
            self.assertEqual(state["regime"], f"{state['trend']}_{state['vol_regime']}")

    def test_the_flip_rate_is_published_because_regimes_are_noisy(self):
        for state in (self.eurusd, self.gold):
            self.assertGreater(state["transitions"]["flip_rate"], 0)
            self.assertLess(state["transitions"]["flip_rate"], 0.5)
            self.assertIn("bars", state["transitions"])

    def test_the_history_tail_is_available_for_inspection(self):
        self.assertEqual(len(self.eurusd["history"]), 20)
        for row in self.eurusd["history"]:
            self.assertIn("regime", row)

    def test_the_record_declares_online_labels(self):
        self.assertIn("hindsight", self.eurusd["limits"]["online_only"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.gold, schema=REGIME_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
