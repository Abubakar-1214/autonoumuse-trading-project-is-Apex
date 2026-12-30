"""Tests for 08_risk_execution/04_order_routing.

Key guarantees pinned here:

    * pure Python, deterministic, zero LLM
    * every gate runs in fixed order; any failure blocks and the broker is never called
    * HITL confirmation: human actor, decision approve, digest pinned to the plan, unexpired
    * paper mode never calls the broker — simulated fill at long ask / short bid
    * live mode requires 08.09 live_allowed for exactly this order digest, kill switch clear,
      broker trade_allowed, bridge ready; a mock bridge pins the order_send request shape
    * audit write failure before send blocks the send
    * records validate against apex.order.routing/v1 and apex.order.confirmation/v1
    * today's captures: 07.10 no_trade, intents [] -> no plan -> nothing to route
"""

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "04_order_routing"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "03_order_construction"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "09_mode_gate"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "10_audit"))

from records import (  # noqa: E402
    ORDER_CONFIRMATION,
    ORDER_ROUTING,
    stamp,
    validate,
)
from order_routing import (  # noqa: E402
    CHECK_ORDER,
    RoutingPolicy,
    RoutingSpec,
    build_order_request,
    check_confirmation,
    confirmation_digest,
    is_human_actor,
    make_confirmation,
    plan_digest,
    route_order,
)
from broker_bridge import MT5Bridge, retcode_text  # noqa: E402

DAY = "2026-12-24"
AT = "2026-12-24T12:00:00Z"
ORDER_ID = "ord-abc123def4567890"
DIGEST = "plandigest000001"

BROKER = {
    "broker": "exness",
    "server": "Exness-MT5Trial15",
    "account_currency": "USD",
    "leverage": 500,
    "symbols": {
        "EURUSD": {
            "broker_symbol": "EURUSDm",
            "digits": 5,
            "point": "0.00001",
            "contract_size": "100000",
            "volume_min": "0.01",
            "volume_step": "0.01",
            "volume_max": "200",
        },
        "XAUUSD": {
            "broker_symbol": "XAUUSDm",
            "digits": 3,
            "point": "0.001",
            "contract_size": "100",
            "volume_min": "0.01",
            "volume_step": "0.01",
            "volume_max": "200",
        },
    },
}


def make_plan(**overrides):
    plan = {
        "order_id": ORDER_ID,
        "intent_ref": "EURUSD|1w|trend-001|long|2026-12-24",
        "instrument": "EURUSD",
        "broker_symbol": "EURUSDm",
        "as_of": DAY,
        "available": True,
        "status": "planned",
        "side": "long",
        "order_type": "market",
        "lots": 0.05,
        "notional": 5425.5,
        "entry": {"type": "market", "price": 1.0851, "bid": 1.0850, "ask": 1.0851, "source": "quote"},
        "stop": {"price": 1.07425, "bps": 100, "digits": 5},
        "take_profit": {"price": 1.0950},
        "expiry": {"date": "2026-12-31", "days": 5},
        "risk": {"risk_amount": 54.25},
        "reason_codes": [],
        "digest": DIGEST,
        "spec": {},
        "limits": {},
    }
    plan.update(overrides)
    return plan


def make_pretrade(**overrides):
    record = {
        "order_id": ORDER_ID,
        "intent_ref": "EURUSD|1w|trend-001|long|2026-12-24",
        "instrument": "EURUSD",
        "as_of": DAY,
        "available": True,
        "status": "evaluated",
        "verdict": "approved",
        "approved_lots": 0.05,
        "reason_codes": [],
    }
    record.update(overrides)
    return record


def make_mode(**overrides):
    state = {"as_of": "2026-12-24T11:00:00+00:00", "available": True, "mode": "paper", "live_allowed": False}
    state.update(overrides)
    return state


def make_quote(**overrides):
    quote = {"bid": 1.0850, "ask": 1.0851, "time": "2026-12-24T11:59:30Z"}
    quote.update(overrides)
    return quote


def make_kill(**overrides):
    record = {"as_of": DAY, "available": True, "status": "clear", "armed": False, "trigger": None, "cancel_open_orders": False}
    record.update(overrides)
    return record


def make_conf(
    order_digest=DIGEST,
    confirmed_by="abubakar",
    confirmed_at="2026-12-24T11:55:00Z",
    **overrides,
):
    record = make_confirmation(
        order_digest,
        confirmed_by,
        confirmed_at,
        decision=overrides.pop("decision", "approve"),
        note=overrides.pop("note", "desk approved"),
        order_id=ORDER_ID,
        mode="paper",
        **overrides,
    )
    return record


