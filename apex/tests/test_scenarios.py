"""Tests for 06_forecasting/08_scenarios.

Sab se ahem baatein:

    * likelihood realized resolved outcomes se aati hai, story/positioning se nahi
    * pool point-in-time hai (j + h <= i); future bars record nahi badalte
    * chaar scenarios lazmi, tail included; ranges Wilson 90% se bante hain
"""

import datetime
import json
import math
import random
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "06_volatility"))
sys.path.insert(0, str(APEX / "05_positioning" / "10_crowding"))
sys.path.insert(0, str(APEX / "06_forecasting" / "01_multi_timeframe"))
sys.path.insert(0, str(APEX / "06_forecasting" / "02_market_regime"))
sys.path.insert(0, str(APEX / "06_forecasting" / "04_trend_momentum"))
sys.path.insert(0, str(APEX / "06_forecasting" / "08_scenarios"))

from market_regime import RegimeSpec, market_regime_state  # noqa: E402
from multi_timeframe import multi_timeframe_state  # noqa: E402
from records import SCENARIO_STATE, validate  # noqa: E402
from scenarios import (  # noqa: E402
    BASE,
    DOWNSIDE,
    GAUSSIAN_REFERENCE,
    SCENARIO_ORDER,
    TAIL,
    UPSIDE,
    ScenarioSpec,
    classify_eps,
    daily_sigmas,
    horizon_tree,
    partition,
    regime_by_index,
    scenario_state,
    standardised_outcomes,
    wilson_interval,
)
from trend_momentum import rows_from_bars  # noqa: E402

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


