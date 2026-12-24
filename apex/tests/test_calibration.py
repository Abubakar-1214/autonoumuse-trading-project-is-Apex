"""Tests for 06_forecasting/09_calibration.

Sab se ahem do baatein:

    * har forecast sirf un outcomes se banta hai jo us bar par pehle se maloom the
      (j + h <= i) — isi liye calibration out-of-sample hai
    * baseline (random walk) ke bagair koi skill ka dawa nahi — aur coverage
      walk-forward hai, in-sample nahi
"""

import datetime
import json
import math
import random
import statistics
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "06_forecasting" / "01_multi_timeframe"))
sys.path.insert(0, str(APEX / "06_forecasting" / "02_market_regime"))
sys.path.insert(0, str(APEX / "06_forecasting" / "04_trend_momentum"))
sys.path.insert(0, str(APEX / "06_forecasting" / "09_calibration"))

from calibration import (  # noqa: E402
    CalibrationSpec,
    daily_sigmas,
    forecast_at_index,
    forecast_state,
    momentum_directions,
    standardised_outcomes,
)
from multi_timeframe import multi_timeframe_state  # noqa: E402
from records import FORECAST_STATE, validate  # noqa: E402
from trend_momentum import LONG, rows_from_bars  # noqa: E402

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
                "high": value * 1.001,
                "low": value * 0.999,
                "close": value,
                "spread": spread,
            }
        )
    return out


def gaussian_walk(count=1500, sigma=0.005, seed=7, drift=0.0):
    rng = random.Random(seed)
    price = 100.0
    prices = [price]
    for _ in range(count - 1):
        price *= math.exp(drift + sigma * rng.gauss(0.0, 1.0))
        prices.append(price)
    return prices


def rising_prices(count=420, rate=0.002):
    return [100.0 * (1.0 + rate) ** index for index in range(count)]


def flat_prices(count=420):
    return [100.0 + (0.05 if index % 2 == 0 else -0.05) for index in range(count)]


class TestSigma(unittest.TestCase):
    def test_sigma_starts_only_when_the_window_is_full(self):
        rows = rows_from_bars(bars_from(gaussian_walk(60)))
        sigmas = daily_sigmas(rows, 21)
        self.assertIsNone(sigmas[19])
        self.assertIsNone(sigmas[20])
        self.assertIsNotNone(sigmas[21])

    def test_sigma_matches_the_manual_standard_deviation(self):
        rows = rows_from_bars(bars_from(gaussian_walk(80)))
        sigmas = daily_sigmas(rows, 21)
        returns = [
            math.log(rows[index]["close"] / rows[index - 1]["close"])
            for index in range(len(rows) - 21, len(rows))
        ]
        self.assertAlmostEqual(sigmas[-1], statistics.stdev(returns))

    def test_flat_prices_have_no_sigma(self):
        rows = rows_from_bars(bars_from([100.0] * 60))
        self.assertTrue(all(value is None for value in daily_sigmas(rows, 21)))


class TestStandardised(unittest.TestCase):
    def test_standardised_return_divides_by_sigma_and_root_horizon(self):
        prices = gaussian_walk(120)
        bars = bars_from(prices)
        rows = rows_from_bars(bars)
        sigmas = daily_sigmas(rows, 21)
        eps = standardised_outcomes(rows, 5, sigmas)
        index = 60
        sigma = sigmas[index]
        expected = math.log(prices[index + 5] / prices[index]) / (sigma * math.sqrt(5))
        self.assertAlmostEqual(eps[index], expected)

    def test_outcomes_that_have_not_resolved_yet_are_absent(self):
        rows = rows_from_bars(bars_from(gaussian_walk(120)))
        eps = standardised_outcomes(rows, 5, daily_sigmas(rows, 21))
        self.assertIsNotNone(eps[114])
        self.assertIsNone(eps[115])
        self.assertIsNone(eps[119])


