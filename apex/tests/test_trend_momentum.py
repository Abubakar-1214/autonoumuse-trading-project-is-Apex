"""Tests for 06_forecasting/04_trend_momentum.

Sab se ahem: teen hypotheses **alag** hain, har ek ka apna signal, apni history aur
invalidation — aur signal sirf us waqt tak ke data se banta hai.
"""

import datetime
import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "06_forecasting" / "02_market_regime"))
sys.path.insert(0, str(APEX / "06_forecasting" / "04_trend_momentum"))

from market_regime import market_regime_state  # noqa: E402
from records import TREND_STATE, validate  # noqa: E402
from trend_momentum import (  # noqa: E402
    ACTIVE,
    HYPOTHESES,
    INACTIVE,
    LONG,
    MOMENTUM_PERSISTENCE,
    REVERSAL,
    SHORT,
    TREND_CONTINUATION,
    TrendSpec,
    atr,
    rows_from_bars,
    round_trip_cost_pct,
    signal_at,
    sma,
    trend_momentum_state,
)

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"


def bars_from(prices, spread=8):
    start = datetime.date(2024, 1, 1)
    out = []
    for index, value in enumerate(prices):
        out.append(
            {
                "time": (start + datetime.timedelta(days=index)).isoformat() + "T00:00:00Z",
                "open": value,
                "high": value,
                "low": value,
                "close": value,
                "spread": spread,
            }
        )
    return out


def rising_prices(count=400, rate=0.002):
    return [100.0 * (1.0 + rate) ** index for index in range(count)]


def falling_prices(count=400, rate=0.002):
    return [100.0 * (1.0 - rate) ** index for index in range(count)]


def flat_prices(count=400):
    return [100.0 + (0.05 if index % 2 == 0 else -0.05) for index in range(count)]


class TestFeatures(unittest.TestCase):
    def test_atr_is_the_average_true_range(self):
        rows = [
            {"date": "d1", "open": 1, "high": 2, "low": 1, "close": 1.5, "spread_points": 1},
            {"date": "d2", "open": 1.5, "high": 3, "low": 1.5, "close": 2.5, "spread_points": 1},
            {"date": "d3", "open": 2.5, "high": 3.5, "low": 2, "close": 3, "spread_points": 1},
        ]
        value = atr(rows, 2)
        self.assertAlmostEqual(value, 1.5)
        gapped = rows + [
            {"date": "d4", "open": 5.5, "high": 6.0, "low": 5.5, "close": 5.8, "spread_points": 1}
        ]
        self.assertAlmostEqual(atr(gapped, 2), (1.5 + 3.0) / 2)

    def test_sma_needs_a_full_window(self):
        rows = [{"close": value} for value in (1.0, 2.0, 3.0)]
        self.assertEqual(sma(rows, 3), 2.0)
        self.assertIsNone(sma(rows, 4))

    def test_no_range_means_no_atr(self):
        rows = [{"high": 100.0, "low": 100.0, "close": 100.0}] * 20
        self.assertIsNone(atr(rows, 14))

    def test_round_trip_cost_comes_from_the_bar_spread(self):
        row = {"close": 1.11119, "spread_points": 8}
        self.assertAlmostEqual(round_trip_cost_pct(row, 0.00001), 2 * 8 * 0.00001 / 1.11119 * 100)

    def test_missing_spread_means_no_cost(self):
        self.assertIsNone(round_trip_cost_pct({"close": 100.0, "spread_points": None}, 0.001))

    def test_future_bars_past_as_of_are_dropped(self):
        bars = bars_from(rising_prices(10))
        rows = rows_from_bars(bars, bars[5]["time"][:10])
        self.assertEqual(len(rows), 6)


