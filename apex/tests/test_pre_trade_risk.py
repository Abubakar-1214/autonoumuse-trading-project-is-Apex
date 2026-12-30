"""Tests for 08_risk_execution/01_pre_trade_risk.

Sab se ahem baatein:

    * pure Python, deterministic, zero LLM; every check runs on every candidate
    * fail-closed: a check that cannot be verified is `unavailable`, and
      `unavailable` never passes
    * kill switch armed/missing, mode missing/paper-live, stale intent, stale or
      missing account, limit breaches, missing positions/margin/spread/events,
      duplicates, bad stop, bad lot size -> reject (or resize for lot granularity)
    * today's 07.10 captures have intents: [] -> status `no_intents`, no check
      runs, nothing is approved
    * records validate against apex.risk.pretrade/v1
"""

import copy
import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "01_integrity" / "08_trading_calendar"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "01_pre_trade_risk"))

from records import PRETRADE_RISK, SCHEMAS, stamp, validate  # noqa: E402
from pre_trade_risk import (  # noqa: E402
    CHECK_ORDER,
    REASON_PRIORITY,
    RiskGovernorPolicy,
    RiskGovernorSpec,
    effective_limits,
    evaluate_intent,
    pretrade_records,
    state_snapshot,
)

DAY = "2026-12-24"
AT = "2026-12-24T12:00:00Z"
INSTRUMENT = "EURUSD"

BROKER = {
    "broker": "exness",
    "server": "Exness-MT5Trial15",
    "account_currency": "USD",
    "leverage": 500,
    "symbols": {
        "EURUSD": {
            "broker_symbol": "EURUSDm",
            "base": "EUR",
            "quote": "USD",
            "digits": 5,
            "point": "0.00001",
            "contract_size": "100000",
            "volume_min": "0.01",
            "volume_step": "0.01",
            "volume_max": "200",
        },
        "XAUUSD": {
            "broker_symbol": "XAUUSDm",
            "base": "XAU",
            "quote": "USD",
            "digits": 3,
            "point": "0.001",
            "contract_size": "100",
            "volume_min": "0.01",
            "volume_step": "0.01",
            "volume_max": "200",
        },
    },
}


def intent(**overrides):
    base = {
        "horizon": "1w",
        "days": 5,
        "action": "propose",
        "reason": "all_hard_rules_passed",
        "reasons": [],
        "direction": "long",
        "size": {
            "unit": "pct_equity",
            "notional": 5.8,
            "risk_pct": 0.058,
            "notional_pct": 5.8,
            "lots": 0.5,
            "lots_available": True,
        },
        "invalidation": {"return_pct": -1.0, "stop_bps": 100.0, "basis": "sizing stop"},
        "expiry": {"days": 5, "rule": "hold to horizon end"},
        "strategy_id": "S_1w",
    }
    base.update(overrides)
    return base


def decision_record(as_of=DAY, decision="propose", intents=None, instrument=INSTRUMENT):
    if intents is None:
        intents = [intent()] if decision == "propose" else []
    return {
        "instrument": instrument,
        "as_of": as_of,
        "available": True,
        "decision": decision,
        "reason": "all_hard_rules_passed" if decision == "propose" else "no_trade",
        "reasons": [],
        "data_through": as_of,
        "inputs": {},
        "horizons": {},
        "intents": intents,
        "gates": {},
        "spec": {},
        "limits": {},
    }


def limits_record(
    as_of=DAY,
    daily_loss=2.0,
    max_dd=8.0,
    max_risk=1.0,
    gross=20.0,
    inst=10.0,
    ccy=15.0,
    blackout=30,
    digest="dfbe2f4c255a2855",
):
    return {
        "as_of": as_of,
        "available": True,
        "status": "no_proposals",
        "policy": {
            "version": "v1",
            "unit_basis": {
                "pct_equity": {
                    "max_risk_per_trade_pct": max_risk,
                    "max_gross_exposure": gross,
                    "max_per_instrument_pct": inst,
                    "max_per_currency_pct": ccy,
                }
            },
            "daily_loss_limit_pct": daily_loss,
            "max_drawdown_pct": max_dd,
            "event_blackout_minutes": blackout,
            "max_source_age_days": 7,
            "digest": digest,
        },
        "account": {"available": False},
        "verdicts": [],
    }


