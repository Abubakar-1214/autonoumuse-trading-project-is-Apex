"""Tests for 07_strategy/07_position_sizing.

Sab se ahem baatein:

    * size calibrated distribution se aata hai — gross edge = quantile points ka mean,
      minus 07.06 round-trip cost; net edge <= 0 ya gross < min_edge → size 0
    * skill_vs_random_walk <= 0, abstention no_trade, route off, ya library mein
      validated strategy na ho to `no_position` — koi chhota made-up number nahi
    * fractional Kelly cap <= 1/4, vol target, per-trade risk cap — inka minimum
    * lots sirf equity + price + instrument intel se, floor rounding (kabhi upar nahi)
"""

import copy
import json
import math
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "07_position_sizing"))

from position_sizing import (  # noqa: E402
    SizingSpec,
    abstention_factor,
    carry_context,
    carry_tail_factor,
    distribution_stats,
    edge_for_side,
    kelly_size,
    lots_for,
    route_factor,
    sizing_state,
    vol_target_size,
)
from records import POSITION_SIZING_STATE, stamp, validate  # noqa: E402

AS_OF = "2026-12-20"
HORIZONS = ("1w", "1m", "3m")
STRONG = {"10": 1.72, "25": 2.32, "50": 3.0, "75": 3.68, "90": 4.28}


def quantiles(q10=-1.5, q25=-0.5, q50=0.0, q75=0.5, q90=1.5):
    return {"10": q10, "25": q25, "50": q50, "75": q75, "90": q90}


def forecast_record(per_horizon=None, as_of=AS_OF, available=True):
    per_horizon = per_horizon or {h: {"quantiles": STRONG, "skill": 0.05} for h in HORIZONS}
    horizons = {}
    for horizon, item in per_horizon.items():
        horizons[horizon] = {
            "days": item.get("days", 5),
            "forecast": {
                "available": item.get("forecast_available", True),
                "quantiles_pct": item.get("quantiles", quantiles()),
                "p_up": item.get("p_up", 0.5),
                "vol_daily_pct": 1.0,
                "scale_pct": 1.0,
            },
            "calibration": {
                "available": item.get("calibration_available", True),
                "brier": {"skill_vs_random_walk": item.get("skill", 0.05)},
                "calibration_error": item.get("calibration_error", 0.03),
                "effective_n": item.get("effective_n", 100.0),
                "n": 1000,
            },
        }
    return {
        "pair": "TEST",
        "as_of": as_of,
        "available": available,
        "data_through": as_of,
        "regime": "trend_calm",
        "horizons": horizons,
    }


def cost_sides(round_trip=10.0, min_edge=12.5):
    return {
        "long": {"round_trip_bps": round_trip, "min_edge_bps": min_edge},
        "short": {"round_trip_bps": round_trip, "min_edge_bps": min_edge},
    }


def cost_record(per_horizon=None, as_of=AS_OF, available=True):
    per_horizon = per_horizon or {h: cost_sides() for h in HORIZONS}
    return {
        "instrument": "TEST",
        "as_of": as_of,
        "available": available,
        "data_through": as_of,
        "horizons": {h: {"days": 5, "nights": 7.0, "sides": sides} for h, sides in per_horizon.items()},
    }


def abstention_record(decisions=None, scores=None, as_of=AS_OF, pair_decision="trade_allowed"):
    decisions = decisions or {}
    scores = scores or {}
    horizons = {
        h: {
            "days": 5,
            "available": True,
            "model_uncertainty": {"score": scores.get(h, 0.2)},
            "decision": decisions.get(h, "trade_allowed"),
            "reasons": [],
        }
        for h in HORIZONS
    }
    return {
        "pair": "TEST",
        "as_of": as_of,
        "available": True,
        "decision": pair_decision,
        "horizons": horizons,
    }


def routing_record(factors=None, as_of=AS_OF, available=True):
    factors = factors if factors is not None else {h: 1.0 for h in HORIZONS}
    strategies = [
        {
            "strategy_id": f"test_{h}",
            "instrument": "TEST",
            "horizon": h,
            "route": "active" if factor >= 1.0 else ("reduced" if factor > 0 else "off"),
            "sizing_factor": factor,
            "current_regime": {"route": "active", "sizing_factor": 1.0},
        }
        for h, factor in factors.items()
    ]
    return {
        "instrument": "TEST",
        "as_of": as_of,
        "available": available,
        "strategies": strategies,
    }


