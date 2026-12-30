"""Tests for 07_strategy/10_decision_gate.

Sab se ahem baatein:

    * hard rules deterministic: abstention / skill <= 0 / no validated strategy /
      route off / net edge cost ke neeche / limit blocked / missing data -> no_trade
    * reason priority: pehla match jeeta (abstention ... missing_data)
    * propose sirf jab saare rules pass hon; size 07.08 target ka adjusted size hai
    * horizons alag: 3m abstention 1w/1m ke propose ko block nahi karta
    * pair-level strict abstention evidence mein record hota hai
    * stale / future inputs refuse (missing_data)
    * real captures: dono instruments par har horizon no_trade
"""

import copy
import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "10_decision_gate"))

from records import DECISION_INTENT, SCHEMAS, publish_one, stamp, validate  # noqa: E402
from decision_gate import (  # noqa: E402
    DecisionSpec,
    REASON_PRIORITY,
    decision_state,
    distribution_stats,
    horizon_intent,
    library_context,
    limits_context,
    portfolio_context,
    sizing_context,
)

AS_OF = "2026-12-24"
INSTRUMENT = "EURUSD"
HORIZONS = ("1w", "1m", "3m")


def forecast_record(as_of=AS_OF, skill=0.05, quantiles=None, instrument=INSTRUMENT):
    quantiles = quantiles or {"10": -1.0, "25": -0.4, "50": 0.3, "75": 0.8, "90": 1.5}
    horizons = {}
    for name in HORIZONS:
        horizons[name] = {
            "forecast": {
                "available": True,
                "as_of_bar": "2026-12-23",
                "quantiles_pct": dict(quantiles),
                "p_up": 0.6,
            },
            "calibration": {
                "available": True,
                "n": 500,
                "effective_n": 100.0,
                "calibration_error": 0.03,
                "brier": {"skill_vs_random_walk": skill, "skill_vs_unconditional": 0.01},
            },
        }
    return {
        "pair": instrument,
        "as_of": as_of,
        "available": True,
        "data_through": "2026-12-23",
        "regime": "trend_calm",
        "horizons": horizons,
    }


def abstention_record(as_of=AS_OF, pair_decision="trade_allowed", horizon_decisions=None):
    horizons = {}
    for name in HORIZONS:
        decision = (horizon_decisions or {}).get(name, "trade_allowed")
        horizons[name] = {
            "available": True,
            "decision": decision,
            "model_uncertainty": {"score": 0.2},
            "reasons": [] if decision == "trade_allowed" else [{"rule": "max_calibration_error"}],
        }
    return {
        "pair": INSTRUMENT,
        "as_of": as_of,
        "available": True,
        "decision": pair_decision,
        "decision_reasons": [] if pair_decision == "trade_allowed" else [{"scope": "model", "rule": "min_effective_n"}],
        "horizons": horizons,
    }


def routing_record(as_of=AS_OF, factor=1.0):
    strategies = []
    for name in HORIZONS:
        strategies.append(
            {
                "strategy_id": f"S_{name}",
                "instrument": INSTRUMENT,
                "horizon": name,
                "current_regime": {"sizing_factor": factor, "route": "active" if factor > 0 else "off"},
            }
        )
    return {"instrument": INSTRUMENT, "as_of": as_of, "available": True, "strategies": strategies}


def cost_record(as_of=AS_OF, round_trip=10.0, min_edge=12.5):
    return {
        "instrument": INSTRUMENT,
        "as_of": as_of,
        "available": True,
        "estimated": False,
        "data_through": "2026-12-23",
        "horizons": {
            name: {
                "sides": {
                    "long": {"round_trip_bps": round_trip, "min_edge_bps": min_edge},
                    "short": {"round_trip_bps": round_trip, "min_edge_bps": min_edge},
                }
            }
            for name in HORIZONS
        },
    }


