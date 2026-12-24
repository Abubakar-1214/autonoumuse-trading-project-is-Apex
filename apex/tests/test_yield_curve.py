"""Tests for 04_rates/01_yield_curve.

Two layers: the arithmetic on synthetic curves, then the real FRED/ECB captures.
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "01_yield_curve"))

from records import CURVE_STATE, validate  # noqa: E402
from yield_curve import (  # noqa: E402
    FLAT,
    INFLATION_EXPECTATIONS,
    INVERTED,
    MIXED,
    NORMAL,
    REAL_YIELD,
    STEEP,
    UNCHANGED,
    curve_state,
    decompose,
    driver,
    parse_levels,
    relative,
    shape,
)

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def months(values):
    return [(f"2025-{index + 1:02d}", value) for index, value in enumerate(values)]


class TestShape(unittest.TestCase):
    def test_negative_slope_is_inverted(self):
        self.assertEqual(shape(-0.4), INVERTED)

    def test_tiny_slope_is_flat(self):
        self.assertEqual(shape(0.1), FLAT)

    def test_moderate_slope_is_normal(self):
        self.assertEqual(shape(0.6), NORMAL)

    def test_large_slope_is_steep(self):
        self.assertEqual(shape(1.6), STEEP)


class TestDecomposition(unittest.TestCase):
    def test_nominal_splits_into_real_and_breakeven(self):
        result = decompose(4.93, 2.78, 2.15)
        self.assertTrue(result["available"])
        self.assertAlmostEqual(result["residual"], 0.0, places=4)

    def test_a_missing_input_is_unavailable(self):
        self.assertFalse(decompose(4.93, None, 2.15)["available"])


class TestDriver(unittest.TestCase):
    def test_a_real_yield_led_rise_is_named_so(self):
        self.assertEqual(driver(40.0, 35.0, 5.0)["label"], REAL_YIELD)

    def test_a_breakeven_led_rise_is_named_so(self):
        self.assertEqual(driver(40.0, 5.0, 35.0)["label"], INFLATION_EXPECTATIONS)

    def test_a_mixed_move_is_named_mixed(self):
        self.assertEqual(driver(40.0, 20.0, 20.0)["label"], MIXED)

    def test_a_small_move_is_not_attributed(self):
        self.assertEqual(driver(2.0, 1.0, 1.0)["label"], UNCHANGED)


class TestCurveState(unittest.TestCase):
    def test_slope_and_shape_come_from_the_levels(self):
        state = curve_state("USD", months([4.9, 4.93]), months([4.7, 4.74]), AS_OF)
        self.assertAlmostEqual(state["slope"], 0.19, places=3)
        self.assertEqual(state["shape"], FLAT)

    def test_missing_series_is_reported_not_filled(self):
        self.assertFalse(curve_state("USD", [], months([4.7]), AS_OF)["available"])

    def test_no_breakeven_capture_means_no_driver(self):
        state = curve_state("EUR", months([3.2]), months([2.9]), AS_OF)
        self.assertFalse(state["decomposition"]["available"])
        self.assertEqual(state["driver"]["label"], UNCHANGED)


class TestParse(unittest.TestCase):
    def test_csv_rows_are_read_without_the_headers(self):
        text = (
            "KEY,FREQ,CURRENCY,PERIOD,VALUE\n"
            "YC,B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y,B,U2,2026-11,3.10\n"
            "YC,B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y,B,U2,2026-12,3.21\n"
        )
        self.assertEqual(parse_levels(text), [("2026-11", 3.10), ("2026-12", 3.21)])

    def test_fred_missing_values_are_dropped(self):
        doc = {
            "observations": [
                {"date": "2026-11-01", "value": "4.90"},
                {"date": "2026-12-01", "value": "."},
            ]
        }
        self.assertEqual(parse_levels(doc), [("2026-11", 4.90)])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def fred(name):
            return parse_levels(
                json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8"))
            )

        def ecb(name):
            return parse_levels((FIXTURES / f"{name}.csv").read_text(encoding="utf-8"))

        cls.usd = curve_state(
            "USD",
            fred("dgs10_monthly"),
            fred("dgs2_monthly"),
            AS_OF,
            nominal_rows=fred("dgs10_monthly"),
            real_rows=fred("dfii10_monthly"),
            breakeven_rows=fred("t10yie_monthly"),
        )
        cls.eur = curve_state("EUR", ecb("ecb_10y"), ecb("ecb_2y"), AS_OF)
        cls.view = relative(cls.usd, cls.eur)

    def test_the_us_curve_is_captured_with_its_split(self):
        self.assertTrue(self.usd["available"])
        self.assertTrue(self.usd["decomposition"]["available"])
        self.assertEqual(self.usd["decomposition"]["residual"], 0.0)

    def test_the_us_driver_is_attributed_to_real_yields(self):
        self.assertEqual(self.usd["driver"]["label"], REAL_YIELD)

    def test_both_curves_are_flat_on_this_date(self):
        self.assertEqual(self.usd["shape"], FLAT)
        self.assertEqual(self.eur["shape"], FLAT)

    def test_the_differential_is_positive_for_the_dollar(self):
        self.assertGreater(self.view["long_differential"], 0)
        self.assertIn("not a clean rate spread", self.view["caveat"])

    def test_yields_are_rounded_for_comparison(self):
        self.assertEqual(self.eur["long_yield"], round(self.eur["long_yield"], 3))
        self.assertEqual(self.eur["short_yield"], round(self.eur["short_yield"], 3))

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.usd, schema=CURVE_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
