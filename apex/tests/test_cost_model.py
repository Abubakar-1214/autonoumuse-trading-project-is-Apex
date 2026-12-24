"""Tests for 07_strategy/06_cost_model.

Sab se ahem baatein:

    * round_trip_bps breakdown ka sum hai — spread + slippage + commission + carry
    * jahan record nahi, wahan zero nahi chupke — conservative default + estimated flag
    * carry horizon aur side dono ke saath scale hota hai (long vs short alag)
    * stale ya future-dated source as_of par use nahi hota
"""

import json
import math
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "06_cost_model"))

from cost_model import (  # noqa: E402
    CostSpec,
    capacity_for,
    carry_component,
    cost_state,
    horizon_costs,
    slippage_component,
    spread_component,
)
from records import COST_MODEL, validate  # noqa: E402

AS_OF = "2026-12-20"
SPREAD_FILE = APEX / "02_microstructure" / "05_spread_state" / "spread" / "XAUUSD" / "2026-12-18.json"
IMPACT_FILE = APEX / "02_microstructure" / "08_market_impact" / "curves" / "XAUUSD.json"
FORWARD_DIR = APEX / "04_rates" / "03_fx_forward" / "forward"


def spread_payload(bps=0.549, bars=200, sessions=("London",), p95=0.551, day="2026-12-18"):
    return {
        "date": day,
        "record": {
            "bars": bars,
            "spread_bps_median": bps,
            "spread_bps_p95": p95,
            "baselines": {name: {} for name in sessions},
        },
    }


def impact_payload(y=0.6166, sigma=4.7207, band=(0.3594, 1.0304), calibrated=True, bars=199):
    return {
        "instrument": "XAUUSD",
        "calibration_source": "bar_volume_proxy",
        "curve": {
            "calibrated": calibrated,
            "model": "sqrt_law",
            "Y": y,
            "Y_band": list(band),
            "sigma_bps": sigma,
            "calibration_bars": bars,
        },
    }


def forward_payload(
    long_per_night=-0.012806,
    short_per_night=0.0,
    as_of="2026-12-19",
    verdict="no_rate_benchmark",
    expected=None,
    available=True,
):
    return {
        "pair": "XAUUSD",
        "as_of": as_of,
        "available": available,
        "kind": "metal_storage_carry",
        "swap": {
            "available": available,
            "long": {"pct_per_night": long_per_night, "pct_per_year": round(long_per_night * 365 * 100, 3)},
            "short": {"pct_per_night": short_per_night, "pct_per_year": round(short_per_night * 365 * 100, 3)},
        },
        "rates": {"expected_long_carry_pct": expected},
        "verdict": {"label": verdict},
    }


def gold_state(**kwargs):
    spec = kwargs.pop("spec", CostSpec())
    return cost_state(
        "XAUUSD",
        kwargs.pop("as_of", AS_OF),
        spread=kwargs.pop("spread", spread_payload()),
        impact=kwargs.pop("impact", impact_payload()),
        forward=kwargs.pop("forward", forward_payload()),
        spec=spec,
    )


class TestSpread(unittest.TestCase):
    def test_observed_record_is_used_and_flagged_thin(self):
        component = spread_component("XAUUSD", spread_payload(), AS_OF, CostSpec())
        self.assertEqual(component["bps"], 0.549)
        self.assertFalse(component["estimated"])
        self.assertTrue(component["thin_evidence"])
        self.assertEqual(component["sessions"], ["London"])
        self.assertEqual(component["record_date"], "2026-12-18")

    def test_deep_multi_session_record_is_not_thin(self):
        payload = spread_payload(bps=0.8, bars=1200, sessions=("Asia", "London", "NewYork"))
        component = spread_component("XAUUSD", payload, AS_OF, CostSpec())
        self.assertFalse(component["thin_evidence"])
        self.assertEqual(component["bps"], 0.8)

    def test_missing_record_falls_to_the_conservative_default(self):
        component = spread_component("EURUSD", None, AS_OF, CostSpec())
        self.assertEqual(component["bps"], 1.0)
        self.assertTrue(component["estimated"])
        self.assertTrue(component["thin_evidence"])
        self.assertEqual(component["source"], "conservative_default")
        self.assertIn("no spread record", component["reason"])

    def test_stale_and_future_records_are_refused(self):
        old = spread_component("XAUUSD", spread_payload(day="2026-12-01"), AS_OF, CostSpec())
        self.assertTrue(old["estimated"])
        self.assertIn("stale or future", old["reason"])
        future = spread_component("XAUUSD", spread_payload(day="2026-12-25"), AS_OF, CostSpec())
        self.assertTrue(future["estimated"])
        self.assertEqual(future["bps"], 1.5)

    def test_date_can_be_derived_from_rows_when_envelope_has_none(self):
        payload = {
            "record": {
                "bars": 200,
                "spread_bps_median": 0.549,
                "baselines": {"London": {}},
                "rows": [{"time": "2026-12-18T12:06:00Z", "spread_bps": 0.447}],
            }
        }
        component = spread_component("XAUUSD", payload, AS_OF, CostSpec())
        self.assertFalse(component["estimated"])
        self.assertEqual(component["record_date"], "2026-12-18")