class TestSignals(unittest.TestCase):
    def test_a_rising_series_breaks_out_long_and_momentum_is_long(self):
        rows = rows_from_bars(bars_from(rising_prices()))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        self.assertEqual(signal[TREND_CONTINUATION]["state"], ACTIVE)
        self.assertEqual(signal[TREND_CONTINUATION]["direction"], LONG)
        self.assertEqual(signal[MOMENTUM_PERSISTENCE]["state"], ACTIVE)
        self.assertEqual(signal[MOMENTUM_PERSISTENCE]["direction"], LONG)

    def test_a_falling_series_breaks_out_short(self):
        rows = rows_from_bars(bars_from(falling_prices()))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        self.assertEqual(signal[TREND_CONTINUATION]["direction"], SHORT)
        self.assertEqual(signal[MOMENTUM_PERSISTENCE]["direction"], SHORT)

    def test_a_stretched_spike_activates_reversal_against_it(self):
        prices = flat_prices(380) + [112.0 + 0.3 * index for index in range(20)]
        rows = rows_from_bars(bars_from(prices))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        self.assertEqual(signal[REVERSAL]["state"], ACTIVE)
        self.assertEqual(signal[REVERSAL]["direction"], SHORT)
        self.assertGreater(signal[REVERSAL]["features"]["stretch_atr"], 2.5)

    def test_a_quiet_series_has_no_reversal(self):
        rows = rows_from_bars(bars_from(flat_prices()))
        signal = signal_at(rows, len(rows) - 1, TrendSpec(breakout_lookback=55))
        self.assertEqual(signal[REVERSAL]["state"], INACTIVE)

    def test_every_hypothesis_is_always_present(self):
        rows = rows_from_bars(bars_from(flat_prices(60)))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        self.assertEqual(set(signal), set(HYPOTHESES))

    def test_short_history_gives_inactive_with_a_reason(self):
        rows = rows_from_bars(bars_from(rising_prices(20)))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        for key in HYPOTHESES:
            self.assertEqual(signal[key]["state"], INACTIVE)
            self.assertFalse(signal[key]["invalidation"]["available"])
            self.assertIn("reason", signal[key]["invalidation"])


class TestInvalidation(unittest.TestCase):
    def test_active_long_invalidation_is_below_price(self):
        rows = rows_from_bars(bars_from(rising_prices()))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        close = rows[-1]["close"]
        for key in (TREND_CONTINUATION, MOMENTUM_PERSISTENCE):
            invalidation = signal[key]["invalidation"]
            self.assertTrue(invalidation["available"])
            self.assertLess(invalidation["price"], close)
            self.assertGreater(invalidation["distance_atr"], 0)

    def test_active_short_invalidation_is_above_price(self):
        rows = rows_from_bars(bars_from(falling_prices()))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        close = rows[-1]["close"]
        for key in (TREND_CONTINUATION, MOMENTUM_PERSISTENCE):
            invalidation = signal[key]["invalidation"]
            self.assertTrue(invalidation["available"])
            self.assertGreater(invalidation["price"], close)
            self.assertGreater(invalidation["distance_atr"], 0)

    def test_reversal_invalidation_is_beyond_the_signal_bar(self):
        prices = flat_prices(380) + [112.0 + 0.3 * index for index in range(20)]
        rows = rows_from_bars(bars_from(prices))
        signal = signal_at(rows, len(rows) - 1, TrendSpec())
        self.assertEqual(signal[REVERSAL]["direction"], SHORT)
        self.assertGreater(signal[REVERSAL]["invalidation"]["price"], rows[-1]["high"])


class TestOnline(unittest.TestCase):
    def test_signal_at_an_index_ignores_later_bars(self):
        prices = rising_prices(380)
        rows_full = rows_from_bars(bars_from(prices))
        rows_prefix = rows_full[:370]
        spec = TrendSpec()
        self.assertEqual(
            signal_at(rows_full, 369, spec),
            signal_at(rows_prefix, 369, spec),
        )

    def test_state_uses_only_bars_up_to_as_of(self):
        prices = rising_prices(400)
        bars = bars_from(prices)
        as_of = bars[379]["time"][:10]
        truncated = trend_momentum_state("EURUSD", bars[:380], as_of, TrendSpec(min_bars=100))
        full = trend_momentum_state("EURUSD", bars, as_of, TrendSpec(min_bars=100))
        self.assertTrue(truncated["available"])
        self.assertEqual(truncated["hypotheses"], full["hypotheses"])
        self.assertEqual(truncated["data_through"], as_of)

    def test_the_last_bar_only_sees_the_last_bar(self):
        prices = rising_prices(400)
        bars = bars_from(prices)
        as_of = bars[349]["time"][:10]
        state = trend_momentum_state("EURUSD", bars, as_of, TrendSpec(min_bars=100))
        self.assertEqual(state["data_through"], as_of)
        self.assertEqual(state["observations"], 350)