def sizing_record(as_of=AS_OF, decision="position", side="long", gross=24.0, net=14.0, min_edge=12.5, passes=True, risk_pct=0.4):
    horizons = {}
    for name in HORIZONS:
        horizons[name] = {
            "decision": decision,
            "side": side,
            "risk_pct": risk_pct if decision == "position" else 0.0,
            "notional_pct": 40.0 if decision == "position" else 0.0,
            "stop_bps": 100.0,
            "invalidation_return_pct": -1.0,
            "lots": {"available": False, "value": None},
            "edge": {
                "gross_edge_bps": gross,
                "net_edge_bps": net,
                "min_edge_bps": min_edge,
                "passes": passes,
            },
            "gate": {"passed": decision == "position", "reasons": [] if decision == "position" else [{"rule": "route_off"}]},
        }
    return {
        "instrument": INSTRUMENT,
        "as_of": as_of,
        "available": True,
        "result": "position" if decision == "position" else "no_position",
        "reason": "position" if decision == "position" else "no_position — route_off",
        "data_through": "2026-12-23",
        "horizons": horizons,
    }


def portfolio_record(as_of=AS_OF, horizons=HORIZONS, status="constructed", empty=False, unit="pct_equity"):
    targets = []
    for name in horizons:
        targets.append(
            {
                "target_id": f"{INSTRUMENT}|{name}|S_{name}|long",
                "instrument": INSTRUMENT,
                "horizon": name,
                "direction": "long",
                "notional": 40.0,
                "notional_signed": 40.0,
                "risk_pct": 0.4,
                "lots": None,
                "stop_bps": 100.0,
                "strategy_id": f"S_{name}",
            }
        )
    return {
        "as_of": as_of,
        "available": True,
        "empty": empty,
        "status": status,
        "exposure_unit": unit,
        "targets": targets,
        "excluded": [],
    }


def limits_record(as_of=AS_OF, verdict="allowed", target_ids=None):
    if target_ids is None:
        target_ids = [f"{INSTRUMENT}|{name}|S_{name}|long" for name in HORIZONS]
    return {
        "as_of": as_of,
        "available": True,
        "verdicts": [
            {
                "target_id": target_id,
                "candidate_id": target_id,
                "instrument": INSTRUMENT,
                "horizon": target_id.split("|")[1],
                "strategy_id": target_id.split("|")[2],
                "verdict": verdict,
                "reasons": [] if verdict != "blocked" else [{"rule": "var_limit"}],
            }
            for target_id in target_ids
        ],
    }


def library_index(as_of=AS_OF, library_state="populated", active=True):
    strategies = []
    if active:
        strategies = [
            {
                "id": f"S_{name}",
                "version": 1,
                "state": "active",
                "instrument": INSTRUMENT,
                "horizon": name,
            }
            for name in HORIZONS
        ]
    return {
        "as_of": as_of,
        "available": True,
        "total": len(strategies),
        "counts": {"active": len(strategies), "suspended": 0, "retired": 0},
        "strategies": strategies,
        "registered": {"total": 1},
        "validation": {"records": 1, "validated_ids": ["H1"]},
        "library_state": library_state,
        "reason": "fixture library",
    }


def passing_inputs():
    return {
        "forecast": forecast_record(),
        "abstention": abstention_record(),
        "routing": routing_record(),
        "cost": cost_record(),
        "sizing": sizing_record(),
        "portfolio": portfolio_record(),
        "limits": limits_record(),
        "library": library_index(),
    }


def run(day=AS_OF, **overrides):
    inputs = passing_inputs()
    for key, value in overrides.items():
        if value is None:
            inputs.pop(key, None)
        else:
            inputs[key] = value
    return decision_state(INSTRUMENT, day, spec=DecisionSpec(), **inputs)


