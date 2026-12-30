"""Tests for 08_risk_execution/06_trade_lifecycle.

Sab se ahem baatein:

    * allowed transitions fixed table; anything else -> invalid_transition,
      state unchanged (history records the refusal)
    * idempotent: same event_id / fill_id twice -> no state change
    * accepted -> partially_filled -> filled -> open (trade record with
      lot-weighted average entry) -> partially_closed / closing -> closed
    * P&L = (exit - entry) * lots * contract_size * sign, fees unavailable
      when not reported, equity % null (never invented)
    * hard stop / expiry / invalidation rules are predeclared and pure
    * every applied transition yields a lifecycle_transition audit event
    * real capture: 07.10 no_trade, 0 orders, 0 states, 0 trades
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "06_trade_lifecycle"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "10_audit"))

from records import (  # noqa: E402
    NULLABLE_BY_SCHEMA,
    SCHEMAS,
    TRADE_LIFECYCLE,
    TRADE_RECORD,
    stamp,
    validate,
)
from trade_lifecycle import (  # noqa: E402
    EVENT_TYPES,
    flatten_transitions,
    ORDER_STATES,
    TERMINAL_STATES,
    TRADE_STATES,
    TRANSITIONS,
    LifecycleSpec,
    apply_event,
    apply_events,
    audit_events,
    contract_size,
    event_from_confirmation,
    event_from_fill,
    event_from_order_plan,
    event_from_pretrade,
    event_from_routing,
    expiry_reached,
    invalidation_reached,
    management_status,
    normalise_event,
    sort_events,
    stop_hit,
    trade_id_for,
    trade_record,
)

BROKER = json.loads(
    (APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json").read_text(
        encoding="utf-8"
    )
)

ORDER_ID = "ord-test-0001"


def plan_event(**overrides):
    event = {
        "type": "order_planned",
        "ts": "2026-12-29T10:00:00Z",
        "order_id": ORDER_ID,
        "instrument": "EURUSD",
        "side": "long",
        "lots": 0.02,
        "entry": {"price": 1.0850},
        "stop": {"price": 1.0745},
        "take_profit": None,
        "expiry": {"date": "2026-12-31"},
        "intent_ref": "EURUSD|1w|S_1w|long|2026-12-24",
        "strategy_id": "S_1w",
        "invalidation": {"return_pct": -1.0},
        "mode": "paper",
    }
    event.update(overrides)
    return event


def event(kind, ts, **fields):
    base = {"type": kind, "ts": ts, "order_id": ORDER_ID}
    base.update(fields)
    return base


T_PLAN = "2026-12-29T10:00:00Z"
T_PRETRADE = "2026-12-29T10:01:00Z"
T_CONFIRM = "2026-12-29T10:02:00Z"
T_ROUTE = "2026-12-29T10:03:00Z"
T_ACK = "2026-12-29T10:03:05Z"
T_FILL1 = "2026-12-29T10:03:10Z"
T_FILL2 = "2026-12-29T10:03:12Z"
T_EXIT1 = "2026-12-29T11:00:00Z"
T_EXIT2 = "2026-12-29T11:30:00Z"


def approved_events(**plan_overrides):
    return [
        plan_event(**plan_overrides),
        event("pretrade_verdict", T_PRETRADE, verdict="approved"),
    ]


def state_after(events, broker=BROKER):
    state = None
    transitions = []
    for item in events:
        state, tr = apply_event(state, item, broker_config=broker)
        transitions.append(tr)
    return state, transitions


def submitted_events():
    return approved_events() + [
        event("confirmation", T_CONFIRM, decision="approve", confirmed_by="human:owner"),
        event("routing", T_ROUTE, status="simulated"),
    ]


def accepted_events():
    return submitted_events() + [event("broker_response", T_ACK, result="accepted")]


def open_trade_events(lots=0.02, side="long", instrument="EURUSD", price=1.0850, **plan_overrides):
    plan = {"lots": lots, "side": side, "instrument": instrument, "entry": {"price": price}}
    plan.update(plan_overrides)
    return approved_events(**plan) + [
        event("confirmation", T_CONFIRM, decision="approve", confirmed_by="human:owner"),
        event("routing", T_ROUTE, status="simulated"),
        event("broker_response", T_ACK, result="accepted"),
        event("fill", T_FILL1, fill_id="f1", lots=lots, price=price),
    ]


class SpecTableTests(unittest.TestCase):
    def test_state_sets_cover_contract(self):
        self.assertEqual(
            ORDER_STATES,
            (
                "draft",
                "approved",
                "rejected",
                "confirmed",
                "submitted",
                "accepted",
                "partially_filled",
                "filled",
                "cancelled",
                "rejected_by_broker",
                "expired",
                "failed",
            ),
        )
        self.assertEqual(
            TRADE_STATES, ("open", "partially_closed", "closing", "closed", "stopped_out", "expired")
        )

    def test_transition_table_matches_contract(self):
        expected = {
            "draft": ("approved", "rejected"),
            "approved": ("confirmed", "cancelled"),
            "confirmed": ("submitted", "failed"),
            "submitted": ("accepted", "rejected_by_broker", "failed", "expired"),
            "accepted": ("partially_filled", "filled", "cancelled", "expired"),
            "partially_filled": ("partially_filled", "filled", "cancelled"),
            "filled": ("open",),
            "open": ("partially_closed", "closing", "closed", "stopped_out", "expired"),
            "partially_closed": ("partially_closed", "closing", "closed", "stopped_out"),
            "closing": ("closing", "closed"),
        }
        for state, targets in expected.items():
            self.assertEqual(TRANSITIONS[state], targets, state)

    def test_terminal_states_have_no_outgoing(self):
        for state in TERMINAL_STATES:
            self.assertEqual(TRANSITIONS[state], (), state)

    def test_spec_allowed_and_legal(self):
        spec = LifecycleSpec()
        self.assertEqual(spec.allowed("draft"), ("approved", "rejected"))
        self.assertTrue(spec.is_legal(None, "draft"))
        self.assertFalse(spec.is_legal(None, "approved"))
        self.assertTrue(spec.is_legal("draft", "approved"))
        self.assertFalse(spec.is_legal("draft", "submitted"))

    def test_spec_to_dict_exports_table(self):
        data = LifecycleSpec().to_dict()
        self.assertEqual(data["transitions"]["filled"], ["open"])
        self.assertEqual(data["event_types"], list(EVENT_TYPES))
        self.assertEqual(data["audit_event_type"], "lifecycle_transition")

    def test_trade_id_is_deterministic(self):
        first = trade_id_for(ORDER_ID)
        self.assertEqual(first, trade_id_for(ORDER_ID))
        self.assertNotEqual(first, trade_id_for("ord-other"))
        self.assertTrue(first.startswith("trd-"))
        self.assertEqual(len(first), 20)

    def test_contract_size_from_broker_config(self):
        self.assertEqual(contract_size("EURUSD", BROKER), 100000.0)
        self.assertEqual(contract_size("XAUUSD", BROKER), 100.0)
        self.assertIsNone(contract_size("EURUSD", None))
        self.assertIsNone(contract_size("GBPUSD", BROKER))


class CreateAndApprovalTests(unittest.TestCase):
    def test_plan_creates_draft(self):
        state, transition = apply_event(None, plan_event(), broker_config=BROKER)
        self.assertEqual(state["state"], "draft")
        self.assertIsNone(state["previous_state"])
        self.assertEqual(state["order_id"], ORDER_ID)
        self.assertEqual(state["instrument"], "EURUSD")
        self.assertEqual(state["as_of"], T_PLAN)
        self.assertIsNone(state["trade_id"])
        self.assertIsNone(state["trade"])
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(len(state["history"]), 1)
        self.assertEqual(transition["status"], "applied")
        self.assertEqual(transition["to"], "draft")
        self.assertEqual(state["order"]["lots"], 0.02)
        self.assertEqual(state["order"]["stop"], {"price": 1.0745})
        self.assertEqual(state["order"]["side"], "long")
        validate(stamp(state, TRADE_LIFECYCLE))

    def test_plan_requires_instrument_side_lots(self):
        state, transition = apply_event(None, plan_event(instrument=None), broker_config=BROKER)
        self.assertIsNone(state)
        self.assertEqual(transition["reason"], "invalid_plan")
        state, transition = apply_event(None, plan_event(side="sideways"), broker_config=BROKER)
        self.assertEqual(transition["reason"], "invalid_plan")
        state, transition = apply_event(None, plan_event(lots=0), broker_config=BROKER)
        self.assertEqual(transition["reason"], "invalid_plan")

    def test_first_event_must_be_order_planned(self):
        state, transition = apply_event(None, event("pretrade_verdict", T_PRETRADE, verdict="approved"))
        self.assertIsNone(state)
        self.assertEqual(transition["status"], "rejected")
        self.assertEqual(transition["reason"], "no_state")

    def test_pretrade_approved(self):
        state, transitions = state_after(approved_events())
        self.assertEqual(state["state"], "approved")
        self.assertEqual(state["previous_state"], "draft")
        self.assertEqual(transitions[-1]["to"], "approved")

    def test_pretrade_resized_changes_lots(self):
        state, _ = state_after(
            [plan_event(), event("pretrade_verdict", T_PRETRADE, verdict="resized", approved_lots=0.01)]
        )
        self.assertEqual(state["state"], "approved")
        self.assertEqual(state["order"]["lots"], 0.01)
        self.assertEqual(state["order"]["approved_lots"], 0.01)

    def test_pretrade_resized_needs_positive_lots(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(
            state, event("pretrade_verdict", "2026-12-29T10:01:30Z", verdict="resized"), broker_config=BROKER
        )
        self.assertEqual(transition["status"], "rejected")
        self.assertEqual(transition["reason"], "invalid_resize")
        self.assertEqual(state["order"]["lots"], 0.02)

    def test_pretrade_rejected_is_terminal(self):
        state, _ = state_after(
            [plan_event(), event("pretrade_verdict", T_PRETRADE, verdict="rejected")]
        )
        self.assertEqual(state["state"], "rejected")
        state, transition = apply_event(
            state, event("confirmation", T_CONFIRM, decision="approve"), broker_config=BROKER
        )
        self.assertEqual(transition["status"], "rejected")
        self.assertEqual(transition["reason"], "invalid_transition")
        self.assertEqual(state["state"], "rejected")

    def test_pretrade_invalid_verdict_rejected(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(
            state, event("pretrade_verdict", T_PRETRADE, verdict="maybe"), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_verdict")
        self.assertEqual(state["state"], "draft")

    def test_second_plan_rejected(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(
            state, plan_event(ts="2026-12-29T10:00:30Z"), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "state_exists")
        self.assertEqual(state["state"], "draft")

    def test_order_id_mismatch_rejected(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(
            state, event("pretrade_verdict", T_PRETRADE, order_id="ord-other", verdict="approved")
        )
        self.assertEqual(transition["reason"], "order_id_mismatch")
        self.assertEqual(state["state"], "draft")


class ConfirmationRoutingBrokerTests(unittest.TestCase):
    def test_confirmation_approve_then_confirm(self):
        state, _ = state_after(
            approved_events() + [event("confirmation", T_CONFIRM, decision="approve")]
        )
        self.assertEqual(state["state"], "confirmed")

    def test_confirmation_reject_cancels(self):
        state, _ = state_after(
            approved_events() + [event("confirmation", T_CONFIRM, decision="reject")]
        )
        self.assertEqual(state["state"], "cancelled")

    def test_confirmation_invalid_decision(self):
        state, _ = state_after(approved_events())
        state, transition = apply_event(
            state, event("confirmation", T_CONFIRM, decision="maybe"), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_decision")
        self.assertEqual(state["state"], "approved")

    def test_routing_statuses(self):
        base, _ = state_after(
            approved_events() + [event("confirmation", T_CONFIRM, decision="approve")]
        )
        state, transition = apply_event(
            base, event("routing", T_ROUTE, status="sent"), broker_config=BROKER
        )
        self.assertEqual(state["state"], "submitted")
        self.assertEqual(transition["to"], "submitted")
        state, transition = apply_event(
            base, event("routing", T_ROUTE, status="blocked"), broker_config=BROKER
        )
        self.assertEqual(state["state"], "failed")
        state, transition = apply_event(
            base, event("routing", T_ROUTE, status="rejected"), broker_config=BROKER
        )
        self.assertEqual(state["state"], "failed")

    def test_routing_unknown_status(self):
        base, _ = state_after(
            approved_events() + [event("confirmation", T_CONFIRM, decision="approve")]
        )
        state, transition = apply_event(
            base, event("routing", T_ROUTE, status="teleported"), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_routing_status")
        self.assertEqual(state["state"], "confirmed")

    def test_broker_results(self):
        base, _ = state_after(submitted_events())
        state, transition = apply_event(
            base, event("broker_response", T_ACK, result="accepted"), broker_config=BROKER
        )
        self.assertEqual(state["state"], "accepted")
        state, transition = apply_event(
            base, event("broker_response", T_ACK, result="rejected"), broker_config=BROKER
        )
        self.assertEqual(state["state"], "rejected_by_broker")
        state, transition = apply_event(
            base, event("broker_response", T_ACK, result="failed"), broker_config=BROKER
        )
        self.assertEqual(state["state"], "failed")

    def test_broker_unknown_result(self):
        base, _ = state_after(submitted_events())
        state, transition = apply_event(
            base, event("broker_response", T_ACK, result="shrug"), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_broker_result")
        self.assertEqual(state["state"], "submitted")


class TransitionTableEnforcementTests(unittest.TestCase):
    def test_confirmation_before_approval_is_invalid(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(
            state, event("confirmation", T_CONFIRM, decision="approve"), broker_config=BROKER
        )
        self.assertEqual(transition["status"], "rejected")
        self.assertEqual(transition["reason"], "invalid_transition")
        self.assertEqual(state["state"], "draft")

    def test_routing_before_confirmation_is_invalid(self):
        state, _ = state_after(approved_events())
        state, transition = apply_event(
            state, event("routing", T_ROUTE, status="sent"), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_transition")
        self.assertEqual(state["state"], "approved")

    def test_fill_before_accepted_is_invalid(self):
        state, _ = state_after(submitted_events())
        state, transition = apply_event(
            state, event("fill", T_FILL1, fill_id="f1", lots=0.02, price=1.085), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_transition")
        self.assertEqual(state["state"], "submitted")

    def test_cancel_from_submitted_is_invalid(self):
        state, _ = state_after(submitted_events())
        state, transition = apply_event(state, event("cancel", T_ACK, reason="changed mind"), broker_config=BROKER)
        self.assertEqual(transition["reason"], "invalid_transition")
        self.assertEqual(state["state"], "submitted")

    def test_cancel_from_accepted_is_allowed(self):
        state, _ = state_after(accepted_events())
        state, transition = apply_event(state, event("cancel", T_ACK, reason="changed mind"), broker_config=BROKER)
        self.assertEqual(transition["status"], "applied")
        self.assertEqual(state["state"], "cancelled")

    def test_terminal_state_rejects_everything(self):
        state, _ = state_after(
            [plan_event(), event("pretrade_verdict", T_PRETRADE, verdict="rejected")]
        )
        before = state["state"]
        for item in (
            event("pretrade_verdict", T_CONFIRM, verdict="approved"),
            event("confirmation", T_CONFIRM, decision="approve"),
            event("routing", T_ROUTE, status="sent"),
        ):
            state, transition = apply_event(state, item, broker_config=BROKER)
            self.assertEqual(transition["status"], "rejected")
            self.assertEqual(transition["reason"], "invalid_transition")
            self.assertEqual(state["state"], before)

    def test_rejected_event_does_not_corrupt_state(self):
        state, _ = state_after(approved_events())
        snapshot = json.dumps(state["order"], sort_keys=True)
        order_state = state["state"]
        state, transition = apply_event(
            state, event("routing", T_ROUTE, status="sent"), broker_config=BROKER
        )
        self.assertEqual(state["state"], order_state)
        self.assertEqual(json.dumps(state["order"], sort_keys=True), snapshot)
        self.assertEqual(state["history"][-1]["status"], "rejected")
        self.assertEqual(state["history"][-1]["reason"], "invalid_transition")

    def test_exit_before_trade_open_invalid(self):
        state, _ = state_after(accepted_events())
        state, transition = apply_event(
            state, event("exit", T_EXIT1, lots=0.01, price=1.086), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_transition")
        self.assertEqual(state["state"], "accepted")


class FillAndTradeOpenTests(unittest.TestCase):
    def test_full_fill_opens_trade(self):
        state, transitions = state_after(
            accepted_events() + [event("fill", T_FILL1, fill_id="f1", lots=0.02, price=1.085)]
        )
        self.assertEqual(state["state"], "open")
        self.assertEqual(state["trade_id"], trade_id_for(ORDER_ID))
        self.assertEqual(state["trade"]["entry_price"], 1.085)
        self.assertEqual(state["trade"]["lots"], 0.02)
        self.assertEqual(state["trade"]["opened_at"], T_FILL1)
        applied = [(t["from"], t["to"]) for t in flatten_transitions(transitions) if t["status"] == "applied"]
        self.assertEqual(applied[-2:], [("accepted", "filled"), ("filled", "open")])

    def test_partial_then_full_fill_weighted_average(self):
        state, transitions = state_after(
            accepted_events()
            + [
                event("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.0850),
                event("fill", T_FILL2, fill_id="f2", lots=0.01, price=1.0860),
            ]
        )
        self.assertEqual(state["state"], "open")
        self.assertEqual(state["order"]["avg_fill_price"], 1.0855)
        flat = flatten_transitions(transitions)
        self.assertEqual(flat[-3]["to"], "partially_filled")
        self.assertEqual(flat[-2]["to"], "filled")
        self.assertEqual(flat[-1]["to"], "open")
        self.assertEqual(len(state["order"]["fills"]), 2)
        self.assertEqual(state["trade"]["entry_price"], 1.0855)

    def test_partial_fill_stays_partially_filled(self):
        state, _ = state_after(
            accepted_events() + [event("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.085)]
        )
        self.assertEqual(state["state"], "partially_filled")
        self.assertIsNone(state["trade"])
        self.assertIsNone(state["trade_id"])
        self.assertEqual(state["order"]["fills_total_lots"], 0.01)

    def test_duplicate_fill_id_ignored(self):
        events = accepted_events() + [event("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.085)]
        state, _ = state_after(events)
        state, transition = apply_event(
            state,
            event("fill", "2026-12-29T10:03:11Z", fill_id="f1", lots=0.01, price=1.085),
            broker_config=BROKER,
        )
        self.assertEqual(transition["status"], "duplicate")
        self.assertEqual(transition["reason"], "duplicate_fill")
        self.assertEqual(state["order"]["fills_total_lots"], 0.01)
        self.assertEqual(state["state"], "partially_filled")

    def test_duplicate_event_id_ignored(self):
        events = accepted_events() + [
            event("fill", T_FILL1, event_id="evt-fill-1", fill_id="f1", lots=0.01, price=1.085)
        ]
        state, _ = state_after(events)
        before = state["state"]
        state, transition = apply_event(state, events[-1], broker_config=BROKER)
        self.assertEqual(transition["status"], "duplicate")
        self.assertEqual(transition["reason"], "duplicate_event")
        self.assertEqual(state["state"], before)
        self.assertEqual(state["order"]["fills_total_lots"], 0.01)

    def test_overfill_rejected(self):
        state, _ = state_after(accepted_events())
        state, transition = apply_event(
            state, event("fill", T_FILL1, fill_id="f1", lots=0.03, price=1.085), broker_config=BROKER
        )
        self.assertEqual(transition["status"], "rejected")
        self.assertEqual(transition["reason"], "overfill")
        self.assertEqual(state["state"], "accepted")
        self.assertEqual(state["order"]["fills"], [])

    def test_invalid_fill_values_rejected(self):
        state, _ = state_after(accepted_events())
        for fields in ({"lots": 0, "price": 1.085}, {"lots": 0.01, "price": -1}, {"lots": None, "price": 1.085}):
            state, transition = apply_event(
                state, event("fill", T_FILL1, fill_id="f1", **fields), broker_config=BROKER
            )
            self.assertEqual(transition["reason"], "invalid_fill")

    def test_out_of_order_event_rejected(self):
        state, _ = state_after(accepted_events())
        state, transition = apply_event(
            state,
            event("fill", "2026-12-29T09:00:00Z", fill_id="f1", lots=0.02, price=1.085),
            broker_config=BROKER,
        )
        self.assertEqual(transition["reason"], "out_of_order")
        self.assertEqual(state["state"], "accepted")

    def test_missing_ts_and_unknown_type_rejected(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(state, {"type": "pretrade_verdict", "order_id": ORDER_ID}, broker_config=BROKER)
        self.assertEqual(transition["reason"], "invalid_ts")
        state, transition = apply_event(
            state, event("teleport", T_PRETRADE), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "unknown_event_type")
        self.assertEqual(state["state"], "draft")

    def test_trade_record_validates(self):
        state, _ = state_after(open_trade_events())
        record = trade_record(state, broker_config=BROKER)
        self.assertEqual(record["trade_id"], trade_id_for(ORDER_ID))
        self.assertEqual(record["order_id"], ORDER_ID)
        self.assertEqual(record["direction"], "long")
        self.assertEqual(record["state"], "open")
        self.assertEqual(record["entry"]["price"], 1.0850)
        self.assertEqual(record["entry"]["lots"], 0.02)
        self.assertEqual(record["entry"]["fills"], 1)
        self.assertEqual(record["stop"], {"price": 1.0745})
        self.assertEqual(record["mode"], "paper")
        self.assertIsNone(record["closed_at"])
        validate(stamp(record, TRADE_RECORD))

    def test_trade_record_none_before_open(self):
        state, _ = state_after(accepted_events())
        self.assertIsNone(trade_record(state, broker_config=BROKER))


class TradeCloseAndPnlTests(unittest.TestCase):
    def test_partial_then_full_close_long_pnl(self):
        events = open_trade_events(lots=0.02, entry={"price": 1.0850}, stop={"price": 1.0745}) + [
            event("exit", T_EXIT1, exit_id="x1", lots=0.01, price=1.0870),
            event("exit", T_EXIT2, exit_id="x2", lots=0.01, price=1.0858),
        ]
        state, transitions = state_after(events)
        self.assertEqual(state["state"], "closed")
        self.assertEqual(state["trade"]["remaining_lots"], 0.0)
        self.assertEqual(state["trade"]["closed_lots"], 0.02)
        self.assertEqual(state["trade"]["exit_price"], 1.0864)
        self.assertEqual(state["trade"]["closed_at"], T_EXIT2)
        record = trade_record(state, broker_config=BROKER)
        self.assertEqual(record["pnl"]["gross"], 2.8)
        self.assertEqual(record["pnl"]["contract_size"], 100000.0)
        self.assertIsNone(record["pnl"]["net"])
        self.assertFalse(record["pnl"]["equity_available"])
        self.assertIsNone(record["pnl"]["pct_equity"])
        self.assertAlmostEqual(record["pnl"]["pct_notional"], 2.8 / (1.0850 * 0.02 * 100000) * 100, places=4)
        validate(stamp(record, TRADE_RECORD))
        applied = [(t["from"], t["to"]) for t in transitions if t["status"] == "applied"]
        self.assertIn(("open", "partially_closed"), applied)
        self.assertIn(("partially_closed", "closed"), applied)

    def test_short_pnl_sign(self):
        events = open_trade_events(
            lots=0.01, side="short", entry={"price": 1.0850}, stop={"price": 1.0950}
        ) + [event("exit", T_EXIT1, exit_id="x1", lots=0.01, price=1.0800)]
        state, _ = state_after(events)
        record = trade_record(state, broker_config=BROKER)
        self.assertEqual(record["pnl"]["gross"], 5.0)
        self.assertGreater(record["pnl"]["gross"], 0)

    def test_gold_contract_size_100(self):
        events = open_trade_events(
            lots=0.1,
            instrument="XAUUSD",
            price=2650.0,
            stop={"price": 2600.0},
            expiry={"date": "2026-12-31"},
        ) + [event("exit", T_EXIT1, exit_id="x1", lots=0.1, price=2660.0)]
        state, _ = state_after(events)
        record = trade_record(state, broker_config=BROKER)
        self.assertEqual(record["pnl"]["gross"], 100.0)
        self.assertEqual(record["pnl"]["contract_size"], 100.0)

    def test_fees_reported_are_net_of_gross(self):
        events = approved_events(lots=0.02) + [
            event("confirmation", T_CONFIRM, decision="approve"),
            event("routing", T_ROUTE, status="simulated"),
            event("broker_response", T_ACK, result="accepted"),
            event("fill", T_FILL1, fill_id="f1", lots=0.02, price=1.0850, commission=0.1, swap=0.0),
            event("exit", T_EXIT1, exit_id="x1", lots=0.02, price=1.0870, commission=0.1, swap=0.0),
        ]
        state, _ = state_after(events)
        record = trade_record(state, broker_config=BROKER)
        self.assertTrue(record["fees"]["available"])
        self.assertEqual(record["fees"]["commission"], 0.2)
        self.assertEqual(record["fees"]["swap"], 0.0)
        self.assertEqual(record["pnl"]["gross"], 4.0)
        self.assertEqual(record["pnl"]["net"], 3.8)

    def test_missing_commission_stays_unavailable(self):
        events = open_trade_events(lots=0.02) + [
            event("exit", T_EXIT1, exit_id="x1", lots=0.02, price=1.0870)
        ]
        state, _ = state_after(events)
        record = trade_record(state, broker_config=BROKER)
        self.assertFalse(record["fees"]["available"])
        self.assertIsNone(record["fees"]["commission"])
        self.assertIsNone(record["fees"]["total"])
        self.assertIsNone(record["pnl"]["net"])
        self.assertEqual(record["pnl"]["gross"], 4.0)

    def test_exit_overfill_rejected(self):
        state, _ = state_after(open_trade_events(lots=0.02))
        state, transition = apply_event(
            state, event("exit", T_EXIT1, exit_id="x1", lots=0.03, price=1.086), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "overfill_exit")
        self.assertEqual(state["state"], "open")

    def test_exit_invalid_lots_rejected(self):
        state, _ = state_after(open_trade_events(lots=0.02))
        state, transition = apply_event(
            state, event("exit", T_EXIT1, exit_id="x1", lots=0, price=1.086), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_exit_lots")

    def test_close_request_then_exit_closes(self):
        events = open_trade_events(lots=0.02) + [
            event("close_request", "2026-12-29T10:30:00Z", reason="signal"),
            event("exit", T_EXIT1, exit_id="x1", lots=0.02, price=1.0860),
        ]
        state, transitions = state_after(events)
        self.assertEqual(state["state"], "closed")
        applied = [(t["from"], t["to"]) for t in transitions if t["status"] == "applied"]
        self.assertIn(("open", "closing"), applied)
        self.assertIn(("closing", "closed"), applied)

    def test_close_request_from_draft_invalid(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(
            state, event("close_request", T_CONFIRM, reason="x"), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "invalid_transition")

    def test_stop_hit_long_stopped_out(self):
        state, _ = state_after(open_trade_events(lots=0.02, stop={"price": 1.0745}))
        state, transition = apply_event(
            state, event("stop_hit", T_EXIT1, price=1.0740), broker_config=BROKER
        )
        self.assertEqual(transition["status"], "applied")
        self.assertEqual(state["state"], "stopped_out")
        self.assertEqual(state["trade"]["exit_reason"], "stop")
        self.assertEqual(state["trade"]["closed_lots"], 0.02)
        self.assertLess(trade_record(state, broker_config=BROKER)["pnl"]["gross"], 0)

    def test_stop_hit_not_through_stop_is_rejected(self):
        state, _ = state_after(open_trade_events(lots=0.02, stop={"price": 1.0745}))
        state, transition = apply_event(
            state, event("stop_hit", T_EXIT1, price=1.0800), broker_config=BROKER
        )
        self.assertEqual(transition["reason"], "stop_not_hit")
        self.assertEqual(state["state"], "open")

    def test_stop_hit_short_stopped_out(self):
        state, _ = state_after(
            open_trade_events(lots=0.01, side="short", entry={"price": 1.0850}, stop={"price": 1.0950})
        )
        state, transition = apply_event(
            state, event("stop_hit", T_EXIT1, price=1.0955), broker_config=BROKER
        )
        self.assertEqual(state["state"], "stopped_out")

    def test_expire_order_flow_states(self):
        state, _ = state_after(submitted_events())
        state, transition = apply_event(state, event("expire", T_ACK, reason="timeout"), broker_config=BROKER)
        self.assertEqual(state["state"], "expired")
        state, _ = state_after(accepted_events())
        state, transition = apply_event(state, event("expire", T_ACK, reason="timeout"), broker_config=BROKER)
        self.assertEqual(state["state"], "expired")

    def test_expire_trade_expired(self):
        state, _ = state_after(open_trade_events(lots=0.02) + [event("expire", T_EXIT1, price=1.0840)])
        self.assertEqual(state["state"], "expired")
        self.assertEqual(state["trade"]["exit_reason"], "expiry")
        record = trade_record(state, broker_config=BROKER)
        self.assertEqual(record["pnl"]["gross"], -2.0)

    def test_expire_trade_without_price_pnl_unavailable(self):
        state, _ = state_after(open_trade_events(lots=0.02) + [event("expire", T_EXIT1)])
        self.assertEqual(state["state"], "expired")
        record = trade_record(state, broker_config=BROKER)
        self.assertIsNone(record["pnl"]["gross"])
        self.assertEqual(record["pnl"]["unavailable_reason"], "exit price unavailable")

    def test_duplicate_exit_id_ignored(self):
        events = open_trade_events(lots=0.02) + [
            event("exit", T_EXIT1, exit_id="x1", lots=0.01, price=1.087)
        ]
        state, _ = state_after(events)
        state, transition = apply_event(
            state,
            event("exit", "2026-12-29T11:05:00Z", exit_id="x1", lots=0.01, price=1.087),
            broker_config=BROKER,
        )
        self.assertEqual(transition["status"], "duplicate")
        self.assertEqual(transition["reason"], "duplicate_exit")
        self.assertEqual(state["trade"]["closed_lots"], 0.01)

    def test_no_broker_config_contract_size_unavailable(self):
        events = approved_events(lots=0.02) + [
            event("confirmation", T_CONFIRM, decision="approve"),
            event("routing", T_ROUTE, status="simulated"),
            event("broker_response", T_ACK, result="accepted"),
            event("fill", T_FILL1, fill_id="f1", lots=0.02, price=1.085),
            event("exit", T_EXIT1, exit_id="x1", lots=0.02, price=1.087),
        ]
        state, _ = state_after(events, broker=None)
        record = trade_record(state, broker_config=None)
        self.assertIsNone(record["pnl"]["gross"])
        self.assertIn("contract size", record["pnl"]["unavailable_reason"])


class IdempotencyReplayTests(unittest.TestCase):
    def test_replaying_the_stream_changes_nothing(self):
        events = open_trade_events(lots=0.02) + [
            event("exit", T_EXIT1, exit_id="x1", lots=0.02, price=1.0870)
        ]
        state, _ = state_after(events)
        snapshot = {
            k: state[k]
            for k in ("state", "previous_state", "as_of", "trade_id", "trade", "order", "events")
        }
        for item in events:
            state, transition = apply_event(state, item, broker_config=BROKER)
            self.assertEqual(transition["status"], "duplicate")
        after = {k: state[k] for k in snapshot}
        self.assertEqual(after, snapshot)

    def test_apply_events_equals_sequential(self):
        events = sort_events(open_trade_events(lots=0.02))
        state, transitions = apply_events(None, events, broker_config=BROKER)
        self.assertEqual(state["state"], "open")
        self.assertEqual(len(transitions), len(events))
        self.assertTrue(all(t["status"] == "applied" for t in transitions))

    def test_event_id_is_deterministic(self):
        first, _ = normalise_event(event("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.085))
        second, _ = normalise_event(event("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.085))
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertTrue(first["event_id"].startswith("ev-"))
        other, _ = normalise_event(event("fill", T_FILL1, fill_id="f2", lots=0.01, price=1.085))
        self.assertNotEqual(first["event_id"], other["event_id"])

    def test_explicit_event_id_kept(self):
        norm, err = normalise_event(event("fill", T_FILL1, event_id="evt-123", fill_id="f1"))
        self.assertIsNone(err)
        self.assertEqual(norm["event_id"], "evt-123")

    def test_sort_events_orders_by_ts_then_priority(self):
        items = [
            event("fill", T_FILL1),
            event("order_planned", T_PLAN),
            event("pretrade_verdict", T_PRETRADE),
        ]
        ordered = sort_events(items)
        self.assertEqual([row["type"] for row in ordered], ["order_planned", "pretrade_verdict", "fill"])

    def test_normalise_rejects_bad_envelopes(self):
        self.assertEqual(normalise_event("x")[1], "event_not_object")
        self.assertEqual(normalise_event({"type": "nope", "ts": T_PLAN, "order_id": ORDER_ID})[1], "unknown_event_type")
        self.assertEqual(normalise_event({"type": "fill", "ts": "not-a-ts", "order_id": ORDER_ID})[1], "invalid_ts")
        self.assertEqual(normalise_event({"type": "fill", "ts": T_PLAN})[1], "missing_order_id")
        self.assertEqual(
            normalise_event({"type": "fill", "ts": T_PLAN, "order_id": ORDER_ID, "mode": "turbo"})[1],
            "invalid_mode",
        )

    def test_normalise_bare_date_uses_end_of_day(self):
        norm, err = normalise_event({"type": "order_planned", "ts": "2026-12-29", "order_id": ORDER_ID})
        self.assertIsNone(err)
        self.assertEqual(norm["ts"], "2026-12-29T23:59:59Z")


class TradeManagementTests(unittest.TestCase):
    def test_stop_hit_long(self):
        self.assertTrue(stop_hit("long", 1.0745, 1.0745))
        self.assertTrue(stop_hit("long", 1.0745, 1.0700))
        self.assertFalse(stop_hit("long", 1.0745, 1.0800))
        self.assertIsNone(stop_hit("long", None, 1.08))

    def test_stop_hit_short(self):
        self.assertTrue(stop_hit("short", 1.0950, 1.0950))
        self.assertTrue(stop_hit("short", 1.0950, 1.1000))
        self.assertFalse(stop_hit("short", 1.0950, 1.0900))

    def test_expiry_reached(self):
        self.assertTrue(expiry_reached({"date": "2026-12-31"}, "2026-12-31"))
        self.assertTrue(expiry_reached({"date": "2026-12-31"}, "2027-01-02"))
        self.assertFalse(expiry_reached({"date": "2026-12-31"}, "2026-12-30"))
        self.assertIsNone(expiry_reached(None, "2026-12-30"))
        self.assertIsNone(expiry_reached({"date": "2026-12-31"}, None))

    def test_invalidation_reached(self):
        self.assertTrue(invalidation_reached("long", 1.0850, {"return_pct": -1.0}, 1.0740))
        self.assertFalse(invalidation_reached("long", 1.0850, {"return_pct": -1.0}, 1.0800))
        self.assertTrue(invalidation_reached("short", 1.0850, {"return_pct": -1.0}, 1.0960))
        self.assertIsNone(invalidation_reached("long", 1.0850, {}, 1.0740))

    def test_management_status_actions(self):
        state, _ = state_after(open_trade_events(lots=0.02, stop={"price": 1.0745}))
        status = management_status(state, price=1.0800, as_of="2026-12-29")
        self.assertTrue(status["available"])
        self.assertFalse(status["stop_hit"])
        self.assertFalse(status["expiry_reached"])
        self.assertEqual(status["action"], "hold")
        status = management_status(state, price=1.0700, as_of="2026-12-29")
        self.assertTrue(status["stop_hit"])
        self.assertEqual(status["action"], "stop_out")
        status = management_status(state, price=1.0800, as_of="2027-01-01")
        self.assertTrue(status["expiry_reached"])
        self.assertEqual(status["action"], "expire")

    def test_management_status_without_trade(self):
        state, _ = state_after([plan_event()])
        status = management_status(state, price=1.08, as_of="2026-12-29")
        self.assertFalse(status["available"])
        self.assertIsNone(status["action"])


class AuditHookTests(unittest.TestCase):
    def test_audit_events_only_for_applied_transitions(self):
        events = open_trade_events(lots=0.02) + [
            event("routing", T_ROUTE, status="sent"),
        ]
        state, transitions = state_after(events)
        applied = [t for t in flatten_transitions(transitions) if t["status"] == "applied"]
        audit = audit_events(transitions)
        self.assertEqual(len(audit), len(applied))
        self.assertEqual(len(audit), 7)
        for row in audit:
            self.assertEqual(row["type"], "lifecycle_transition")
            self.assertEqual(row["actor"], "service:trade_lifecycle")
            self.assertEqual(row["order_id"], ORDER_ID)
            self.assertIn(row["mode"], ("paper", "micro_live", "live"))
            self.assertTrue(row["event_id"].startswith("life-"))
            self.assertIn("from", row["payload"])
            self.assertIn("to", row["payload"])

    def test_audit_event_id_is_deterministic(self):
        events = open_trade_events(lots=0.02)
        _, transitions = state_after(events)
        first = audit_events(transitions)
        second = audit_events(transitions)
        self.assertEqual([r["event_id"] for r in first], [r["event_id"] for r in second])

    def test_rejected_transition_has_no_audit_event(self):
        state, _ = state_after([plan_event()])
        state, transition = apply_event(
            state, event("confirmation", T_CONFIRM, decision="approve"), broker_config=BROKER
        )
        self.assertEqual(transition["status"], "rejected")
        self.assertEqual(audit_events([transition]), [])


class AdapterTests(unittest.TestCase):
    def test_order_plan_adapter(self):
        plan = {
            "order_id": "ord-abc",
            "intent_ref": "EURUSD|1w|S_1w|long|2026-12-24",
            "instrument": "EURUSD",
            "broker_symbol": "EURUSDm",
            "as_of": "2026-12-24",
            "status": "planned",
            "side": "long",
            "order_type": "market",
            "lots": 0.05,
            "entry": {"price": 1.0850},
            "stop": {"price": 1.0745},
            "take_profit": None,
            "expiry": {"date": "2026-12-31"},
            "digest": "abc",
        }
        ev = event_from_order_plan(plan)
        self.assertEqual(ev["type"], "order_planned")
        self.assertEqual(ev["order_id"], "ord-abc")
        self.assertEqual(ev["side"], "long")
        self.assertEqual(ev["lots"], 0.05)
        self.assertEqual(ev["broker_symbol"], "EURUSDm")
        self.assertIsNone(event_from_order_plan(dict(plan, status="no_intents")))

    def test_pretrade_adapter(self):
        record = {
            "order_id": "ord-abc",
            "status": "evaluated",
            "verdict": "resized",
            "approved_lots": 0.01,
            "evaluated_at": "2026-12-24T12:00:00Z",
            "as_of": "2026-12-24",
        }
        ev = event_from_pretrade(record)
        self.assertEqual(ev["type"], "pretrade_verdict")
        self.assertEqual(ev["verdict"], "resized")
        self.assertEqual(ev["approved_lots"], 0.01)
        self.assertIsNone(event_from_pretrade({"status": "no_intents", "order_id": "ord-abc"}))

    def test_confirmation_routing_fill_adapters(self):
        cf = event_from_confirmation(
            {"order_id": "ord-abc", "decision": "approve", "confirmed_by": "human:owner", "confirmed_at": T_CONFIRM}
        )
        self.assertEqual(cf["type"], "confirmation")
        self.assertEqual(cf["decision"], "approve")
        rt = event_from_routing({"order_id": "ord-abc", "status": "simulated", "as_of": "2026-12-24"})
        self.assertEqual(rt["type"], "routing")
        self.assertEqual(rt["status"], "simulated")
        fl = event_from_fill(
            {"fill_id": "f1", "order_id": "ord-abc", "lots": 0.01, "price": 1.085, "deal_time": T_FILL1}
        )
        self.assertEqual(fl["type"], "fill")
        self.assertEqual(fl["fill_id"], "f1")
        self.assertIsNone(event_from_fill({"order_id": "ord-abc"}))


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertEqual(TRADE_LIFECYCLE, "apex.trade.lifecycle/v1")
        self.assertEqual(TRADE_RECORD, "apex.trade.record/v1")
        self.assertIn(TRADE_LIFECYCLE, SCHEMAS)
        self.assertIn(TRADE_RECORD, SCHEMAS)
        self.assertEqual(
            set(NULLABLE_BY_SCHEMA[TRADE_LIFECYCLE]), {"trade_id", "previous_state", "trade"}
        )

    def test_state_record_validates(self):
        state, _ = state_after([plan_event()])
        validate(stamp(state, TRADE_LIFECYCLE))

    def test_validate_rejects_missing_key(self):
        state, _ = state_after([plan_event()])
        broken = dict(state)
        broken.pop("history")
        with self.assertRaises(ValueError):
            validate(stamp(broken, TRADE_LIFECYCLE))


class RunToolTests(unittest.TestCase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(APEX / "_tools" / "run_trade_lifecycle.py"), *args],
            cwd=str(APEX),
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_real_capture_no_orders(self):
        proc = self._run("--date", "2026-12-29")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("no orders on disk", proc.stdout)
        self.assertIn("EURUSD: decision no_trade | intents 0", proc.stdout)
        self.assertIn("XAUUSD: decision no_trade | intents 0", proc.stdout)
        self.assertIn("states written 0", proc.stdout)
        state_dir = APEX / "08_risk_execution" / "06_trade_lifecycle" / "state"
        trades_dir = APEX / "08_risk_execution" / "06_trade_lifecycle" / "trades"
        if state_dir.exists():
            self.assertEqual(list(state_dir.glob("*.json")), [])
        if trades_dir.exists():
            self.assertEqual(list(trades_dir.glob("*.json")), [])

    def _feed(self, folder, items):
        path = Path(folder) / "feed.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in items) + "\n", encoding="utf-8")
        return path

    def _full_feed(self):
        return open_trade_events(lots=0.02) + [
            event("exit", T_EXIT1, exit_id="x1", lots=0.02, price=1.0870)
        ]

    def test_feed_runs_end_to_end_and_writes_valid_records(self):
        from audit_ledger import verify_ledger

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            feed = self._feed(tmp, self._full_feed())
            state_dir = tmp / "state"
            trades_dir = tmp / "trades"
            audit_dir = tmp / "audit"
            proc = self._run(
                "--date", "2026-12-29",
                "--events", str(feed),
                "--state-dir", str(state_dir),
                "--trades-dir", str(trades_dir),
                "--audit-dir", str(audit_dir),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            state_path = state_dir / f"{ORDER_ID}.json"
            self.assertTrue(state_path.exists())
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["schema"], TRADE_LIFECYCLE)
            self.assertEqual(state["state"], "closed")
            validate(state)
            trade_path = trades_dir / f"{trade_id_for(ORDER_ID)}.json"
            self.assertTrue(trade_path.exists())
            trade = json.loads(trade_path.read_text(encoding="utf-8"))
            self.assertEqual(trade["schema"], TRADE_RECORD)
            self.assertEqual(trade["state"], "closed")
            self.assertEqual(trade["pnl"]["gross"], 4.0)
            validate(trade)
            report = verify_ledger(audit_dir)
            self.assertTrue(report["ok"], report["problems"])
            self.assertEqual(report["types"], {"lifecycle_transition": 8})
            self.assertEqual(report["actor_kinds"], {"service": 8})

    def test_feed_replay_is_idempotent(self):
        from audit_ledger import read_events

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            feed = self._feed(tmp, self._full_feed())
            args = [
                "--date", "2026-12-29",
                "--events", str(feed),
                "--state-dir", str(tmp / "state"),
                "--trades-dir", str(tmp / "trades"),
                "--audit-dir", str(tmp / "audit"),
            ]
            first = self._run(*args)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            ledger_before = len(read_events(tmp / "audit"))
            second = self._run(*args)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(len(read_events(tmp / "audit")), ledger_before)
            state = json.loads((tmp / "state" / f"{ORDER_ID}.json").read_text(encoding="utf-8"))
            self.assertEqual(state["state"], "closed")

    def test_invalid_transition_is_rejected_and_state_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            feed = self._feed(
                tmp,
                [plan_event(), event("confirmation", T_CONFIRM, decision="approve")],
            )
            proc = self._run(
                "--date", "2026-12-29",
                "--events", str(feed),
                "--state-dir", str(tmp / "state"),
                "--trades-dir", str(tmp / "trades"),
                "--audit-dir", str(tmp / "audit"),
                "--no-audit",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("rejected confirmation (invalid_transition)", proc.stdout)
            state = json.loads((tmp / "state" / f"{ORDER_ID}.json").read_text(encoding="utf-8"))
            self.assertEqual(state["state"], "draft")

    def test_broken_ledger_blocks_state_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            audit_dir = tmp / "audit"
            audit_dir.mkdir()
            (audit_dir / "2026-12.jsonl").write_text("{not json}\n", encoding="utf-8")
            feed = self._feed(tmp, self._full_feed())
            proc = self._run(
                "--date", "2026-12-29",
                "--events", str(feed),
                "--state-dir", str(tmp / "state"),
                "--trades-dir", str(tmp / "trades"),
                "--audit-dir", str(audit_dir),
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("fail-closed", proc.stdout)
            self.assertFalse((tmp / "state" / f"{ORDER_ID}.json").exists())

    def test_missing_feed_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            proc = self._run(
                "--date", "2026-12-29",
                "--events", str(tmp / "nope.jsonl"),
                "--state-dir", str(tmp / "state"),
                "--trades-dir", str(tmp / "trades"),
                "--audit-dir", str(tmp / "audit"),
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("fail-closed", proc.stdout)

    def test_corrupt_state_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            state_dir = tmp / "state"
            state_dir.mkdir()
            (state_dir / f"{ORDER_ID}.json").write_text(json.dumps({"order_id": ORDER_ID}), encoding="utf-8")
            feed = self._feed(tmp, self._full_feed())
            proc = self._run(
                "--date", "2026-12-29",
                "--events", str(feed),
                "--state-dir", str(state_dir),
                "--trades-dir", str(tmp / "trades"),
                "--audit-dir", str(tmp / "audit"),
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("fail-closed", proc.stdout)

    def test_no_audit_flag_writes_no_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            feed = self._feed(tmp, self._full_feed())
            proc = self._run(
                "--date", "2026-12-29",
                "--events", str(feed),
                "--state-dir", str(tmp / "state"),
                "--trades-dir", str(tmp / "trades"),
                "--audit-dir", str(tmp / "audit"),
                "--no-audit",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse((tmp / "audit").exists())


if __name__ == "__main__":
    unittest.main()