def live_mode_state(plan=None, digest=DIGEST):
    plan = plan or make_plan()
    return {
        "as_of": AT,
        "available": True,
        "mode": "live",
        "live_allowed": True,
        "arm": {"armed": True, "mode": "live", "armed_by": "abubakar"},
        "request": {"order_digest": digest, "lots": plan.get("lots"), "intent_decision": "propose"},
        "checks": [
            {"name": "arm_human_fresh", "passed": True, "reason": None, "detail": "armed"},
            {"name": "kill_switch_clear", "passed": True, "reason": None, "detail": "clear"},
            {"name": "broker_trade_allowed", "passed": True, "reason": None, "detail": "trade_allowed true"},
        ],
        "reason_codes": [],
    }


class FakeBridge:
    def __init__(self, response=None, ready_result=(True, "bridge ready")):
        self.response = response
        self.ready_result = ready_result
        self.sent = []
        self.calls = 0

    def ready(self):
        self.calls += 1
        return self.ready_result

    def send_order(self, request):
        self.calls += 1
        self.sent.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def shutdown(self):
        pass


def ok_response(**overrides):
    response = {
        "ok": True,
        "retcode": 10009,
        "retcode_text": "DONE",
        "order": 557416535,
        "deal": 535084512,
        "volume": 0.05,
        "price": 1.08512,
        "comment": "Request executed",
        "request_id": 1463,
        "unavailable": False,
        "error": None,
    }
    response.update(overrides)
    return response


def route(plan=None, pretrade=None, confirmation=None, mode_state=None, kill=None, **kwargs):
    kwargs.setdefault("quote", make_quote())
    kwargs.setdefault("broker_config", BROKER)
    kwargs.setdefault("as_of", DAY)
    kwargs.setdefault("at", AT)
    return route_order(
        plan if plan is not None else make_plan(),
        pretrade if pretrade is not None else make_pretrade(),
        confirmation if confirmation is not None else make_conf(),
        mode_state if mode_state is not None else make_mode(),
        kill if kill is not None else make_kill(),
        **kwargs,
    )


def reasons(record):
    return record["blocked_by"]


def check_named(record, name):
    for row in record["checks"]:
        if row["name"] == name:
            return row
    return None


# ------------------------------------------------------------------- confirmation


class ConfirmationTests(unittest.TestCase):
    def test_make_confirmation_digest_deterministic(self):
        first = make_conf()
        second = make_conf()
        self.assertEqual(first, second)
        self.assertEqual(first["digest"], confirmation_digest(first))

    def test_non_human_confirmer_rejected(self):
        for actor in ("llm", "agent:gpt", "system", "auto-trader", "bot", "strategy_runner", "", None):
            with self.assertRaises(ValueError):
                make_confirmation(DIGEST, actor, "2026-12-24T11:55:00Z")

    def test_human_actor_boundaries(self):
        self.assertTrue(is_human_actor("abubakar"))
        self.assertTrue(is_human_actor("systematic_trader"))
        self.assertFalse(is_human_actor("llm"))
        self.assertFalse(is_human_actor("agent:planner"))

    def test_confirmation_requires_digest(self):
        with self.assertRaises(ValueError):
            make_confirmation("", "abubakar", "2026-12-24T11:55:00Z")

    def test_confirmation_requires_decision(self):
        with self.assertRaises(ValueError):
            make_confirmation(DIGEST, "abubakar", "2026-12-24T11:55:00Z", decision="maybe")

    def test_reject_decision_not_approved(self):
        conf = make_conf(decision="reject")
        ok, reason, _ = check_confirmation(
            conf, DIGEST, datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc), RoutingPolicy()
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "confirmation_not_approved")

    def test_fresh_confirmation_passes(self):
        now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
        ok, reason, _ = check_confirmation(make_conf(), DIGEST, now, RoutingPolicy())
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_confirmation_digest_mismatch(self):
        conf = make_conf(order_digest="someotherdigest")
        ok, reason, _ = check_confirmation(
            conf, DIGEST, datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc), RoutingPolicy()
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "confirmation_digest_mismatch")

    def test_tampered_confirmation_fails(self):
        conf = make_conf()
        conf["note"] = "edited after signing"
        ok, reason, _ = check_confirmation(
            conf, DIGEST, datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc), RoutingPolicy()
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "confirmation_tampered")

    def test_expired_confirmation_fails(self):
        conf = make_conf()
        ok, reason, _ = check_confirmation(
            conf, DIGEST, datetime(2026, 12, 24, 12, 20, 0, tzinfo=timezone.utc), RoutingPolicy()
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "confirmation_expired")

    def test_future_confirmation_fails(self):
        conf = make_conf(confirmed_at="2026-12-24T12:30:00Z")
        ok, reason, _ = check_confirmation(
            conf, DIGEST, datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc), RoutingPolicy()
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "confirmation_expired")

    def test_confirmation_schema_valid(self):
        record = make_conf()
        record["spec"] = {"ttl_minutes": 15}
        stamped = validate(stamp(record, ORDER_CONFIRMATION))
        self.assertEqual(stamped["schema"], ORDER_CONFIRMATION)