def library_index(active=()):
    strategies = list(active)
    return {
        "as_of": AS_OF,
        "total": len(strategies),
        "strategies": strategies,
        "library_state": "populated" if strategies else "empty",
        "registered": {"total": 33, "by_status": {"proposed": 33}},
        "validation": {"validated_ids": [item["id"] for item in strategies]},
        "reason": "test library",
    }


def active_strategies(instrument="TEST", horizons=HORIZONS):
    return [
        {
            "id": f"{instrument.lower()}_{h}_test",
            "version": 1,
            "state": "active",
            "instrument": instrument,
            "horizon": h,
            "direction_rule": "two_sided",
        }
        for h in horizons
    ]


def carry_record(side="short", crash="crash_tail_present", as_of=AS_OF, available=True):
    return {
        "pair": "TEST",
        "as_of": as_of,
        "available": available,
        "carry": {
            "side": side,
            "kind": "fx_rate_carry",
            "long_pct_per_year": -2.0,
            "short_pct_per_year": 0.0,
            "carry_as_of": as_of,
            "uip_warning": "positive carry is not appreciation",
        },
        "crash_risk": {"label": crash},
        "verdict": {"label": "carry_asymmetric"},
    }


def strong_kwargs(**overrides):
    kwargs = dict(
        forecast=forecast_record(),
        cost=cost_record(),
        carry=carry_record(side="short"),
        abstention=abstention_record(scores={h: 0.2 for h in HORIZONS}),
        routing=routing_record({h: 1.0 for h in HORIZONS}),
        library=library_index(active_strategies()),
        equity=None,
        price=None,
        broker=None,
    )
    kwargs.update(overrides)
    return kwargs


class TestDistribution(unittest.TestCase):
    def test_mean_and_sigma_from_five_quantile_points(self):
        stats = distribution_stats({"10": -1.0, "25": -0.5, "50": 0.0, "75": 0.5, "90": 1.0})
        self.assertTrue(stats["available"])
        self.assertEqual(stats["mean_pct"], 0.0)
        expected = math.sqrt((1.0 + 0.25 + 0.0 + 0.25 + 1.0) / 5)
        self.assertAlmostEqual(stats["sigma_pct"], round(expected, 4), places=4)
        self.assertEqual(stats["q10_pct"], -1.0)
        self.assertEqual(stats["q90_pct"], 1.0)
        self.assertEqual(stats["median_pct"], 0.0)

    def test_shifted_distribution_moves_mean_not_sigma(self):
        base = distribution_stats(quantiles(-1.0, -0.5, 0.0, 0.5, 1.0))
        shifted = distribution_stats(quantiles(1.0, 1.5, 2.0, 2.5, 3.0))
        self.assertEqual(shifted["mean_pct"], 2.0)
        self.assertEqual(shifted["sigma_pct"], base["sigma_pct"])

    def test_missing_quantiles_are_unavailable_not_zero(self):
        self.assertFalse(distribution_stats(None)["available"])
        self.assertFalse(distribution_stats({"10": 1.0, "90": 2.0})["available"])
        self.assertFalse(distribution_stats({"50": None, "25": 1.0, "75": 2.0})["available"])


