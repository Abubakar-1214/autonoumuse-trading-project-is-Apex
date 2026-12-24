"""Tests for 04_rates/03_fx_forward.

Swap arithmetic on the real symbol terms, rate carry, aur teen deviation labels.
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "03_fx_forward"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import CARRY_STATE, validate  # noqa: E402
from forward_carry import (  # noqa: E402
    ASYMMETRIC,
    KIND_FX,
    KIND_METAL,
    MARKUP,
    MATCHES,
    NO_BENCHMARK,
    CarrySpec,
    carry_state,
    deviation,
    expected_long_carry,
    parse_estr,
    swap_terms,
    verdict,
)
from risk_appetite import parse_fred  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def info(swap_long, swap_short, point=1e-5, price=1.0):
    return {
        "point": point,
        "bid": price,
        "swap_long": swap_long,
        "swap_short": swap_short,
        "swap_mode": 1,
        "swap_rollover3days": 3,
    }


class TestSwapTerms(unittest.TestCase):
    def test_a_point_is_worth_point_over_price(self):
        terms = swap_terms(info(-5.7, 0.0, point=1e-5, price=1.0))
        self.assertAlmostEqual(terms["long"]["pct_per_night"], -0.0057, places=6)

    def test_annualisation_multiplies_by_nights(self):
        terms = swap_terms(info(-5.7, 0.0, point=1e-5, price=1.0), CarrySpec(nights_per_year=365))
        self.assertAlmostEqual(terms["long"]["pct_per_year"], -2.081, places=3)

    def test_no_price_means_swap_is_unavailable(self):
        self.assertFalse(swap_terms(info(-5.7, 0.0, price=0.0))["available"])

    def test_a_five_digit_symbol_is_flagged_as_points_not_pips(self):
        self.assertTrue(swap_terms(info(-5.7, 0.0, point=1e-5, price=1.1))["point_is_not_a_pip"])
        self.assertFalse(swap_terms(info(-5.7, 0.0, point=1e-4, price=1.1))["point_is_not_a_pip"])


class TestCarry(unittest.TestCase):
    def test_long_base_earns_base_minus_quote(self):
        self.assertAlmostEqual(expected_long_carry(2.44, 4.03), -1.59, places=2)

    def test_missing_rate_means_no_expectation(self):
        self.assertIsNone(expected_long_carry(None, 4.03))

    def test_deviation_is_reported_in_basis_points(self):
        self.assertAlmostEqual(deviation(-1.95, -1.59), -36.0, places=1)


class TestVerdict(unittest.TestCase):
    def test_a_swap_matching_rates_is_not_flagged(self):
        swap = swap_terms(info(-4.356, 4.356), CarrySpec())
        self.assertEqual(verdict(swap, -1.59)["label"], MATCHES)

    def test_a_favourable_long_side_does_not_excuse_the_short_side(self):
        swap = swap_terms(info(-2.178, 2.178), CarrySpec())
        result = verdict(swap, -1.59)
        self.assertEqual(result["label"], MARKUP)
        self.assertGreater(result["long_deviation_bp"], 0)
        self.assertLess(result["short_deviation_bp"], 0)

    def test_a_one_sided_markup_is_named_markup(self):
        swap = swap_terms(info(-5.2, 5.2), CarrySpec())
        result = verdict(swap, -1.59)
        self.assertEqual(result["label"], MARKUP)
        self.assertLess(result["long_deviation_bp"], 0)

    def test_a_missing_benchmark_is_reported(self):
        swap = swap_terms(info(-4.356, 4.356), CarrySpec())
        self.assertEqual(verdict(swap, None)["label"], "unavailable")

    def test_one_sided_swap_is_asymmetric(self):
        swap = swap_terms(info(-5.7, 0.0, point=1e-5, price=1.06659))
        result = verdict(swap, -1.59)
        self.assertEqual(result["label"], ASYMMETRIC)
        self.assertGreaterEqual(result["asymmetry"], 0.5)


class TestState(unittest.TestCase):
    def test_forward_points_are_declared_unavailable(self):
        state = carry_state("EURUSD", info(-5.7, 0.0, price=1.06659), 2.44, 4.03, AS_OF)
        self.assertFalse(state["forward_points"]["available"])
        self.assertIn("approved source", state["forward_points"]["reason"])

    def test_uip_is_not_claimed_to_be_measured(self):
        state = carry_state("EURUSD", info(-5.7, 0.0, price=1.06659), 2.44, 4.03, AS_OF)
        self.assertFalse(state["uip"]["measured"])

    def test_metal_carry_has_no_rate_benchmark(self):
        state = carry_state("XAUUSD", info(-468.3, 0.0, point=1e-3, price=3656.9), None, 4.03, AS_OF, kind=KIND_METAL)
        self.assertEqual(state["verdict"]["label"], NO_BENCHMARK)


class TestEstr(unittest.TestCase):
    def test_the_ecb_csv_is_read_without_its_header(self):
        text = (
            "KEY,FREQ,BENCHMARK_ITEM,DATA_TYPE_EST,TIME_PERIOD,OBS_VALUE\n"
            "EST.B.EU000A2X2A25.WT,B,EU000A2X2A25,WT,2026-12-16,2.44\n"
            "EST.B.EU000A2X2A25.WT,B,EU000A2X2A25,WT,2026-12-17,2.443\n"
        )
        self.assertEqual(parse_estr(text), [("2026-12-16", 2.44), ("2026-12-17", 2.443)])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.swaps = json.loads((FIXTURES / "mt5_swaps.json").read_text(encoding="utf-8"))["symbols"]
        cls.estr = parse_estr((FIXTURES / "ecb_estr_daily.csv").read_text(encoding="utf-8"))
        cls.sofr = parse_fred(
            json.loads((FIXTURES / "fred_sofr.json").read_text(encoding="utf-8"))
        )
        cls.fx = carry_state(
            "EURUSD", cls.swaps["EURUSDm"], cls.estr[-1][1], cls.sofr[-1][1], AS_OF, kind=KIND_FX
        )
        cls.gold = carry_state(
            "XAUUSD", cls.swaps["XAUUSDm"], None, cls.sofr[-1][1], AS_OF, kind=KIND_METAL
        )

    def test_the_broker_charges_carry_on_the_long_side(self):
        self.assertLess(self.fx["swap"]["long"]["pct_per_year"], 0)

    def test_the_carry_does_not_match_the_rate_differential(self):
        self.assertEqual(self.fx["verdict"]["label"], ASYMMETRIC)
        self.assertLess(self.fx["deviation"]["long_deviation_bp"], 0)

    def test_the_short_side_pays_nothing_in_this_account(self):
        self.assertEqual(self.fx["swap"]["short"]["pct_per_year"], 0.0)

    def test_gold_carry_is_reported_without_a_rate_benchmark(self):
        self.assertLess(self.gold["swap"]["long"]["pct_per_year"], -1.0)
        self.assertEqual(self.gold["verdict"]["label"], NO_BENCHMARK)

    def test_the_fixture_declares_point_sizes(self):
        self.assertEqual(self.swaps["EURUSDm"]["point"], 1e-05)
        self.assertEqual(self.swaps["XAUUSDm"]["point"], 0.001)

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.fx, schema=CARRY_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