class DecisionGateProposeTests(unittest.TestCase):
    def test_all_rules_pass_produces_propose_for_every_horizon(self):
        state = run()
        self.assertEqual(state["decision"], "propose")
        self.assertEqual(state["reason"], "all_hard_rules_passed")
        self.assertEqual(len(state["intents"]), 3)
        self.assertEqual(state["gates"]["outcome"], "proposed")
        for name in HORIZONS:
            block = state["horizons"][name]
            self.assertEqual(block["action"], "propose")
            self.assertEqual(block["direction"], "long")
            self.assertEqual(block["size"]["notional"], 40.0)
            self.assertEqual(block["size"]["risk_pct"], 0.4)
            self.assertEqual(block["size"]["unit"], "pct_equity")
            self.assertEqual(block["strategy_id"], f"S_{name}")
            self.assertEqual(block["invalidation"]["return_pct"], -1.0)
            self.assertEqual(block["expiry"]["days"], {"1w": 5, "1m": 21, "3m": 63}[name])
            self.assertEqual(block["reasons"], [])

    def test_record_validates_against_schema(self):
        state = run()
        record = validate(stamp(state, DECISION_INTENT))
        self.assertEqual(record["schema"], DECISION_INTENT)
        for key in SCHEMAS[DECISION_INTENT]:
            self.assertIn(key, record)
        self.assertIsNotNone(record["decision"])
        self.assertIsNotNone(record["reason"])

    def test_size_is_the_portfolio_adjusted_size_not_sizing_raw(self):
        inputs = passing_inputs()
        inputs["portfolio"]["targets"][0]["notional"] = 12.5
        inputs["portfolio"]["targets"][0]["risk_pct"] = 0.125
        state = decision_state(INSTRUMENT, AS_OF, spec=DecisionSpec(), **inputs)
        self.assertEqual(state["horizons"]["1w"]["size"]["notional"], 12.5)
        self.assertEqual(state["horizons"]["1w"]["size"]["risk_pct"], 0.125)

    def test_non_positive_target_size_fails_closed(self):
        inputs = passing_inputs()
        inputs["portfolio"]["targets"][0]["notional"] = 0.0
        state = decision_state(INSTRUMENT, AS_OF, spec=DecisionSpec(), **inputs)
        self.assertEqual(state["horizons"]["1w"]["action"], "no_trade")
        self.assertEqual(state["horizons"]["1w"]["reason"], "no_edge")

    def test_capped_limit_verdict_still_allows_propose(self):
        inputs = passing_inputs()
        inputs["limits"] = limits_record(verdict="capped")
        state = decision_state(INSTRUMENT, AS_OF, spec=DecisionSpec(), **inputs)
        self.assertEqual(state["decision"], "propose")
        self.assertEqual(state["horizons"]["1w"]["evidence"]["limits"]["verdict"], "capped")


