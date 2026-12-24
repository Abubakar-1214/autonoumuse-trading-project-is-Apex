"""Tests for 04_rates/08_dollar_funding."""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "08_dollar_funding"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import FUNDING_STATE, validate  # noqa: E402
from dollar_funding import (  # noqa: E402
    BENIGN,
    CALM,
    DOLLAR_ONLY,
    DOLLAR_SQUEEZE,
    FUNDING_ONLY,
    MIXED,
    NEUTRAL,
    STRESSED,
    STRONG,
    TIGHT,
    WEAK,
    FundingSpec,
    cycle,
    dollar_regime,
    episodes,
    funding_regime,
    funding_state,
    quantile,
    spread_series,
)
from risk_appetite import parse_fred  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def months(values, start=2021):
    return [(f"{start + (index // 12):04d}-{index % 12 + 1:02d}", value) for index, value in enumerate(values)]


class TestSpread(unittest.TestCase):
    def test_spread_is_market_minus_policy_in_basis_points(self):
        result = spread_series(months([4.03]), months([3.88]))
        self.assertEqual(result, [("2021-01", 15.0)])

    def test_only_shared_months_are_used(self):
        market = months([4.00, 4.10])
        policy = [("2021-02", 3.90)]
        self.assertEqual(spread_series(market, policy), [("2021-02", 20.0)])


class TestRegime(unittest.TestCase):
    def test_top_decile_spread_is_stressed(self):
        history = [float(value) for value in range(1, 21)]
        self.assertEqual(funding_regime(20.0, history), STRESSED)

    def test_middle_spread_is_tight(self):
        history = [float(value) for value in range(1, 21)]
        self.assertEqual(funding_regime(14.0, history), TIGHT)

    def test_low_spread_is_calm(self):
        history = [float(value) for value in range(1, 21)]
        self.assertEqual(funding_regime(2.0, history), CALM)

    def test_a_strong_dollar_is_named_strong(self):
        history = [float(value) for value in range(1, 21)]
        self.assertEqual(dollar_regime(20.0, history), STRONG)
        self.assertEqual(dollar_regime(1.0, history), WEAK)
        self.assertEqual(dollar_regime(10.0, history), NEUTRAL)


class TestEpisodes(unittest.TestCase):
    def test_runs_of_extreme_spread_are_clustered(self):
        spread = months([1, 1, 1, 1, 1, 1, 1, 1, 1, 30, 40, 1, 1, 1, 1, 1, 1, 1, 1, 1, 50])
        runs = episodes(spread, [value for _, value in spread], FundingSpec())
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0], ["2021-10", "2021-11"])

    def test_no_history_means_no_episodes(self):
        self.assertEqual(episodes([], []), [])


class TestCycle(unittest.TestCase):
    def test_strong_dollar_and_tight_funding_is_a_squeeze(self):
        self.assertEqual(cycle(STRONG, STRESSED)["label"], DOLLAR_SQUEEZE)

    def test_tight_funding_alone_is_not_a_dollar_story(self):
        self.assertEqual(cycle(NEUTRAL, TIGHT)["label"], FUNDING_ONLY)

    def test_strong_dollar_alone_is_not_a_funding_story(self):
        self.assertEqual(cycle(STRONG, CALM)["label"], DOLLAR_ONLY)

    def test_weak_dollar_with_calm_funding_is_benign(self):
        self.assertEqual(cycle(WEAK, CALM)["label"], BENIGN)

    def test_missing_dimension_yields_no_verdict(self):
        self.assertIsNone(cycle(None, CALM)["label"])

    def test_neutral_and_calm_is_mixed_not_benign(self):
        self.assertEqual(cycle(NEUTRAL, CALM)["label"], MIXED)


class TestState(unittest.TestCase):
    def test_missing_sofr_is_unavailable_with_a_reason(self):
        state = funding_state(AS_OF, [], months([3.5]), months([100.0]))
        self.assertFalse(state["available"])
        self.assertIn("SOFR", state["reason"])

    def test_no_overlap_is_unavailable_rather_than_blank_numbers(self):
        state = funding_state(AS_OF, months([4.0], start=2021), [("2019-01", 2.0)], months([100.0]))
        self.assertFalse(state["available"])
        self.assertIn("overlap", state["reason"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def fred(name):
            return parse_fred(
                json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8"))
            )

        cls.state = funding_state(AS_OF, fred("sofr"), fred("fedfunds"), fred("dxy"), FundingSpec())

    def test_the_spread_is_computed_from_both_rates(self):
        self.assertTrue(self.state["available"])
        expected = round(
            (self.state["market_rate"]["value"] - self.state["policy_rate"]["value"]) * 100.0, 2
        )
        self.assertAlmostEqual(self.state["spread"]["value_bp"], expected, places=2)

    def test_the_regime_is_a_percentile_of_its_own_history(self):
        spread = self.state["spread"]
        self.assertGreater(spread["history_months"], 40)
        self.assertGreaterEqual(spread["percentile"], 0.0)
        self.assertLessEqual(spread["percentile"], 1.0)
        self.assertIn(spread["regime"], (CALM, TIGHT, STRESSED))

    def test_the_base_currency_is_not_assumed_to_be_a_haven(self):
        limits = self.state["limits"]
        self.assertIn("basis", limits["basis"])
        self.assertIn("reserves", limits["reserves"])

    def test_monthly_resolution_limits_are_declared(self):
        self.assertIn("intraday", self.state["limits"]["resolution"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=FUNDING_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