def account_record(**overrides):
    base = {
        "equity": 1000000.0,
        "balance": 1000000.0,
        "peak_equity": 1000000.0,
        "day_pnl_pct": 0.0,
        "as_of": "2026-12-24T11:50:00Z",
    }
    base.update(overrides)
    return base


def cost_record(spread_bps=1.0, as_of=DAY, estimated=True):
    return {
        "instrument": INSTRUMENT,
        "as_of": as_of,
        "available": True,
        "components": {
            "spread": {
                "bps": spread_bps,
                "bp95": None,
                "estimated": estimated,
                "source": "07.06 cost model" if not estimated else "conservative_default",
            }
        },
    }


def kill_switch_record(armed=False, **overrides):
    base = {"as_of": DAY, "available": True, "status": "clear" if not armed else "armed", "armed": armed, "trigger": None}
    base.update(overrides)
    return base


def mode_record(mode="paper", **overrides):
    base = {"as_of": DAY, "available": True, "mode": mode, "live_allowed": mode != "paper"}
    base.update(overrides)
    return base


def margin_record(**overrides):
    base = {"available": True, "required_margin": 116.0, "margin_used": 0.0, "equity": 1000000.0}
    base.update(overrides)
    return base


def order_plan(**overrides):
    plan = {
        "order_id": "ord_test_0001",
        "intent_ref": f"{INSTRUMENT}|1w|S_1w|long|{DAY}",
        "instrument": INSTRUMENT,
        "broker_symbol": "EURUSDm",
        "as_of": DAY,
        "status": "planned",
        "side": "long",
        "lots": 0.5,
        "notional": 58000.0,
        "entry": 1.16,
        "stop": 1.1484,
        "take_profit": 1.19,
        "mode": "paper",
    }
    plan.update(overrides)
    return plan


def passing_inputs(**overrides):
    inputs = dict(
        decision=decision_record(),
        limits=limits_record(),
        account=account_record(),
        positions=[],
        open_orders=[],
        prior_orders=[],
        broker_config=BROKER,
        cost=cost_record(),
        events=[],
        quote=None,
        kill_switch=kill_switch_record(),
        mode=mode_record(),
        margin=margin_record(),
        order_plan=order_plan(),
        at=AT,
    )
    inputs.update(overrides)
    return inputs


def run(**overrides):
    inputs = passing_inputs(**overrides)
    decision = inputs.pop("decision")
    order_plan_value = inputs.pop("order_plan")
    return evaluate_intent(
        INSTRUMENT,
        DAY,
        intent(),
        decision=decision,
        order_plan=order_plan_value,
        spec=RiskGovernorSpec(),
        **inputs,
    )


def check_row(record, name):
    for row in record["checks"]:
        if row["name"] == name:
            return row
    raise AssertionError(f"no check row {name}")