class TestForecastAt(unittest.TestCase):
    def setUp(self):
        self.prices = gaussian_walk(700, seed=3)
        self.rows = rows_from_bars(bars_from(self.prices))
        self.spec = CalibrationSpec(min_bars=100)

    def _forecast(self, rows, index, horizon=5):
        sigmas = daily_sigmas(rows, max(self.spec.vol_window, horizon))
        directions = momentum_directions(rows, self.spec)
        return forecast_at_index(rows, index, horizon, sigmas, directions, self.spec)

    def test_forecast_ignores_unresolved_outcomes(self):
        index = 400
        full = self._forecast(self.rows, index)
        # outcome for bar `index` resolves at index + 5 — rows only up to index + 2
        short = self._forecast(self.rows[: index + 3], index)
        self.assertEqual(full, short)
        self.assertEqual(short["as_of_bar"], self.rows[index]["date"])

    def test_forecast_ignores_bars_after_the_index(self):
        index = 400
        full = self._forecast(self.rows, index)
        altered = [dict(row) for row in self.rows]
        for spot in range(index + 1, len(altered)):
            altered[spot] = dict(altered[spot], close=altered[spot]["close"] * 1.4)
        self.assertEqual(full, self._forecast(altered, index))

    def test_quantiles_are_ordered_and_bands_are_the_outer_quantiles(self):
        forecast = self._forecast(self.rows, 400)
        self.assertTrue(forecast["available"])
        q = forecast["quantiles_pct"]
        self.assertLess(q["10"], q["25"])
        self.assertLess(q["25"], q["50"])
        self.assertLess(q["50"], q["75"])
        self.assertLess(q["75"], q["90"])
        self.assertEqual(forecast["bands_pct"]["80"], [q["10"], q["90"]])
        self.assertEqual(forecast["bands_pct"]["50"], [q["25"], q["75"]])
        self.assertAlmostEqual(forecast["scale_pct"], forecast["vol_daily_pct"] * math.sqrt(5), 1)

    def test_pool_too_small_is_unavailable_with_a_reason(self):
        small = CalibrationSpec(min_bars=100, min_samples=5000)
        sigmas = daily_sigmas(self.rows, 21)
        directions = momentum_directions(self.rows, small)
        forecast = forecast_at_index(self.rows, 400, 5, sigmas, directions, small)
        self.assertFalse(forecast["available"])
        self.assertIn("outcomes", forecast["reason"])

    def test_conditional_table_needs_a_deep_enough_cell(self):
        rows = rows_from_bars(bars_from(rising_prices()))
        spec = CalibrationSpec(min_bars=100, min_samples=60)
        sigmas = daily_sigmas(rows, 21)
        directions = momentum_directions(rows, spec)
        index = len(rows) - 1
        self.assertEqual(directions[index], LONG)
        conditional = forecast_at_index(rows, index, 5, sigmas, directions, spec)
        self.assertEqual(conditional["conditioning"]["basis"], "conditional")
        self.assertIsNone(conditional["conditioning"]["fallback_reason"])

        picky = CalibrationSpec(min_bars=100, min_samples=60, conditional_min_samples=10 ** 6)
        fallback = forecast_at_index(rows, index, 5, sigmas, directions, picky)
        self.assertEqual(fallback["conditioning"]["basis"], "unconditional")
        self.assertIn("chahiye", fallback["conditioning"]["fallback_reason"])

    def test_inactive_signal_falls_back_to_unconditional(self):
        rows = rows_from_bars(bars_from(flat_prices()))
        spec = CalibrationSpec(min_bars=100, min_samples=60)
        sigmas = daily_sigmas(rows, 21)
        directions = momentum_directions(rows, spec)
        forecast = forecast_at_index(rows, len(rows) - 1, 5, sigmas, directions, spec)
        self.assertEqual(forecast["conditioning"]["direction"], "none")
        self.assertEqual(forecast["conditioning"]["basis"], "unconditional")
        self.assertIn("inactive", forecast["conditioning"]["fallback_reason"])