class TestEdge(unittest.TestCase):
    def test_long_gross_is_positive_mean_short_is_negative_mean(self):
        stats = distribution_stats(quantiles(-1.0, 2.0, 4.0, 5.0, 8.0))
        spec = SizingSpec()
        long_edge = edge_for_side(stats, "long", cost_sides(round_trip=10.0, min_edge=12.5)["long"], spec)
        short_edge = edge_for_side(stats, "short", cost_sides(round_trip=10.0, min_edge=12.5)["short"], spec)
        self.assertAlmostEqual(long_edge["gross_edge_bps"], round(stats["mean_pct"] * 100, 4), places=4)
        self.assertEqual(short_edge["gross_edge_bps"], round(-stats["mean_pct"] * 100, 4))
        self.assertTrue(long_edge["passes"])
        self.assertFalse(short_edge["passes"])

    def test_net_edge_is_gross_minus_round_trip(self):
        stats = distribution_stats(STRONG)
        edge = edge_for_side(stats, "long", cost_sides(round_trip=10.0, min_edge=12.5)["long"], SizingSpec())
        self.assertEqual(edge["gross_edge_bps"], 300.0)
        self.assertEqual(edge["round_trip_bps"], 10.0)
        self.assertEqual(edge["net_edge_bps"], 290.0)
        self.assertTrue(edge["meets_min_edge"])

    def test_cost_can_flip_pass_to_fail(self):
        stats = distribution_stats(STRONG)
        spec = SizingSpec()
        cheap = edge_for_side(stats, "long", {"round_trip_bps": 10.0, "min_edge_bps": 12.5}, spec)
        expensive = edge_for_side(stats, "long", {"round_trip_bps": 260.0, "min_edge_bps": 325.0}, spec)
        self.assertTrue(cheap["passes"])
        self.assertFalse(expensive["passes"])
        self.assertTrue(expensive["net_positive"])
        self.assertFalse(expensive["meets_min_edge"])

    def test_net_negative_fails_even_if_min_edge_cleared(self):
        stats = distribution_stats(STRONG)
        edge = edge_for_side(stats, "long", {"round_trip_bps": 310.0, "min_edge_bps": 312.5}, SizingSpec())
        self.assertFalse(edge["net_positive"])
        self.assertFalse(edge["passes"])

    def test_stop_is_the_80pct_band_edge_of_the_same_forecast(self):
        stats = distribution_stats(quantiles(-2.0, -1.0, 0.5, 2.0, 4.0))
        long_edge = edge_for_side(stats, "long", cost_sides()["long"], SizingSpec())
        short_edge = edge_for_side(stats, "short", cost_sides()["short"], SizingSpec())
        self.assertEqual(long_edge["stop_bps"], 200.0)
        self.assertEqual(short_edge["stop_bps"], 400.0)
        self.assertEqual(long_edge["invalidation_return_pct"], -2.0)
        self.assertEqual(short_edge["invalidation_return_pct"], 4.0)

    def test_missing_cost_is_unavailable(self):
        stats = distribution_stats(STRONG)
        edge = edge_for_side(stats, "long", {}, SizingSpec())
        self.assertFalse(edge["available"])


class TestKellyAndVolTarget(unittest.TestCase):
    def test_full_kelly_is_net_edge_over_variance_and_fractional_is_capped(self):
        result = kelly_size(290.0, 0.9167, 172.0, SizingSpec())
        mu = 290.0 / 10000.0
        sigma = 0.9167 / 100.0
        expected_full = mu / (sigma * sigma)
        self.assertAlmostEqual(result["full_kelly"], round(expected_full, 6), places=5)
        self.assertEqual(result["fraction_of_full_kelly"], 0.25)
        self.assertAlmostEqual(result["fractional_kelly"], round(0.25 * expected_full, 6), places=5)
        self.assertLessEqual(result["fractional_kelly"], 0.25 * result["full_kelly"] + 1e-9)

    def test_kelly_fraction_spec_cannot_exceed_one_quarter(self):
        result = kelly_size(290.0, 0.9167, 172.0, SizingSpec(kelly_fraction=0.9))
        self.assertEqual(result["fraction_of_full_kelly"], 0.25)

    def test_zero_or_negative_net_edge_means_zero_kelly(self):
        result = kelly_size(-5.0, 1.0, 100.0, SizingSpec())
        self.assertTrue(result["available"])
        self.assertEqual(result["fractional_kelly"], 0.0)
        self.assertEqual(result["risk_pct"], 0.0)

    def test_vol_target_notional_scales_inversely_with_sigma(self):
        low = vol_target_size(1.0, 100.0, SizingSpec())
        high = vol_target_size(2.0, 100.0, SizingSpec())
        self.assertEqual(low["notional_pct"], 100.0)
        self.assertEqual(high["notional_pct"], 50.0)
        self.assertEqual(high["risk_pct"], 50.0)

    def test_risk_pct_is_notional_times_stop(self):
        result = kelly_size(100.0, 5.0, 200.0, SizingSpec())
        self.assertAlmostEqual(result["risk_pct"], round(result["notional_pct"] * 200.0 / 100.0, 4), places=4)

    def test_degenerate_sigma_is_unavailable_not_division_error(self):
        self.assertFalse(kelly_size(100.0, 0.0, 100.0, SizingSpec())["available"])
        self.assertFalse(vol_target_size(0.0, 100.0, SizingSpec())["available"])