class PreTradeApprovedTests(unittest.TestCase):
    def test_passing_order_is_approved(self):
        record = run()
        self.assertEqual(record["status"], "evaluated")
        self.assertEqual(record["verdict"], "approved")
        self.assertEqual(record["reason_codes"], [])
        self.assertEqual(record["approved_lots"], 0.5)
        self.assertEqual(len(record["checks"]), len(CHECK_ORDER))
        for row in record["checks"]:
            self.assertEqual(row["status"], "pass", row)

    def test_record_validates_against_schema(self):
        record = validate(stamp(run(), PRETRADE_RISK))
        self.assertEqual(record["schema"], PRETRADE_RISK)
        for key in SCHEMAS[PRETRADE_RISK]:
            self.assertIn(key, record)
        self.assertEqual(record["instrument"], INSTRUMENT)
        self.assertEqual(record["as_of"], DAY)

    def test_all_checks_present_in_fixed_order(self):
        record = run()
        names = [row["name"] for row in record["checks"]]
        self.assertEqual(names, list(CHECK_ORDER))
        self.assertEqual(names[0], "policy")
        self.assertLess(names.index("kill_switch"), names.index("mode"))
        self.assertLess(names.index("intent_state"), names.index("intent_freshness"))
        self.assertLess(names.index("exposure"), names.index("margin"))
        self.assertLess(names.index("price_stop"), names.index("lot_size"))

    def test_policy_block_pins_governor_and_limits_digest(self):
        record = run()
        policy = record["policy"]
        self.assertEqual(policy["version"], "v1")
        self.assertEqual(policy["limits_source"]["digest"], "dfbe2f4c255a2855")
        self.assertTrue(policy["limits_source"]["available"])
        self.assertEqual(policy["limits"]["max_daily_loss_pct"], 2.0)
        self.assertEqual(policy["limits"]["max_drawdown_pct"], 8.0)
        self.assertEqual(policy["limits"]["max_per_instrument_pct"], 10.0)
        self.assertEqual(policy["limits"]["max_gross_exposure_pct"], 20.0)
        self.assertEqual(policy["digest"], run()["policy"]["digest"])

    def test_order_id_is_deterministic(self):
        first = run()["order_id"]
        second = run()["order_id"]
        self.assertEqual(first, second)
        self.assertEqual(first, "ord_test_0001")

    def test_order_id_without_plan_is_deterministic_from_intent(self):
        a = run(order_plan=None)
        b = run(order_plan=None)
        self.assertEqual(a["order_id"], b["order_id"])
        self.assertTrue(a["order_id"].startswith("ord-"))
        self.assertEqual(a["verdict"], "rejected")
        self.assertIn("price_stop_missing", a["reason_codes"])

    def test_short_side_with_stop_above_entry_is_approved(self):
        short_intent = intent(direction="short")
        decision = decision_record(intents=[short_intent])
        plan = order_plan(side="short", stop=1.1716, take_profit=1.13, entry=1.16)
        record = evaluate_intent(
            INSTRUMENT,
            DAY,
            short_intent,
            decision=decision,
            order_plan=plan,
            **{k: v for k, v in passing_inputs().items() if k not in ("decision", "order_plan")},
        )
        self.assertEqual(record["verdict"], "approved")
        self.assertEqual(check_row(record, "price_stop")["status"], "pass")

    def test_limits_record_overrides_governor_thresholds(self):
        limits = limits_record(max_risk=0.01)
        record = run(limits=limits)
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("risk_per_trade_breach", record["reason_codes"])
        self.assertEqual(record["policy"]["limits"]["max_risk_per_trade_pct"], 0.01)


class PreTradeKillSwitchAndModeTests(unittest.TestCase):
    def test_kill_switch_armed_rejects(self):
        record = run(kill_switch=kill_switch_record(armed=True, trigger="manual"))
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("kill_switch_armed", record["reason_codes"])
        self.assertEqual(check_row(record, "kill_switch")["status"], "fail")
        self.assertIsNone(record["approved_lots"])

    def test_kill_switch_missing_rejects(self):
        record = run(kill_switch=None)
        self.assertEqual(record["verdict"], "rejected")
        self.assertEqual(record["reason_codes"][0], "kill_switch_unavailable")
        self.assertEqual(check_row(record, "kill_switch")["status"], "unavailable")
        self.assertFalse(check_row(record, "kill_switch")["passed"])

    def test_mode_missing_rejects(self):
        record = run(mode=None)
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("mode_unavailable", record["reason_codes"])

    def test_live_request_in_paper_mode_rejects(self):
        record = run(request_mode="live")
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("mode_not_live", record["reason_codes"])
        self.assertEqual(check_row(record, "mode")["status"], "fail")

    def test_live_request_in_live_mode_passes_mode_check(self):
        record = run(mode=mode_record("live"), request_mode="live")
        self.assertNotIn("mode_not_live", record["reason_codes"])
        self.assertEqual(check_row(record, "mode")["status"], "pass")

    def test_paper_mode_paper_request_is_allowed(self):
        record = run()
        self.assertEqual(check_row(record, "mode")["status"], "pass")
        self.assertEqual(record["mode"]["mode"], "paper")


