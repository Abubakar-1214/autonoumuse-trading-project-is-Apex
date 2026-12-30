"""Tests for 07_strategy/05_regime_routing.

Sab se ahem baatein:

    * thin / missing regime cell -> unknown -> off (koi guess nahi)
    * active sirf validated strategy par, positive regime evidence ke saath
    * active change-point affected model family ko off karta hai, warna reduced
    * regime transition / missing change-point reduced karta hai; off factor 0
    * horizon conflict sirf flag hota hai — horizons merge nahi hote
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "05_regime_routing"))

from records import ROUTING_RECORD, validate  # noqa: E402
from regime_routing import (  # noqa: E402
    REGIME_LABELS,
    ROUTE_ACTIVE,
    ROUTE_OFF,
    ROUTE_REDUCED,
    RoutingSpec,
    _cell_entry,
    regime_applicability_map,
    normalise_strategy,
    routing_state,
)

AS_OF = "2026-12-20"
INSTRUMENTS = ("EURUSD", "XAUUSD")


def positive_cells(score=0.05, n=100):
    return {label: {"n": n, "skill_vs_random_walk": score} for label in REGIME_LABELS}


def calibration(cells=None, horizon="1m", min_samples=30, as_of=AS_OF, available=True):
    return {
        "pair": "EURUSD",
        "as_of": as_of,
        "available": available,
        "horizons": {
            horizon: {
                "calibration": {
                    "by_regime": {
                        "min_samples": min_samples,
                        "cells": cells if cells is not None else positive_cells(),
                    }
                }
            }
        },
    }


def regime(label="trend_normal", alert=False, as_of=AS_OF, available=True, last_change=2):
    trend, vol = label.split("_", 1)
    return {
        "pair": "EURUSD",
        "as_of": as_of,
        "available": available,
        "regime": label,
        "trend": trend,
        "vol_regime": vol,
        "features": {"efficiency_ratio": 0.4, "vol_ann_pct": 6.0},
        "transitions": {
            "count": 10,
            "bars": 100,
            "flip_rate": 0.27,
            "spells": {"trend": 4.0},
            "last_change_bars_ago": last_change,
            "transition_alert": alert,
        },
    }


def changepoint(active=False, affected=(), break_state=None, as_of=AS_OF, available=True):
    breaks = (
        [{"kind": "mean", "active": True, "break_date": "2026-12-01"}]
        if active
        else []
    )
    return {
        "instrument": "EURUSD",
        "as_of": as_of,
        "available": available,
        "break_state": break_state or ("persistent_break" if active else "no_break"),
        "breaks": breaks,
        "active_breaks": breaks,
        "affected_models": list(affected),
    }


def horizon_record(states=None, as_of=AS_OF, available=True):
    states = states or {"1w": "flat", "1m": "up", "3m": "down", "12m": "up"}
    horizons = {
        name: {"available": True, "label": label, "z": 0.5, "return_pct": 1.0}
        for name, label in states.items()
    }
    return {
        "pair": "EURUSD",
        "as_of": as_of,
        "available": available,
        "horizons": horizons,
        "conflicts": [],
    }


def strategy(
    sid="s1",
    horizon="1m",
    direction="two_sided",
    verdict="validated",
    rule="momentum_persistence",
    by_regime=None,
    instrument="EURUSD",
    as_of=AS_OF,
):
    record = {
        "hypothesis_id": sid,
        "instrument": instrument,
        "horizon": horizon,
        "as_of": as_of,
        "available": verdict != "unavailable",
        "verdict": verdict,
        "hypothesis": {"rule": rule, "direction": direction, "mechanism": "test"},
    }
    if by_regime is not None:
        record["by_regime"] = by_regime
    return record


def build(
    strategies=None,
    regime_record=None,
    cp_record=None,
    horizons_record=None,
    calibration_record=None,
    as_of=AS_OF,
):
    return routing_state(
        "EURUSD",
        as_of,
        regime=regime_record if regime_record is not None else regime(),
        changepoint=cp_record if cp_record is not None else changepoint(),
        horizons=horizons_record if horizons_record is not None else horizon_record(),
        calibration=calibration_record if calibration_record is not None else calibration(),
        strategies=strategies if strategies is not None else [strategy()],
        spec=RoutingSpec(),
    )


class TestEvidenceCells(unittest.TestCase):
    def test_missing_cell_is_off_unknown(self):
        entry = _cell_entry(None, "none", 30, RoutingSpec())
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertEqual(entry["evidence"], "missing")
        self.assertEqual(entry["sizing_factor"], 0.0)

    def test_thin_cell_is_off_unknown(self):
        entry = _cell_entry(
            {"n": 29, "skill_vs_random_walk": 0.5}, "calibration_by_regime", 30, RoutingSpec()
        )
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertEqual(entry["evidence"], "thin")
        self.assertEqual(entry["sizing_factor"], 0.0)

    def test_non_positive_score_is_off(self):
        entry = _cell_entry(
            {"n": 100, "skill_vs_random_walk": -0.02}, "calibration_by_regime", 30, RoutingSpec()
        )
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertEqual(entry["evidence"], "non_positive")

    def test_positive_score_is_active(self):
        entry = _cell_entry(
            {"n": 100, "skill_vs_random_walk": 0.05}, "calibration_by_regime", 30, RoutingSpec()
        )
        self.assertEqual(entry["route"], ROUTE_ACTIVE)
        self.assertEqual(entry["sizing_factor"], 1.0)

    def test_explicit_reduced_route_carries_sizing_factor(self):
        entry = _cell_entry(
            {"n": 100, "route": "reduced"}, "strategy_by_regime", 30, RoutingSpec()
        )
        self.assertEqual(entry["route"], ROUTE_REDUCED)
        self.assertEqual(entry["sizing_factor"], 0.5)


class TestRouting(unittest.TestCase):
    def test_validated_positive_strategy_is_active(self):
        state = build()
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_ACTIVE)
        self.assertEqual(entry["sizing_factor"], 1.0)
        self.assertIn("ok", entry["reasons"])
        self.assertEqual(state["summary"]["active"], 1)
        validate(dict(state, schema=ROUTING_RECORD, schema_version=1))

    def test_rejected_and_unavailable_strategies_are_off(self):
        state = build(
            strategies=[
                strategy(sid="rej", verdict="rejected"),
                strategy(sid="una", verdict="unavailable"),
            ]
        )
        routes = {entry["strategy_id"]: entry for entry in state["strategies"]}
        self.assertEqual(routes["rej"]["route"], ROUTE_OFF)
        self.assertIn("strategy_not_validated:rejected", routes["rej"]["reasons"])
        self.assertEqual(routes["una"]["route"], ROUTE_OFF)
        self.assertIn("strategy_unavailable", routes["una"]["reasons"])
        self.assertEqual(state["summary"]["active"], 0)

    def test_thin_regime_cell_blocks_otherwise_validated_strategy(self):
        cells = positive_cells()
        cells["trend_normal"] = {"n": 10, "skill_vs_random_walk": 0.2}
        state = build(calibration_record=calibration(cells=cells))
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertIn("regime_thin", entry["reasons"])
        self.assertEqual(entry["current_regime"]["n"], 10)

    def test_negative_calibration_skill_routes_off(self):
        state = build(calibration_record=calibration(cells=positive_cells(score=-0.05)))
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertIn("regime_non_positive", entry["reasons"])

    def test_missing_horizon_cell_is_unknown_off(self):
        state = build(
            strategies=[strategy(horizon="12m")],
            calibration_record=calibration(horizon="1m"),
        )
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertIn("regime_missing", entry["reasons"])
        self.assertEqual(entry["current_regime"]["source"], "none")

    def test_strategy_level_by_regime_evidence_is_preferred(self):
        by_regime = {"cells": {"trend_normal": {"n": 50, "mean_net_pct": 0.2}}}
        state = build(
            strategies=[strategy(by_regime=by_regime)],
            calibration_record=calibration(cells=positive_cells(score=-0.1)),
        )
        current = state["strategies"][0]["current_regime"]
        self.assertEqual(current["source"], "strategy_by_regime")
        self.assertEqual(current["metric"], "mean_net_pct")
        self.assertEqual(state["strategies"][0]["route"], ROUTE_ACTIVE)
        self.assertEqual(state["summary"]["current_evidence_sources"]["strategy_by_regime"], 1)

    def test_strategy_level_thin_cell_falls_back_to_off_not_calibration(self):
        by_regime = {"cells": {"trend_normal": {"n": 5, "mean_net_pct": 0.2}}}
        state = build(strategies=[strategy(by_regime=by_regime)])
        entry = state["strategies"][0]
        self.assertEqual(entry["current_regime"]["source"], "strategy_by_regime")
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertIn("regime_thin", entry["reasons"])

    def test_active_changepoint_affecting_model_family_is_off(self):
        state = build(
            cp_record=changepoint(active=True, affected=("trend_momentum",))
        )
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertEqual(entry["sizing_factor"], 0.0)
        self.assertIn("changepoint_affected", entry["reasons"])
        self.assertTrue(entry["gates"]["changepoint"]["affected"])

    def test_active_changepoint_not_affecting_model_family_reduces(self):
        state = build(cp_record=changepoint(active=True, affected=("volatility",)))
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_REDUCED)
        self.assertEqual(entry["sizing_factor"], 0.5)
        self.assertIn("changepoint_active", entry["reasons"])

    def test_unavailable_changepoint_reduces_active_strategy(self):
        state = build(cp_record=changepoint(available=False))
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_REDUCED)
        self.assertEqual(entry["sizing_factor"], 0.5)
        self.assertIn("changepoint_unavailable", entry["reasons"])

    def test_historical_break_does_not_gate(self):
        state = build(
            cp_record=changepoint(
                active=False, affected=("trend_momentum",), break_state="historical_break"
            )
        )
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_ACTIVE)
        self.assertFalse(entry["gates"]["changepoint"]["applied"])

    def test_regime_transition_alert_reduces(self):
        state = build(regime_record=regime(alert=True))
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_REDUCED)
        self.assertEqual(entry["sizing_factor"], 0.5)
        self.assertIn("regime_transition_alert", entry["reasons"])

    def test_reduced_floor_is_applied_once_not_multiplied(self):
        state = build(
            regime_record=regime(alert=True),
            cp_record=changepoint(active=True, affected=("volatility",)),
        )
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_REDUCED)
        self.assertEqual(entry["sizing_factor"], 0.5)

    def test_horizon_conflict_is_flagged_not_merged(self):
        state = build(
            strategies=[strategy(direction="up")],
            horizons_record=horizon_record({"1m": "down"}),
        )
        entry = state["strategies"][0]
        match = entry["gates"]["horizon"]
        self.assertTrue(match["conflict"])
        self.assertFalse(match["aligned"])
        self.assertEqual(match["state_label"], "down")
        self.assertEqual(entry["route"], ROUTE_ACTIVE)
        self.assertEqual(state["horizons"]["states"]["1m"]["label"], "down")
        self.assertNotIn("overall", state["horizons"])

    def test_two_sided_and_flat_horizons_do_not_conflict(self):
        state = build(
            strategies=[strategy(direction="two_sided")],
            horizons_record=horizon_record({"1m": "up"}),
        )
        match = state["strategies"][0]["gates"]["horizon"]
        self.assertFalse(match["conflict"])
        self.assertTrue(match["aligned"])
        flat = build(
            strategies=[strategy(direction="up")],
            horizons_record=horizon_record({"1m": "flat"}),
        )["strategies"][0]["gates"]["horizon"]
        self.assertFalse(flat["conflict"])
        self.assertIsNone(flat["aligned"])

    def test_missing_horizon_state_is_not_a_conflict(self):
        state = build(
            strategies=[strategy(direction="up", horizon="1m")],
            horizons_record=horizon_record({"1w": "up"}),
        )
        match = state["strategies"][0]["gates"]["horizon"]
        self.assertFalse(match["available"])
        self.assertFalse(match["conflict"])

    def test_regime_unavailable_makes_record_unavailable_and_all_off(self):
        state = build(regime_record=regime(available=False))
        self.assertFalse(state["available"])
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertIn("regime_unavailable", entry["reasons"])
        validate(dict(state, schema=ROUTING_RECORD, schema_version=1))

    def test_stale_or_future_regime_is_refused(self):
        stale = build(regime_record=regime(as_of="2026-12-01"))
        future = build(regime_record=regime(as_of="2026-12-25"))
        self.assertFalse(stale["available"])
        self.assertFalse(future["available"])
        self.assertIn("stale or future", stale["reason"])
        self.assertIn("stale or future", future["reason"])

    def test_stale_validation_record_cannot_validate_strategy(self):
        state = build(strategies=[strategy(as_of="2026-12-01")])
        entry = state["strategies"][0]
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertIn("validation_stale", entry["reasons"])

    def test_unknown_instrument_strategy_is_excluded(self):
        state = build(
            strategies=[
                strategy(sid="mine", instrument="EURUSD"),
                strategy(sid="other", instrument="XAUUSD"),
            ]
        )
        ids = [entry["strategy_id"] for entry in state["strategies"]]
        self.assertEqual(ids, ["mine"])

    def test_all_regimes_have_a_map_entry(self):
        state = build()
        entry = state["strategies"][0]
        self.assertEqual(set(entry["regime_applicability"]), set(REGIME_LABELS))
        for cell in entry["regime_applicability"].values():
            self.assertIn(cell["route"], (ROUTE_ACTIVE, ROUTE_REDUCED, ROUTE_OFF))

    def test_deterministic(self):
        self.assertEqual(build(), build())


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _latest(folder, day):
    dated = sorted(
        (path.stem, path) for path in folder.glob("*.json") if path.stem <= day
    )
    if not dated:
        return None
    return _read(dated[-1][1])


def _validation_records(day):
    folder = APEX / "07_strategy" / "02_research_protocol" / "validation"
    records = []
    for sub in sorted(folder.iterdir()):
        if sub.is_dir():
            record = _latest(sub, day)
            if record:
                records.append(record)
    return records


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        strategies = _validation_records(AS_OF)
        cls.states = {}
        for instrument in INSTRUMENTS:
            root = APEX / "06_forecasting"
            cls.states[instrument] = routing_state(
                instrument,
                AS_OF,
                regime=_latest(root / "02_market_regime" / "regime" / instrument, AS_OF),
                changepoint=_latest(
                    root / "03_change_point" / "changepoint" / instrument, AS_OF
                ),
                horizons=_latest(root / "01_multi_timeframe" / "state" / instrument, AS_OF),
                calibration=_latest(
                    root / "09_calibration" / "forecast" / instrument, AS_OF
                ),
                strategies=strategies,
                spec=RoutingSpec(),
            )

    def test_real_records_validate_and_regime_states_match(self):
        self.assertTrue(self.states["EURUSD"]["available"])
        self.assertTrue(self.states["XAUUSD"]["available"])
        self.assertEqual(self.states["EURUSD"]["regime"]["label"], "trend_stressed")
        self.assertEqual(self.states["XAUUSD"]["regime"]["label"], "range_normal")
        self.assertTrue(self.states["EURUSD"]["regime"]["transition_alert"])
        self.assertFalse(self.states["XAUUSD"]["regime"]["transition_alert"])
        for state in self.states.values():
            validate(dict(state, schema=ROUTING_RECORD, schema_version=1))
            self.assertEqual(state["data_through"], AS_OF)

    def test_no_active_break_and_no_validated_strategy_today(self):
        for state in self.states.values():
            self.assertFalse(state["changepoint"]["active"])
            self.assertEqual(state["summary"]["active"], 0)
            self.assertEqual(state["summary"]["reduced"], 0)
            self.assertEqual(state["summary"]["off"], state["summary"]["total"])
            for entry in state["strategies"]:
                self.assertEqual(entry["route"], ROUTE_OFF)
                self.assertEqual(entry["sizing_factor"], 0.0)

    def test_real_strategy_counts_and_evidence_sources(self):
        eur = self.states["EURUSD"]
        xau = self.states["XAUUSD"]
        self.assertEqual(eur["summary"]["total"], 18)
        self.assertEqual(xau["summary"]["total"], 15)
        self.assertEqual(
            eur["summary"]["current_evidence_sources"]["calibration_by_regime"], 18
        )
        self.assertEqual(
            xau["summary"]["current_evidence_sources"]["calibration_by_regime"], 15
        )
        self.assertEqual(eur["summary"]["by_reason"]["strategy_unavailable"], 9)
        self.assertEqual(xau["summary"]["by_reason"]["strategy_unavailable"], 6)

    def test_gold_3m_positive_cell_is_off_because_strategy_is_thin(self):
        xau = self.states["XAUUSD"]
        entry = next(
            item
            for item in xau["strategies"]
            if item["strategy_id"] == "xauusd_3m_momentum_persistence_two_sided"
        )
        self.assertGreater(entry["current_regime"]["score"], 0.0)
        self.assertEqual(entry["current_regime"]["route"], ROUTE_ACTIVE)
        self.assertEqual(entry["route"], ROUTE_OFF)
        self.assertIn("strategy_not_validated:thin", entry["reasons"])

    def test_eurusd_horizon_conflict_is_flagged(self):
        eur = self.states["EURUSD"]
        self.assertEqual(eur["summary"]["horizon_conflicts"], 1)
        conflicted = [
            item["strategy_id"]
            for item in eur["strategies"]
            if item["gates"]["horizon"]["conflict"]
        ]
        self.assertEqual(conflicted, ["eurusd_3m_uncovered_interest_parity_up"])


if __name__ == "__main__":
    unittest.main()
