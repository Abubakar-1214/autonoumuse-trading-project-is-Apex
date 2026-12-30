"""Tests for 07_strategy/09_risk_limits.

Sab se ahem baatein:

    * VaR/CVaR historical quantile se (as_of tak bars), horizon sqrt scaling
    * policy versioned + deterministic digest; pct_equity aur quote_currency dono units
    * verdict: allowed / capped (size_factor + adjusted_notional) / blocked (reasons)
    * caps: gross / net / instrument / currency / cluster / per-trade risk / VaR / CVaR / stress
    * blocked: event blackout, market closed, drawdown stop, daily loss, zero headroom
    * account equity unavailable (Layer 08) -> drawdown/daily-loss checks `unavailable`, number nahi
    * koi proposal na ho -> verdicts khali, status no_proposals
    * real captures: sizing no_position / portfolio empty -> no_proposals; real VaR/CVaR + tail
"""

import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "09_risk_limits"))
sys.path.insert(0, str(APEX / "_tools"))
sys.path.insert(0, str(APEX / "07_strategy" / "08_portfolio_construction"))

from records import RISK_LIMITS, validate  # noqa: E402
from risk_limits import (  # noqa: E402
    RiskLimitsSpec,
    RiskPolicy,
    build_clusters,
    limits_state,
    portfolio_risk,
    return_series,
    standalone_risk,
    var_cvar,
)

AS_OF = "2026-12-24"
LEGS = {
    "EURUSD": {"base": "EUR", "quote": "USD"},
    "XAUUSD": {"base": "XAU", "quote": "USD"},
}


def make_bars(returns_pct, end="2026-12-18", start_close=100.0):
    """Synthetic daily bars from a list of daily % returns, ending on `end`."""
    end_day = date.fromisoformat(end)
    days = []
    cursor = end_day
    while len(days) < len(returns_pct) + 1:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    days = list(reversed(days))
    bars = [{"time": days[0].isoformat() + "T00:00:00Z", "close": start_close}]
    close = start_close
    for stamp, ret in zip(days[1:], returns_pct):
        close = close * (1.0 + ret / 100.0)
        bars.append({"time": stamp.isoformat() + "T00:00:00Z", "close": close})
    return bars


def alternating_returns(n=120, amplitude=0.6):
    """Deterministic small return series: -0.6% / +0.5% alternating."""
    return [amplitude if i % 2 == 0 else -amplitude * 0.8 for i in range(n)]


def bars_for(trend=0.01):
    return make_bars([trend * ((i % 4) - 1.5) for i in range(120)])


def portfolio(targets=None, as_of=AS_OF, unit="quote_currency", status=None):
    targets = targets or []
    return {
        "as_of": as_of,
        "available": True,
        "empty": not targets,
        "status": status or ("constructed" if targets else "no_candidates"),
        "reason": "test portfolio",
        "exposure_unit": unit,
        "targets": targets,
    }


def target(candidate_id="EURUSD|1m|S1|long", instrument="EURUSD", horizon="1m", direction="long", notional=10000.0, strategy_id="S1", risk_pct=0.2):
    return {
        "target_id": candidate_id,
        "instrument": instrument,
        "horizon": horizon,
        "direction": direction,
        "notional": notional,
        "strategy_id": strategy_id,
        "risk_pct": risk_pct,
    }


def cross_asset_eurusd(as_of=AS_OF):
    return {
        "pair": "EURUSD",
        "as_of": as_of,
        "available": True,
        "observations": 57,
        "drivers": [
            {"driver": "dollar", "correlation": -0.919, "label": "stable"},
            {"driver": "gold", "correlation": 0.541, "label": "stable"},
            {"driver": "equity", "correlation": 0.376, "label": "regime_dependent"},
        ],
    }


def carry_record(instrument="EURUSD", as_of=AS_OF):
    if instrument == "XAUUSD":
        crash = {
            "label": "crash_tail_present",
            "episodes": [{"date": "2026-01-28", "return_pct": -6.58}],
            "worst_5day_episodes": [{"end_date": "2026-01-28", "return_pct": -10.51}],
            "jumps": {"against_carry": 7, "total": 13},
        }
    else:
        crash = {
            "label": "crash_tail_present",
            "episodes": [{"date": "2025-04-10", "return_pct": -2.8}],
            "worst_5day_episodes": [{"end_date": "2022-11-11", "return_pct": -4.2}],
            "jumps": {"against_carry": 5, "total": 9},
        }
    return {"pair": instrument, "as_of": as_of, "available": True, "crash_risk": crash}