class TestGates(unittest.TestCase):
    def test_all_gates_pass_gives_a_position(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs())
        self.assertTrue(state["available"])
        self.assertEqual(state["result"], "position")
        block = state["horizons"]["1w"]
        self.assertEqual(block["decision"], "position")
        self.assertEqual(block["side"], "long")
        self.assertEqual(block["cap"]["risk_before_factors_pct"], 0.5)
        self.assertEqual(block["cap"]["binding"], "risk_cap")
        self.assertAlmostEqual(block["risk_pct"], round(0.5 * 1.0 * 0.8 * 1.0, 4), places=4)
        self.assertEqual(block["risk_pct"], 0.4)
        self.assertAlmostEqual(block["notional_pct"], round(0.4 * 100 / 172.0, 4), places=4)

    def test_no_validated_strategy_means_no_position(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs(library=library_index()))
        self.assertEqual(state["result"], "no_position")
        for block in state["horizons"].values():
            self.assertEqual(block["decision"], "no_position")
            self.assertEqual(block["risk_pct"], 0.0)
            rules = [item["rule"] for item in block["gate"]["reasons"]]
            self.assertIn("no_validated_strategy", rules)
        self.assertIn("no_validated_strategy", [item["rule"] for item in state["reasons"]])

    def test_skill_non_positive_means_no_position(self):
        per_h = {h: {"quantiles": STRONG, "skill": 0.0} for h in HORIZONS}
        state = sizing_state("TEST", AS_OF, **strong_kwargs(forecast=forecast_record(per_h)))
        self.assertEqual(state["result"], "no_position")
        rules = [item["rule"] for item in state["horizons"]["1w"]["gate"]["reasons"]]
        self.assertIn("skill_non_positive", rules)

    def test_abstention_no_trade_blocks_only_that_horizon(self):
        abstention = abstention_record(decisions={"3m": "no_trade", "1w": "trade_allowed", "1m": "trade_allowed"})
        state = sizing_state("TEST", AS_OF, **strong_kwargs(abstention=abstention))
        self.assertEqual(state["result"], "position")
        self.assertEqual(state["horizons"]["1w"]["decision"], "position")
        self.assertEqual(state["horizons"]["3m"]["decision"], "no_position")
        rules = [item["rule"] for item in state["horizons"]["3m"]["gate"]["reasons"]]
        self.assertIn("abstention_no_trade", rules)

    def test_abstention_unavailable_fails_closed(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs(abstention=None))
        self.assertEqual(state["result"], "no_position")
        rules = [item["rule"] for item in state["horizons"]["1w"]["gate"]["reasons"]]
        self.assertIn("abstention_unavailable", rules)

    def test_route_off_means_no_position_and_reduced_halves_size(self):
        off = sizing_state("TEST", AS_OF, **strong_kwargs(routing=routing_record({h: 0.0 for h in HORIZONS})))
        self.assertEqual(off["result"], "no_position")
        self.assertIn("route_off", [item["rule"] for item in off["horizons"]["1w"]["gate"]["reasons"]])

        reduced = sizing_state("TEST", AS_OF, **strong_kwargs(routing=routing_record({h: 0.5 for h in HORIZONS})))
        self.assertEqual(reduced["result"], "position")
        self.assertAlmostEqual(reduced["horizons"]["1w"]["risk_pct"], 0.2, places=4)

    def test_routing_unavailable_fails_closed(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs(routing=None))
        self.assertEqual(state["result"], "no_position")
        self.assertIn("routing_unavailable", [item["rule"] for item in state["horizons"]["1w"]["gate"]["reasons"]])

    def test_cost_gate_blocks_position(self):
        costs = {h: cost_sides(round_trip=290.0, min_edge=360.0) for h in HORIZONS}
        state = sizing_state("TEST", AS_OF, **strong_kwargs(cost=cost_record(costs)))
        self.assertEqual(state["result"], "no_position")
        rules = [item["rule"] for item in state["horizons"]["1w"]["gate"]["reasons"]]
        self.assertIn("gross_edge_below_min_edge", rules)

    def test_below_minimum_size_is_no_position(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs(spec=SizingSpec(min_risk_pct=0.5)))
        self.assertEqual(state["result"], "no_position")
        self.assertIn("below_minimum_size", [item["rule"] for item in state["horizons"]["1w"]["gate"]["reasons"]])

    def test_uncertainty_shrinks_size_but_does_not_zero_a_passing_gate(self):
        low = sizing_state("TEST", AS_OF, **strong_kwargs(abstention=abstention_record(scores={h: 0.1 for h in HORIZONS})))
        high = sizing_state("TEST", AS_OF, **strong_kwargs(abstention=abstention_record(scores={h: 0.8 for h in HORIZONS})))
        self.assertEqual(low["horizons"]["1w"]["decision"], "position")
        self.assertEqual(high["horizons"]["1w"]["decision"], "position")
        self.assertAlmostEqual(low["horizons"]["1w"]["risk_pct"], 0.45, places=4)
        self.assertAlmostEqual(high["horizons"]["1w"]["risk_pct"], 0.1, places=4)
        self.assertGreater(high["horizons"]["1w"]["risk_pct"], 0.0)

    def test_carry_tail_haircut_hits_the_carry_side_only(self):
        carry_side = sizing_state("TEST", AS_OF, **strong_kwargs(carry=carry_record(side="long")))
        other_side = sizing_state("TEST", AS_OF, **strong_kwargs(carry=carry_record(side="short")))
        self.assertEqual(carry_side["horizons"]["1w"]["factors"]["carry_tail"], 0.75)
        self.assertTrue(carry_side["horizons"]["1w"]["factors"]["carry_tail_applied"])
        self.assertAlmostEqual(carry_side["horizons"]["1w"]["risk_pct"], 0.3, places=4)
        self.assertEqual(other_side["horizons"]["1w"]["factors"]["carry_tail"], 1.0)
        self.assertAlmostEqual(other_side["horizons"]["1w"]["risk_pct"], 0.4, places=4)

    def test_carry_without_crash_tail_gets_no_haircut(self):
        block = carry_context(carry_record(side="long", crash="no_tail"), AS_OF, SizingSpec())
        factor = carry_tail_factor("long", block, SizingSpec())
        self.assertEqual(factor["factor"], 1.0)
        self.assertFalse(factor["applied"])

    def test_stale_carry_record_is_refused(self):
        block = carry_context(carry_record(as_of="2026-12-01"), AS_OF, SizingSpec())
        self.assertFalse(block["available"])


