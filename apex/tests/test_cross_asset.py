"""Tests for 04_rates/07_cross_asset.

The arithmetic on constructed series, then the real EURUSD/FRED/MT5 captures.
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "07_cross_asset"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import CROSSASSET_STATE, validate  # noqa: E402
from cross_asset import (  # noqa: E402
    REGIME_DEPENDENT,
    STABLE,
    UNSTABLE,
    CrossAssetSpec,
    align,
    beta,
    dependency,
    pearson,
    returns,
    rolling_correlations,
    stability,
)
from risk_appetite import RiskSpec, monthly_from_bars, parse_fred, stress_months  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def month_key(index):
    year = 2021 + index // 12
    return f"{year:04d}-{index % 12 + 1:02d}"


def levels_from(changes, start=100.0):
    rows = [(month_key(0), start)]
    level = start
    for index, change in enumerate(changes, start=1):
        level *= 1 + change / 100.0
        rows.append((month_key(index), level))
    return rows


class TestArithmetic(unittest.TestCase):
    def test_pearson_is_one_for_a_perfect_pair(self):
        self.assertAlmostEqual(pearson([1, 2, 3, 4], [2, 4, 6, 8]), 1.0, places=3)

    def test_pearson_is_minus_one_when_it_inverts(self):
        self.assertAlmostEqual(pearson([1, 2, 3, 4], [4, 3, 2, 1]), -1.0, places=3)

    def test_no_variance_means_no_correlation(self):
        self.assertIsNone(pearson([1, 1, 1, 1], [1, 2, 3, 4]))

    def test_beta_is_the_slope_not_the_correlation(self):
        self.assertAlmostEqual(beta([2, 4, 6, 8], [1, 2, 3, 4]), 2.0, places=2)

    def test_returns_are_percent_changes(self):
        self.assertEqual(returns([("2021-01", 100.0), ("2021-02", 105.0)]), {"2021-02": 5.0})


class TestAlign(unittest.TestCase):
    def test_only_common_months_survive(self):
        left = levels_from([1.0, 1.0, 1.0])
        right = levels_from([1.0, 1.0])[1:]
        aligned, months = align({"left": left, "right": right})
        self.assertEqual(months, sorted(set(returns(left)) & set(returns(right))))
        self.assertEqual(len(aligned["left"]), len(months))


class TestStability(unittest.TestCase):
    def test_a_window_series_that_never_flips_has_zero_flips(self):
        result = stability([0.4, 0.5, 0.6])
        self.assertEqual(result["flips"], 0)
        self.assertEqual(result["share_positive"], 1.0)

    def test_sign_changes_are_counted(self):
        result = stability([0.4, -0.2, -0.1, 0.3])
        self.assertEqual(result["flips"], 2)


class TestLabels(unittest.TestCase):
    def test_a_strong_stable_relation_is_labelled_stable(self):
        driver = levels_from([1.0, -1.0, 1.5, -0.5, 1.0, -1.5, 0.5, -1.0, 1.0, -0.5, 1.2, -1.0, 0.8, -1.1])
        dependent = levels_from([2.0, -2.0, 3.0, -1.0, 2.0, -3.0, 1.0, -2.0, 2.0, -1.0, 2.4, -2.0, 1.6, -2.2])
        state = dependency("EURUSD", dependent, {"driver": driver}, CrossAssetSpec(window=6))
        self.assertEqual(state["drivers"][0]["label"], STABLE)
        self.assertIn("driver", state["usable_drivers"])

    def test_a_weak_relation_is_labelled_unstable(self):
        driver = levels_from([1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0])
        dependent = levels_from([0.3, -1.0, -0.4, 1.0, 0.2, -1.0, 0.5, 1.0, -0.3, -1.0, 0.4, 1.0])
        state = dependency("EURUSD", dependent, {"driver": driver}, CrossAssetSpec(window=6))
        self.assertEqual(state["drivers"][0]["label"], UNSTABLE)

    def test_opposite_regime_signs_beat_a_stable_rolling_average(self):
        calm = [1.0, -1.0, 1.2, -0.8, 1.0, -1.2, 0.8, -1.0, 1.0, -0.6, 1.1, -1.0,
                0.9, -1.1, 1.0, -0.9, 1.2, -1.0, 0.8, -1.0, 1.0, -1.0, 1.1, -0.9,
                1.0, -1.1, 0.9, -1.0, 1.0, -0.8, 1.1, -1.0, 1.0, -1.0, 1.0, -0.9]
        stress = [-1.0, 1.0, -1.2, 0.8, -1.0, 1.2, -0.8, 1.0, -1.0, 0.6, -1.1, 1.0]
        driver = levels_from(calm + stress)
        dependent = levels_from(
            [value * 1.5 for value in calm] + [-value * 1.5 for value in stress]
        )
        stress_months = [month_key(index) for index in range(37, 49)]
        state = dependency(
            "EURUSD", dependent, {"driver": driver}, CrossAssetSpec(window=12),
            stress_months=stress_months,
        )
        row = state["drivers"][0]
        self.assertEqual(row["label"], REGIME_DEPENDENT)
        self.assertIn("sign", row["why"])

    def test_a_short_overlap_is_reported_not_computed(self):
        state = dependency(
            "EURUSD", levels_from([1.0, 1.0]), {"driver": levels_from([1.0, 1.0])}, CrossAssetSpec()
        )
        self.assertFalse(state["drivers"][0]["available"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def fred(name):
            return parse_fred(
                json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8"))
            )

        def bars(name):
            document = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
            return monthly_from_bars(document["bars"])

        vix = fred("vix")
        _, episodes = stress_months(vix, RiskSpec())
        cls.stress = [month for episode in episodes for month in episode]
        cls.state = dependency(
            "EURUSD",
            bars("mt5_eurusd_d1_long"),
            {
                "equity": fred("sp500"),
                "credit": fred("credit"),
                "dollar": fred("dxy"),
                "gold": bars("mt5_xauusd_d1"),
                "us_10y": fred("dgs10_monthly"),
            },
            CrossAssetSpec(),
            stress_months=cls.stress,
            as_of=AS_OF,
        )

    def test_the_capture_is_long_enough_to_say_anything(self):
        self.assertGreater(self.state["observations"], 36)

    def test_the_dollar_relation_is_the_one_stable_dependency(self):
        dollar = next(row for row in self.state["drivers"] if row["driver"] == "dollar")
        self.assertEqual(dollar["label"], STABLE)
        self.assertLess(dollar["correlation"], -0.8)
        self.assertEqual(dollar["stability"]["flips"], 0)

    def test_equity_is_not_accepted_as_a_permanent_relation(self):
        equity = next(row for row in self.state["drivers"] if row["driver"] == "equity")
        self.assertNotEqual(equity["label"], STABLE)
        self.assertLess(equity["stability"]["share_positive"], 1.0)

    def test_per_driver_observations_differ_because_sources_differ(self):
        observations = {
            row["driver"]: row.get("observations")
            for row in self.state["drivers"]
            if row.get("available")
        }
        self.assertLess(observations["credit"], observations["dollar"])

    def test_every_row_carries_a_label_and_a_reason(self):
        for row in self.state["drivers"]:
            if not row.get("available"):
                continue
            self.assertIn(row["label"], (STABLE, REGIME_DEPENDENT, UNSTABLE))
            self.assertTrue(row["why"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=CROSSASSET_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