class DecisionGateHardRuleTests(unittest.TestCase):
    def test_abstention_horizon_no_trade_blocks_that_horizon(self):
        state = run(abstention=abstention_record(horizon_decisions={"3m": "no_trade"}))
        self.assertEqual(state["horizons"]["3m"]["action"], "no_trade")
        self.assertEqual(state["horizons"]["3m"]["reason"], "abstention")
        self.assertEqual(state["horizons"]["1w"]["action"], "propose")
        self.assertEqual(state["decision"], "propose")

    def test_pair_level_strict_no_trade_does_not_merge_horizons(self):
        state = run(abstention=abstention_record(pair_decision="no_trade"))
        self.assertEqual(state["decision"], "propose")
        evidence = state["horizons"]["1w"]["evidence"]["abstention"]
        self.assertTrue(evidence["pair_strict_no_trade"])
        self.assertEqual(evidence["pair_decision"], "no_trade")
        self.assertEqual(evidence["decision"], "trade_allowed")

    def test_all_horizons_abstained_gives_no_trade_reason_abstention(self):
        state = run(abstention=abstention_record(horizon_decisions={"1w": "no_trade", "1m": "no_trade", "3m": "no_trade"}))
        self.assertEqual(state["decision"], "no_trade")
        self.assertEqual(state["reason"], "abstention")
        self.assertEqual(state["intents"], [])
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "abstention")

    def test_zero_or_negative_skill_gives_no_edge(self):
        state = run(forecast=forecast_record(skill=0.0))
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "no_edge")
            self.assertEqual(state["horizons"][name]["action"], "no_trade")

    def test_calibration_missing_gives_calibration_unavailable(self):
        forecast = forecast_record()
        for name in HORIZONS:
            forecast["horizons"][name]["calibration"] = {"available": False}
        state = run(forecast=forecast)
        for name in HORIZONS:
            self.assertIn("calibration_unavailable", [b["code"] for b in state["horizons"][name]["reasons"]])

    def test_empty_library_gives_no_validated_strategy(self):
        state = run(library=library_index(library_state="empty", active=False))
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "no_validated_strategy")
            self.assertEqual(state["horizons"][name]["direction"], None)
            self.assertIsNone(state["horizons"][name]["strategy_id"])
            self.assertEqual(state["horizons"][name]["size"]["notional"], 0.0)

    def test_route_off_gives_route_off(self):
        state = run(routing=routing_record(factor=0.0))
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "route_off")

    def test_net_edge_below_cost(self):
        state = run(
            sizing=sizing_record(decision="position", gross=8.0, net=-2.0, min_edge=12.5, passes=False),
            cost=cost_record(round_trip=10.0, min_edge=12.5),
        )
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "net_edge_below_cost")
            self.assertIn("net_edge_below_cost", [b["code"] for b in state["horizons"][name]["reasons"]])

    def test_blocked_limit_verdict_binds(self):
        state = run(limits=limits_record(verdict="blocked"))
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "limit_blocked")
            self.assertIn("limit_blocked", [b["code"] for b in state["horizons"][name]["reasons"]])

    def test_missing_limit_verdict_fails_closed(self):
        state = run(limits=limits_record(target_ids=[]))
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "missing_data")

    def test_missing_limits_record_fails_closed_with_target(self):
        state = run(limits=None)
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            codes = [b["code"] for b in state["horizons"][name]["reasons"]]
            self.assertIn("missing_data", codes)

    def test_empty_portfolio_gives_limit_blocked(self):
        state = run(portfolio=portfolio_record(horizons=(), status="no_candidates", empty=True))
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["reason"], "limit_blocked")

    def test_sizing_no_position_with_everything_else_ok_gives_no_edge(self):
        state = run(sizing=sizing_record(decision="no_position", risk_pct=0.0))
        for name in HORIZONS:
            self.assertIn("no_edge", [b["code"] for b in state["horizons"][name]["reasons"]])


class DecisionGatePriorityAndFreshnessTests(unittest.TestCase):
    def test_reason_priority_order_deterministic(self):
        state = run(
            forecast=forecast_record(skill=-0.1),
            abstention=abstention_record(horizon_decisions={"3m": "no_trade"}),
            library=library_index(library_state="empty", active=False),
            routing=routing_record(factor=0.0),
        )
        self.assertEqual(state["horizons"]["1w"]["reason"], "no_validated_strategy")
        self.assertEqual(state["horizons"]["3m"]["reason"], "abstention")
        codes = [b["code"] for b in state["horizons"]["1w"]["reasons"]]
        # priority order in the reasons list follows REASON_PRIORITY
        priority = [c for c in REASON_PRIORITY if c in codes]
        self.assertEqual(codes, priority)
        self.assertLess(priority.index("no_validated_strategy"), priority.index("route_off"))
        self.assertLess(priority.index("route_off"), priority.index("no_edge"))

    def test_stale_forecast_is_missing_data(self):
        state = run(forecast=forecast_record(as_of="2026-12-01"))
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertIn("missing_data", [b["code"] for b in state["horizons"][name]["reasons"]])
        self.assertFalse(state["inputs"]["forecast"]["available"])

    def test_future_forecast_is_refused(self):
        state = run(forecast=forecast_record(as_of="2026-12-30"))
        self.assertFalse(state["inputs"]["forecast"]["available"])
        self.assertEqual(state["decision"], "no_trade")

    def test_missing_forecast_and_abstention_marks_unavailable(self):
        state = run(forecast=None, abstention=None)
        self.assertFalse(state["available"])
        self.assertEqual(state["decision"], "no_trade")
        for name in HORIZONS:
            self.assertIn("missing_data", [b["code"] for b in state["horizons"][name]["reasons"]])

    def test_abstention_present_but_forecast_missing_keeps_record_available(self):
        state = run(forecast=None)
        self.assertTrue(state["available"])
        self.assertEqual(state["decision"], "no_trade")

    def test_routing_reduced_factor_is_not_off(self):
        state = run(routing=routing_record(factor=0.5))
        self.assertEqual(state["decision"], "propose")
        self.assertEqual(state["horizons"]["1w"]["evidence"]["routing"]["route"], "reduced")

    def test_stale_portfolio_is_missing_data(self):
        state = run(portfolio=portfolio_record(as_of="2026-12-01"))
        self.assertFalse(state["inputs"]["portfolio"]["available"])
        for name in HORIZONS:
            self.assertIn("missing_data", [b["code"] for b in state["horizons"][name]["reasons"]])