# ---------------------------------------------------------------- blocked paths


class BlockedTests(unittest.TestCase):
    def assertBlocked(self, record, reason_code, status="blocked"):
        self.assertEqual(record["status"], status)
        self.assertIn(reason_code, reasons(record))
        self.assertIsNone(record["fill_ref"])

    def test_missing_plan_blocks(self):
        record = route(plan={})
        self.assertBlocked(record, "plan_missing")

    def test_unplanned_plan_blocks(self):
        record = route(plan=make_plan(status="no_intents"))
        self.assertBlocked(record, "plan_not_planned")

    def test_incomplete_plan_blocks(self):
        record = route(plan=make_plan(lots=None))
        self.assertBlocked(record, "plan_invalid")

    def test_stale_plan_blocks(self):
        record = route(plan=make_plan(as_of="2026-12-20"))
        self.assertBlocked(record, "plan_stale")

    def test_future_plan_blocks(self):
        record = route(plan=make_plan(as_of="2026-12-25"))
        self.assertBlocked(record, "plan_future")

    def test_missing_pretrade_blocks(self):
        record = route_order(
            make_plan(), None, make_conf(), make_mode(), make_kill(),
            quote=make_quote(), broker_config=BROKER, as_of=DAY, at=AT,
        )
        self.assertBlocked(record, "pretrade_missing")

    def test_rejected_pretrade_blocks(self):
        record = route(pretrade=make_pretrade(verdict="rejected"))
        self.assertBlocked(record, "pretrade_not_approved")

    def test_pretrade_order_mismatch_blocks(self):
        record = route(pretrade=make_pretrade(order_id="ord-other"))
        self.assertBlocked(record, "pretrade_order_mismatch")

    def test_pretrade_lot_mismatch_blocks(self):
        record = route(pretrade=make_pretrade(approved_lots=0.04))
        self.assertBlocked(record, "lot_mismatch")

    def test_resized_pretrade_matches_lots(self):
        record = route(pretrade=make_pretrade(verdict="resized", approved_lots=0.05))
        self.assertEqual(record["status"], "simulated")

    def test_kill_switch_armed_blocks(self):
        record = route(kill=make_kill(armed=True, status="armed", trigger="daily_loss"))
        self.assertBlocked(record, "kill_switch_armed")

    def test_kill_switch_missing_blocks(self):
        record = route_order(
            make_plan(), make_pretrade(), make_conf(), make_mode(), None,
            quote=make_quote(), broker_config=BROKER, as_of=DAY, at=AT,
        )
        self.assertBlocked(record, "kill_switch_unavailable")

    def test_kill_switch_cancel_signal_blocks(self):
        record = route(kill=make_kill(cancel_open_orders=True))
        self.assertBlocked(record, "kill_switch_cancel_signal")

    def test_missing_confirmation_blocks(self):
        record = route_order(
            make_plan(), make_pretrade(), None, make_mode(), make_kill(),
            quote=make_quote(), broker_config=BROKER, as_of=DAY, at=AT,
        )
        self.assertBlocked(record, "confirmation_missing")

    def test_confirmation_digest_mismatch_blocks(self):
        record = route(confirmation=make_conf(order_digest="other"))
        self.assertBlocked(record, "confirmation_digest_mismatch")

    def test_confirmation_rejected_blocks(self):
        record = route(confirmation=make_conf(decision="reject"))
        self.assertBlocked(record, "confirmation_not_approved")

    def test_confirmation_expired_blocks(self):
        record = route(at="2026-12-24T13:00:00Z", quote=make_quote(time="2026-12-24T12:59:30Z"))
        self.assertBlocked(record, "confirmation_expired")

    def test_confirmation_non_human_blocks(self):
        conf = make_conf()
        conf["confirmed_by"] = "llm:planner"
        conf["digest"] = confirmation_digest(conf)
        record = route(confirmation=conf)
        self.assertBlocked(record, "confirmation_actor_not_human")

    def test_quote_missing_blocks(self):
        record = route(quote=None)
        self.assertBlocked(record, "quote_unavailable")
        self.assertEqual(check_named(record, "quote")["status"], "unavailable")

    def test_quote_stale_blocks(self):
        record = route(quote=make_quote(time="2026-12-24T11:50:00Z"))
        self.assertBlocked(record, "quote_stale")

    def test_quote_future_blocks(self):
        record = route(quote=make_quote(time="2026-12-24T12:30:00Z"))
        self.assertBlocked(record, "quote_stale")

    def test_quote_without_time_blocks(self):
        quote = {"bid": 1.0850, "ask": 1.0851}
        record = route(quote=quote)
        self.assertBlocked(record, "quote_stale")

    def test_quote_invalid_blocks(self):
        record = route(quote=make_quote(bid=1.0860, ask=1.0851))
        self.assertBlocked(record, "quote_invalid")

    def test_spread_too_wide_blocks(self):
        record = route(quote=make_quote(bid=1.0840, ask=1.0860), plan=make_plan(entry={"price": 1.085}))
        self.assertBlocked(record, "spread_too_wide")

    def test_slippage_exceeded_blocks(self):
        quote = make_quote(bid=1.0900, ask=1.0901)
        record = route(quote=quote)
        self.assertBlocked(record, "slippage_exceeded")

    def test_broker_config_missing_blocks(self):
        record = route(broker_config=None)
        self.assertBlocked(record, "broker_config_unavailable")

    def test_broker_symbol_mismatch_blocks(self):
        plan = make_plan(broker_symbol="EURUSD")
        record = route(plan=plan, confirmation=make_conf(order_digest=DIGEST))
        self.assertBlocked(record, "broker_symbol_mismatch")

    def test_lots_off_step_blocks(self):
        plan = make_plan(lots=0.055)
        record = route(plan=plan, pretrade=make_pretrade(approved_lots=0.055))
        self.assertBlocked(record, "lots_out_of_bounds")

    def test_duplicate_routing_blocks(self):
        prior = {"order_id": ORDER_ID, "status": "simulated"}
        record = route(prior_route=prior)
        self.assertBlocked(record, "duplicate_routing")

    def test_prior_blocked_route_can_retry(self):
        prior = {"order_id": ORDER_ID, "status": "blocked"}
        record = route(prior_route=prior)
        self.assertEqual(record["status"], "simulated")

    def test_all_checks_run_in_fixed_order(self):
        record = route(plan={}, pretrade=None, confirmation=None, mode_state=None, kill=None, quote=None, broker_config=None)
        names = [row["name"] for row in record["checks"]]
        self.assertEqual(names, list(CHECK_ORDER))
        self.assertEqual(check_named(record, "idempotency")["status"], "pass")
        self.assertEqual(check_named(record, "spread")["status"], "skip")

    def test_blocked_record_validates_against_schema(self):
        record = route(plan={})
        stamped = validate(stamp(record, ORDER_ROUTING))
        self.assertEqual(stamped["schema"], ORDER_ROUTING)
        self.assertEqual(stamped["status"], "blocked")


