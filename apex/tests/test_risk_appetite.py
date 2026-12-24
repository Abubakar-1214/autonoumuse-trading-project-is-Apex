"""Tests for 04_rates/09_risk_appetite.

The arithmetic on synthetic series, then the real FRED/MT5 captures — including the
guard that matters most: no haven ranking from a single stress episode.
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import RISK_STATE, validate  # noqa: E402
from risk_appetite import (  # noqa: E402
    CONDITIONAL,
    HAVEN,
    MIXED,
    NEUTRAL,
    RISK_ASSET,
    RISK_OFF,
    RISK_ON,
    UNRANKED,
    RiskSpec,
    appetite,
    defensive_score,
    haven_ranking,
    monthly_from_bars,
    parse_fred,
    quantile,
    regime,
    returns,
    risk_state,
    stress_months,
)

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def months(values, start=2021):
    return [(f"{start + (index // 12):04d}-{index % 12 + 1:02d}", value) for index, value in enumerate(values)]


class TestQuantile(unittest.TestCase):
    def test_median_of_an_odd_series_is_the_middle(self):
        self.assertEqual(quantile([1, 2, 3, 4, 5], 0.5), 3)

    def test_interpolates_between_two_points(self):
        self.assertAlmostEqual(quantile([0, 10], 0.25), 2.5)

    def test_single_value_is_returned_for_any_quantile(self):
        self.assertEqual(quantile([7], 0.9), 7)


class TestRegime(unittest.TestCase):
    def test_a_top_decile_reading_is_stressed(self):
        history = list(range(1, 21))
        self.assertEqual(regime(20, history), "stressed")

    def test_a_bottom_reading_is_calm(self):
        history = list(range(1, 21))
        self.assertEqual(regime(1, history), "calm")

    def test_nothing_to_compare_means_no_regime(self):
        self.assertIsNone(regime(20, []))


class TestReturns(unittest.TestCase):
    def test_returns_are_percent_changes_not_differences(self):
        rows = [("2021-01", 100.0), ("2021-02", 110.0)]
        self.assertEqual(returns(rows), [("2021-02", 10.0)])

    def test_a_zero_base_is_skipped(self):
        rows = [("2021-01", 0.0), ("2021-02", 5.0)]
        self.assertEqual(returns(rows), [])


class TestAppetite(unittest.TestCase):
    def test_two_of_three_risk_off_components_make_a_risk_off_state(self):
        components = [
            {"stance": RISK_OFF},
            {"stance": RISK_OFF},
            {"stance": RISK_ON},
        ]
        result = appetite(components)
        self.assertEqual(result["label"], RISK_OFF)
        self.assertAlmostEqual(result["agreement"], 0.67, places=2)

    def test_a_three_way_split_is_mixed_not_a_guess(self):
        components = [{"stance": RISK_OFF}, {"stance": RISK_ON}, {"stance": NEUTRAL}]
        self.assertEqual(appetite(components)["label"], MIXED)

    def test_no_usable_component_is_mixed(self):
        self.assertEqual(appetite([{"stance": None}])["label"], MIXED)


class TestEpisodes(unittest.TestCase):
    def test_consecutive_stress_months_are_one_episode(self):
        vix = [10, 10, 10, 40, 40, 10, 10, 10, 10, 40, 10]
        _, episodes = stress_months(months(vix), RiskSpec(stress_quantile=0.85))
        self.assertEqual(episodes, [["2021-04", "2021-05"], ["2021-10"]])

    def test_too_short_a_capture_yields_no_episodes(self):
        self.assertEqual(stress_months(months([20, 21, 22]), RiskSpec()), ([], []))


class TestHavenGuard(unittest.TestCase):
    def test_one_episode_does_not_crown_a_haven(self):
        vix = [10] * 10 + [40]
        assets = {"equity": months([100] * 11), "gold": months([100] * 11)}
        result = haven_ranking(assets, months(vix), RiskSpec(min_episodes=3))
        self.assertFalse(result["ranked"])
        self.assertEqual(result["label"], UNRANKED)
        self.assertIn("episode", result["reason"])

    def test_a_haven_needs_a_positive_score(self):
        scored = defensive_score([("2021-01", -5.0), ("2021-02", 2.0)], {"2021-01"}, {"2021-02"})
        self.assertAlmostEqual(scored["score"], -7.0)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def fred(name):
            return parse_fred(
                json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8"))
            )

        bars = json.loads((FIXTURES / "mt5_xauusd_d1.json").read_text(encoding="utf-8"))["bars"]
        cls.vix = fred("vix")
        cls.state = risk_state(
            AS_OF, cls.vix, fred("credit"), fred("sp500"), fred("dxy"), monthly_from_bars(bars)
        )

    def test_the_ranking_is_published_because_there_are_enough_episodes(self):
        self.assertTrue(self.state["haven"]["ranked"])
        self.assertGreaterEqual(self.state["haven"]["episodes"], 3)

    def test_equity_behaves_like_a_risk_asset_in_stress(self):
        equity = next(row for row in self.state["haven"]["ranking"] if row["asset"] == "equity")
        self.assertEqual(equity["label"], RISK_ASSET)
        self.assertLess(equity["score"], 0)

    def test_every_asset_is_compared_over_the_same_months(self):
        self.assertEqual(
            {row["asset"] for row in self.state["haven"]["ranking"]},
            {"equity", "gold", "dollar"},
        )
        self.assertGreater(self.state["haven"]["months_compared"], 12)

    def test_ranking_is_sorted_by_score(self):
        scores = [row["score"] for row in self.state["haven"]["ranking"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_appetite_is_a_majority_not_a_blend(self):
        self.assertIn(self.state["appetite"]["label"], (RISK_OFF, RISK_ON, NEUTRAL, MIXED))
        self.assertGreaterEqual(self.state["appetite"]["agreement"], 0.5)

    def test_the_dollar_is_not_asserted_to_be_a_permanent_haven(self):
        dollar = next(row for row in self.state["haven"]["ranking"] if row["asset"] == "dollar")
        self.assertIn(dollar["label"], (HAVEN, CONDITIONAL, RISK_ASSET))
        self.assertIsNotNone(dollar["episode_hit_rate"])

    def test_missing_inputs_are_named_in_the_limits(self):
        self.assertIn("JPY", self.state["limits"]["missing"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=RISK_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