class TestOnline(unittest.TestCase):
    def test_state_does_not_change_when_bars_after_as_of_change(self):
        bars = bars_from(gaussian_walk(500, seed=5))
        as_of = bars[449]["time"][:10]
        spec = CalibrationSpec(min_bars=100)
        base = forecast_state("EURUSD", bars, as_of, spec)
        altered = [dict(bar) for bar in bars]
        for spot in range(450, len(altered)):
            altered[spot] = dict(altered[spot], close=altered[spot]["close"] * 1.5)
        self.assertEqual(base["horizons"], forecast_state("EURUSD", altered, as_of, spec)["horizons"])

    def test_bars_after_as_of_are_dropped(self):
        bars = bars_from(gaussian_walk(500, seed=5))
        as_of = bars[399]["time"][:10]
        state = forecast_state("EURUSD", bars, as_of, CalibrationSpec(min_bars=100))
        self.assertEqual(state["observations"], 400)
        self.assertEqual(state["data_through"], as_of)

    def test_walk_forward_outcomes_end_before_the_last_bar(self):
        state = forecast_state(
            "EURUSD", bars_from(gaussian_walk(600, seed=5)), AS_OF, CalibrationSpec(min_bars=100)
        )
        for name, days in (("1w", 5), ("1m", 21), ("3m", 63)):
            calibration = state["horizons"][name]["calibration"]
            self.assertTrue(calibration["available"])
            self.assertLess(calibration["period"][1], state["data_through"])
            self.assertGreater(calibration["period"][0], state["period"][0])


class TestCalibration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = CalibrationSpec(min_bars=100)
        cls.state = forecast_state(
            "EURUSD", bars_from(gaussian_walk(1500, seed=7)), AS_OF, cls.spec
        )

    def test_gaussian_walk_is_about_calibrated(self):
        for name in ("1w", "1m"):
            calibration = self.state["horizons"][name]["calibration"]
            self.assertTrue(calibration["available"])
            self.assertAlmostEqual(calibration["coverage"]["80"]["realized"], 0.80, delta=0.06)
            self.assertAlmostEqual(calibration["coverage"]["50"]["realized"], 0.50, delta=0.06)

    def test_coverage_parts_add_to_one(self):
        for name in ("1w", "1m", "3m"):
            for key, cell in self.state["horizons"][name]["calibration"]["coverage"].items():
                total = cell["realized"] + cell["below"] + cell["above"]
                self.assertAlmostEqual(total, 1.0, delta=0.002, msg=key)

    def test_brier_carries_baselines_and_skill(self):
        calibration = self.state["horizons"]["1w"]["calibration"]
        brier = calibration["brier"]
        self.assertAlmostEqual(brier["random_walk"], 0.25, places=4)
        for key in ("model", "unconditional", "random_walk"):
            self.assertGreaterEqual(brier[key], 0.0)
            self.assertLessEqual(brier[key], 1.0)
        self.assertAlmostEqual(
            brier["skill_vs_random_walk"], 1.0 - brier["model"] / brier["random_walk"], places=3
        )
        self.assertIn("pinball", calibration)
        self.assertGreater(calibration["pinball"]["model"], 0.0)
        self.assertAlmostEqual(
            calibration["effective_n"], round(calibration["n"] / 5, 1), places=1
        )

    def test_drifted_walk_moves_p_up_above_half(self):
        state = forecast_state(
            "EURUSD", bars_from(gaussian_walk(1500, seed=11, drift=0.0008)), AS_OF, self.spec
        )
        forecast = state["horizons"]["1w"]["forecast"]
        self.assertGreater(forecast["p_up"], 0.55)
        calibration = state["horizons"]["1w"]["calibration"]
        self.assertLess(calibration["brier"]["unconditional"], 0.25)

    def test_calibration_is_unavailable_when_the_walk_forward_is_too_short(self):
        state = forecast_state(
            "EURUSD", bars_from(gaussian_walk(300, seed=2)), AS_OF, CalibrationSpec(min_bars=100)
        )
        self.assertFalse(state["horizons"]["1w"]["calibration"]["available"])
        self.assertIn("chahiye", state["horizons"]["1w"]["calibration"]["reason"])