class TestSlippage(unittest.TestCase):
    def test_sqrt_law_matches_the_curve_formula(self):
        spec = CostSpec()
        component = slippage_component("XAUUSD", 0.549, False, impact_payload(), spec)
        expected = spec.legs * 0.6166 * 4.7207 * math.sqrt(spec.base_participation)
        self.assertAlmostEqual(component["slippage_bps"], expected, places=4)
        self.assertEqual(component["model"], "sqrt_law")
        self.assertFalse(component["estimated"])
        self.assertTrue(component["thin_evidence"])
        self.assertLess(component["band_low_bps"], component["slippage_bps"])
        self.assertGreater(component["band_high_bps"], component["slippage_bps"])

    def test_no_curve_falls_to_spread_multiple_and_is_estimated(self):
        component = slippage_component("EURUSD", 1.0, True, None, CostSpec())
        self.assertEqual(component["model"], "spread_multiple")
        self.assertEqual(component["slippage_bps"], 1.0)
        self.assertTrue(component["estimated"])
        self.assertIn("no market-impact curve", component["reason"])

    def test_uncalibrated_curve_is_treated_as_missing(self):
        component = slippage_component("XAUUSD", 0.549, False, impact_payload(calibrated=False), CostSpec())
        self.assertEqual(component["model"], "spread_multiple")
        self.assertTrue(component["estimated"])


class TestCarry(unittest.TestCase):
    def test_negative_swap_becomes_positive_cost(self):
        carry = carry_component("XAUUSD", forward_payload(), AS_OF, CostSpec())
        self.assertTrue(carry["available"])
        self.assertFalse(carry["estimated"])
        self.assertGreater(carry["per_night_bps"]["long"], 0.0)
        self.assertEqual(carry["per_night_bps"]["short"], 0.0)
        self.assertAlmostEqual(carry["per_night_bps"]["long"], 1.2806, places=4)

    def test_gold_uses_broker_swap_even_without_rate_benchmark(self):
        carry = carry_component(
            "XAUUSD", forward_payload(verdict="no_rate_benchmark", expected=None), AS_OF, CostSpec()
        )
        self.assertTrue(carry["available"])
        self.assertFalse(carry["rate_benchmark"]["available"])
        self.assertGreater(carry["per_night_bps"]["long"], 0.0)
        self.assertIn("no rate-differential benchmark", carry["note"])

    def test_stale_forward_record_sets_carry_to_zero_and_flags_it(self):
        carry = carry_component("XAUUSD", forward_payload(as_of="2026-11-01"), AS_OF, CostSpec())
        self.assertFalse(carry["available"])
        self.assertTrue(carry["estimated"])
        self.assertEqual(carry["per_night_bps"], {"long": 0.0, "short": 0.0})
        self.assertIn("stale or future", carry["reason"])

    def test_missing_forward_record_is_unavailable_not_zero_cost(self):
        carry = carry_component("XAUUSD", None, AS_OF, CostSpec())
        self.assertFalse(carry["available"])
        self.assertTrue(carry["estimated"])
        self.assertIn("carry set to 0", carry["reason"])

    def test_positive_swap_is_a_credit_negative_cost(self):
        carry = carry_component(
            "EURUSD", forward_payload(long_per_night=0.002, short_per_night=-0.001), AS_OF, CostSpec()
        )
        self.assertLess(carry["per_night_bps"]["long"], 0.0)
        self.assertGreater(carry["per_night_bps"]["short"], 0.0)


