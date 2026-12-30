"""Tests for 07_strategy/08_portfolio_construction.

Sab se ahem baatein:

    * look-through: EURUSD long = +EUR / -USD; XAUUSD = XAU (metal) / -USD
    * gross net se alag; opposing positions net karte hain, gross nahi
    * library empty -> koi target nahi; library active spec -> candidate pass
    * cost gate: gross >= min_edge_bps, net = gross - round_trip
    * 09 limits verdict binding: allowed / capped (trim) / blocked (drop) / missing (drop)
    * portfolio caps: gross / net / instrument / currency / cluster trim deterministically
    * koi candidate na ho -> empty: true, zero exposure — koi default position nahi
    * real captures: sizing no_position (skill <= 0, route off, library empty) -> empty record
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "08_portfolio_construction"))
sys.path.insert(0, str(APEX / "_tools"))

from records import PORTFOLIO_TARGET, validate  # noqa: E402
from portfolio_construction import (  # noqa: E402
    PortfolioSpec,
    account_exposures,
    build_clusters,
    candidates_from_sizing,
    legs_from_registry,
    normalise_candidate,
    portfolio_state,
)

AS_OF = "2026-12-24"
LEGS = {
    "EURUSD": {"base": "EUR", "quote": "USD", "source": "registry"},
    "XAUUSD": {"base": "XAU", "quote": "USD", "source": "registry"},
}

EUR_COST = {
    "1w": {"long": (5.7408, 7.176), "short": (2.0, 2.5)},
    "1m": {"long": (17.7114, 22.1393), "short": (2.0, 2.5)},
    "3m": {"long": (49.1341, 61.4176), "short": (2.0, 2.5)},
}
XAU_COST = {
    "1w": {"long": (10.0954, 12.6192), "short": (1.1312, 1.414)},
    "1m": {"long": (38.7808, 48.476), "short": (1.1312, 1.414)},
    "3m": {"long": (114.0801, 142.6001), "short": (1.1312, 1.414)},
}


def cost_record(table=None, as_of=AS_OF, instrument="EURUSD"):
    table = table or (XAU_COST if instrument == "XAUUSD" else EUR_COST)
    return {
        "instrument": instrument,
        "as_of": as_of,
        "available": True,
        "horizons": {
            horizon: {
                "sides": {
                    side: {"round_trip_bps": values[0], "min_edge_bps": values[1]}
                    for side, values in sides.items()
                }
            }
            for horizon, sides in table.items()
        },
    }


def sizing_record(instrument="EURUSD", as_of=AS_OF, entries=None):
    if entries is None:
        entries = [("1m", "long", 10.0, 30.0, "S1")]
    horizons = {}
    for entry in entries:
        if isinstance(entry, dict):
            horizons[entry.get("horizon", "1m")] = entry
            continue
        horizon, side, notional_pct, gross, sid = entry
        horizons[horizon] = {
            "decision": "position",
            "side": side,
            "risk_pct": 0.2,
            "notional_pct": notional_pct,
            "lots": {"available": False, "value": None},
            "stop_bps": 150.0,
            "edge": {"gross_edge_bps": gross, "net_edge_bps": gross, "side": side},
            "strategy_id": sid,
        }
    return {
        "instrument": instrument,
        "as_of": as_of,
        "available": True,
        "result": "position" if horizons else "no_position",
        "reason": "sized",
        "horizons": horizons,
    }


def empty_sizing(instrument="EURUSD", as_of=AS_OF, reason="no_position — skill_non_positive"):
    return {
        "instrument": instrument,
        "as_of": as_of,
        "available": True,
        "result": "no_position",
        "reason": reason,
        "horizons": {
            "1m": {"decision": "no_position", "side": "long", "risk_pct": 0.0, "notional_pct": 0.0}
        },
    }


def active_library(as_of=AS_OF, strategies=None):
    strategies = strategies if strategies is not None else [
        {"id": "S1", "state": "active"},
        {"id": "S2", "state": "active"},
    ]
    return {
        "index": {
            "as_of": as_of,
            "available": True,
            "library_state": "populated" if strategies else "empty",
            "strategies": strategies,
        },
        "specs": {},
    }


def empty_library(as_of=AS_OF):
    return {
        "index": {
            "as_of": as_of,
            "available": True,
            "library_state": "empty",
            "strategies": [],
            "registered": {"total": 33},
            "validation": {
                "records": 33,
                "by_verdict": {"validated": 0, "rejected": 8, "thin": 10, "unavailable": 15},
            },
            "reason": "0 validated hypotheses",
        },
        "specs": {},
    }


def limits_record(verdicts=None, policy=None, as_of=AS_OF):
    if verdicts is None:
        verdicts = [
            {"instrument": "EURUSD", "horizon": "1m", "strategy_id": "S1", "verdict": "allowed"},
            {"instrument": "EURUSD", "horizon": "3m", "strategy_id": "S2", "verdict": "allowed"},
            {"instrument": "XAUUSD", "horizon": "1m", "strategy_id": "S1", "verdict": "allowed"},
            {"instrument": "XAUUSD", "horizon": "1w", "strategy_id": "S1", "verdict": "allowed"},
        ]
    return {
        "as_of": as_of,
        "available": True,
        "policy": policy or {},
        "verdicts": verdicts,
    }


def allow_all(*keys):
    return [
        {"instrument": instrument, "horizon": horizon, "strategy_id": sid, "verdict": "allowed"}
        for instrument, horizon, sid in keys
    ]


def spillover(as_of=AS_OF, links=None):
    if links is None:
        links = [
            {
                "source": "EURUSD",
                "target": "GOLD",
                "available": True,
                "shock_beta": 0.948,
                "label": "dampens",
                "same_sign": True,
                "shock_months": 9,
            },
            {
                "source": "GOLD",
                "target": "EURUSD",
                "available": True,
                "shock_beta": 0.153,
                "label": "unstable_sample",
                "same_sign": False,
            },
        ]
    return {"as_of": as_of, "available": True, "links": links}


DEFAULT = object()


def build(
    sizing=None,
    limits=DEFAULT,
    costs=DEFAULT,
    library=DEFAULT,
    spillover_record=DEFAULT,
    day=AS_OF,
    legs=None,
    **kwargs,
):
    if sizing is None:
        sizing = {"EURUSD": sizing_record(), "XAUUSD": None}
    if limits is DEFAULT:
        limits = limits_record()
    if costs is DEFAULT:
        costs = {"EURUSD": cost_record(instrument="EURUSD"), "XAUUSD": cost_record(instrument="XAUUSD")}
    if library is DEFAULT:
        library = active_library()
    if spillover_record is DEFAULT:
        spillover_record = spillover()
    return portfolio_state(
        day,
        sizing=sizing,
        limits=limits,
        costs=costs,
        library=library,
        legs=legs if legs is not None else LEGS,
        spillover=spillover_record,
        cross_asset={},
        strength=None,
        regime={},
        risk_appetite=None,
        spec=PortfolioSpec(),
        **kwargs,
    )


class TestExposureAccounting(unittest.TestCase):
    def test_long_eurusd_look_through_currency_legs(self):
        state = build()
        exp = state["exposures"]
        self.assertEqual(exp["gross"], 10.0)
        self.assertEqual(exp["net"], 10.0)
        self.assertEqual(exp["by_currency"]["EUR"]["net"], 10.0)
        self.assertEqual(exp["by_currency"]["EUR"]["gross"], 10.0)
        self.assertEqual(exp["by_currency"]["USD"]["net"], -10.0)
        self.assertEqual(exp["by_currency"]["USD"]["gross"], 10.0)
        self.assertEqual(exp["by_instrument"]["EURUSD"]["net"], 10.0)
        self.assertEqual(exp["by_instrument"]["EURUSD"]["count"], 1)
        self.assertEqual(exp["by_instrument"]["XAUUSD"]["gross"], 0.0)
        self.assertEqual(exp["by_horizon"]["1m"]["gross"], 10.0)
        self.assertEqual(exp["by_horizon"]["1w"]["count"], 0)

    def test_opposite_horizons_offset_net_but_not_gross(self):
        sizing = {
            "EURUSD": sizing_record(
                entries=[
                    ("1m", "long", 10.0, 30.0, "S1"),
                    ("3m", "short", 4.0, 10.0, "S2"),
                ]
            ),
            "XAUUSD": None,
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("EURUSD", "3m", "S2"))
        )
        state = build(sizing=sizing, limits=limits)
        exp = state["exposures"]
        self.assertEqual(exp["gross"], 14.0)
        self.assertEqual(exp["net"], 6.0)
        self.assertEqual(exp["long"], 10.0)
        self.assertEqual(exp["short"], 4.0)
        self.assertEqual(exp["by_currency"]["EUR"]["net"], 6.0)
        self.assertEqual(exp["by_currency"]["USD"]["net"], -6.0)
        self.assertEqual(exp["by_currency"]["USD"]["gross"], 14.0)
        self.assertEqual(state["horizons"]["1m"]["net"], 10.0)
        self.assertEqual(state["horizons"]["3m"]["net"], -4.0)

    def test_cross_instrument_usd_offset(self):
        sizing = {
            "EURUSD": sizing_record(entries=[("1m", "long", 10.0, 30.0, "S1")]),
            "XAUUSD": sizing_record(entries=[("1w", "short", 6.0, 10.0, "S1")]),
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("XAUUSD", "1w", "S1"))
        )
        state = build(sizing=sizing, limits=limits)
        exp = state["exposures"]
        self.assertEqual(exp["gross"], 16.0)
        self.assertEqual(exp["net"], 4.0)
        self.assertEqual(exp["by_currency"]["USD"]["net"], -4.0)
        self.assertEqual(exp["by_currency"]["USD"]["gross"], 16.0)
        self.assertEqual(exp["by_currency"]["XAU"]["net"], -6.0)
        self.assertEqual(exp["by_currency"]["EUR"]["net"], 10.0)

    def test_metal_is_marked_as_metal_not_currency(self):
        sizing = {
            "EURUSD": None,
            "XAUUSD": sizing_record(entries=[("1m", "long", 5.0, 60.0, "S1")]),
        }
        limits = limits_record(verdicts=allow_all(("XAUUSD", "1m", "S1")))
        state = build(sizing=sizing, limits=limits)
        self.assertEqual(state["exposures"]["by_currency"]["XAU"]["kind"], "metal")
        self.assertEqual(state["exposures"]["by_currency"]["EUR"]["kind"], "currency")
        self.assertEqual(state["exposures"]["by_currency"]["XAU"]["net"], 5.0)

    def test_empty_portfolio_still_lists_zero_exposures(self):
        state = build(sizing={"EURUSD": empty_sizing(), "XAUUSD": empty_sizing()})
        exp = state["exposures"]
        self.assertTrue(state["empty"])
        self.assertEqual(exp["gross"], 0.0)
        self.assertEqual(set(exp["by_currency"]), {"EUR", "USD", "XAU"})
        self.assertEqual(set(exp["by_instrument"]), {"EURUSD", "XAUUSD"})
        for row in exp["by_currency"].values():
            self.assertEqual(row["gross"], 0.0)
            self.assertEqual(row["net"], 0.0)


class TestLibraryGate(unittest.TestCase):
    def test_empty_library_excludes_every_candidate(self):
        state = build(library=empty_library())
        self.assertTrue(state["empty"])
        self.assertEqual(state["status"], "no_targets")
        self.assertEqual(state["targets"], [])
        self.assertEqual(state["excluded"][0]["stage"], "library")
        self.assertEqual(state["excluded"][0]["reason"], "library_empty")
        self.assertEqual(state["exposures"]["gross"], 0.0)

    def test_suspended_strategy_is_excluded(self):
        library = active_library(strategies=[{"id": "S1", "state": "suspended"}])
        state = build(library=library)
        self.assertEqual(state["excluded"][0]["reason"], "strategy_not_active:suspended")

    def test_unknown_strategy_is_excluded(self):
        library = active_library(strategies=[{"id": "S2", "state": "active"}])
        state = build(library=library)
        self.assertEqual(state["excluded"][0]["reason"], "strategy_not_in_library")

    def test_missing_strategy_id_passes_when_library_has_active_strategy(self):
        state = build(sizing={"EURUSD": sizing_record(entries=[("1m", "long", 10.0, 30.0, None)]), "XAUUSD": None},
                      limits=limits_record(verdicts=[
                          {"instrument": "EURUSD", "horizon": "1m", "verdict": "allowed"}
                      ]))
        self.assertEqual(state["status"], "constructed")
        self.assertEqual(state["targets"][0]["strategy_id"], None)

    def test_missing_strategy_id_excluded_when_library_has_no_active_strategy(self):
        library = active_library(strategies=[{"id": "S2", "state": "suspended"}])
        state = build(
            sizing={"EURUSD": sizing_record(entries=[("1m", "long", 10.0, 30.0, None)]), "XAUUSD": None},
            library=library,
        )
        self.assertEqual(state["excluded"][0]["reason"], "strategy_not_in_library")

    def test_stale_library_index_is_refused(self):
        state = build(library=active_library(as_of="2026-12-01"))
        self.assertEqual(state["excluded"][0]["reason"], "strategy_library_unavailable")
        self.assertIn("stale or future", state["excluded"][0]["detail"])

    def test_missing_library_is_refused(self):
        state = build(library=None)
        self.assertEqual(state["excluded"][0]["reason"], "strategy_library_unavailable")


class TestCostGate(unittest.TestCase):
    def test_below_min_edge_is_excluded(self):
        sizing = {"EURUSD": sizing_record(entries=[("1m", "long", 10.0, 20.0, "S1")]), "XAUUSD": None}
        state = build(sizing=sizing)
        self.assertEqual(state["status"], "no_targets")
        self.assertEqual(state["excluded"][0]["reason"], "below_min_edge")

    def test_net_edge_is_gross_minus_round_trip(self):
        state = build()
        target = state["targets"][0]
        self.assertAlmostEqual(target["cost"]["round_trip_bps"], 17.7114)
        self.assertAlmostEqual(target["cost"]["net_edge_bps"], 30.0 - 17.7114, places=4)
        self.assertEqual(target["cost"]["net_edge_basis"], "gross_minus_cost")
        self.assertEqual(state["cost"]["per_target"][0]["target_id"], target["target_id"])

    def test_negative_sizing_net_edge_is_excluded(self):
        block = {
            "decision": "position",
            "side": "long",
            "risk_pct": 0.2,
            "notional_pct": 10.0,
            "stop_bps": 150.0,
            "net_edge_bps": -0.5,
            "strategy_id": "S1",
        }
        sizing = {"EURUSD": sizing_record(entries=[block]), "XAUUSD": None}
        state = build(sizing=sizing)
        self.assertEqual(state["excluded"][0]["reason"], "net_edge_non_positive")

    def test_unverified_edge_is_excluded(self):
        block = {
            "decision": "position",
            "side": "long",
            "risk_pct": 0.2,
            "notional_pct": 10.0,
            "stop_bps": 150.0,
            "strategy_id": "S1",
        }
        sizing = {"EURUSD": sizing_record(entries=[block]), "XAUUSD": None}
        state = build(sizing=sizing)
        self.assertEqual(state["excluded"][0]["reason"], "edge_unverified")

    def test_missing_cost_record_is_excluded(self):
        costs = {"EURUSD": None, "XAUUSD": cost_record(instrument="XAUUSD")}
        state = build(costs=costs)
        self.assertEqual(state["status"], "no_targets")
        self.assertEqual(state["excluded"][0]["reason"], "cost_unavailable")
        self.assertEqual(state["excluded"][0]["stage"], "cost")

    def test_invalid_direction_and_horizon_are_excluded_at_normalise(self):
        sizing = {
            "EURUSD": {
                "instrument": "EURUSD",
                "as_of": AS_OF,
                "available": True,
                "candidates": [
                    {"horizon": "1m", "direction": "up", "notional_pct": 10.0, "strategy_id": "S1"},
                    {"horizon": "12m", "direction": "long", "notional_pct": 10.0, "strategy_id": "S1"},
                    {"horizon": "1m", "direction": "long", "notional_pct": 0.0, "strategy_id": "S1"},
                ],
            },
            "XAUUSD": None,
        }
        state = build(sizing=sizing)
        reasons = sorted(entry["reason"] for entry in state["excluded"])
        self.assertEqual(reasons, ["direction_invalid", "horizon_unknown", "zero_size"])
        self.assertTrue(state["empty"])
        self.assertEqual(state["status"], "no_candidates")


class TestLimitsGate(unittest.TestCase):
    def test_missing_limits_record_withholds_targets(self):
        state = build(limits=None)
        self.assertTrue(state["empty"])
        self.assertEqual(state["status"], "limits_unavailable")
        self.assertEqual(state["excluded"][0]["reason"], "limits_unavailable")
        self.assertFalse(state["limits_applied"]["source_available"])

    def test_blocked_verdict_drops_candidate_with_reason(self):
        limits = limits_record(
            verdicts=[
                {
                    "instrument": "EURUSD",
                    "horizon": "1m",
                    "strategy_id": "S1",
                    "verdict": "blocked",
                    "reasons": ["event blackout", "drawdown stop"],
                }
            ]
        )
        state = build(limits=limits)
        self.assertEqual(state["excluded"][0]["reason"], "limit_blocked")
        self.assertIn("event blackout", state["excluded"][0]["detail"])
        self.assertEqual(state["targets"], [])

    def test_capped_verdict_trims_notional(self):
        limits = limits_record(
            verdicts=[
                {
                    "instrument": "EURUSD",
                    "horizon": "1m",
                    "strategy_id": "S1",
                    "verdict": "capped",
                    "adjusted_notional": 4.0,
                    "reasons": ["per-instrument cap"],
                }
            ]
        )
        state = build(limits=limits)
        target = state["targets"][0]
        self.assertEqual(target["notional"], 4.0)
        self.assertEqual(target["notional_original"], 10.0)
        self.assertTrue(target["trimmed"])
        self.assertEqual(target["adjustments"][0]["stage"], "limit_verdict")
        self.assertEqual(state["exposures"]["gross"], 4.0)
        self.assertEqual(len(state["limits_applied"]["trims"]), 0)

    def test_capped_verdict_by_size_factor(self):
        limits = limits_record(
            verdicts=[
                {
                    "instrument": "EURUSD",
                    "horizon": "1m",
                    "strategy_id": "S1",
                    "verdict": "capped",
                    "size_factor": 0.5,
                }
            ]
        )
        state = build(limits=limits)
        self.assertEqual(state["targets"][0]["notional"], 5.0)

    def test_capped_without_adjustment_is_excluded(self):
        limits = limits_record(
            verdicts=[
                {
                    "instrument": "EURUSD",
                    "horizon": "1m",
                    "strategy_id": "S1",
                    "verdict": "capped",
                }
            ]
        )
        state = build(limits=limits)
        self.assertEqual(state["excluded"][0]["reason"], "capped_without_adjustment")

    def test_no_matching_verdict_is_excluded(self):
        limits = limits_record(
            verdicts=[
                {"instrument": "XAUUSD", "horizon": "1m", "strategy_id": "S1", "verdict": "allowed"}
            ]
        )
        state = build(limits=limits)
        self.assertEqual(state["excluded"][0]["reason"], "no_limit_verdict")
        self.assertEqual(state["targets"], [])


class TestPortfolioCaps(unittest.TestCase):
    def test_currency_cap_trims_second_candidate(self):
        sizing = {
            "EURUSD": sizing_record(
                entries=[("1m", "long", 10.0, 30.0, "S1"), ("3m", "short", 10.0, 10.0, "S2")]
            ),
            "XAUUSD": None,
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("EURUSD", "3m", "S2")),
            policy={"max_per_currency_pct": 12.0},
        )
        state = build(sizing=sizing, limits=limits)
        by_h = {t["horizon"]: t for t in state["targets"]}
        self.assertEqual(by_h["1m"]["notional"], 10.0)
        self.assertEqual(by_h["3m"]["notional"], 2.0)
        self.assertTrue(by_h["3m"]["trimmed"])
        self.assertEqual(by_h["3m"]["adjustments"][0]["stage"], "portfolio_caps")
        self.assertEqual(state["exposures"]["by_currency"]["EUR"]["gross"], 12.0)
        self.assertEqual(state["exposures"]["by_currency"]["EUR"]["cap"], 12.0)
        self.assertEqual(state["exposures"]["by_currency"]["EUR"]["cap_utilization"], 1.0)
        self.assertEqual(len(state["limits_applied"]["trims"]), 1)

    def test_cluster_cap_caps_combined_exposure(self):
        sizing = {
            "EURUSD": sizing_record(entries=[("1m", "long", 10.0, 30.0, "S1")]),
            "XAUUSD": sizing_record(entries=[("1w", "long", 10.0, 60.0, "S1")]),
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("XAUUSD", "1w", "S1")),
            policy={"max_cluster_pct": 12.0},
        )
        state = build(sizing=sizing, limits=limits)
        self.assertEqual(state["exposures"]["by_cluster"]["cluster_1"]["gross"], 12.0)
        self.assertEqual(state["exposures"]["gross"], 12.0)
        trimmed = [t for t in state["targets"] if t["trimmed"]]
        self.assertEqual(len(trimmed), 1)
        self.assertEqual(trimmed[0]["instrument"], "XAUUSD")
        self.assertEqual(trimmed[0]["notional"], 2.0)
        self.assertIn("cluster:cluster_1", trimmed[0]["adjustments"][0]["reason"])

    def test_instrument_cap_applies(self):
        sizing = {
            "EURUSD": sizing_record(
                entries=[("1m", "long", 10.0, 30.0, "S1"), ("3m", "short", 10.0, 10.0, "S2")]
            ),
            "XAUUSD": None,
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("EURUSD", "3m", "S2")),
            policy={"max_per_instrument_pct": 15.0},
        )
        state = build(sizing=sizing, limits=limits)
        by_h = {t["horizon"]: t["notional"] for t in state["targets"]}
        self.assertEqual(by_h, {"1m": 10.0, "3m": 5.0})
        self.assertEqual(state["exposures"]["by_instrument"]["EURUSD"]["gross"], 15.0)

    def test_gross_and_net_caps_keep_net_within_limit(self):
        sizing = {
            "EURUSD": sizing_record(entries=[("1m", "long", 10.0, 30.0, "S1")]),
            "XAUUSD": sizing_record(entries=[("1w", "short", 6.0, 10.0, "S1")]),
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("XAUUSD", "1w", "S1")),
            policy={"max_net_exposure": 5.0, "max_gross_exposure": 15.0},
        )
        state = build(sizing=sizing, limits=limits)
        exp = state["exposures"]
        self.assertLessEqual(abs(exp["net"]), 5.0 + 1e-9)
        self.assertLessEqual(exp["gross"], 15.0 + 1e-9)
        self.assertEqual(exp["gross"], 11.0)
        self.assertEqual(exp["net"], -1.0)

    def test_zero_headroom_excludes_candidate_with_cap_reason(self):
        sizing = {
            "EURUSD": sizing_record(
                entries=[("1m", "long", 10.0, 30.0, "S1"), ("3m", "short", 10.0, 10.0, "S2")]
            ),
            "XAUUSD": None,
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("EURUSD", "3m", "S2")),
            policy={"max_per_currency_pct": 10.0},
        )
        state = build(sizing=sizing, limits=limits)
        self.assertEqual(len(state["targets"]), 1)
        self.assertEqual(state["excluded"][0]["reason"], "portfolio_cap")
        self.assertEqual(state["excluded"][0]["cap"], "currency:EUR")

    def test_quote_currency_policy_uses_notional_caps(self):
        sizing = {
            "EURUSD": {
                "instrument": "EURUSD",
                "as_of": AS_OF,
                "available": True,
                "candidates": [
                    {"horizon": "1m", "direction": "long", "notional": 10000.0, "gross_edge_bps": 30.0, "strategy_id": "S1"},
                    {"horizon": "3m", "direction": "short", "notional": 10000.0, "gross_edge_bps": 10.0, "strategy_id": "S2"},
                ],
            },
            "XAUUSD": None,
        }
        limits = limits_record(
            verdicts=allow_all(("EURUSD", "1m", "S1"), ("EURUSD", "3m", "S2")),
            policy={"max_currency_notional": 15000.0},
        )
        state = build(sizing=sizing, limits=limits)
        self.assertEqual(state["exposure_unit"], "quote_currency")
        by_h = {t["horizon"]: t["notional"] for t in state["targets"]}
        self.assertEqual(by_h, {"1m": 10000.0, "3m": 5000.0})

    def test_mixed_units_are_rejected(self):
        sizing = {
            "EURUSD": {
                "instrument": "EURUSD",
                "as_of": AS_OF,
                "available": True,
                "candidates": [
                    {"horizon": "1m", "direction": "long", "notional_pct": 10.0, "gross_edge_bps": 30.0, "strategy_id": "S1"},
                    {"horizon": "3m", "direction": "short", "notional": 10000.0, "gross_edge_bps": 10.0, "strategy_id": "S2"},
                ],
            },
            "XAUUSD": None,
        }
        state = build(sizing=sizing)
        self.assertEqual(state["excluded"][0]["reason"], "unit_mismatch")


class TestStateAndDeterminism(unittest.TestCase):
    def test_no_sizing_records_is_honest_empty(self):
        state = build(sizing={"EURUSD": None, "XAUUSD": None})
        self.assertTrue(state["available"])
        self.assertTrue(state["empty"])
        self.assertEqual(state["status"], "no_candidates")
        self.assertEqual(state["inputs"]["sizing"]["EURUSD"]["status"], "unavailable")
        self.assertEqual(state["inputs"]["sizing"]["XAUUSD"]["status"], "unavailable")
        self.assertIn("sizing unavailable for EURUSD, XAUUSD", state["reason"])
        self.assertEqual(state["targets"], [])
        self.assertEqual(state["excluded"], [])

    def test_no_position_sizing_is_reported(self):
        state = build(sizing={"EURUSD": empty_sizing(), "XAUUSD": empty_sizing()})
        self.assertEqual(state["status"], "no_candidates")
        self.assertEqual(state["inputs"]["sizing"]["EURUSD"]["status"], "no_position")
        self.assertIn("no position for EURUSD, XAUUSD", state["reason"])

    def test_stale_sizing_record_is_unavailable(self):
        state = build(sizing={"EURUSD": sizing_record(as_of="2026-12-01"), "XAUUSD": None})
        self.assertEqual(state["inputs"]["sizing"]["EURUSD"]["status"], "unavailable")
        self.assertIn("stale or future", state["inputs"]["sizing"]["EURUSD"]["reason"])

    def test_constructed_status_and_schema(self):
        state = build()
        self.assertFalse(state["empty"])
        self.assertEqual(state["status"], "constructed")
        self.assertEqual(len(state["targets"]), 1)
        target = state["targets"][0]
        self.assertEqual(target["instrument"], "EURUSD")
        self.assertEqual(target["direction"], "long")
        self.assertEqual(target["notional"], 10.0)
        self.assertEqual(target["notional_signed"], 10.0)
        self.assertEqual(target["strategy_id"], "S1")
        self.assertEqual(state["limits_applied"]["verdicts_matched"], 1)
        validate(dict(state, schema=PORTFOLIO_TARGET, schema_version=1))

    def test_deterministic(self):
        self.assertEqual(build(), build())

    def test_no_leg_definitions_makes_record_unavailable(self):
        state = build(legs={})
        self.assertFalse(state["available"])
        self.assertEqual(state["status"], "unavailable")
        self.assertTrue(state["empty"])
        validate(dict(state, schema=PORTFOLIO_TARGET, schema_version=1))

    def test_spillover_unavailable_falls_back_to_shared_currency_cluster(self):
        clusters = build_clusters(
            ["EURUSD", "XAUUSD"], LEGS, None, AS_OF, PortfolioSpec()
        )
        self.assertEqual(len(clusters["clusters"]), 1)
        self.assertEqual(clusters["clusters"][0]["basis"], ["shared_currency_leg"])

    def test_unstable_spillover_link_is_not_used_for_cluster(self):
        links = [
            {
                "source": "EURUSD",
                "target": "GOLD",
                "available": True,
                "shock_beta": 0.9,
                "label": "unstable_sample",
                "same_sign": False,
            }
        ]
        clusters = build_clusters(
            ["EURUSD", "XAUUSD"], LEGS, spillover(links=links), AS_OF, PortfolioSpec()
        )
        self.assertEqual(clusters["clusters"][0]["basis"], ["shared_currency_leg"])
        self.assertEqual(
            clusters["pairs"]["EURUSD|XAUUSD"]["evidence"]["spillover"]["label"],
            "unstable_sample",
        )

    def test_legs_from_registry_parses_fallback(self):
        registry = {
            "instruments": [
                {"symbol": "EURUSD", "base": "EUR", "quote": "USD", "source": "convention"},
                {"symbol": "XAUUSD", "base": "XAU", "quote": "USD", "source": "broker_sheet"},
            ]
        }
        self.assertEqual(legs_from_registry(registry, ["EURUSD"])["EURUSD"]["base"], "EUR")
        self.assertEqual(legs_from_registry({}, ["GBPJPY"])["GBPJPY"], {"base": "GBP", "quote": "JPY", "source": "symbol_parse"})

    def test_candidates_from_sizing_reads_real_contract_shape(self):
        record = sizing_record(entries=[("1m", "short", 4.0, 12.0, "S1")])
        candidates, bad, info = candidates_from_sizing(record, "EURUSD", AS_OF, PortfolioSpec())
        self.assertEqual(bad, [])
        self.assertEqual(info["status"], "candidate")
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["direction"], "short")
        self.assertEqual(candidate["sign"], -1)
        self.assertEqual(candidate["notional"], 4.0)
        self.assertEqual(candidate["notional_unit"], "pct_equity")
        self.assertEqual(candidate["gross_edge_bps"], 12.0)

    def test_normalise_candidate_rejects_bad_input(self):
        candidate, reason, _ = normalise_candidate(
            {"horizon": "1m", "direction": "long", "notional": -5.0}, "EURUSD", AS_OF, PortfolioSpec()
        )
        self.assertIsNone(candidate)
        self.assertEqual(reason, "zero_size")

    def test_exposures_accounting_pure_function(self):
        targets = [
            {"instrument": "EURUSD", "horizon": "1m", "sign": 1, "notional": 100.0},
            {"instrument": "XAUUSD", "horizon": "1m", "sign": -1, "notional": 40.0},
        ]
        clusters = build_clusters(
            ["EURUSD", "XAUUSD"], LEGS, spillover(), AS_OF, PortfolioSpec()
        )["clusters"]
        exp = account_exposures(targets, LEGS, clusters, {}, "quote_currency", PortfolioSpec())
        self.assertEqual(exp["gross"], 140.0)
        self.assertEqual(exp["net"], 60.0)
        self.assertEqual(exp["by_currency"]["USD"]["net"], -60.0)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from run_portfolio import load_sources  # noqa: E402

        cls.sources = load_sources(AS_OF)
        cls.state = portfolio_state(
            AS_OF,
            sizing=cls.sources["sizing"],
            limits=cls.sources["limits"],
            costs=cls.sources["costs"],
            library=cls.sources["library"],
            legs=cls.sources["legs"],
            spillover=cls.sources["spillover"],
            cross_asset=cls.sources["cross_asset"],
            strength=cls.sources["strength"],
            regime=cls.sources["regime"],
            risk_appetite=cls.sources["risk_appetite"],
            spec=PortfolioSpec(),
        )

    def test_real_record_validates_and_is_honestly_empty(self):
        validate(dict(self.state, schema=PORTFOLIO_TARGET, schema_version=1))
        self.assertTrue(self.state["available"])
        self.assertTrue(self.state["empty"])
        self.assertEqual(self.state["status"], "no_candidates")
        self.assertEqual(self.state["targets"], [])
        self.assertEqual(self.state["excluded"], [])
        self.assertIn("no position without a validated strategy", self.state["reason"])
        self.assertEqual(self.state["data_through"], AS_OF)

    def test_real_sizing_is_no_position_and_library_empty(self):
        sizing = self.state["inputs"]["sizing"]
        self.assertEqual(sizing["EURUSD"]["status"], "no_position")
        self.assertEqual(sizing["XAUUSD"]["status"], "no_position")
        library = self.state["inputs"]["strategy_library"]
        self.assertTrue(library["available"])
        self.assertEqual(library["library_state"], "empty")
        self.assertEqual(library["registered_total"], 33)
        self.assertEqual(library["by_verdict"]["validated"], 0)
        self.assertEqual(library["by_verdict"]["rejected"], 8)
        self.assertEqual(library["by_verdict"]["thin"], 10)
        self.assertEqual(library["by_verdict"]["unavailable"], 15)

    def test_real_exposures_are_zero_with_all_factor_rows(self):
        exp = self.state["exposures"]
        self.assertEqual(exp["gross"], 0.0)
        self.assertEqual(exp["net"], 0.0)
        self.assertEqual(set(exp["by_currency"]), {"EUR", "USD", "XAU"})
        self.assertEqual(exp["by_currency"]["XAU"]["kind"], "metal")
        self.assertEqual(set(exp["by_instrument"]), {"EURUSD", "XAUUSD"})

    def test_real_cluster_comes_from_stable_spillover_beta(self):
        clusters = self.state["clusters"]
        self.assertTrue(clusters["source_available"])
        self.assertEqual(len(clusters["clusters"]), 1)
        cluster = clusters["clusters"][0]
        self.assertEqual(cluster["members"], ["EURUSD", "XAUUSD"])
        self.assertEqual(cluster["basis"], ["spillover:EURUSD->GOLD"])
        pair = clusters["pairs"]["EURUSD|XAUUSD"]
        self.assertTrue(pair["linked"])
        self.assertEqual(pair["evidence"]["shock_beta"], 0.948)
        self.assertEqual(pair["evidence"]["label"], "dampens")

    def test_real_strength_is_context_only_no_tilt(self):
        strength = self.state["context"]["currency_strength"]
        self.assertTrue(strength["available"])
        self.assertFalse(strength["cross_section"])
        self.assertFalse(strength["portfolio_usefulness"]["available"])
        self.assertFalse(strength["tilt_applied"])
        self.assertEqual(strength["pairs_available"], ["EURUSD"])

    def test_real_regime_and_cross_asset_context(self):
        regime = self.state["context"]["regime"]
        self.assertEqual(regime["EURUSD"]["label"], "trend_stressed")
        self.assertTrue(regime["EURUSD"]["transition_alert"])
        self.assertEqual(regime["XAUUSD"]["label"], "range_normal")
        cross = self.state["context"]["cross_asset"]
        self.assertTrue(cross["EURUSD"]["available"])
        self.assertIn("dollar", cross["EURUSD"]["usable_drivers"])
        self.assertFalse(cross["XAUUSD"]["available"])

    def test_real_empty_library_blocks_a_hypothetical_sized_candidate(self):
        sizing = dict(self.sources["sizing"])
        sizing["EURUSD"] = sizing_record(entries=[("1m", "short", 4.0, 12.0, "S1")])
        state = portfolio_state(
            AS_OF,
            sizing=sizing,
            limits=limits_record(verdicts=allow_all(("EURUSD", "1m", "S1"))),
            costs=self.sources["costs"],
            library=self.sources["library"],
            legs=self.sources["legs"],
            spillover=self.sources["spillover"],
            cross_asset=self.sources["cross_asset"],
            strength=self.sources["strength"],
            regime=self.sources["regime"],
            risk_appetite=self.sources["risk_appetite"],
            spec=PortfolioSpec(),
        )
        self.assertTrue(state["empty"])
        self.assertEqual(state["status"], "no_targets")
        self.assertEqual(state["excluded"][0]["stage"], "library")
        self.assertEqual(state["excluded"][0]["reason"], "library_empty")
        self.assertEqual(state["exposures"]["gross"], 0.0)


if __name__ == "__main__":
    unittest.main()