class PreTradeIntentStateTests(unittest.TestCase):
    def test_no_intents_is_no_intents_record(self):
        records = pretrade_records(
            INSTRUMENT,
            DAY,
            decision=decision_record(decision="no_trade", intents=[]),
            limits=limits_record(),
            kill_switch=kill_switch_record(),
            mode=mode_record(),
            events=[],
            cost=cost_record(),
            broker_config=BROKER,
            positions=[],
            open_orders=[],
            at=AT,
        )
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["status"], "no_intents")
        self.assertIsNone(record["verdict"])
        self.assertEqual(record["checks"], [])
        self.assertEqual(record["reason_codes"], ["no_intent"])
        self.assertIsNone(record["approved_lots"])
        self.assertIsNone(record["intent_ref"])
        self.assertTrue(record["available"])
        validate(stamp(record, PRETRADE_RISK))

    def test_missing_decision_record_is_unavailable(self):
        records = pretrade_records(INSTRUMENT, DAY, decision=None, limits=limits_record(), at=AT)
        self.assertEqual(records[0]["status"], "unavailable")
        self.assertFalse(records[0]["available"])
        self.assertIsNone(records[0]["verdict"])
        self.assertIn("intent_unavailable", records[0]["reason_codes"])

    def test_stale_decision_record_is_unavailable(self):
        records = pretrade_records(
            INSTRUMENT, DAY, decision=decision_record(as_of="2026-12-01"), limits=limits_record(), at=AT
        )
        self.assertEqual(records[0]["status"], "unavailable")
        self.assertFalse(records[0]["available"])

    def test_future_decision_record_is_unavailable(self):
        records = pretrade_records(
            INSTRUMENT, DAY, decision=decision_record(as_of="2026-12-30"), limits=limits_record(), at=AT
        )
        self.assertEqual(records[0]["status"], "unavailable")

    def test_decision_no_trade_with_intent_rejects(self):
        record = run(decision=decision_record(decision="no_trade", intents=[intent()]))
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("intent_not_propose", record["reason_codes"])

    def test_stale_intent_rejects(self):
        record = run(at="2026-12-25T02:00:00Z")
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("intent_stale", record["reason_codes"])

    def test_expired_intent_records_expiry(self):
        record = run(at="2027-01-10T12:00:00Z", decision=decision_record(as_of=DAY))
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("intent_expired", record["reason_codes"])
        self.assertIn("intent_stale", record["reason_codes"])
        codes = record["reason_codes"]
        self.assertLess(codes.index("intent_stale"), codes.index("intent_expired"))

    def test_intent_fresh_same_day(self):
        record = run()
        self.assertEqual(check_row(record, "intent_freshness")["status"], "pass")


class PreTradeAccountTests(unittest.TestCase):
    def test_account_missing_rejects_and_fails_closed(self):
        record = run(account=None)
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("account_unavailable", record["reason_codes"])
        for name in ("account_state", "daily_loss", "drawdown"):
            row = check_row(record, name)
            self.assertEqual(row["status"], "unavailable", name)
            self.assertFalse(row["passed"], name)
        self.assertFalse(record["account"]["available"])
        self.assertIsNone(record["account"]["equity"])

    def test_account_stale_rejects(self):
        record = run(account=account_record(as_of="2026-12-24T11:00:00Z"))
        self.assertEqual(check_row(record, "account_state")["status"], "unavailable")
        self.assertIn("account_unavailable", record["reason_codes"])

    def test_account_future_dated_rejects(self):
        record = run(account=account_record(as_of="2026-12-24T14:00:00Z"))
        self.assertEqual(check_row(record, "account_state")["status"], "unavailable")

    def test_daily_loss_breach_rejects(self):
        record = run(account=account_record(day_pnl_pct=-2.5))
        self.assertEqual(check_row(record, "daily_loss")["status"], "fail")
        self.assertIn("daily_loss_breach", record["reason_codes"])

    def test_daily_loss_boundary_breaches(self):
        record = run(account=account_record(day_pnl_pct=-2.0))
        self.assertEqual(check_row(record, "daily_loss")["status"], "fail")

    def test_drawdown_breach_rejects(self):
        record = run(account=account_record(equity=900000.0, peak_equity=1000000.0))
        self.assertEqual(check_row(record, "drawdown")["status"], "fail")
        self.assertIn("drawdown_breach", record["reason_codes"])
        self.assertAlmostEqual(record["account"]["drawdown_pct"], 10.0, places=4)

    def test_unavailable_never_counts_as_passed(self):
        record = run(account=None, positions=None, margin=None, cost=None, events=None)
        for row in record["checks"]:
            if row["status"] == "unavailable":
                self.assertFalse(row["passed"], row["name"])