class TestState(unittest.TestCase):
    def test_short_history_is_unavailable(self):
        state = forecast_state("EURUSD", bars_from(gaussian_walk(60)), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("bars", state["reason"])

    def test_no_merged_forecast_exists_at_the_top_level(self):
        state = forecast_state(
            "EURUSD", bars_from(gaussian_walk(600, seed=5)), AS_OF, CalibrationSpec(min_bars=100)
        )
        self.assertTrue(state["available"])
        self.assertNotIn("forecast", state)
        self.assertNotIn("p_up", state)
        self.assertNotIn("quantiles_pct", state)
        self.assertEqual(set(state["horizons"]), {"1w", "1m", "3m"})
        for item in state["horizons"].values():
            self.assertEqual(set(item), {"days", "forecast", "calibration"})
            self.assertEqual(set(item["forecast"]["quantiles_pct"]), {"10", "25", "50", "75", "90"})

    def test_record_satisfies_the_schema(self):
        state = forecast_state(
            "EURUSD", bars_from(gaussian_walk(600, seed=5)), AS_OF, CalibrationSpec(min_bars=100)
        )
        validate(dict(state, schema=FORECAST_STATE, schema_version=1))
        short = forecast_state("EURUSD", bars_from(gaussian_walk(60)), AS_OF)
        validate(dict(short, schema=FORECAST_STATE, schema_version=1))


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.eurusd_bars = bars("mt5_eurusd_d1_long")
        cls.gold_bars = bars("mt5_xauusd_d1")
        cls.eurusd = forecast_state("EURUSD", cls.eurusd_bars, AS_OF)
        cls.gold = forecast_state("XAUUSD", cls.gold_bars, AS_OF)

    def test_both_pairs_have_forecasts_and_calibration_on_every_horizon(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            for name in ("1w", "1m", "3m"):
                item = state["horizons"][name]
                self.assertTrue(item["forecast"]["available"], name)
                self.assertTrue(item["calibration"]["available"], name)
                self.assertGreater(item["calibration"]["n"], 100)
                self.assertGreater(item["forecast"]["conditioning"]["table_n"], 0)

    def test_quantiles_are_ordered_on_real_data(self):
        for state in (self.eurusd, self.gold):
            for item in state["horizons"].values():
                q = item["forecast"]["quantiles_pct"]
                self.assertLess(q["10"], q["25"])
                self.assertLess(q["25"], q["50"])
                self.assertLess(q["50"], q["75"])
                self.assertLess(q["75"], q["90"])
                self.assertGreaterEqual(item["forecast"]["p_up"], 0.0)
                self.assertLessEqual(item["forecast"]["p_up"], 1.0)

    def test_vol_scale_matches_the_last_vol_window(self):
        for state, bars in ((self.eurusd, self.eurusd_bars), (self.gold, self.gold_bars)):
            rows = rows_from_bars(bars, AS_OF)
            for name, days in (("1w", 5), ("1m", 21), ("3m", 63)):
                window = max(21, days)
                returns = [
                    math.log(rows[index]["close"] / rows[index - 1]["close"])
                    for index in range(len(rows) - window, len(rows))
                ]
                expected = round(statistics.stdev(returns) * 100.0, 3)
                self.assertAlmostEqual(
                    state["horizons"][name]["forecast"]["vol_daily_pct"], expected, places=2
                )

    def test_calibration_is_strictly_out_of_sample(self):
        for state in (self.eurusd, self.gold):
            for item in state["horizons"].values():
                calibration = item["calibration"]
                self.assertLess(calibration["period"][1], state["data_through"])
                self.assertGreater(calibration["period"][0], state["period"][0])
                self.assertLessEqual(calibration["conditional_share"], 1.0)
                brier = calibration["brier"]
                self.assertAlmostEqual(brier["random_walk"], 0.25, places=4)
                self.assertAlmostEqual(
                    brier["skill_vs_random_walk"],
                    1.0 - brier["model"] / brier["random_walk"],
                    places=3,
                )

    def test_by_regime_cells_respect_min_samples(self):
        for state in (self.eurusd, self.gold):
            for item in state["horizons"].values():
                cells = item["calibration"]["by_regime"]
                self.assertGreater(len(cells["cells"]), 0)
                for name, cell in cells["cells"].items():
                    self.assertGreaterEqual(cell["n"], cells["min_samples"], name)
                    self.assertGreaterEqual(cell["coverage_80"], 0.0)
                    self.assertLessEqual(cell["coverage_80"], 1.0)
                for name, n in cells["thin"].items():
                    self.assertLess(n, cells["min_samples"], name)

    def test_state_labels_match_component_01(self):
        for pair, state, bars in (
            ("EURUSD", self.eurusd, self.eurusd_bars),
            ("XAUUSD", self.gold, self.gold_bars),
        ):
            labels = multi_timeframe_state(pair, bars, AS_OF)
            for name in ("1w", "1m", "3m", "12m"):
                self.assertEqual(
                    state["state_labels"][name], labels["horizons"][name]["label"]
                )


if __name__ == "__main__":
    unittest.main()