DEFAULT = object()


def run(
    proposals=None,
    portfolio_record=DEFAULT,
    *,
    policy=None,
    bars=None,
    cross_asset=None,
    carry=None,
    events=None,
    at=None,
    account_state=None,
    day=AS_OF,
    legs=None,
):
    if bars is None:
        bars = {"EURUSD": bars_for(0.2), "XAUUSD": bars_for(0.5)}
    if carry is None:
        carry = {"EURUSD": carry_record("EURUSD", as_of=min(day, AS_OF)), "XAUUSD": carry_record("XAUUSD", as_of=min(day, AS_OF))}
    if proposals is None and portfolio_record is DEFAULT:
        portfolio_record = portfolio(targets=[])
    return limits_state(
        day,
        portfolio=portfolio_record,
        proposals=proposals,
        cross_asset=cross_asset or {},
        carry=carry,
        strength=None,
        bars=bars,
        volatility={},
        risk_appetite=None,
        events=events,
        at=at,
        legs=legs if legs is not None else LEGS,
        account_state=account_state,
        spec=RiskLimitsSpec(),
        policy=policy or RiskPolicy(),
    )


class TestVarCvar(unittest.TestCase):
    def test_quantile_and_tail_mean(self):
        values = [-5.0, -4.0, -3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
        stats = var_cvar(values, 0.9)
        # 10th percentile of 11 sorted values = -4.0 (cut), tail = [-5, -4]
        self.assertAlmostEqual(stats["var"], 4.0)
        self.assertAlmostEqual(stats["cvar"], 4.5)
        self.assertEqual(stats["tail_count"], 2)

    def test_empty_series_is_unavailable(self):
        stats = var_cvar([])
        self.assertFalse(stats["available"])
        self.assertIsNone(stats["var"])

    def test_positive_only_pnl_has_zero_var(self):
        stats = var_cvar([1.0, 2.0, 3.0], 0.95)
        self.assertEqual(stats["var"], 0.0)
        self.assertEqual(stats["cvar"], 0.0)

    def test_standalone_var_pct_from_bars(self):
        bars = make_bars(alternating_returns(120, 1.0))
        series = return_series(bars, AS_OF, 250)
        stats = standalone_risk(series, 250, 60, 0.95)
        self.assertTrue(stats["available"])
        self.assertEqual(stats["n"], 120)
        # returns are +1% / -0.8% alternating: 5th percentile is -0.8, tail is the -0.8 values
        self.assertAlmostEqual(stats["var_1d_pct"], 0.8, places=3)
        self.assertAlmostEqual(stats["cvar_1d_pct"], 0.8, places=3)
        self.assertAlmostEqual(stats["worst_day_pct"], -0.8, places=3)

    def test_future_bars_are_dropped(self):
        bars = make_bars(alternating_returns(60, 1.0), end="2026-12-18")
        series = return_series(bars, "2026-12-10", 250)
        self.assertTrue(all(stamp <= date.fromisoformat("2026-12-10") for stamp, _ in series))

    def test_too_few_observations_is_unavailable(self):
        bars = make_bars(alternating_returns(10, 1.0))
        stats = standalone_risk(return_series(bars, AS_OF, 250), 250, 60, 0.95)
        self.assertFalse(stats["available"])
        self.assertIn("observations", stats["reason"])

    def test_horizon_scaling_is_sqrt_days(self):
        policy = RiskPolicy()
        bars = {"EURUSD": make_bars(alternating_returns(120, 1.0))}
        returns = {"EURUSD": {stamp.isoformat(): val for stamp, val in return_series(bars["EURUSD"], AS_OF, 250)}}
        standalone = {"EURUSD": standalone_risk(return_series(bars["EURUSD"], AS_OF, 250), 250, 60, 0.95)}
        positions = [{"instrument": "EURUSD", "sign": 1, "notional": 100.0}]
        one_week = portfolio_risk(positions, returns, standalone, policy, "1w")
        one_month = portfolio_risk(positions, returns, standalone, policy, "1m")
        self.assertAlmostEqual(one_week["var"], one_week["var_1d"] * 5 ** 0.5, places=2)
        self.assertAlmostEqual(one_month["var"], one_month["var_1d"] * 21 ** 0.5, places=2)
        self.assertAlmostEqual(one_week["var_1d"], 100.0 * 0.8 / 100.0, places=3)

    def test_joint_history_credits_negative_correlation(self):
        policy = RiskPolicy()
        tb = make_bars(alternating_returns(120, 1.0))
        series = return_series(tb, AS_OF, 250)
        returns = {"A": {s.isoformat(): v for s, v in series}, "B": {s.isoformat(): -v for s, v in series}}
        standalone = {
            "A": standalone_risk(series, 250, 60, 0.95),
            "B": standalone_risk(series, 250, 60, 0.95),
        }
        positions = [
            {"instrument": "A", "sign": 1, "notional": 100.0},
            {"instrument": "B", "sign": 1, "notional": 100.0},
        ]
        risk = portfolio_risk(positions, returns, standalone, policy, "1w")
        self.assertEqual(risk["basis"], "historical_quantile_joint_history")
        self.assertLess(risk["var_1d"], risk["var"] + 1e-9)
        self.assertAlmostEqual(risk["var_1d"], 0.0, places=6)

    def test_fallback_standalone_sum_without_joint_history(self):
        policy = RiskPolicy()
        series_a = return_series(make_bars(alternating_returns(120, 1.0)), AS_OF, 250)
        returns = {"A": {s.isoformat(): v for s, v in series_a}, "B": {}}
        standalone = {
            "A": standalone_risk(series_a, 250, 60, 0.95),
            "B": standalone_risk(series_a, 250, 60, 0.95),
        }
        positions = [
            {"instrument": "A", "sign": 1, "notional": 100.0},
            {"instrument": "B", "sign": 1, "notional": 100.0},
        ]
        risk = portfolio_risk(positions, returns, standalone, policy, "1w")
        self.assertEqual(risk["basis"], "standalone_sum_no_correlation_credit")
        self.assertAlmostEqual(risk["var_1d"], 1.6, places=3)


class TestPolicy(unittest.TestCase):
    def test_policy_digest_is_deterministic_and_versioned(self):
        first, second = RiskPolicy(), RiskPolicy()
        self.assertEqual(first.digest(), second.digest())
        self.assertEqual(len(first.digest()), 16)
        changed = RiskPolicy(max_gross_exposure=25.0)
        self.assertNotEqual(first.digest(), changed.digest())

    def test_policy_snapshot_has_both_units(self):
        state = run(proposals=[])
        policy = state["policy"]
        self.assertEqual(policy["version"], "v1")
        self.assertIn("pct_equity", policy["unit_basis"])
        self.assertIn("quote_currency", policy["unit_basis"])
        self.assertEqual(policy["unit_basis"]["quote_currency"]["var_limit_notional"], 4000.0)
        self.assertEqual(policy["unit_basis"]["pct_equity"]["var_limit_pct"], 2.0)


class TestVerdicts(unittest.TestCase):
    def test_small_proposal_is_allowed(self):
        state = run(
            portfolio_record=portfolio(targets=[target(notional=10000.0)]),
            cross_asset={"EURUSD": cross_asset_eurusd()},
        )
        self.assertEqual(state["status"], "evaluated")
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "allowed")
        self.assertEqual(row["adjusted_notional"], 10000.0)
        self.assertEqual(row["size_factor"], 1.0)
        self.assertEqual(state["summary"]["allowed"], 1)
        self.assertEqual(state["summary"]["accepted_gross"], 10000.0)

    def test_instrument_cap_caps_notional(self):
        state = run(
            portfolio_record=portfolio(targets=[target(notional=150000.0)]),
            cross_asset={"EURUSD": cross_asset_eurusd()},
        )
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "capped")
        self.assertAlmostEqual(row["size_factor"], 100000.0 / 150000.0, places=5)
        self.assertAlmostEqual(row["adjusted_notional"], 100000.0, places=3)
        self.assertIn("instrument_exposure", row["reasons"])
        check = next(item for item in row["checks"] if item["check"] == "instrument_exposure")
        self.assertEqual(check["status"], "capped")
        self.assertAlmostEqual(check["applied"], 100000.0, places=3)

    def test_no_headroom_blocks_second_exposure(self):
        targets = [
            target(candidate_id="A", horizon="1m", notional=100000.0),
            target(candidate_id="B", horizon="1w", notional=10000.0),
        ]
        state = run(
            portfolio_record=portfolio(targets=targets),
            cross_asset={"EURUSD": cross_asset_eurusd()},
        )
        verdicts = {row["candidate_id"]: row for row in state["verdicts"]}
        self.assertEqual(verdicts["A"]["verdict"], "allowed")
        self.assertEqual(verdicts["B"]["verdict"], "blocked")
        self.assertIn("cap_no_headroom", verdicts["B"]["reasons"])
        self.assertIn("instrument_exposure", verdicts["B"]["reasons"])
        self.assertEqual(state["summary"]["accepted_gross"], 100000.0)

    def test_cluster_cap_binds_across_instruments(self):
        policy = RiskPolicy(max_cluster_notional=50000.0, max_instrument_notional=100000.0)
        targets = [
            target(candidate_id="E", instrument="EURUSD", notional=40000.0),
            target(candidate_id="G", instrument="XAUUSD", notional=40000.0),
        ]
        state = run(portfolio_record=portfolio(targets=targets), policy=policy)
        self.assertEqual(len(state["clusters"]["clusters"]), 1)
        verdicts = {row["candidate_id"]: row for row in state["verdicts"]}
        self.assertEqual(verdicts["E"]["verdict"], "allowed")
        self.assertEqual(verdicts["G"]["verdict"], "capped")
        self.assertIn("cluster_exposure", verdicts["G"]["reasons"])
        self.assertAlmostEqual(verdicts["G"]["adjusted_notional"], 10000.0, places=3)

    def test_per_trade_risk_cap_scales_size(self):
        targets = [target(notional=5000.0, risk_pct=2.0)]
        state = run(portfolio_record=portfolio(targets=targets))
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "capped")
        self.assertIn("risk_per_trade", row["reasons"])
        self.assertAlmostEqual(row["size_factor"], 0.5, places=4)
        self.assertAlmostEqual(row["adjusted_notional"], 2500.0, places=3)

    def test_var_cap_caps_notional_with_bisection(self):
        policy = RiskPolicy(var_limit_notional=100.0, cvar_limit_notional=2000.0)
        bars = {"EURUSD": make_bars(alternating_returns(120, 1.0)), "XAUUSD": bars_for(0.5)}
        targets = [target(instrument="EURUSD", notional=10000.0, horizon="1w")]
        state = run(portfolio_record=portfolio(targets=targets), policy=policy, bars=bars)
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "capped")
        self.assertIn("var", row["reasons"])
        self.assertLessEqual(row["var"]["var"], 100.0 + 1e-3)
        self.assertGreater(row["var"]["var"], 99.0)
        expected = 100.0 / (10000.0 * 0.8 / 100.0 * 5 ** 0.5)
        self.assertAlmostEqual(row["size_factor"], expected, places=3)

    def test_stress_cap_uses_carry_crash_tail(self):
        policy = RiskPolicy(stress_limit_notional=1000.0)
        targets = [target(instrument="XAUUSD", notional=50000.0)]
        state = run(portfolio_record=portfolio(targets=targets), policy=policy)
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "capped")
        self.assertIn("stress_5d", row["reasons"])
        # XAUUSD crash worst 5-day episode 10.51% of notional
        self.assertAlmostEqual(row["adjusted_notional"], 1000.0 / 0.1051, places=1)
        check = next(item for item in row["checks"] if item["check"] == "stress_5d")
        self.assertEqual(check["status"], "capped")
        self.assertIn("10.51%", check["detail"])

    def test_pct_equity_unit_uses_pct_caps(self):
        targets = [
            target(candidate_id="E", instrument="EURUSD", horizon="1m", direction="long", notional=8.0, risk_pct=0.4),
        ]
        record = portfolio(targets=[], unit="pct_equity")
        record["targets"] = [
            {
                "target_id": "E",
                "instrument": "EURUSD",
                "horizon": "1m",
                "direction": "long",
                "notional_pct": 8.0,
                "strategy_id": "S1",
                "risk_pct": 0.4,
            }
        ]
        state = run(portfolio_record=record)
        row = state["verdicts"][0]
        self.assertEqual(row["notional_unit"], "pct_equity")
        self.assertEqual(row["verdict"], "allowed")
        self.assertEqual(state["book_risk"]["unit"], "pct_equity")
        self.assertEqual(state["book_risk"]["caps"]["gross"], 20.0)

    def test_mixed_units_blocked(self):
        proposals = [
            {"candidate_id": "A", "instrument": "EURUSD", "horizon": "1m", "direction": "long", "notional": 1000.0},
            {"candidate_id": "B", "instrument": "EURUSD", "horizon": "1m", "direction": "long", "notional_pct": 2.0},
        ]
        state = run(proposals=proposals)
        verdicts = {row["candidate_id"]: row for row in state["verdicts"]}
        self.assertEqual(sorted(row["verdict"] for row in verdicts.values()), ["allowed", "blocked"])
        blocked = next(row for row in verdicts.values() if row["verdict"] == "blocked")
        self.assertEqual(blocked["reason"], "unit_mismatch")

    def test_invalid_proposal_is_blocked(self):
        proposals = [{"candidate_id": "bad", "instrument": "EURUSD", "horizon": "1m", "direction": "sideways", "notional": 100.0}]
        state = run(proposals=proposals)
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "blocked")
        self.assertEqual(row["reason"], "proposal_invalid")

    def test_drawdown_stop_blocks_all_new_trades(self):
        account = {"equity": 90.0, "peak_equity": 100.0, "day_pnl_pct": 0.0}
        state = run(portfolio_record=portfolio(targets=[target()]), account_state=account)
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "blocked")
        self.assertEqual(row["reasons"], ["drawdown_stop_breached"])
        self.assertTrue(state["account"]["drawdown_breached"])
        self.assertAlmostEqual(state["account"]["drawdown_pct"], 10.0)

    def test_daily_loss_breach_blocks_all_new_trades(self):
        account = {"equity": 100.0, "peak_equity": 100.0, "day_pnl_pct": -2.5}
        state = run(portfolio_record=portfolio(targets=[target()]), account_state=account)
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "blocked")
        self.assertEqual(row["reasons"], ["daily_loss_limit_breached"])

    def test_account_state_within_limits_allows(self):
        account = {"equity": 98.0, "peak_equity": 100.0, "day_pnl_pct": -0.5}
        state = run(portfolio_record=portfolio(targets=[target()]), account_state=account)
        self.assertEqual(state["verdicts"][0]["verdict"], "allowed")
        self.assertTrue(state["account"]["available"])
        self.assertEqual(state["summary"]["unverified_checks"], [])
        checks = {row["check"]: row for row in state["verdicts"][0]["checks"]}
        self.assertEqual(checks["drawdown_stop"]["status"], "pass")
        self.assertEqual(checks["daily_loss"]["status"], "pass")

    def test_missing_account_state_is_unavailable_not_invented(self):
        state = run(portfolio_record=portfolio(targets=[target()]))
        self.assertFalse(state["account"]["available"])
        self.assertIsNone(state["account"]["equity"])
        self.assertIsNone(state["account"]["drawdown_pct"])
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "allowed")
        checks = {item["check"]: item for item in row["checks"]}
        self.assertEqual(checks["drawdown_stop"]["status"], "unavailable")
        self.assertEqual(checks["daily_loss"]["status"], "unavailable")
        self.assertIn("drawdown_stop", state["summary"]["unverified_checks"])
        self.assertIn("Layer 08", state["account"]["reason"])
        self.assertIn("equity unavailable", state["reason"])

    def test_fail_closed_policy_blocks_without_account_state(self):
        policy = RiskPolicy(fail_closed_on_unverifiable_limit=True)
        state = run(portfolio_record=portfolio(targets=[target()]), policy=policy)
        row = state["verdicts"][0]
        self.assertEqual(row["verdict"], "blocked")
        self.assertIn("account_state_unavailable", row["reasons"])

    def test_event_blackout_blocks_on_day_and_within_window(self):
        events = [
            {"event_type": "cpi_yoy", "currency": "USD", "scheduled_at": "2026-12-24T13:30:00Z"},
            {"event_type": "housing_starts", "currency": "USD", "scheduled_at": "2026-12-24T15:00:00Z"},
        ]
        day_state = run(portfolio_record=portfolio(targets=[target()]), events=events)
        self.assertTrue(day_state["gates"]["event_blackout"]["active"])
        self.assertEqual(day_state["verdicts"][0]["verdict"], "blocked")
        self.assertIn("event_blackout", day_state["verdicts"][0]["reasons"])

        inside = run(
            portfolio_record=portfolio(targets=[target()]),
            events=events,
            at="2026-12-24T13:50:00Z",
        )
        self.assertTrue(inside["gates"]["event_blackout"]["active"])
        self.assertEqual(inside["gates"]["event_blackout"]["mode"], "time_window")

        outside = run(
            portfolio_record=portfolio(targets=[target()]),
            events=events,
            at="2026-12-24T15:00:00Z",
        )
        self.assertFalse(outside["gates"]["event_blackout"]["active"])
        self.assertEqual(outside["verdicts"][0]["verdict"], "allowed")

    def test_missing_events_feed_is_unverified_not_blocking(self):
        state = run(portfolio_record=portfolio(targets=[target()]), events=None)
        self.assertFalse(state["gates"]["event_blackout"]["available"])
        self.assertFalse(state["gates"]["event_blackout"]["active"])
        self.assertEqual(state["verdicts"][0]["verdict"], "allowed")

    def test_market_closed_weekend_blocks(self):
        saturday = "2026-12-26"
        state = run(
            portfolio_record=portfolio(targets=[target()]),
            day=saturday,
            bars={"EURUSD": make_bars(alternating_returns(120, 1.0)), "XAUUSD": bars_for(0.5)},
            carry={"EURUSD": carry_record("EURUSD", as_of=AS_OF), "XAUUSD": carry_record("XAUUSD", as_of=AS_OF)},
        )
        self.assertEqual(state["gates"]["market_open"]["status"], "closed")
        self.assertEqual(state["verdicts"][0]["verdict"], "blocked")
        self.assertIn("market_closed", state["verdicts"][0]["reasons"])