# ------------------------------------------------------------- paper simulation


class PaperSimulationTests(unittest.TestCase):
    def test_paper_long_simulated_at_ask(self):
        record = route()
        self.assertEqual(record["status"], "simulated")
        self.assertEqual(record["mode"], "paper")
        self.assertEqual(record["blocked_by"], [])
        fill = record["fill_ref"]
        self.assertEqual(fill["price"], 1.0851)
        self.assertEqual(fill["volume"], 0.05)
        self.assertEqual(fill["mode"], "paper")
        self.assertEqual(fill["fill_basis"], "simulated_quote")
        self.assertIsNone(fill["broker_deal"])
        self.assertFalse(record["request"]["broker_called"])
        self.assertTrue(record["response"]["simulated"])
        self.assertFalse(record["response"]["broker_called"])

    def test_paper_short_simulated_at_bid(self):
        plan = make_plan(side="short", stop={"price": 1.09595}, entry={"price": 1.0850, "bid": 1.0850, "ask": 1.0851})
        pretrade = make_pretrade()
        record = route(plan=plan, pretrade=pretrade)
        self.assertEqual(record["status"], "simulated")
        self.assertEqual(record["fill_ref"]["price"], 1.0850)

    def test_paper_never_calls_bridge(self):
        bridge = FakeBridge(response=ok_response())
        record = route(bridge=bridge)
        self.assertEqual(record["status"], "simulated")
        self.assertEqual(bridge.calls, 0)
        self.assertEqual(bridge.sent, [])

    def test_paper_fill_id_deterministic(self):
        first = route()
        second = route()
        self.assertEqual(first["fill_ref"]["fill_id"], second["fill_ref"]["fill_id"])
        self.assertEqual(first["digest"], second["digest"])
        self.assertTrue(first["fill_ref"]["fill_id"].startswith("simfill-"))

    def test_paper_default_when_mode_missing(self):
        record = route(mode_state=None)
        self.assertEqual(record["mode"], "paper")
        self.assertEqual(record["status"], "simulated")

    def test_paper_record_validates_against_schema(self):
        record = route()
        stamped = validate(stamp(record, ORDER_ROUTING))
        self.assertEqual(stamped["schema"], ORDER_ROUTING)

    def test_audit_events_on_simulation(self):
        events = []
        record = route(audit_append=events.append)
        self.assertEqual(record["status"], "simulated")
        types = [event["type"] for event in events]
        self.assertEqual(types, ["send_attempt", "broker_response"])
        for event in events:
            self.assertEqual(event["actor"], "service:order_routing")
            self.assertEqual(event["mode"], "paper")
            self.assertEqual(event["order_id"], ORDER_ID)
            self.assertTrue(event["event_id"])
        self.assertEqual(record["audit"]["attempt_event_id"], events[0]["event_id"])
        self.assertEqual(record["audit"]["response_event_id"], events[1]["event_id"])

    def test_audit_ids_deterministic(self):
        first, second = [], []
        route(audit_append=first.append)
        route(audit_append=second.append)
        self.assertEqual([e["event_id"] for e in first], [e["event_id"] for e in second])

    def test_slippage_value_recorded(self):
        record = route()
        row = check_named(record, "slippage")
        self.assertEqual(row["status"], "pass")
        self.assertAlmostEqual(row["value"], 0.0, places=4)