class DecisionGateHelperTests(unittest.TestCase):
    def test_distribution_stats_mean_sigma(self):
        stats = distribution_stats({"10": -1.0, "25": -0.4, "50": 0.3, "75": 0.8, "90": 1.5})
        self.assertTrue(stats["available"])
        self.assertAlmostEqual(stats["mean_pct"], 0.24, places=4)
        self.assertGreater(stats["sigma_pct"], 0)
        self.assertEqual(stats["q10_pct"], -1.0)

    def test_distribution_stats_needs_three_points(self):
        self.assertFalse(distribution_stats({"10": -1.0, "90": 1.0})["available"])
        self.assertFalse(distribution_stats(None)["available"])

    def test_limits_context_tolerant_to_alternative_shape(self):
        record = {
            "as_of": AS_OF,
            "candidates": [
                {"candidate_id": "X", "instrument": "EURUSD", "horizon": "1w", "decision": "allowed"}
            ],
        }
        ctx = limits_context(record, AS_OF, DecisionSpec())
        self.assertTrue(ctx["available"])
        self.assertEqual(ctx["verdicts"][0]["verdict"], "allowed")
        self.assertEqual(ctx["verdicts"][0]["candidate_id"], "X")

    def test_limits_context_missing_record_unavailable(self):
        ctx = limits_context(None, AS_OF, DecisionSpec())
        self.assertFalse(ctx["available"])
        self.assertEqual(ctx["verdicts"], [])

    def test_portfolio_context_carries_targets_and_excluded(self):
        record = portfolio_record()
        ctx = portfolio_context(record, INSTRUMENT, AS_OF, DecisionSpec())
        self.assertEqual(len(ctx["targets"]), 3)
        self.assertEqual(ctx["exposure_unit"], "pct_equity")

    def test_library_context_active_specs_only(self):
        index = library_index()
        index["strategies"].append({"id": "S_old", "state": "retired", "instrument": INSTRUMENT, "horizon": "1w"})
        ctx = library_context(index, AS_OF, DecisionSpec())
        self.assertEqual(len(ctx["active"]), 3)
        self.assertTrue(all(item["id"].startswith("S_") for item in ctx["active"]))

    def test_sizing_context_requires_fresh_record(self):
        ctx = sizing_context(sizing_record(as_of="2026-12-01"), INSTRUMENT, AS_OF, DecisionSpec())
        self.assertFalse(ctx["available"])

    def test_horizon_intent_direct_call_with_no_inputs_fails_closed(self):
        spec = DecisionSpec()
        contexts = {
            "forecast": {"available": False, "horizons": {}, "reason": "none"},
            "abstention": {"available": False, "horizons": {}, "decision": None, "pair_strict_no_trade": False, "decision_reasons": [], "reason": "none"},
            "routing": {"available": False, "horizons": {}, "reason": "none"},
            "cost": {"available": False, "horizons": {}, "reason": "none"},
            "sizing": {"available": False, "horizons": {}, "reason": "none"},
            "portfolio": {"available": False, "horizons": {}, "targets": [], "excluded": [], "reason": "none"},
            "limits": {"available": False, "verdicts": [], "reason": "none"},
            "library": {"available": False, "active": [], "validated_ids": [], "reason": "none"},
        }
        block = horizon_intent(INSTRUMENT, "1w", 5, contexts, spec)
        self.assertEqual(block["action"], "no_trade")
        self.assertEqual(block["reason"], "missing_data")