class TestPortfolioInput(unittest.TestCase):
    def test_empty_portfolio_gives_no_proposals(self):
        state = run(portfolio_record=portfolio(targets=[], status="no_candidates"))
        self.assertEqual(state["status"], "no_proposals")
        self.assertEqual(state["verdicts"], [])
        self.assertIn("no_candidates", state["reason"])
        self.assertIn("no exposure allowed", state["reason"])

    def test_missing_portfolio_is_unavailable(self):
        state = run(portfolio_record=None)
        self.assertEqual(state["status"], "portfolio_unavailable")
        self.assertEqual(state["verdicts"], [])
        self.assertIn("no portfolio_target record", state["reason"])

    def test_stale_portfolio_is_unavailable(self):
        state = run(portfolio_record=portfolio(targets=[target()], as_of="2026-12-01"))
        self.assertEqual(state["status"], "portfolio_unavailable")
        self.assertIn("stale or future", state["reason"])

    def test_verdict_row_matches_portfolio_construction_contract(self):
        portfolio_record = portfolio(targets=[target(candidate_id="EURUSD|1m|S1|long")])
        state = run(portfolio_record=portfolio_record)
        self.assertEqual(state["verdicts"][0]["candidate_id"], "EURUSD|1m|S1|long")
        self.assertEqual(state["verdicts"][0]["instrument"], "EURUSD")
        self.assertEqual(state["verdicts"][0]["horizon"], "1m")
        from portfolio_construction import PortfolioSpec, match_limit_verdict

        candidate = {
            "candidate_id": "EURUSD|1m|S1|long",
            "instrument": "EURUSD",
            "horizon": "1m",
            "strategy_id": "S1",
        }
        matched = match_limit_verdict(candidate, state)
        self.assertIsNotNone(matched)
        self.assertEqual(matched["verdict"], "allowed")