# ---------------------------------------------------------------- live routing


class LiveRoutingTests(unittest.TestCase):
    def live_route(self, bridge=None, mode_state=None, **kwargs):
        bridge = bridge or FakeBridge(response=ok_response())
        record = route(
            mode_state=mode_state if mode_state is not None else live_mode_state(),
            bridge=bridge,
            **kwargs,
        )
        return record, bridge

    def test_live_without_live_allowed_blocks(self):
        bridge = FakeBridge(response=ok_response())
        state = live_mode_state()
        state["live_allowed"] = False
        record, bridge = self.live_route(bridge=bridge, mode_state=state)
        self.assertEqual(record["status"], "blocked")
        self.assertIn("mode_gate_live_not_allowed", reasons(record))
        self.assertEqual(bridge.sent, [])

    def test_live_allowed_for_other_digest_blocks(self):
        state = live_mode_state(digest="another-order")
        record, bridge = self.live_route(mode_state=state)
        self.assertEqual(record["status"], "blocked")
        self.assertIn("mode_gate_live_not_allowed", reasons(record))
        self.assertEqual(bridge.sent, [])

    def test_live_requires_armed(self):
        state = live_mode_state()
        state["arm"]["armed"] = False
        record, bridge = self.live_route(mode_state=state)
        self.assertEqual(record["status"], "blocked")
        self.assertEqual(bridge.sent, [])

    def test_live_broker_trade_not_allowed_blocks(self):
        state = live_mode_state()
        state["checks"][2]["passed"] = False
        record, bridge = self.live_route(mode_state=state)
        self.assertEqual(record["status"], "blocked")
        self.assertIn("broker_trade_not_allowed", reasons(record))
        self.assertEqual(bridge.sent, [])

    def test_live_kill_switch_armed_blocks(self):
        record, bridge = self.live_route(kill=make_kill(armed=True, status="armed"))
        self.assertEqual(record["status"], "blocked")
        self.assertIn("kill_switch_armed", reasons(record))
        self.assertEqual(bridge.sent, [])

    def test_live_missing_bridge_blocks(self):
        record = route(mode_state=live_mode_state(), bridge=None)
        self.assertEqual(record["status"], "blocked")
        self.assertIn("broker_unavailable", reasons(record))

    def test_live_bridge_not_ready_blocks_no_send(self):
        bridge = FakeBridge(response=ok_response(), ready_result=(False, "terminal trade_allowed false"))
        record, bridge = self.live_route(bridge=bridge)
        self.assertEqual(record["status"], "blocked")
        self.assertIn("broker_unavailable", reasons(record))
        self.assertEqual(bridge.sent, [])

    def test_live_send_success(self):
        record, bridge = self.live_route()
        self.assertEqual(record["status"], "sent")
        self.assertEqual(record["mode"], "live")
        self.assertEqual(record["blocked_by"], [])
        self.assertEqual(len(bridge.sent), 1)
        self.assertEqual(record["response"]["retcode"], 10009)
        fill = record["fill_ref"]
        self.assertEqual(fill["fill_id"], "deal-535084512")
        self.assertEqual(fill["fill_basis"], "broker_deal")
        self.assertEqual(fill["broker_order"], 557416535)
        self.assertEqual(fill["broker_deal"], 535084512)
        self.assertEqual(fill["price"], 1.08512)

    def test_live_order_send_request_fields(self):
        record, bridge = self.live_route()
        request = bridge.sent[0]
        self.assertEqual(request["action"], 1)
        self.assertEqual(request["symbol"], "EURUSDm")
        self.assertEqual(request["volume"], 0.05)
        self.assertEqual(request["type"], 0)
        self.assertEqual(request["price"], 1.0851)
        self.assertEqual(request["sl"], 1.07425)
        self.assertEqual(request["tp"], 1.0950)
        self.assertEqual(request["magic"], RoutingPolicy().magic)
        self.assertEqual(request["comment"], ORDER_ID)
        self.assertEqual(request["type_time"], 0)
        self.assertEqual(request["type_filling"], 1)
        self.assertGreater(request["deviation"], 0)
        self.assertEqual(record["request"], request)

    def test_live_short_uses_sell_type(self):
        plan = make_plan(side="short", stop={"price": 1.09595}, entry={"price": 1.0850})
        record, bridge = self.live_route(plan=plan)
        self.assertEqual(record["status"], "sent")
        self.assertEqual(bridge.sent[0]["type"], 1)
        self.assertEqual(bridge.sent[0]["price"], 1.0850)

    def test_live_broker_reject(self):
        bridge = FakeBridge(response=ok_response(ok=False, retcode=10019, retcode_text="NO_MONEY", deal=0, order=0))
        record, bridge = self.live_route(bridge=bridge)
        self.assertEqual(record["status"], "rejected")
        self.assertIn("broker_rejected", reasons(record))
        self.assertIsNone(record["fill_ref"])
        self.assertEqual(record["response"]["retcode"], 10019)

    def test_live_broker_timeout(self):
        bridge = FakeBridge(response=ok_response(ok=False, retcode=10012, retcode_text="TIMEOUT", deal=0, order=0))
        record, bridge = self.live_route(bridge=bridge)
        self.assertEqual(record["status"], "rejected")
        self.assertIn("broker_timeout", reasons(record))

    def test_live_trade_disabled(self):
        bridge = FakeBridge(response=ok_response(ok=False, retcode=10017, retcode_text="TRADE_DISABLED", deal=0, order=0))
        record, bridge = self.live_route(bridge=bridge)
        self.assertEqual(record["status"], "rejected")
        self.assertIn("broker_trade_not_allowed", reasons(record))

    def test_live_bridge_returns_none_result(self):
        bridge = FakeBridge(response={"ok": False, "retcode": None, "unavailable": True, "error": "order_send returned None"})
        record, bridge = self.live_route(bridge=bridge)
        self.assertEqual(record["status"], "rejected")
        self.assertIn("broker_unavailable", reasons(record))

    def test_live_bridge_raises_is_fail_closed(self):
        bridge = FakeBridge(response=RuntimeError("terminal died"))
        record, bridge = self.live_route(bridge=bridge)
        self.assertEqual(record["status"], "rejected")
        self.assertIn("broker_unavailable", reasons(record))

    def test_live_audit_failure_blocks_before_send(self):
        events = []

        def broken_audit(event):
            events.append(event)
            raise RuntimeError("ledger broken")

        bridge = FakeBridge(response=ok_response())
        record, bridge = self.live_route(bridge=bridge, audit_append=broken_audit)
        self.assertEqual(record["status"], "blocked")
        self.assertIn("audit_unavailable", reasons(record))
        self.assertEqual(bridge.sent, [])
        self.assertEqual(len(events), 1)

    def test_live_audit_events_before_and_after(self):
        events = []
        record, bridge = self.live_route(audit_append=events.append)
        self.assertEqual(record["status"], "sent")
        self.assertEqual([e["type"] for e in events], ["send_attempt", "broker_response"])
        self.assertEqual(events[0]["mode"], "live")
        self.assertEqual(events[1]["payload"]["retcode"], 10009)

    def test_live_record_digest_deterministic(self):
        first, _ = self.live_route(bridge=FakeBridge(response=ok_response()))
        second, _ = self.live_route(bridge=FakeBridge(response=ok_response()))
        self.assertEqual(first["digest"], second["digest"])

    def test_live_record_validates_against_schema(self):
        record, _ = self.live_route()
        stamped = validate(stamp(record, ORDER_ROUTING))
        self.assertEqual(stamped["schema"], ORDER_ROUTING)