class DecisionGateRealCaptureTests(unittest.TestCase):
    DAY = "2026-12-24"
    SOURCE_DAY = "2026-12-20"

    @classmethod
    def _read(cls, relative):
        path = APEX / relative
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def _state(self, instrument):
        return decision_state(
            instrument,
            self.DAY,
            forecast=self._read(f"06_forecasting/09_calibration/forecast/{instrument}/{self.SOURCE_DAY}.json"),
            abstention=self._read(f"06_forecasting/10_abstention/uncertainty/{instrument}/{self.SOURCE_DAY}.json"),
            routing=self._read(f"07_strategy/05_regime_routing/routing/{instrument}/{self.SOURCE_DAY}.json"),
            cost=self._read(f"07_strategy/06_cost_model/cost/{instrument}/{self.SOURCE_DAY}.json"),
            sizing=self._read(f"07_strategy/07_position_sizing/sizing/{instrument}/{self.SOURCE_DAY}.json"),
            portfolio=self._read("07_strategy/08_portfolio_construction/portfolio/2026-12-24.json"),
            limits=self._read("07_strategy/09_risk_limits/limits/2026-12-24.json"),
            library=self._read("07_strategy/04_strategy_library/library/index.json"),
            spec=DecisionSpec(),
        )

    def test_real_records_exist(self):
        for name in ("forecast", "abstention"):
            folder = "09_calibration/forecast" if name == "forecast" else "10_abstention/uncertainty"
            for instrument in ("EURUSD", "XAUUSD"):
                self.assertTrue(
                    (APEX / f"06_forecasting/{folder}/{instrument}/{self.SOURCE_DAY}.json").exists()
                )
        self.assertTrue((APEX / "07_strategy/08_portfolio_construction/portfolio/2026-12-24.json").exists())
        self.assertTrue((APEX / "07_strategy/04_strategy_library/library/index.json").exists())

    def test_real_both_instruments_are_no_trade_on_every_horizon(self):
        for instrument in ("EURUSD", "XAUUSD"):
            state = self._state(instrument)
            self.assertEqual(state["decision"], "no_trade", instrument)
            self.assertEqual(state["intents"], [], instrument)
            self.assertEqual(state["available"], True, instrument)
            for name in HORIZONS:
                self.assertEqual(state["horizons"][name]["action"], "no_trade", (instrument, name))
                self.assertEqual(state["horizons"][name]["size"]["notional"], 0.0)
                self.assertEqual(state["horizons"][name]["size"]["risk_pct"], 0.0)
                self.assertIsNone(state["horizons"][name]["direction"])
                self.assertIsNone(state["horizons"][name]["strategy_id"])

    def test_real_reasons_match_contract(self):
        for instrument in ("EURUSD", "XAUUSD"):
            state = self._state(instrument)
            self.assertEqual(state["reason"], "no_validated_strategy")
            self.assertEqual(state["horizons"]["1w"]["reason"], "no_validated_strategy")
            self.assertEqual(state["horizons"]["1m"]["reason"], "no_validated_strategy")
            self.assertEqual(state["horizons"]["3m"]["reason"], "abstention")
            codes_1w = [b["code"] for b in state["horizons"]["1w"]["reasons"]]
            self.assertIn("route_off", codes_1w)
            self.assertIn("limit_blocked", codes_1w)
            self.assertIn("no_validated_strategy", codes_1w)

    def test_real_skill_values_are_read_from_captures(self):
        eur = self._state("EURUSD")
        xau = self._state("XAUUSD")
        self.assertAlmostEqual(eur["horizons"]["1w"]["evidence"]["calibration"]["skill_vs_random_walk"], -0.0144, places=4)
        self.assertAlmostEqual(eur["horizons"]["3m"]["evidence"]["calibration"]["skill_vs_random_walk"], -0.1527, places=4)
        self.assertAlmostEqual(xau["horizons"]["1w"]["evidence"]["calibration"]["skill_vs_random_walk"], 0.0043, places=4)
        self.assertGreater(xau["horizons"]["1w"]["evidence"]["calibration"]["skill_vs_random_walk"], 0)
        self.assertNotIn("no_edge", [b["code"] for b in xau["horizons"]["1w"]["reasons"]])

    def test_real_portfolio_is_empty_and_limits_carry_no_verdicts(self):
        state = self._state("EURUSD")
        self.assertTrue(state["inputs"]["portfolio"]["available"])
        self.assertTrue(state["inputs"]["portfolio"]["empty"])
        self.assertEqual(state["inputs"]["portfolio"]["status"], "no_candidates")
        self.assertEqual(state["inputs"]["portfolio"]["targets"], 0)
        self.assertEqual(state["inputs"]["risk_limits"]["verdicts"], 0)
        self.assertTrue(state["inputs"]["risk_limits"]["binding"])

    def test_real_library_is_empty(self):
        state = self._state("EURUSD")
        lib = state["inputs"]["strategy_library"]
        self.assertTrue(lib["available"])
        self.assertEqual(lib["library_state"], "empty")
        self.assertEqual(lib["active"], 0)
        self.assertEqual(lib["registered_total"], 33)
        self.assertEqual(lib["validated_ids"], [])

    def test_real_pair_abstention_is_strict_no_trade(self):
        state = self._state("EURUSD")
        abst = state["horizons"]["1w"]["evidence"]["abstention"]
        self.assertTrue(abst["pair_strict_no_trade"])
        self.assertEqual(abst["pair_decision"], "no_trade")
        self.assertEqual(abst["decision"], "trade_allowed")
        self.assertEqual(state["horizons"]["3m"]["evidence"]["abstention"]["decision"], "no_trade")

    def test_real_edge_numbers_for_1w(self):
        state = self._state("EURUSD")
        edge = state["horizons"]["1w"]["evidence"]["edge"]
        self.assertAlmostEqual(edge["gross_edge_bps"], 15.48, places=2)
        self.assertAlmostEqual(edge["net_edge_bps"], 13.48, places=2)
        self.assertTrue(edge["passes"])
        xau = self._state("XAUUSD")
        edge3 = xau["horizons"]["3m"]["evidence"]["edge"]
        self.assertAlmostEqual(edge3["gross_edge_bps"], 209.57, places=2)
        self.assertAlmostEqual(edge3["net_edge_bps"], 95.4899, places=3)

    def test_stored_records_match_state_and_validate(self):
        for instrument in ("EURUSD", "XAUUSD"):
            path = APEX / f"07_strategy/10_decision_gate/decision/{instrument}/{self.DAY}.json"
            self.assertTrue(path.exists(), path)
            stored = json.loads(path.read_text(encoding="utf-8"))
            state = self._state(instrument)
            validate(stamp(state, DECISION_INTENT))
            self.assertEqual(stored["schema"], DECISION_INTENT)
            self.assertEqual(stored["decision"], state["decision"])
            self.assertEqual(stored["reason"], state["reason"])
            self.assertEqual(stored["horizons"], state["horizons"])
            self.assertEqual(stored["intents"], state["intents"])


if __name__ == "__main__":
    unittest.main()