class PreTradeExposureAndMarginTests(unittest.TestCase):
    def test_positions_missing_rejects_positions_unavailable(self):
        record = run(positions=None)
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("positions_unavailable", record["reason_codes"])
        self.assertEqual(check_row(record, "exposure")["status"], "unavailable")

    def test_exposure_breach_rejected(self):
        plan = order_plan(notional=120000.0, lots=1.0)
        record = run(order_plan=plan)
        self.assertEqual(check_row(record, "exposure")["status"], "fail")
        self.assertIn("exposure_breach", record["reason_codes"])

    def test_currency_exposure_breach_from_existing_position(self):
        positions = [{"instrument": "XAUUSD", "notional_signed": 100000.0}]
        record = run(positions=positions)
        self.assertEqual(check_row(record, "exposure")["status"], "fail")
        self.assertIn("exposure_breach", record["reason_codes"])

    def test_exposure_counts_existing_gross(self):
        positions = [{"instrument": "XAUUSD", "notional_signed": 160000.0}]
        record = run(positions=positions)
        self.assertGreater(record["exposure"]["after"]["gross_pct"], 20.0)
        self.assertIn("exposure_breach", record["reason_codes"])

    def test_risk_per_trade_breach_rejected(self):
        limits = limits_record(max_risk=0.01)
        record = run(limits=limits)
        self.assertEqual(check_row(record, "risk_per_trade")["status"], "fail")
        self.assertIn("risk_per_trade_breach", record["reason_codes"])

    def test_margin_missing_rejects_margin_unavailable(self):
        record = run(margin=None)
        self.assertEqual(check_row(record, "margin")["status"], "unavailable")
        self.assertIn("margin_unavailable", record["reason_codes"])

    def test_margin_breach_rejected(self):
        record = run(margin=margin_record(required_margin=600000.0))
        self.assertEqual(check_row(record, "margin")["status"], "fail")
        self.assertIn("margin_breach", record["reason_codes"])

    def test_margin_leverage_estimate_fallback(self):
        record = run(margin={"available": True, "margin_used": 0.0, "equity": 1000000.0})
        row = check_row(record, "margin")
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["value"]["basis"], "leverage_estimate")
        self.assertAlmostEqual(row["value"]["required_margin"], 116.0, places=4)