class TestClusters(unittest.TestCase):
    def test_shared_currency_leg_links(self):
        result = build_clusters(
            ["EURUSD", "XAUUSD"], LEGS, {}, {}, AS_OF, RiskPolicy(), RiskLimitsSpec()
        )
        pair = result["pairs"]["EURUSD|XAUUSD"]
        self.assertTrue(pair["linked"])
        self.assertIn("shared_currency_leg:USD", pair["bases"])
        self.assertEqual(result["cluster_of"]["EURUSD"], result["cluster_of"]["XAUUSD"])

    def test_cross_asset_stable_driver_links(self):
        legs = {"EURUSD": {"base": "EUR", "quote": "USD"}, "XAUUSD": {"base": "XAU", "quote": "USD"}}
        result = build_clusters(
            ["EURUSD", "XAUUSD"],
            legs,
            {"EURUSD": cross_asset_eurusd()},
            {},
            AS_OF,
            RiskPolicy(),
            RiskLimitsSpec(),
        )
        pair = result["pairs"]["EURUSD|XAUUSD"]
        self.assertIn("cross_asset_driver:gold", pair["bases"])
        self.assertIn("shared_currency_leg:USD", pair["bases"])

    def test_unstable_driver_and_disjoint_legs_not_linked(self):
        legs = {"EURUSD": {"base": "EUR", "quote": "USD"}, "GBPJPY": {"base": "GBP", "quote": "JPY"}}
        unstable = {
            "pair": "EURUSD",
            "as_of": AS_OF,
            "available": True,
            "drivers": [{"driver": "equity", "correlation": 0.376, "label": "regime_dependent"}],
        }
        result = build_clusters(
            ["EURUSD", "GBPJPY"], legs, {"EURUSD": unstable}, {}, AS_OF, RiskPolicy(), RiskLimitsSpec()
        )
        self.assertFalse(result["pairs"]["EURUSD|GBPJPY"]["linked"])
        self.assertEqual(len(result["clusters"]), 2)

    def test_empirical_return_correlation_links(self):
        legs = {"EURUSD": {"base": "EUR", "quote": "USD"}, "GBPJPY": {"base": "GBP", "quote": "JPY"}}
        series = return_series(make_bars(alternating_returns(120, 1.0)), AS_OF, 250)
        returns = {
            "EURUSD": {s.isoformat(): v for s, v in series},
            "GBPJPY": {s.isoformat(): v for s, v in series},
        }
        result = build_clusters(
            ["EURUSD", "GBPJPY"], legs, {}, returns, AS_OF, RiskPolicy(), RiskLimitsSpec()
        )
        pair = result["pairs"]["EURUSD|GBPJPY"]
        self.assertTrue(pair["linked"])
        self.assertTrue(any(base.startswith("return_correlation") for base in pair["bases"]))


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from run_risk_limits import load_sources  # noqa: E402

        cls.sources = load_sources(AS_OF)
        cls.state = limits_state(
            AS_OF,
            portfolio=cls.sources["portfolio"],
            cross_asset=cls.sources["cross_asset"],
            carry=cls.sources["carry"],
            strength=cls.sources["strength"],
            bars=cls.sources["bars"],
            volatility=cls.sources["volatility"],
            risk_appetite=cls.sources["risk_appetite"],
            events=cls.sources["events"],
            at=None,
            legs=cls.sources["legs"],
            account_state=None,
            spec=RiskLimitsSpec(),
            policy=RiskPolicy(),
        )

    def test_real_record_validates_and_has_no_proposals(self):
        validate(dict(self.state, schema=RISK_LIMITS, schema_version=1))
        self.assertTrue(self.state["available"])
        self.assertEqual(self.state["status"], "no_proposals")
        self.assertEqual(self.state["verdicts"], [])
        self.assertEqual(self.state["summary"]["proposals"], 0)
        self.assertEqual(self.state["summary"]["accepted_gross"], 0.0)
        self.assertEqual(self.state["data_through"], AS_OF)
        self.assertIn("no_candidates", self.state["reason"])

    def test_real_account_equity_is_unavailable(self):
        account = self.state["account"]
        self.assertFalse(account["available"])
        self.assertIsNone(account["equity"])
        self.assertIsNone(account["peak_equity"])
        self.assertIsNone(account["drawdown_pct"])
        self.assertIn("Layer 08", account["reason"])
        self.assertEqual(
            self.state["summary"]["unverified_checks"], ["drawdown_stop", "daily_loss"]
        )

    def test_real_var_cvar_from_daily_bars(self):
        eur = self.state["market_risk"]["EURUSD"]["standalone"]
        xau = self.state["market_risk"]["XAUUSD"]["standalone"]
        self.assertTrue(eur["available"])
        self.assertEqual(eur["n"], 250)
        self.assertEqual(eur["as_of"], "2026-12-18")
        self.assertAlmostEqual(eur["var_1d_pct"], 0.5911, places=3)
        self.assertAlmostEqual(eur["cvar_1d_pct"], 0.7773, places=3)
        self.assertLess(eur["var_1d_pct"], eur["cvar_1d_pct"])
        self.assertAlmostEqual(xau["var_1d_pct"], 2.6648, places=3)
        self.assertAlmostEqual(xau["cvar_1d_pct"], 3.4223, places=3)
        # horizon scaling
        self.assertAlmostEqual(
            self.state["market_risk"]["XAUUSD"]["var_by_horizon_pct"]["1m"]["var_pct"],
            2.6648 * 21 ** 0.5,
            places=2,
        )

    def test_real_carry_crash_tail_stress(self):
        eur_tail = self.state["inputs"]["carry_crash_tail"]["EURUSD"]
        xau_tail = self.state["inputs"]["carry_crash_tail"]["XAUUSD"]
        self.assertTrue(eur_tail["available"])
        self.assertEqual(eur_tail["label"], "crash_tail_present")
        self.assertAlmostEqual(eur_tail["worst_day_abs_pct"], 2.8, places=3)
        self.assertAlmostEqual(eur_tail["worst_5day_abs_pct"], 4.2, places=3)
        self.assertAlmostEqual(xau_tail["worst_day_abs_pct"], 6.58, places=3)
        self.assertAlmostEqual(xau_tail["worst_5day_abs_pct"], 10.51, places=3)
        self.assertAlmostEqual(self.state["market_risk"]["EURUSD"]["stress_5d_pct"], 4.2, places=3)
        self.assertAlmostEqual(self.state["market_risk"]["XAUUSD"]["stress_5d_pct"], 10.51, places=3)

    def test_real_clusters_use_stable_evidence(self):
        pair = self.state["clusters"]["pairs"]["EURUSD|XAUUSD"]
        self.assertTrue(pair["linked"])
        self.assertIn("cross_asset_driver:gold", pair["bases"])
        self.assertIn("shared_currency_leg:USD", pair["bases"])
        self.assertTrue(any(base.startswith("return_correlation") for base in pair["bases"]))
        evidence = pair["evidence"]["cross_asset_driver"]
        self.assertEqual(evidence["driver"], "gold")
        self.assertAlmostEqual(evidence["correlation"], 0.541, places=3)
        self.assertGreater(pair["evidence"]["return_correlation"]["correlation"], 0.4)
        self.assertEqual(len(self.state["clusters"]["clusters"]), 1)

    def test_real_strength_is_context_only(self):
        strength = self.state["inputs"]["currency_strength"]
        self.assertTrue(strength["available"])
        self.assertFalse(strength["cross_section"])
        self.assertEqual(strength["pairs_available"], ["EURUSD"])

    def test_real_gates(self):
        gates = self.state["gates"]
        self.assertEqual(gates["market_open"]["status"], "open")
        self.assertFalse(gates["event_blackout"]["active"])
        self.assertEqual(gates["event_blackout"]["events_considered"], 2)

    def test_real_capture_with_hypothetical_proposal_caps_by_limits(self):
        policy = RiskPolicy()
        proposals = [
            {
                "candidate_id": "XAUUSD|1m|S1|long",
                "instrument": "XAUUSD",
                "horizon": "1m",
                "direction": "long",
                "notional": 100000.0,
                "strategy_id": "S1",
                "risk_pct": 0.5,
            }
        ]
        state = limits_state(
            AS_OF,
            portfolio=self.sources["portfolio"],
            proposals=proposals,
            cross_asset=self.sources["cross_asset"],
            carry=self.sources["carry"],
            strength=self.sources["strength"],
            bars=self.sources["bars"],
            volatility=self.sources["volatility"],
            events=self.sources["events"],
            legs=self.sources["legs"],
            spec=RiskLimitsSpec(),
            policy=policy,
        )
        row = state["verdicts"][0]
        # real XAUUSD 1m VaR 2.6648% x sqrt(21) = 12.21% of notional -> var cap binds
        self.assertEqual(row["verdict"], "capped")
        self.assertIn("var", row["reasons"])
        expected = policy.var_limit_notional / (100000.0 * 0.026648 * 21 ** 0.5)
        self.assertAlmostEqual(row["size_factor"], expected, places=2)
        self.assertAlmostEqual(row["adjusted_notional"], 100000.0 * expected, delta=10.0)
        self.assertLessEqual(row["var"]["var"], policy.var_limit_notional + 1e-6)
        self.assertLessEqual(row["var"]["cvar"], policy.cvar_limit_notional)
        self.assertLessEqual(
            row["adjusted_notional"] * self.state["market_risk"]["XAUUSD"]["stress_5d_pct"] / 100.0,
            policy.stress_limit_notional + 1e-6,
        )
        validate(dict(state, schema=RISK_LIMITS, schema_version=1))


if __name__ == "__main__":
    unittest.main()