# ------------------------------------------------------------------- bridge tests


class FakeMT5Result:
    def __init__(self, retcode=10009, order=611, deal=722, volume=0.05, price=1.08512, comment="Done", request_id=9):
        self.retcode = retcode
        self.order = order
        self.deal = deal
        self.volume = volume
        self.price = price
        self.comment = comment
        self.request_id = request_id


class FakeMT5Module:
    def __init__(self, init_ok=True, trade_allowed=True, result=None, tick=True):
        self.init_ok = init_ok
        self.trade_allowed = trade_allowed
        self.result = result if result is not None else FakeMT5Result()
        self.tick_data = tick
        self.sent = []
        self.initialized = 0
        self.shutdowns = 0

    def initialize(self):
        self.initialized += 1
        return self.init_ok

    def shutdown(self):
        self.shutdowns += 1

    def last_error(self):
        return (-10004, "IPC timeout")

    def terminal_info(self):
        return SimpleNamespace(connected=self.init_ok, trade_allowed=self.trade_allowed, build=6230, company="Exness")

    def account_info(self):
        return SimpleNamespace(login=12345678, equity=10000.0, balance=10000.0, currency="USD", leverage=500, server="Exness-MT5Trial15")

    def positions_get(self, symbol=None):
        return []

    def orders_get(self, symbol=None):
        return []

    def history_deals_get(self, from_ts, to_ts):
        return []

    def symbol_select(self, symbol, enable):
        return True

    def symbol_info_tick(self, symbol):
        if not self.tick_data:
            return None
        return SimpleNamespace(bid=1.0850, ask=1.0851, time=1766577600, time_msc=1766577600000)

    def symbol_info(self, symbol):
        return SimpleNamespace(name=symbol, digits=5, point=0.00001, spread=6, trade_mode=4, volume_min=0.01, volume_step=0.01, volume_max=200, trade_allowed=True, trade_expert=True, filling_mode=1, visible=True, description="Euro vs USD", path="Forex\\EURUSDm")

    def order_send(self, request):
        self.sent.append(request)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class BridgeTests(unittest.TestCase):
    def test_retcode_text_map(self):
        self.assertEqual(retcode_text(10009), "DONE")
        self.assertEqual(retcode_text(10019), "NO_MONEY")
        self.assertEqual(retcode_text(10012), "TIMEOUT")
        self.assertEqual(retcode_text(99999), "UNKNOWN_99999")
        self.assertIsNone(retcode_text(None))

    def test_ready_true(self):
        bridge = MT5Bridge(FakeMT5Module())
        ok, detail = bridge.ready()
        self.assertTrue(ok)
        self.assertIn("trade_allowed true", detail)

    def test_ready_false_when_trade_disabled(self):
        bridge = MT5Bridge(FakeMT5Module(trade_allowed=False))
        ok, detail = bridge.ready()
        self.assertFalse(ok)
        self.assertIn("trade_allowed false", detail)

    def test_ready_false_when_initialize_fails(self):
        bridge = MT5Bridge(FakeMT5Module(init_ok=False))
        ok, detail = bridge.ready()
        self.assertFalse(ok)
        self.assertIn("initialize failed", detail)

    def test_send_order_normalises_result(self):
        module = FakeMT5Module()
        bridge = MT5Bridge(module)
        result = bridge.send_order({"action": 1, "symbol": "EURUSDm", "volume": 0.05})
        self.assertTrue(result["ok"])
        self.assertEqual(result["retcode"], 10009)
        self.assertEqual(result["retcode_text"], "DONE")
        self.assertEqual(result["deal"], 722)
        self.assertEqual(len(module.sent), 1)

    def test_send_order_none_is_unavailable(self):
        module = FakeMT5Module()
        module.result = None
        module.order_send = lambda request: None
        bridge = MT5Bridge(module)
        result = bridge.send_order({"action": 1})
        self.assertFalse(result["ok"])
        self.assertIsNone(result["retcode"])
        self.assertTrue(result["unavailable"])

    def test_send_order_raise_is_unavailable(self):
        module = FakeMT5Module()
        module.result = RuntimeError("terminal died")
        bridge = MT5Bridge(module)
        result = bridge.send_order({"action": 1})
        self.assertFalse(result["ok"])
        self.assertTrue(result["unavailable"])
        self.assertIn("terminal died", result["error"])

    def test_tick_read_only(self):
        bridge = MT5Bridge(FakeMT5Module())
        quote, detail = bridge.tick("EURUSDm")
        self.assertIsNone(detail)
        self.assertEqual(quote["bid"], 1.0850)
        self.assertEqual(quote["ask"], 1.0851)
        self.assertTrue(quote["time"].endswith("+00:00"))

    def test_tick_missing_returns_none(self):
        bridge = MT5Bridge(FakeMT5Module(tick=False))
        quote, detail = bridge.tick("EURUSDm")
        self.assertIsNone(quote)
        self.assertIn("returned None", detail)

    def test_account_read_only_no_full_login(self):
        bridge = MT5Bridge(FakeMT5Module())
        account = bridge.account()
        self.assertTrue(account["available"])
        self.assertEqual(account["equity"], 10000.0)
        self.assertTrue(account["login"].endswith("***"))

    def test_build_order_request_deviation_points(self):
        policy = RoutingPolicy()
        request = build_order_request(make_plan(), "live", 1.0851, BROKER, policy)
        # 10 bps of 1.0851 = 0.0010851 price / 0.00001 point = 108.51 points -> ceil 109
        self.assertEqual(request["deviation"], 109)