class TestLots(unittest.TestCase):
    BROKER = {"contract_size": 100, "volume_min": 0.01, "volume_step": 0.01, "volume_max": 200}

    def test_lots_round_down_never_up(self):
        result = lots_for(15.0, 100000.0, 2000.0, self.BROKER, "XAUUSD")
        self.assertTrue(result["available"])
        self.assertEqual(result["value"], 0.07)
        self.assertLess(result["value"], result["raw_lots"])
        self.assertFalse(result["below_minimum"])

    def test_below_minimum_volume_is_flagged(self):
        result = lots_for(0.1, 1000.0, 2000.0, self.BROKER, "XAUUSD")
        self.assertTrue(result["available"])
        self.assertEqual(result["value"], 0.0)
        self.assertTrue(result["below_minimum"])

    def test_no_equity_means_lots_unavailable_not_a_guess(self):
        result = lots_for(20.0, None, 2000.0, self.BROKER, "XAUUSD")
        self.assertFalse(result["available"])
        self.assertIsNone(result["value"])
        self.assertIn("Layer 08", result["reason"])

    def test_no_price_or_contract_means_unavailable(self):
        self.assertFalse(lots_for(20.0, 100000.0, None, self.BROKER, "XAUUSD")["available"])
        self.assertFalse(lots_for(20.0, 100000.0, 2000.0, None, "XAUUSD")["available"])

    def test_equity_given_turns_position_into_lots(self):
        state = sizing_state(
            "TEST",
            AS_OF,
            **strong_kwargs(equity=100000.0, price=200.0, broker=self.BROKER),
        )
        block = state["horizons"]["1w"]
        self.assertEqual(block["decision"], "position")
        self.assertTrue(block["lots"]["available"])
        self.assertEqual(block["lots"]["value"], 0.01)

    def test_position_without_equity_reports_lots_unavailable(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs())
        block = state["horizons"]["1w"]
        self.assertEqual(block["decision"], "position")
        self.assertFalse(block["lots"]["available"])
        self.assertIsNone(block["lots"]["value"])