class TestState(unittest.TestCase):
    def test_short_history_is_unavailable(self):
        state = trend_momentum_state("EURUSD", bars_from(rising_prices(60)), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("bars", state["reason"])

    def test_no_merged_score_exists(self):
        state = trend_momentum_state("EURUSD", bars_from(rising_prices()), AS_OF, TrendSpec(min_bars=100))
        self.assertTrue(state["available"])
        self.assertNotIn("score", state)
        self.assertNotIn("overall_trend", state)
        for hypothesis in state["hypotheses"].values():
            self.assertNotIn("score", hypothesis)
            self.assertEqual(set(hypothesis), {"kind", "state", "direction", "features", "invalidation", "horizons"})

    def test_each_hypothesis_has_its_own_horizon_table(self):
        state = trend_momentum_state("EURUSD", bars_from(rising_prices()), AS_OF, TrendSpec(min_bars=100))
        for hypothesis in state["hypotheses"].values():
            self.assertEqual(set(hypothesis["horizons"]), {"1w", "1m", "3m"})
            for horizon in hypothesis["horizons"].values():
                self.assertIn("overall", horizon)
                self.assertIn("by_regime", horizon)
                self.assertIn("this_regime", horizon)

    def test_thin_evidence_is_marked_unavailable_not_guessed(self):
        state = trend_momentum_state(
            "EURUSD", bars_from(rising_prices()), AS_OF, TrendSpec(min_bars=100, min_samples=5000)
        )
        horizon = state["hypotheses"][TREND_CONTINUATION]["horizons"]["1m"]
        self.assertFalse(horizon["this_regime"]["available"])
        self.assertIn("samples", horizon["this_regime"]["reason"])

    def test_crowding_context_is_passed_through_and_checked_for_time(self):
        bars = bars_from(rising_prices())
        as_of = "2024-06-01"
        crowding = {"available": True, "as_of": "2024-05-30", "label": "crowded", "score": 0.7, "scenarios": {"squeeze_side": "long"}}
        state = trend_momentum_state("EURUSD", bars, as_of, TrendSpec(min_bars=100), crowding=crowding)
        self.assertTrue(state["context"]["available"])
        self.assertEqual(state["context"]["label"], "crowded")
        later = dict(crowding, as_of="2024-06-02")
        state = trend_momentum_state("EURUSD", bars, as_of, TrendSpec(min_bars=100), crowding=later)
        self.assertFalse(state["context"]["available"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.eurusd_bars = bars("mt5_eurusd_d1_long")
        cls.gold_bars = bars("mt5_xauusd_d1")
        cls.eurusd = trend_momentum_state("EURUSD", cls.eurusd_bars, AS_OF)
        cls.gold = trend_momentum_state("XAUUSD", cls.gold_bars, AS_OF)

    def test_both_pairs_are_available_with_all_three_hypotheses(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertEqual(set(state["hypotheses"]), set(HYPOTHESES))
            self.assertIn(state["hypotheses"][TREND_CONTINUATION]["kind"], ("continuation", "reversal"))
            self.assertEqual(state["hypotheses"][REVERSAL]["kind"], "reversal")

    def test_every_hypothesis_carries_an_invalidation_or_a_reason(self):
        for state in (self.eurusd, self.gold):
            for hypothesis in state["hypotheses"].values():
                invalidation = hypothesis["invalidation"]
                if hypothesis["state"] == ACTIVE:
                    self.assertTrue(invalidation["available"])
                    self.assertIn("price", invalidation)
                    self.assertIn("basis", invalidation)
                else:
                    self.assertFalse(invalidation["available"])
                    self.assertIn("reason", invalidation)

    def test_each_hypothesis_has_its_own_evidence_history(self):
        for state in (self.eurusd, self.gold):
            for key, hypothesis in state["hypotheses"].items():
                self.assertNotEqual(hypothesis["kind"], "")
                horizon = hypothesis["horizons"]["1m"]
                self.assertTrue(horizon["overall"]["available"])
                self.assertGreater(horizon["overall"]["n"], 0)
                self.assertIn("hit_rate_net", horizon["overall"])
                self.assertIn("edge_net", horizon["overall"])

    def test_regimes_get_different_tables_and_thin_cells_stay_unavailable(self):
        gold_trend = self.gold["hypotheses"][TREND_CONTINUATION]["horizons"]["1m"]["by_regime"]
        self.assertIn("trend_calm", gold_trend)
        self.assertIn("range_normal", gold_trend)
        self.assertTrue(gold_trend["trend_calm"]["available"])
        self.assertFalse(gold_trend["range_normal"]["available"])
        self.assertIn("samples", gold_trend["range_normal"]["reason"])
        self.assertNotEqual(
            gold_trend["trend_calm"]["hit_rate_net"],
            gold_trend["trend_normal"]["hit_rate_net"],
        )

    def test_costs_are_calculated_from_the_real_bar_spread(self):
        for state in (self.eurusd, self.gold):
            self.assertGreater(state["cost_bps_round_trip"], 0)
            self.assertLess(state["cost_bps_round_trip"], 10)

    def test_regime_matches_component_02(self):
        for pair, state, bars in (
            ("EURUSD", self.eurusd, self.eurusd_bars),
            ("XAUUSD", self.gold, self.gold_bars),
        ):
            regime = market_regime_state(pair, bars, AS_OF)
            self.assertEqual(state["regime"], regime["regime"])

    def test_report_satisfies_the_record_schema(self):
        for state in (self.eurusd, self.gold):
            validate(dict(state, schema=TREND_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