class TestHorizons(unittest.TestCase):
    def test_breakdown_sums_to_round_trip(self):
        state = gold_state()
        for name, item in state["horizons"].items():
            for side, cell in item["sides"].items():
                total = (
                    cell["spread_bps"]
                    + cell["slippage_bps"]
                    + cell["commission_bps"]
                    + cell["carry_bps"]
                )
                self.assertAlmostEqual(total, cell["round_trip_bps"], places=6, msg=f"{name}/{side}")

    def test_min_edge_is_round_trip_plus_safety_margin(self):
        state = gold_state()
        for item in state["horizons"].values():
            for cell in item["sides"].values():
                self.assertGreater(cell["min_edge_bps"], cell["round_trip_bps"])
                self.assertAlmostEqual(
                    cell["min_edge_bps"], cell["round_trip_bps"] * 1.25, places=3
                )

    def test_carry_scales_with_holding_period(self):
        state = gold_state()
        long_1w = state["horizons"]["1w"]["sides"]["long"]["carry_bps"]
        long_1m = state["horizons"]["1m"]["sides"]["long"]["carry_bps"]
        long_3m = state["horizons"]["3m"]["sides"]["long"]["carry_bps"]
        self.assertAlmostEqual(long_1m, long_1w * 21 / 5, places=2)
        self.assertAlmostEqual(long_3m, long_1w * 63 / 5, places=2)
        self.assertEqual(state["horizons"]["1w"]["nights"], 7.0)

    def test_long_pays_carry_short_does_not_for_asymmetric_swap(self):
        state = gold_state()
        for item in state["horizons"].values():
            long_cell = item["sides"]["long"]
            short_cell = item["sides"]["short"]
            self.assertGreater(long_cell["round_trip_bps"], short_cell["round_trip_bps"])
            self.assertEqual(short_cell["carry_bps"], 0.0)

    def test_horizon_costs_rounding_is_consistent(self):
        item = horizon_costs(5, 0.549, 0.5822, 0.0, {"long": 1.2806, "short": 0.0}, CostSpec())
        self.assertEqual(item["days"], 5)
        self.assertEqual(item["nights"], 7.0)
        cell = item["sides"]["long"]
        self.assertEqual(
            round(
                cell["spread_bps"] + cell["slippage_bps"] + cell["commission_bps"] + cell["carry_bps"], 4
            ),
            cell["round_trip_bps"],
        )


class TestCapacity(unittest.TestCase):
    def test_max_participation_for_edge_earns_exactly_that_impact(self):
        spec = CostSpec()
        capacity = capacity_for("XAUUSD", impact_payload(), 0.549, spec)
        self.assertTrue(capacity["available"])
        self.assertTrue(capacity["thin_evidence"])
        per_unit = spec.legs * 0.6166 * 4.7207
        for edge_key, participation in capacity["max_participation_by_edge_bps"].items():
            impact = per_unit * math.sqrt(participation)
            self.assertAlmostEqual(impact, float(edge_key), places=2)

    def test_spread_dominance_point_matches_spread(self):
        spec = CostSpec()
        capacity = capacity_for("XAUUSD", impact_payload(), 0.549, spec)
        per_unit = spec.legs * 0.6166 * 4.7207
        self.assertAlmostEqual(
            per_unit * math.sqrt(capacity["spread_dominance_participation"]), 0.549, places=3
        )
        edges = capacity["max_participation_by_edge_bps"]
        self.assertLess(edges["5"], edges["10"])
        self.assertLess(edges["10"], edges["20"])
        self.assertFalse(capacity["notional"]["available"])

    def test_no_curve_means_capacity_unavailable(self):
        capacity = capacity_for("EURUSD", None, 1.0, CostSpec())
        self.assertFalse(capacity["available"])
        self.assertIn("no market-impact curve", capacity["reason"])