class TestState(unittest.TestCase):
    def test_record_validates_against_the_schema(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs())
        validate(stamp(state, POSITION_SIZING_STATE))
        json.dumps(state)

    def test_missing_forecast_or_cost_is_unavailable(self):
        no_forecast = sizing_state("TEST", AS_OF, **strong_kwargs(forecast=None))
        self.assertFalse(no_forecast["available"])
        self.assertEqual(no_forecast["result"], "unavailable")
        self.assertIn("forecast", no_forecast["reason"])
        no_cost = sizing_state("TEST", AS_OF, **strong_kwargs(cost=None))
        self.assertFalse(no_cost["available"])
        self.assertEqual(no_cost["result"], "unavailable")
        validate(stamp(no_cost, POSITION_SIZING_STATE))

    def test_stale_or_future_forecast_is_refused(self):
        stale = sizing_state(
            "TEST", AS_OF, **strong_kwargs(forecast=forecast_record(as_of="2026-12-01"))
        )
        self.assertFalse(stale["available"])
        self.assertEqual(stale["result"], "unavailable")
        future = sizing_state(
            "TEST", AS_OF, **strong_kwargs(forecast=forecast_record(as_of="2026-12-25"))
        )
        self.assertFalse(future["available"])

    def test_deterministic(self):
        first = sizing_state("TEST", AS_OF, **strong_kwargs())
        second = sizing_state("TEST", AS_OF, **strong_kwargs())
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_risk_budget_and_limits_are_flagged_as_default(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs())
        self.assertEqual(state["risk_budget"]["source"], "spec_default_pending_07_09")
        self.assertFalse(state["risk_budget"]["risk_limits"]["available"])
        self.assertEqual(state["risk_budget"]["max_risk_per_trade_pct"], 1.0)

    def test_equity_input_is_reported_unavailable_when_absent(self):
        state = sizing_state("TEST", AS_OF, **strong_kwargs())
        self.assertFalse(state["inputs"]["equity"]["available"])
        self.assertIn("Layer 08", state["inputs"]["equity"]["reason"])

    def test_route_factor_uses_final_sizing_factor_not_regime_cell(self):
        routing = {
            "available": True,
            "strategies": [
                {
                    "horizon": "1w",
                    "sizing_factor": 0.0,
                    "current_regime": {"route": "active", "sizing_factor": 1.0},
                }
            ],
        }
        self.assertEqual(route_factor(routing, "TEST", "1w")["factor"], 0.0)

    def test_abstention_factor_is_one_minus_score(self):
        factor = abstention_factor(abstention_record(scores={"1w": 0.35}), "1w")
        self.assertEqual(factor["factor"], 0.65)
        self.assertEqual(factor["decision"], "trade_allowed")


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestRealCapture(unittest.TestCase):
    """Asli 2026-12-20 captures: 06.09 forecast, 07.06 cost, 06.05 carry, 06.10 abstention, 07.05 routing."""

    def _inputs(self, instrument):
        return {
            "forecast": _load(
                APEX / "06_forecasting" / "09_calibration" / "forecast" / instrument / f"{AS_OF}.json"
            ),
            "cost": _load(
                APEX / "07_strategy" / "06_cost_model" / "cost" / instrument / f"{AS_OF}.json"
            ),
            "carry": _load(
                APEX / "06_forecasting" / "05_carry_premium" / "carry" / instrument / f"{AS_OF}.json"
            ),
            "abstention": _load(
                APEX / "06_forecasting" / "10_abstention" / "uncertainty" / instrument / f"{AS_OF}.json"
            ),
            "routing": _load(
                APEX / "07_strategy" / "05_regime_routing" / "routing" / instrument / f"{AS_OF}.json"
            ),
        }

    def _state(self, instrument):
        library = _load(APEX / "07_strategy" / "04_strategy_library" / "library" / "index.json")
        return sizing_state(instrument, AS_OF, library=library, **self._inputs(instrument))

    def test_eurusd_no_position_all_horizons(self):
        state = self._state("EURUSD")
        self.assertTrue(state["available"])
        self.assertEqual(state["result"], "no_position")
        validate(stamp(state, POSITION_SIZING_STATE))
        rules = {item["rule"]: item["horizons"] for item in state["reasons"]}
        self.assertEqual(rules["no_validated_strategy"], ["1w", "1m", "3m"])
        self.assertEqual(rules["skill_non_positive"], ["1w", "1m", "3m"])
        self.assertEqual(rules["route_off"], ["1w", "1m", "3m"])
        self.assertEqual(rules["abstention_no_trade"], ["3m"])
        self.assertEqual(rules["gross_edge_below_min_edge"], ["3m"])
        block = state["horizons"]["1w"]
        self.assertEqual(block["decision"], "no_position")
        self.assertEqual(block["risk_pct"], 0.0)
        self.assertEqual(block["notional_pct"], 0.0)

    def test_eurusd_1w_edge_numbers(self):
        block = self._state("EURUSD")["horizons"]["1w"]
        self.assertEqual(block["side"], "short")
        self.assertAlmostEqual(block["distribution"]["mean_pct"], -0.1548, places=4)
        self.assertAlmostEqual(block["distribution"]["sigma_pct"], 0.8088, places=4)
        self.assertEqual(block["edge"]["gross_edge_bps"], 15.48)
        self.assertEqual(block["edge"]["round_trip_bps"], 2.0)
        self.assertEqual(block["edge"]["net_edge_bps"], 13.48)
        self.assertEqual(block["stop_bps"], 95.95)
        self.assertEqual(block["calibration"]["skill_vs_random_walk"], -0.0144)
        self.assertEqual(block["abstention"]["decision"], "trade_allowed")

    def test_xauusd_1w_skill_positive_but_cost_and_gates_block(self):
        state = self._state("XAUUSD")
        self.assertEqual(state["result"], "no_position")
        block = state["horizons"]["1w"]
        self.assertEqual(block["side"], "long")
        self.assertEqual(block["calibration"]["skill_vs_random_walk"], 0.0043)
        self.assertAlmostEqual(block["edge"]["gross_edge_bps"], 27.19, places=2)
        self.assertAlmostEqual(block["edge"]["round_trip_bps"], 10.0954, places=4)
        self.assertAlmostEqual(block["edge"]["net_edge_bps"], 17.09, places=2)
        self.assertAlmostEqual(block["edge"]["min_edge_bps"], 12.6192, places=4)
        self.assertTrue(block["edge"]["passes"])
        self.assertEqual(block["stop_bps"], 504.72)
        rules = [item["rule"] for item in block["gate"]["reasons"]]
        self.assertNotIn("skill_non_positive", rules)
        self.assertIn("no_validated_strategy", rules)
        self.assertIn("route_off", rules)

    def test_xauusd_3m_positive_distribution_blocked_by_abstention_and_empty_library(self):
        state = self._state("XAUUSD")
        block = state["horizons"]["3m"]
        self.assertAlmostEqual(block["edge"]["gross_edge_bps"], 209.57, places=2)
        self.assertAlmostEqual(block["edge"]["round_trip_bps"], 114.0801, places=4)
        self.assertAlmostEqual(block["edge"]["net_edge_bps"], 95.49, places=2)
        self.assertGreater(block["edge"]["min_edge_bps"], 142.0)
        self.assertTrue(block["edge"]["passes"])
        self.assertEqual(block["abstention"]["decision"], "no_trade")
        rules = [item["rule"] for item in block["gate"]["reasons"]]
        self.assertIn("abstention_no_trade", rules)
        self.assertIn("no_validated_strategy", rules)
        self.assertEqual(block["decision"], "no_position")

    def test_xauusd_1m_skill_non_positive(self):
        block = self._state("XAUUSD")["horizons"]["1m"]
        self.assertEqual(block["side"], "short")
        self.assertEqual(block["calibration"]["skill_vs_random_walk"], -0.0017)
        self.assertIn("skill_non_positive", [item["rule"] for item in block["gate"]["reasons"]])

    def test_real_capture_lots_unavailable_without_equity(self):
        for instrument in ("EURUSD", "XAUUSD"):
            state = self._state(instrument)
            self.assertFalse(state["inputs"]["equity"]["available"])
            for block in state["horizons"].values():
                self.assertFalse(block["lots"]["available"])
                self.assertIsNone(block["lots"]["value"])

    def test_real_capture_deterministic(self):
        first = self._state("EURUSD")
        second = self._state("EURUSD")
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