def jump_walk(count=1500, sigma=0.005, seed=11, every=60, jump=0.03):
    rng = random.Random(seed)
    price = 100.0
    prices = [price]
    for index in range(1, count):
        step = sigma * rng.gauss(0.0, 1.0)
        if index % every == 0:
            step += jump if (index // every) % 2 else -jump
        price *= math.exp(step)
        prices.append(price)
    return prices


def crowding_short():
    return {
        "pair": "EURUSD",
        "as_of": AS_OF,
        "available": True,
        "score": 0.7,
        "label": "crowded",
        "positioning": {
            "contract": "EUR_FX",
            "driver_category": "leveraged_money",
            "percentile": 0.05,
            "net": -79000,
            "net_side": "short",
            "report_date": "2026-12-16",
            "lag_days": 3,
        },
        "price": {"trapped": False},
        "scenarios": {"squeeze_side": "long"},
        "timing": {"reason": "crowding se timing nahi nikalti"},
    }


class TestSigmaAndOutcomes(unittest.TestCase):
    def test_sigma_starts_only_when_the_window_is_full(self):
        rows = rows_from_bars(bars_from(gaussian_walk(60)))
        sigmas = daily_sigmas(rows, 21)
        self.assertIsNone(sigmas[20])
        self.assertIsNotNone(sigmas[21])

    def test_outcomes_not_resolved_yet_are_absent(self):
        rows = rows_from_bars(bars_from(gaussian_walk(120)))
        eps = standardised_outcomes(rows, 5, daily_sigmas(rows, 21))
        self.assertIsNotNone(eps[114])
        self.assertIsNone(eps[115])
        self.assertIsNone(eps[119])

    def test_standardised_return_uses_sigma_and_root_horizon(self):
        prices = gaussian_walk(120)
        rows = rows_from_bars(bars_from(prices))
        sigmas = daily_sigmas(rows, 21)
        eps = standardised_outcomes(rows, 5, sigmas)
        expected = math.log(prices[65] / prices[60]) / (sigmas[60] * math.sqrt(5))
        self.assertAlmostEqual(eps[60], expected)


class TestZones(unittest.TestCase):
    def test_boundaries_are_exclusive_and_exhaustive(self):
        self.assertEqual(classify_eps(0.0, 1.0, 2.0), BASE)
        self.assertEqual(classify_eps(0.99, 1.0, 2.0), BASE)
        self.assertEqual(classify_eps(1.0, 1.0, 2.0), UPSIDE)
        self.assertEqual(classify_eps(1.99, 1.0, 2.0), UPSIDE)
        self.assertEqual(classify_eps(2.0, 1.0, 2.0), TAIL)
        self.assertEqual(classify_eps(-1.0, 1.0, 2.0), DOWNSIDE)
        self.assertEqual(classify_eps(-1.99, 1.0, 2.0), DOWNSIDE)
        self.assertEqual(classify_eps(-2.0, 1.0, 2.0), TAIL)

    def test_partition_counts_tail_split(self):
        values = [-3.0, -1.5, -0.5, 0.0, 0.5, 1.5, 3.0]
        counts = partition(values, 1.0, 2.0)
        self.assertEqual(counts[BASE], 3)
        self.assertEqual(counts[UPSIDE], 1)
        self.assertEqual(counts[DOWNSIDE], 1)
        self.assertEqual(counts[TAIL], 2)
        self.assertEqual(counts["tail_down"], 1)
        self.assertEqual(counts["tail_up"], 1)
        self.assertEqual(counts["n"], 7)

    def test_gaussian_reference_is_the_normal_baseline(self):
        self.assertAlmostEqual(GAUSSIAN_REFERENCE[BASE], 0.6827, places=4)
        self.assertAlmostEqual(GAUSSIAN_REFERENCE[UPSIDE], 0.1359, places=4)
        self.assertAlmostEqual(GAUSSIAN_REFERENCE[DOWNSIDE], 0.1359, places=4)
        self.assertAlmostEqual(GAUSSIAN_REFERENCE[TAIL], 0.0455, places=4)
        self.assertAlmostEqual(sum(GAUSSIAN_REFERENCE.values()), 1.0, places=3)

    def test_gaussian_walk_realized_shares_are_near_the_baseline(self):
        rows = rows_from_bars(bars_from(gaussian_walk(1500)))
        sigmas = daily_sigmas(rows, 21)
        eps = [value for value in standardised_outcomes(rows, 5, sigmas) if value is not None]
        counts = partition(eps, 1.0, 2.0)
        self.assertAlmostEqual(counts[BASE] / counts["n"], 0.683, delta=0.05)
        self.assertAlmostEqual(counts[TAIL] / counts["n"], 0.046, delta=0.03)

    def test_wilson_interval_contains_the_share_and_narrows_with_n(self):
        small = wilson_interval(60, 100, 0.90)
        large = wilson_interval(600, 1000, 0.90)
        self.assertLessEqual(small[0], 0.6)
        self.assertGreaterEqual(small[1], 0.6)
        self.assertLessEqual(large[0], 0.6)
        self.assertGreaterEqual(large[1], 0.6)
        self.assertLess(large[1] - large[0], small[1] - small[0])
        self.assertGreaterEqual(large[0], 0.0)
        self.assertLessEqual(large[1], 1.0)


class TestHorizonTree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = ScenarioSpec(min_bars=100, min_samples=100, regime_min_samples=20)
        cls.bars = bars_from(gaussian_walk(700, seed=3))
        cls.rows = rows_from_bars(cls.bars)
        cls.regimes = regime_by_index(cls.rows, RegimeSpec())

    def _tree(self, rows, index=500, horizon=5, spec=None):
        spec = spec or self.spec
        sigmas = daily_sigmas(rows, max(spec.vol_short_window, horizon))
        return horizon_tree(
            rows,
            index,
            horizon,
            sigmas,
            regime_by_index(rows, RegimeSpec()),
            spec,
        )

    def test_tree_ignores_unresolved_outcomes(self):
        index = 400
        full = self._tree(self.rows, index)
        short = self._tree(self.rows[: index + 3], index)
        self.assertEqual(full, short)

    def test_tree_ignores_bars_after_the_index(self):
        index = 400
        full = self._tree(self.rows, index)
        altered = [dict(row) for row in self.rows]
        for spot in range(index + 1, len(altered)):
            altered[spot] = dict(altered[spot], close=altered[spot]["close"] * 1.9)
        self.assertEqual(full, self._tree(altered, index))

    def test_four_scenarios_with_trigger_assumption_invalidation(self):
        tree = self._tree(self.rows, 500)
        self.assertTrue(tree["available"])
        self.assertEqual(set(tree["scenarios"]), set(SCENARIO_ORDER))
        for name, scenario in tree["scenarios"].items():
            for key in ("trigger", "assumption", "invalidation", "likelihood"):
                self.assertIn(key, scenario, name)
            self.assertTrue(scenario["assumption"], name)
            self.assertIn("condition", scenario["trigger"], name)
            self.assertIn("condition", scenario["invalidation"], name)
            link = scenario["positioning_link"]
            if link["available"]:
                self.assertIn("relation", link, name)
            else:
                self.assertIn("reason", link, name)

    def test_bands_are_ordered_around_the_reference_close(self):
        tree = self._tree(self.rows, 500)
        close = self.rows[500]["close"]
        base = tree["scenarios"][BASE]
        upside = tree["scenarios"][UPSIDE]
        downside = tree["scenarios"][DOWNSIDE]
        tail = tree["scenarios"][TAIL]
        self.assertLess(base["price_band"][0], close)
        self.assertGreater(base["price_band"][1], close)
        self.assertGreater(upside["price_band"][1], upside["price_band"][0])
        self.assertLess(downside["price_band"][0], downside["price_band"][1])
        self.assertLess(tail["trigger"]["levels_price"]["low"], close)
        self.assertGreater(tail["trigger"]["levels_price"]["high"], close)
        scale = tree["scale"]["scale_pct"]
        self.assertAlmostEqual(base["return_band_pct"][1], scale, places=3)
        self.assertAlmostEqual(base["return_band_pct"][0], -scale, places=3)
        self.assertAlmostEqual(upside["return_band_pct"][0], scale, places=3)

    def test_tail_is_two_sided_and_has_a_split(self):
        tree = self._tree(self.rows, 500)
        tail = tree["scenarios"][TAIL]
        self.assertEqual(tail["direction"], "both")
        self.assertIn("lower", tail["return_band_pct"])
        self.assertIn("upper", tail["return_band_pct"])
        split = tail["likelihood"]["tail_split"]
        self.assertGreaterEqual(split["down_share"], 0.0)
        self.assertGreaterEqual(split["up_share"], 0.0)
        self.assertAlmostEqual(
            split["down_share"] + split["up_share"],
            tail["likelihood"]["realized_share"],
            delta=0.002,
        )

    def test_likelihood_shares_sum_to_one_and_ranges_contain_them(self):
        tree = self._tree(self.rows, 500)
        total = sum(tree["scenarios"][name]["likelihood"]["realized_share"] for name in SCENARIO_ORDER)
        self.assertAlmostEqual(total, 1.0, places=2)
        for name in SCENARIO_ORDER:
            likelihood = tree["scenarios"][name]["likelihood"]
            low, high = likelihood["range"]
            self.assertLessEqual(low, likelihood["realized_share"])
            self.assertGreaterEqual(high, likelihood["realized_share"])
            self.assertEqual(likelihood["confidence"], 0.90)
            self.assertEqual(likelihood["pool_n"], tree["pool"]["n"])

    def test_conditional_on_regime_is_unavailable_when_the_cell_is_thin(self):
        picky = ScenarioSpec(min_bars=100, min_samples=100, regime_min_samples=10 ** 6)
        tree = self._tree(self.rows, 500, spec=picky)
        for scenario in tree["scenarios"].values():
            conditional = scenario["likelihood"]["conditional_on_regime"]
            self.assertFalse(conditional["available"])
            self.assertIn("chahiye", conditional["reason"])
            self.assertNotIn("realized_share", conditional)

    def test_pool_too_small_is_unavailable_with_a_reason(self):
        huge = ScenarioSpec(min_bars=100, min_samples=10 ** 6)
        tree = self._tree(self.rows, 500, spec=huge)
        self.assertFalse(tree["available"])
        self.assertIn("outcomes", tree["reason"])

    def test_jump_walk_has_fatter_tail_than_gaussian_reference(self):
        rows = rows_from_bars(bars_from(jump_walk(1500)))
        sigmas = daily_sigmas(rows, 21)
        eps = [value for value in standardised_outcomes(rows, 5, sigmas) if value is not None]
        counts = partition(eps, 1.0, 2.0)
        self.assertGreater(counts[TAIL] / counts["n"], GAUSSIAN_REFERENCE[TAIL])


class TestState(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = ScenarioSpec(min_bars=100, min_samples=100, regime_min_samples=20)
        cls.bars = bars_from(gaussian_walk(600, seed=5))
        cls.state = scenario_state("EURUSD", cls.bars, AS_OF, spec=cls.spec)

    def test_state_does_not_change_when_bars_after_as_of_change(self):
        as_of = self.bars[499]["time"][:10]
        base = scenario_state("EURUSD", self.bars, as_of, spec=self.spec)
        altered = [dict(bar) for bar in self.bars]
        for spot in range(500, len(altered)):
            altered[spot] = dict(altered[spot], close=altered[spot]["close"] * 1.7)
        self.assertEqual(
            base["horizons"], scenario_state("EURUSD", altered, as_of, spec=self.spec)["horizons"]
        )

    def test_bars_after_as_of_are_dropped(self):
        as_of = self.bars[399]["time"][:10]
        state = scenario_state("EURUSD", self.bars, as_of, spec=self.spec)
        self.assertEqual(state["observations"], 400)
        self.assertEqual(state["data_through"], as_of)

    def test_short_history_is_unavailable(self):
        state = scenario_state("EURUSD", bars_from(gaussian_walk(60)), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("bars", state["reason"])

    def test_no_merged_scenario_or_probability_at_the_top_level(self):
        self.assertNotIn("scenarios", self.state)
        self.assertNotIn("likelihood", self.state)
        self.assertNotIn("probability", self.state)
        self.assertEqual(set(self.state["horizons"]), {"1w", "1m", "3m"})
        for item in self.state["horizons"].values():
            self.assertEqual(set(item["scenarios"]), set(SCENARIO_ORDER))

    def test_state_link_reflects_the_horizon_label(self):
        for name, item in self.state["horizons"].items():
            label = self.state["context"]["timeframe"]["labels"].get(name)
            base_link = item["scenarios"][BASE]["state_link"]
            self.assertEqual(base_link["state_label"], label)
            if label is not None:
                self.assertEqual(base_link["agrees"], label == "flat")
            tail_link = item["scenarios"][TAIL]["state_link"]
            self.assertIsNone(tail_link["agrees"])

    def test_positioning_does_not_change_likelihood_only_links(self):
        without = scenario_state("EURUSD", self.bars, AS_OF, spec=self.spec)
        with_crowd = scenario_state(
            "EURUSD", self.bars, AS_OF, crowding=crowding_short(), spec=self.spec
        )
        for name in ("1w", "1m", "3m"):
            for scenario_name in SCENARIO_ORDER:
                left = without["horizons"][name]["scenarios"][scenario_name]["likelihood"]
                right = with_crowd["horizons"][name]["scenarios"][scenario_name]["likelihood"]
                self.assertEqual(left, right)
        upside = with_crowd["horizons"]["1w"]["scenarios"][UPSIDE]["positioning_link"]
        downside = with_crowd["horizons"]["1w"]["scenarios"][DOWNSIDE]["positioning_link"]
        tail = with_crowd["horizons"]["1w"]["scenarios"][TAIL]["positioning_link"]
        base = with_crowd["horizons"]["1w"]["scenarios"][BASE]["positioning_link"]
        self.assertEqual(upside["relation"], "tailwind")
        self.assertEqual(downside["relation"], "headwind")
        self.assertEqual(tail["relation"], "amplifier")
        self.assertEqual(base["relation"], "neutral")
        self.assertFalse(without["horizons"]["1w"]["scenarios"][UPSIDE]["positioning_link"]["available"])

    def test_record_satisfies_the_schema_on_both_paths(self):
        validate(dict(self.state, schema=SCENARIO_STATE, schema_version=1))
        short = scenario_state("EURUSD", bars_from(gaussian_walk(60)), AS_OF)
        validate(dict(short, schema=SCENARIO_STATE, schema_version=1))

    def test_context_forwards_regime_and_timeframe_inputs(self):
        regime = self.state["context"]["regime"]
        timeframe = self.state["context"]["timeframe"]
        self.assertTrue(regime["available"])
        self.assertTrue(timeframe["available"])
        self.assertEqual(set(timeframe["labels"]), {"1w", "1m", "3m", "12m"})
        self.assertTrue(self.state["context"]["volatility"]["available"])
        self.assertFalse(self.state["context"]["positioning"]["available"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.eurusd_bars = bars("mt5_eurusd_d1_long")
        cls.gold_bars = bars("mt5_xauusd_d1")
        cls.eurusd = scenario_state("EURUSD", cls.eurusd_bars, AS_OF, crowding=crowding_short())
        cls.gold = scenario_state("XAUUSD", cls.gold_bars, AS_OF, crowding=crowding_short())

    def test_both_pairs_have_all_horizons_and_scenarios(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertEqual(set(state["horizons"]), {"1w", "1m", "3m"})
            for name, item in state["horizons"].items():
                self.assertTrue(item["available"], name)
                self.assertEqual(set(item["scenarios"]), set(SCENARIO_ORDER))
                self.assertGreater(item["pool"]["n"], 1000)
                for scenario_name in SCENARIO_ORDER:
                    self.assertTrue(item["scenarios"][scenario_name]["likelihood"]["available"])

    def test_realized_shares_sum_to_one_and_cover_the_range(self):
        for state in (self.eurusd, self.gold):
            for item in state["horizons"].values():
                total = 0.0
                for name in SCENARIO_ORDER:
                    likelihood = item["scenarios"][name]["likelihood"]
                    share = likelihood["realized_share"]
                    low, high = likelihood["range"]
                    self.assertLessEqual(low, share)
                    self.assertGreaterEqual(high, share)
                    total += share
                self.assertAlmostEqual(total, 1.0, delta=0.01)

    def test_tail_survives_on_real_data_and_fat_tails_show(self):
        for state in (self.eurusd, self.gold):
            for item in state["horizons"].values():
                tail = item["scenarios"][TAIL]["likelihood"]
                self.assertGreater(tail["realized_share"], 0.0)
                self.assertEqual(tail["gaussian_reference"], GAUSSIAN_REFERENCE[TAIL])
                split = tail["tail_split"]
                self.assertAlmostEqual(
                    split["down_share"] + split["up_share"], tail["realized_share"], delta=0.002
                )
        self.assertGreater(
            self.eurusd["horizons"]["1w"]["scenarios"][TAIL]["likelihood"]["realized_share"],
            GAUSSIAN_REFERENCE[TAIL],
        )
        self.assertGreater(
            self.gold["horizons"]["1m"]["scenarios"][TAIL]["likelihood"]["realized_share"],
            GAUSSIAN_REFERENCE[TAIL],
        )

    def test_scale_uses_21d_vol_for_short_horizons_and_63d_for_three_months(self):
        for state in (self.eurusd, self.gold):
            self.assertEqual(state["horizons"]["1w"]["scale"]["vol_basis"], "short")
            self.assertEqual(state["horizons"]["1m"]["scale"]["vol_basis"], "short")
            self.assertEqual(state["horizons"]["3m"]["scale"]["vol_basis"], "long")
            short = state["context"]["volatility"]["short_vol"]
            long = state["context"]["volatility"]["long_vol"]
            self.assertAlmostEqual(
                state["horizons"]["1w"]["scale"]["scale_pct"],
                round(short * math.sqrt(5 / 252), 4),
                places=3,
            )
            self.assertAlmostEqual(
                state["horizons"]["3m"]["scale"]["scale_pct"],
                round(long * math.sqrt(63 / 252), 4),
                places=3,
            )

    def test_triggers_are_observable_price_levels_on_real_data(self):
        for state in (self.eurusd, self.gold):
            close = state["reference"]["close"]
            for item in state["horizons"].values():
                base = item["scenarios"][BASE]
                upside = item["scenarios"][UPSIDE]
                downside = item["scenarios"][DOWNSIDE]
                tail = item["scenarios"][TAIL]
                self.assertLess(base["price_band"][0], close)
                self.assertGreater(base["price_band"][1], close)
                self.assertAlmostEqual(
                    upside["trigger"]["level_price"], base["price_band"][1], places=4
                )
                self.assertAlmostEqual(
                    downside["trigger"]["level_price"], base["price_band"][0], places=4
                )
                self.assertAlmostEqual(
                    upside["invalidation"]["level_price"], upside["trigger"]["level_price"]
                )
                self.assertAlmostEqual(
                    downside["invalidation"]["level_price"], downside["trigger"]["level_price"]
                )
                self.assertLess(tail["trigger"]["levels_price"]["low"], close)
                self.assertGreater(tail["trigger"]["levels_price"]["high"], close)

    def test_conditional_regime_cell_is_reported_when_deep_enough(self):
        for state in (self.eurusd, self.gold):
            for item in state["horizons"].values():
                for scenario in item["scenarios"].values():
                    conditional = scenario["likelihood"]["conditional_on_regime"]
                    if conditional["available"]:
                        self.assertGreaterEqual(conditional["n"], 60)
                        low, high = conditional["range"]
                        self.assertLessEqual(low, conditional["realized_share"])
                        self.assertGreaterEqual(high, conditional["realized_share"])
                    else:
                        self.assertNotIn("realized_share", conditional)

    def test_context_matches_one_and_two_outputs(self):
        labels = multi_timeframe_state("EURUSD", self.eurusd_bars, AS_OF)["horizons"]
        regime = market_regime_state("EURUSD", self.eurusd_bars, AS_OF)["regime"]
        self.assertEqual(self.eurusd["context"]["timeframe"]["labels"]["1w"], labels["1w"]["label"])
        self.assertEqual(self.eurusd["context"]["regime"]["regime"], regime)

    def test_positioning_link_uses_crowding_without_changing_likelihood(self):
        no_crowd = scenario_state("XAUUSD", self.gold_bars, AS_OF)
        with_crowd = self.gold
        self.assertEqual(
            no_crowd["horizons"]["1w"]["scenarios"][UPSIDE]["likelihood"],
            with_crowd["horizons"]["1w"]["scenarios"][UPSIDE]["likelihood"],
        )
        link = with_crowd["horizons"]["1w"]["scenarios"][UPSIDE]["positioning_link"]
        self.assertTrue(link["available"])
        self.assertEqual(link["relation"], "tailwind")


if __name__ == "__main__":
    unittest.main()