class TestState(unittest.TestCase):
    def test_record_satisfies_the_schema(self):
        validate(dict(gold_state(), schema=COST_MODEL, schema_version=1))

    def test_missing_every_source_still_produces_a_flagged_conservative_record(self):
        state = cost_state("EURUSD", AS_OF, spec=CostSpec())
        self.assertTrue(state["available"])
        self.assertTrue(state["estimated"])
        self.assertTrue(state["thin_evidence"])
        self.assertEqual(state["components"]["spread"]["bps"], 1.0)
        self.assertTrue(state["components"]["spread"]["estimated"])
        self.assertTrue(state["components"]["slippage"]["estimated"])
        self.assertTrue(state["components"]["commission"]["estimated"])
        self.assertFalse(state["components"]["carry"]["available"])
        validate(dict(state, schema=COST_MODEL, schema_version=1))

    def test_unknown_instrument_is_unavailable(self):
        state = cost_state("GBPJPY", AS_OF, spec=CostSpec())
        self.assertFalse(state["available"])
        self.assertIn("no conservative default", state["reason"])
        validate(dict(state, schema=COST_MODEL, schema_version=1))

    def test_deterministic(self):
        first = gold_state()
        second = gold_state()
        self.assertEqual(first, second)

    def test_base_block_matches_the_components(self):
        state = gold_state()
        base = state["base"]
        comp = state["components"]
        expected = round(
            comp["spread"]["bps"] + comp["slippage"]["slippage_bps"] + comp["commission"]["bps"], 4
        )
        self.assertEqual(base["round_trip_ex_carry_bps"], expected)
        self.assertEqual(state["data_through"], "2026-12-19")


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spread_content = json.loads(SPREAD_FILE.read_text(encoding="utf-8"))
        cls.gold_impact = json.loads(IMPACT_FILE.read_text(encoding="utf-8"))
        gold_forward = json.loads(
            (FORWARD_DIR / "XAUUSD" / "2026-12-19.json").read_text(encoding="utf-8")
        )
        eurusd_forward = json.loads(
            (FORWARD_DIR / "EURUSD" / "2026-12-19.json").read_text(encoding="utf-8")
        )
        cls.gold = cost_state(
            "XAUUSD",
            AS_OF,
            spread={"date": "2026-12-18", "record": spread_content},
            impact=cls.gold_impact,
            forward=gold_forward,
        )
        cls.eurusd = cost_state(
            "EURUSD",
            AS_OF,
            spread=None,
            impact=None,
            forward=eurusd_forward,
        )

    def test_gold_spread_is_observed_and_flagged_thin(self):
        spread = self.gold["components"]["spread"]
        self.assertEqual(spread["bps"], 0.549)
        self.assertFalse(spread["estimated"])
        self.assertTrue(spread["thin_evidence"])

    def test_eurusd_spread_is_the_conservative_estimated_default(self):
        spread = self.eurusd["components"]["spread"]
        self.assertEqual(spread["bps"], 1.0)
        self.assertTrue(spread["estimated"])

    def test_gold_slippage_comes_from_the_impact_curve_and_eurusd_is_estimated(self):
        self.assertEqual(self.gold["components"]["slippage"]["model"], "sqrt_law")
        self.assertAlmostEqual(self.gold["components"]["slippage"]["slippage_bps"], 0.582, places=2)
        self.assertEqual(self.eurusd["components"]["slippage"]["model"], "spread_multiple")
        self.assertTrue(self.eurusd["components"]["slippage"]["estimated"])

    def test_carry_is_asymmetric_on_real_swaps(self):
        eurusd_long = self.eurusd["horizons"]["1m"]["sides"]["long"]
        eurusd_short = self.eurusd["horizons"]["1m"]["sides"]["short"]
        self.assertAlmostEqual(eurusd_long["carry_bps"], 15.7114, places=2)
        self.assertEqual(eurusd_short["carry_bps"], 0.0)
        gold_long = self.gold["horizons"]["1m"]["sides"]["long"]
        gold_short = self.gold["horizons"]["1m"]["sides"]["short"]
        self.assertAlmostEqual(gold_long["carry_bps"], 37.65, places=1)
        self.assertEqual(gold_short["carry_bps"], 0.0)

    def test_min_edge_on_real_captures(self):
        self.assertAlmostEqual(self.gold["horizons"]["1w"]["sides"]["short"]["min_edge_bps"], 1.414, places=2)
        self.assertAlmostEqual(self.gold["horizons"]["1w"]["sides"]["long"]["min_edge_bps"], 12.619, places=2)
        self.assertAlmostEqual(self.eurusd["horizons"]["1w"]["sides"]["short"]["min_edge_bps"], 2.5, places=2)

    def test_real_records_validate_and_capacity_differs_by_instrument(self):
        validate(dict(self.gold, schema=COST_MODEL, schema_version=1))
        validate(dict(self.eurusd, schema=COST_MODEL, schema_version=1))
        self.assertTrue(self.gold["capacity"]["available"])
        self.assertTrue(self.gold["capacity"]["thin_evidence"])
        self.assertFalse(self.eurusd["capacity"]["available"])


if __name__ == "__main__":
    unittest.main()