class PreTradeSpreadNewsDuplicateTests(unittest.TestCase):
    def test_spread_too_wide_rejected(self):
        record = run(cost=cost_record(spread_bps=5.0))
        self.assertEqual(check_row(record, "spread")["status"], "fail")
        self.assertIn("spread_too_wide", record["reason_codes"])

    def test_spread_missing_rejects_unavailable(self):
        record = run(cost=None, quote=None)
        self.assertEqual(check_row(record, "spread")["status"], "unavailable")
        self.assertIn("spread_unavailable", record["reason_codes"])

    def test_live_quote_spread_used_and_blocks(self):
        record = run(quote={"bid": 1.16, "ask": 1.1625})
        row = check_row(record, "spread")
        self.assertEqual(row["status"], "fail")
        self.assertEqual(row["value"]["basis"], "live_quote")
        self.assertGreater(row["value"]["spread_bps"], 2.5)

    def test_news_freeze_rejects_inside_window(self):
        events = [
            {"event_type": "cpi_yoy", "currency": "USD", "scheduled_at": "2026-12-24T12:10:00Z"}
        ]
        record = run(events=events)
        self.assertEqual(check_row(record, "news_freeze")["status"], "fail")
        self.assertIn("news_freeze", record["reason_codes"])

    def test_events_missing_rejects_news_unavailable(self):
        record = run(events=None)
        self.assertEqual(check_row(record, "news_freeze")["status"], "unavailable")
        self.assertIn("news_unavailable", record["reason_codes"])

    def test_event_outside_window_passes(self):
        events = [
            {"event_type": "cpi_yoy", "currency": "USD", "scheduled_at": "2026-12-24T12:45:00Z"}
        ]
        record = run(events=events)
        self.assertEqual(check_row(record, "news_freeze")["status"], "pass")

    def test_event_for_other_currency_ignored(self):
        events = [
            {"event_type": "cpi_yoy", "currency": "JPY", "scheduled_at": "2026-12-24T12:05:00Z"}
        ]
        record = run(events=events)
        self.assertEqual(check_row(record, "news_freeze")["status"], "pass")

    def test_duplicate_open_order_rejected(self):
        record = run(open_orders=[{"order_id": "ord_test_0001", "instrument": INSTRUMENT}])
        self.assertEqual(check_row(record, "duplicate_order")["status"], "fail")
        self.assertIn("duplicate_order", record["reason_codes"])

    def test_open_orders_missing_rejects_unavailable(self):
        record = run(open_orders=None)
        self.assertEqual(check_row(record, "duplicate_order")["status"], "unavailable")
        self.assertIn("positions_unavailable", record["reason_codes"])

    def test_prior_approved_order_same_intent_rejected(self):
        prior = [
            {
                "order_id": "ord_other",
                "intent_ref": f"{INSTRUMENT}|1w|S_1w|long|{DAY}",
                "instrument": INSTRUMENT,
                "evaluated_at": "2026-12-24T11:45:00Z",
            }
        ]
        record = run(prior_orders=prior)
        self.assertEqual(check_row(record, "duplicate_order")["status"], "fail")
        self.assertIn("duplicate_order", record["reason_codes"])


