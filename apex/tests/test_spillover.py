"""Tests for 05_positioning/09_contagion_spillover."""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "09_contagion_spillover"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import SPILLOVER_STATE, validate  # noqa: E402
from risk_appetite import monthly_from_bars, parse_fred  # noqa: E402
from spillover import (  # noqa: E402
    AMPLIFIES,
    DAMPENS,
    NO_LINK,
    TRANSMITS,
    UNSTABLE_SAMPLE,
    SpilloverSpec,
    align,
    beta,
    link,
    pct_returns,
    shock_months,
    spillover_state,
)

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"
MONTHS = [f"{2021 + index // 12:04d}-{index % 12 + 1:02d}" for index in range(36)]
SHOCK_AT = {3, 8, 15, 20, 27, 32}


def series_with(shock_ratio, calm_ratio):
    """Source mein shock mahine bare hain (magnitude 5), baqi chhote (1)."""
    source, target = [], []
    for index in range(36):
        size = 5.0 if index in SHOCK_AT else 1.0
        value = size if index % 2 == 0 else -size
        source.append(value)
        ratio = shock_ratio if index in SHOCK_AT else calm_ratio
        target.append(value * ratio)
    return source, target


class TestArithmetic(unittest.TestCase):
    def test_beta_recovers_a_known_slope(self):
        self.assertAlmostEqual(beta([2, 4, 6, 8], [1, 2, 3, 4]), 2.0, places=2)

    def test_beta_of_a_flat_source_is_undefined(self):
        self.assertIsNone(beta([1, 2, 3], [1, 1, 1]))

    def test_returns_are_percentage_changes(self):
        result = pct_returns([("2021-01", 100.0), ("2021-02", 110.0)])
        self.assertAlmostEqual(result["2021-02"], 10.0, places=6)

    def test_alignment_keeps_only_common_months(self):
        left = [("2021-01", 100.0), ("2021-02", 101.0), ("2021-03", 102.0)]
        right = [("2021-02", 50.0), ("2021-03", 51.0), ("2021-04", 52.0)]
        months, aligned = align({"left": left, "right": right})
        self.assertEqual(months, ["2021-03"])
        self.assertEqual(len(aligned["left"]), 1)

    def test_shock_months_are_the_largest_moves(self):
        source = [1.0, -1.0, 8.0, 1.0, -9.0, 1.0, 1.0, 1.0, 1.0, 1.0]
        months = [f"2021-{index + 1:02d}" for index in range(10)]
        shocks = shock_months(source, months, SpilloverSpec(shock_quantile=0.8))
        self.assertEqual(shocks, ["2021-03", "2021-05"])


class TestLinks(unittest.TestCase):
    def test_a_link_that_tightens_in_stress_is_amplification(self):
        source, target = series_with(shock_ratio=2.0, calm_ratio=0.05)
        row = link("A", "B", MONTHS, source, target, SpilloverSpec())
        self.assertEqual(row["label"], AMPLIFIES)
        self.assertGreater(row["amplification"], 2.0)
        self.assertTrue(row["same_sign"])

    def test_a_link_that_loosens_in_stress_is_damping(self):
        source, target = series_with(shock_ratio=0.05, calm_ratio=2.0)
        row = link("A", "B", MONTHS, source, target, SpilloverSpec())
        self.assertEqual(row["label"], DAMPENS)

    def test_a_weak_shock_beta_is_not_a_link(self):
        source, target = series_with(shock_ratio=0.05, calm_ratio=0.05)
        row = link("A", "B", MONTHS, source, target, SpilloverSpec())
        self.assertIn(row["label"], (NO_LINK, TRANSMITS))

    def test_a_source_without_variation_yields_no_beta(self):
        source = [1.0] * 30
        target = [1.0] * 30
        months = [f"2021-{index + 1:02d}" for index in range(30)]
        row = link("A", "B", months, source, target, SpilloverSpec())
        self.assertIsNone(row["shock_beta"])
        self.assertEqual(row["label"], NO_LINK)

    def test_a_link_that_flips_between_halves_is_unstable(self):
        source = [10.0 if index % 2 == 0 else -10.0 for index in range(36)]
        target = []
        for index in range(36):
            sign = 1.0 if index < 18 else -1.0
            target.append(source[index] * sign)
        row = link("A", "B", MONTHS, source, target, SpilloverSpec())
        self.assertEqual(row["label"], UNSTABLE_SAMPLE)

    def test_definitional_overlap_is_flagged_not_discovered(self):
        source, target = series_with(shock_ratio=1.0, calm_ratio=1.0)
        row = link("DXY", "EURUSD", MONTHS, source, target, SpilloverSpec())
        self.assertTrue(row["definitional_overlap"])

    def test_numeraire_links_are_flagged(self):
        source, target = series_with(shock_ratio=1.0, calm_ratio=1.0)
        row = link("DXY", "GOLD", MONTHS, source, target, SpilloverSpec())
        self.assertTrue(row["numeraire_shared"])
        self.assertFalse(row["definitional_overlap"])


class TestState(unittest.TestCase):
    def test_too_short_an_overlap_is_unavailable(self):
        short = [("2021-01", 100.0), ("2021-02", 101.0), ("2021-03", 102.0)]
        state = spillover_state(AS_OF, {"A": short, "B": short})
        self.assertFalse(state["available"])
        self.assertIn("months", state["reason"])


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

        cls.state = spillover_state(
            AS_OF,
            {
                "EURUSD": bars("mt5_eurusd_d1_long"),
                "GOLD": bars("mt5_xauusd_d1"),
                "SPX": fred("sp500"),
                "VIX": fred("vix"),
                "DXY": fred("dxy"),
                "UST10Y": fred("dgs10_monthly"),
            },
            SpilloverSpec(),
        )

    def test_the_capture_has_enough_months_to_build_a_table(self):
        self.assertTrue(self.state["available"])
        self.assertGreater(self.state["observations"], 48)

    def test_the_dollar_is_the_dominant_transmitter_and_that_is_flagged(self):
        self.assertEqual(self.state["transmitters"][0][0], "DXY")
        gold_link = next(
            row for row in self.state["links"] if (row["source"], row["target"]) == ("DXY", "GOLD")
        )
        self.assertTrue(gold_link["numeraire_shared"])

    def test_every_link_carries_a_label_and_a_reason_to_doubt_it(self):
        for row in self.state["links"]:
            self.assertIn(
                row["label"], (TRANSMITS, AMPLIFIES, DAMPENS, NO_LINK, UNSTABLE_SAMPLE)
            )
            self.assertIn("definitional_overlap", row)

    def test_no_link_is_claimed_between_every_pair(self):
        strong = [row for row in self.state["links"] if row["label"] in (TRANSMITS, AMPLIFIES)]
        self.assertLess(len(strong), len(self.state["links"]))

    def test_the_record_says_the_network_is_not_a_forecast(self):
        self.assertIn("transmission table", self.state["limits"]["not_a_forecast"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=SPILLOVER_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