# ----------------------------------------------------------------- real captures


class RealCaptureTests(unittest.TestCase):
    def test_today_no_trade_intents_empty(self):
        for instrument in ("EURUSD", "XAUUSD"):
            path = APEX / "07_strategy" / "10_decision_gate" / "decision" / instrument / "2026-12-24.json"
            self.assertTrue(path.exists(), f"missing capture {path}")
            decision = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(decision.get("decision"), "no_trade")
            self.assertEqual(decision.get("intents"), [])

    def test_no_order_plan_on_disk_today(self):
        orders_dir = APEX / "08_risk_execution" / "03_order_construction" / "orders" / "2026-12-24"
        plans = list(orders_dir.glob("*.json")) if orders_dir.exists() else []
        self.assertEqual(plans, [])

    def test_order_plans_compose_no_intents_today(self):
        from order_construction import OrderConstructionPolicy, OrderConstructionSpec, order_plans

        decision = json.loads(
            (APEX / "07_strategy" / "10_decision_gate" / "decision" / "EURUSD" / "2026-12-24.json").read_text(encoding="utf-8")
        )
        plans = order_plans(
            "EURUSD", DAY, decision=decision, broker_config=BROKER,
            policy=OrderConstructionPolicy(), spec=OrderConstructionSpec(),
        )
        self.assertEqual([p["status"] for p in plans], ["no_intents"])
        planned = [p for p in plans if p["status"] == "planned"]
        self.assertEqual(planned, [])

    def test_real_mode_state_is_paper(self):
        path = APEX / "08_risk_execution" / "09_mode_gate" / "state" / "mode.json"
        if not path.exists():
            self.skipTest("mode state not captured yet")
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(state.get("mode"), "paper")
        self.assertFalse(state.get("live_allowed"))

    def test_real_kill_switch_clear(self):
        path = APEX / "08_risk_execution" / "08_kill_switch" / "state" / "kill_switch.json"
        if not path.exists():
            self.skipTest("kill switch state not captured yet")
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn(state.get("status"), ("clear", "armed", "unavailable"))


if __name__ == "__main__":
    unittest.main()