class PreTradePriceStopAndLotSizeTests(unittest.TestCase):
    def test_missing_order_plan_rejects_price_stop_unavailable(self):
        record = run(order_plan=None)
        self.assertEqual(record["verdict"], "rejected")
        self.assertEqual(check_row(record, "price_stop")["status"], "unavailable")
        self.assertEqual(check_row(record, "price_stop")["reason"], "price_stop_missing")
        self.assertIn("price_stop_missing", record["reason_codes"])

    def test_no_lots_on_plan_or_intent_rejects_lot_size_invalid(self):
        no_lots = intent(size={"unit": "pct_equity", "notional": 5.8, "risk_pct": 0.058, "notional_pct": 5.8, "lots": None, "lots_available": False})
        decision = decision_record(intents=[no_lots])
        record = evaluate_intent(
            INSTRUMENT,
            DAY,
            no_lots,
            decision=decision,
            order_plan=order_plan(lots=None, notional=None),
            **{k: v for k, v in passing_inputs().items() if k not in ("decision", "order_plan")},
        )
        self.assertEqual(check_row(record, "lot_size")["status"], "unavailable")
        self.assertIn("lot_size_invalid", record["reason_codes"])
        self.assertEqual(record["verdict"], "rejected")

    def test_wrong_side_stop_rejected(self):
        record = run(order_plan=order_plan(stop=1.17))
        self.assertEqual(check_row(record, "price_stop")["status"], "fail")
        self.assertIn("price_stop_wrong_side", record["reason_codes"])

    def test_wrong_side_take_profit_rejected(self):
        record = run(order_plan=order_plan(take_profit=1.15))
        self.assertIn("price_stop_wrong_side", record["reason_codes"])

    def test_stop_missing_on_plan_rejected(self):
        record = run(order_plan=order_plan(stop=None))
        self.assertEqual(check_row(record, "price_stop")["status"], "unavailable")
        self.assertIn("price_stop_missing", record["reason_codes"])

    def test_lot_below_min_rejected(self):
        record = run(order_plan=order_plan(lots=0.001))
        self.assertEqual(check_row(record, "lot_size")["status"], "fail")
        self.assertIn("lot_size_invalid", record["reason_codes"])

    def test_lot_off_step_resized_down(self):
        record = run(order_plan=order_plan(lots=0.123))
        self.assertEqual(record["verdict"], "resized")
        self.assertEqual(record["approved_lots"], 0.12)
        self.assertEqual(record["reason_codes"], ["lot_size_adjusted"])
        self.assertEqual(check_row(record, "lot_size")["status"], "pass")

    def test_lot_above_broker_max_resized_down(self):
        record = run(order_plan=order_plan(lots=250.0))
        self.assertEqual(record["verdict"], "resized")
        self.assertEqual(record["approved_lots"], 200.0)

    def test_broker_config_missing_rejects_broker_unavailable(self):
        record = run(broker_config=None)
        self.assertEqual(record["verdict"], "rejected")
        self.assertIn("broker_unavailable", record["reason_codes"])
        self.assertEqual(check_row(record, "lot_size")["status"], "unavailable")

    def test_lot_size_uses_float_safe_step(self):
        record = run(order_plan=order_plan(lots=0.07))
        self.assertEqual(check_row(record, "lot_size")["status"], "pass")
        self.assertEqual(record["verdict"], "approved")
        self.assertEqual(record["approved_lots"], 0.07)


class PreTradePolicyAndDeterminismTests(unittest.TestCase):
    def test_missing_limits_record_rejects_policy_unavailable(self):
        record = run(limits=None)
        self.assertEqual(record["verdict"], "rejected")
        self.assertEqual(record["reason_codes"][0], "policy_unavailable")
        self.assertEqual(check_row(record, "policy")["status"], "unavailable")

    def test_stale_limits_record_rejects_policy_unavailable(self):
        record = run(limits=limits_record(as_of="2026-12-01"))
        self.assertEqual(check_row(record, "policy")["status"], "unavailable")
        self.assertIn("policy_unavailable", record["reason_codes"])

    def test_reason_codes_follow_priority_order(self):
        record = run(
            kill_switch=None,
            mode=mode_record("paper"),
            request_mode="live",
            account=None,
            cost=None,
            order_plan=order_plan(lots=0.001, stop=1.17),
        )
        codes = record["reason_codes"]
        expected = [c for c in REASON_PRIORITY if c in codes]
        self.assertEqual(codes, expected)
        self.assertLess(codes.index("kill_switch_unavailable"), codes.index("mode_not_live"))
        self.assertLess(codes.index("account_unavailable"), codes.index("spread_unavailable"))

    def test_all_checks_run_when_first_check_fails(self):
        record = run(kill_switch=kill_switch_record(armed=True), account=None, cost=None)
        self.assertEqual(len(record["checks"]), len(CHECK_ORDER))
        self.assertGreater(len(record["reason_codes"]), 1)
        self.assertEqual(record["verdict"], "rejected")

    def test_effective_limits_merge_from_limits_record(self):
        limits_dict, info = effective_limits(RiskGovernorPolicy(), limits_record(daily_loss=1.5, gross=12.0), DAY)
        self.assertTrue(info["available"])
        self.assertEqual(limits_dict["max_daily_loss_pct"], 1.5)
        self.assertEqual(limits_dict["max_gross_exposure_pct"], 12.0)
        self.assertEqual(limits_dict["max_spread_bps"], 2.5)

    def test_state_snapshot_is_deterministic(self):
        a = state_snapshot(DAY, limits_record(), RiskGovernorPolicy(), RiskGovernorSpec())
        b = state_snapshot(DAY, limits_record(), RiskGovernorPolicy(), RiskGovernorSpec())
        self.assertEqual(a["policy"]["digest"], b["policy"]["digest"])
        self.assertEqual(a["spec"], b["spec"])

    def test_record_is_json_serialisable(self):
        record = run()
        blob = json.dumps(record, sort_keys=True)
        self.assertEqual(json.loads(blob)["verdict"], "approved")


class PreTradeRealCaptureTests(unittest.TestCase):
    DAY = "2026-12-24"

    @classmethod
    def _read(cls, relative):
        path = APEX / relative
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def _records(self, instrument):
        decision = self._read(f"07_strategy/10_decision_gate/decision/{instrument}/{self.DAY}.json")
        return pretrade_records(
            instrument,
            self.DAY,
            decision=decision,
            limits=self._read(f"07_strategy/09_risk_limits/limits/{self.DAY}.json"),
            account=None,
            positions=None,
            open_orders=None,
            broker_config=self._read("01_integrity/07_instrument_intel/instruments/brokers/exness.json"),
            cost=self._read(f"07_strategy/06_cost_model/cost/{instrument}/2026-12-20.json"),
            events=[],
            quote=None,
            kill_switch=self._read("08_risk_execution/08_kill_switch/state/kill_switch.json"),
            mode=self._read("08_risk_execution/09_mode_gate/state/mode.json"),
            margin=None,
            at=None,
        )

    def test_real_captures_exist(self):
        for instrument in ("EURUSD", "XAUUSD"):
            self.assertTrue(
                (APEX / f"07_strategy/10_decision_gate/decision/{instrument}/{self.DAY}.json").exists()
            )
        self.assertTrue((APEX / f"07_strategy/09_risk_limits/limits/{self.DAY}.json").exists())
        self.assertTrue(
            (APEX / "01_integrity/07_instrument_intel/instruments/brokers/exness.json").exists()
        )

    def test_real_intents_are_empty_so_status_is_no_intents(self):
        for instrument in ("EURUSD", "XAUUSD"):
            records = self._records(instrument)
            self.assertEqual(len(records), 1, instrument)
            record = records[0]
            self.assertEqual(record["status"], "no_intents", instrument)
            self.assertIsNone(record["verdict"], instrument)
            self.assertEqual(record["checks"], [], instrument)
            self.assertEqual(record["reason_codes"], ["no_intent"], instrument)
            self.assertIsNone(record["approved_lots"], instrument)
            self.assertTrue(record["available"], instrument)

    def test_real_record_carries_policy_digest(self):
        record = self._records("EURUSD")[0]
        self.assertEqual(record["policy"]["limits_source"]["digest"], "dfbe2f4c255a2855")
        self.assertEqual(record["policy"]["limits"]["max_daily_loss_pct"], 2.0)
        self.assertEqual(record["policy"]["limits"]["max_drawdown_pct"], 8.0)
        self.assertEqual(record["policy"]["limits"]["max_gross_exposure_pct"], 20.0)
        self.assertFalse(record["account"]["available"])

    def test_real_records_validate_against_schema(self):
        for instrument in ("EURUSD", "XAUUSD"):
            record = self._records(instrument)[0]
            validated = validate(stamp(record, PRETRADE_RISK))
            self.assertEqual(validated["schema"], PRETRADE_RISK)
            self.assertIn(validated["order_id"], f"no_intents-{instrument}-{self.DAY}")

    def test_no_intents_writes_no_order_record(self):
        folder = APEX / "08_risk_execution" / "01_pre_trade_risk" / "pretrade" / self.DAY
        if folder.exists():
            for instrument in ("EURUSD", "XAUUSD"):
                self.assertFalse((folder / f"no_intents-{instrument}-{self.DAY}.json").exists())
        for instrument in ("EURUSD", "XAUUSD"):
            record = self._records(instrument)[0]
            self.assertEqual(record["status"], "no_intents")
            self.assertEqual(record["approved_lots"], None)


if __name__ == "__main__":
    unittest.main()
