"""Tests for 08_risk_execution/03_order_construction.

Sab se ahem baatein:

    * pure Python, deterministic, zero LLM
    * broker symbol from broker config (canonical EURUSD never reaches the broker)
    * lots from approved sizing: explicit lots else notional/(contract*entry), floored to
      volume_step; below volume_min -> lot_below_min; above volume_max -> capped
    * stop price from stop_bps on the protective side, rounded to broker digits
    * no quote -> price_unavailable (price never invented)
    * deterministic order_id: same intent -> same id, retry is not a new order
    * expiry skips weekends; holiday calendar not loaded is flagged
    * today's 07.10 captures have intents: [] -> status no_intents, no plan written
    * records validate against apex.order.plan/v1
"""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "01_integrity" / "08_trading_calendar"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "03_order_construction"))

from records import ORDER_PLAN, stamp, validate  # noqa: E402
from order_construction import (  # noqa: E402
    OrderConstructionPolicy,
    OrderConstructionSpec,
    broker_spec,
    compute_lots,
    compute_stop,
    construct_order,
    expiry_date_for,
    intent_ref,
    order_id_for,
    order_plans,
    quote_price,
)

DAY = "2026-12-24"
AT = "2026-12-24T12:00:00Z"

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
            "spread_points_observed": 6,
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
            "spread_points_observed": 200,
        },
    },
}

QUOTE_EUR = {"bid": 1.0850, "ask": 1.0851, "time": "2026-12-24T11:59:30Z"}
QUOTE_XAU = {"bid": 2650.0, "ask": 2650.5, "time": "2026-12-24T11:59:30Z"}


def intent(**overrides):
    base = {
        "instrument": "EURUSD",
        "horizon": "1w",
        "days": 5,
        "action": "propose",
        "direction": "long",
        "strategy_id": "S_1w",
        "size": {
            "unit": "quote_currency",
            "notional": 5800.0,
            "risk_pct": 0.5,
            "notional_pct": 5.0,
            "lots": None,
            "lots_available": False,
        },
        "invalidation": {"return_pct": -1.0, "stop_bps": 100.0, "basis": "sizing stop"},
        "expiry": {"days": 5, "rule": "hold to horizon end"},
        "entry": {"type": "next_bar_close", "note": "Layer 08 selects price"},
    }
    base.update(overrides)
    return base


def decision(intents=None, **overrides):
    base = {
        "instrument": "EURUSD",
        "as_of": DAY,
        "available": True,
        "decision": "propose" if intents else "no_trade",
        "intents": intents or [],
    }
    base.update(overrides)
    return base


class TestBrokerSpec(unittest.TestCase):
    def test_broker_symbol_and_limits(self):
        spec, reason = broker_spec("EURUSD", BROKER)
        self.assertIsNone(reason)
        self.assertEqual(spec["broker_symbol"], "EURUSDm")
        self.assertEqual(spec["digits"], 5)
        self.assertEqual(spec["contract_size"], 100000.0)
        self.assertEqual(spec["volume_min"], 0.01)
        self.assertEqual(spec["volume_step"], 0.01)
        self.assertEqual(spec["volume_max"], 200.0)

    def test_missing_config_is_fail_closed(self):
        spec, reason = broker_spec("EURUSD", None)
        self.assertIsNone(spec)
        self.assertEqual(reason, "broker_config_unavailable")

    def test_missing_symbol(self):
        spec, reason = broker_spec("GBPUSD", BROKER)
        self.assertIsNone(spec)
        self.assertEqual(reason, "broker_symbol_missing")

    def test_invalid_spec(self):
        broken = json.loads(json.dumps(BROKER))
        broken["symbols"]["EURUSD"]["volume_step"] = "0"
        spec, reason = broker_spec("EURUSD", broken)
        self.assertIsNone(spec)
        self.assertEqual(reason, "broker_spec_invalid")


class TestQuote(unittest.TestCase):
    def test_long_takes_ask_short_takes_bid(self):
        price, ctx, reason = quote_price(QUOTE_EUR, "long")
        self.assertIsNone(reason)
        self.assertEqual(price, 1.0851)
        self.assertEqual(ctx["side_taken"], "ask")
        price, ctx, reason = quote_price(QUOTE_EUR, "short")
        self.assertIsNone(reason)
        self.assertEqual(price, 1.0850)
        self.assertEqual(ctx["side_taken"], "bid")

    def test_missing_quote(self):
        price, ctx, reason = quote_price(None, "long")
        self.assertIsNone(price)
        self.assertEqual(reason, "quote_unavailable")

    def test_inverted_quote_rejected(self):
        price, ctx, reason = quote_price({"bid": 1.09, "ask": 1.08}, "long")
        self.assertIsNone(price)
        self.assertEqual(reason, "quote_invalid")

    def test_stale_quote_rejected(self):
        stale = {"bid": 1.0850, "ask": 1.0851, "time": "2026-12-24T11:00:00Z"}
        from datetime import datetime, timezone

        moment = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        price, ctx, reason = quote_price(stale, "long", moment)
        self.assertIsNone(price)
        self.assertEqual(reason, "quote_stale")


class TestLots(unittest.TestCase):
    def setUp(self):
        self.spec, _ = broker_spec("EURUSD", BROKER)

    def test_notional_conversion_floor_to_step(self):
        lots, basis, raw, reasons = compute_lots(intent(), self.spec, 1.0851, "quote")
        self.assertAlmostEqual(lots, 0.05)
        self.assertAlmostEqual(raw, 5800.0 / (100000.0 * 1.0851))
        self.assertEqual(basis, "notional / (contract_size * entry)")
        self.assertIn("step_rounded", reasons)

    def test_explicit_lots_win(self):
        it = intent(size={"notional": 5800.0, "lots": 0.25})
        lots, basis, raw, reasons = compute_lots(it, self.spec, 1.0851, "quote")
        self.assertAlmostEqual(lots, 0.25)
        self.assertEqual(basis, "intent.size.lots")

    def test_below_min_is_rejected_never_rounded_up(self):
        it = intent(size={"notional": 50.0, "lots": None})
        lots, basis, raw, reasons = compute_lots(it, self.spec, 1.0851, "quote")
        self.assertIn("lot_below_min", reasons)
        self.assertLess(lots, self.spec["volume_min"])

    def test_above_max_is_capped(self):
        it = intent(size={"notional": 0.0, "lots": 500.0})
        lots, basis, raw, reasons = compute_lots(it, self.spec, 1.0851, "quote")
        self.assertAlmostEqual(lots, 200.0)
        self.assertIn("lot_above_max", reasons)

    def test_missing_size_rejected(self):
        lots, basis, raw, reasons = compute_lots({"size": {"notional": 0, "lots": None}}, self.spec, 1.0851, "q")
        self.assertIsNone(lots)
        self.assertIn("lot_missing", reasons)


class TestStop(unittest.TestCase):
    def test_long_stop_below_entry_rounded_to_digits(self):
        stop, reason = compute_stop(1.0851, "long", 100.0, 5)
        self.assertIsNone(reason)
        self.assertEqual(stop, 1.07425)
        self.assertLess(stop, 1.0851)

    def test_short_stop_above_entry_rounded_to_digits(self):
        stop, reason = compute_stop(2650.0, "short", 504.72, 3)
        self.assertIsNone(reason)
        self.assertEqual(stop, 2783.751)
        self.assertGreater(stop, 2650.0)

    def test_missing_stop_bps(self):
        stop, reason = compute_stop(1.0851, "long", None, 5)
        self.assertIsNone(stop)
        self.assertEqual(reason, "stop_unavailable")

    def test_rounding_collapse_rejected(self):
        stop, reason = compute_stop(1.5, "long", 10.0, 2)
        self.assertIsNone(stop)
        self.assertEqual(reason, "stop_rounding_collapse")


class TestExpiry(unittest.TestCase):
    def test_five_business_days(self):
        exp, source = expiry_date_for("2026-12-24", 5)
        self.assertEqual(exp, "2026-12-31")
        self.assertIn("business_days", source)

    def test_friday_plus_one_is_monday(self):
        exp, _ = expiry_date_for("2026-12-25", 1)
        self.assertEqual(exp, "2026-12-28")

    def test_missing_days(self):
        exp, source = expiry_date_for("2026-12-24", None)
        self.assertIsNone(exp)
        self.assertIsNone(source)


class TestConstructOrder(unittest.TestCase):
    def test_planned_long_eurusd(self):
        record = construct_order(
            "EURUSD", DAY, intent(), broker_config=BROKER, quote=QUOTE_EUR, at=AT
        )
        self.assertEqual(record["status"], "planned")
        self.assertEqual(record["side"], "long")
        self.assertEqual(record["broker_symbol"], "EURUSDm")
        self.assertEqual(record["order_type"], "market")
        self.assertEqual(record["lots"], 0.05)
        self.assertEqual(record["entry"]["price"], 1.0851)
        self.assertEqual(record["stop"]["price"], 1.07425)
        self.assertIsNone(record["take_profit"])
        self.assertAlmostEqual(record["notional"], 5425.5, places=2)
        self.assertEqual(record["expiry"]["date"], "2026-12-31")
        self.assertFalse(record["expiry"]["holidays_loaded"])
        self.assertAlmostEqual(record["risk"]["risk_amount"], (1.0851 - 1.07425) * 100000 * 0.05, places=2)
        self.assertFalse(record["risk"]["risk_pct_available"])
        self.assertIsNone(record["risk"]["risk_pct"])
        self.assertEqual(record["reason_codes"], ["step_rounded"])

    def test_planned_short_xauusd_explicit_lots(self):
        it = intent(
            instrument="XAUUSD",
            horizon="1m",
            direction="short",
            strategy_id="S_1m",
            size={"notional": 0.0, "lots": 0.25},
            invalidation={"stop_bps": 504.72},
            expiry={"days": 21},
        )
        record = construct_order(
            "XAUUSD", DAY, it, broker_config=BROKER, quote=QUOTE_XAU, at=AT
        )
        self.assertEqual(record["status"], "planned")
        self.assertEqual(record["broker_symbol"], "XAUUSDm")
        self.assertEqual(record["entry"]["price"], 2650.0)
        self.assertEqual(record["stop"]["price"], 2783.751)
        self.assertEqual(record["lots"], 0.25)
        self.assertAlmostEqual(record["notional"], 66250.0, places=2)
        self.assertEqual(record["expiry"]["date"], "2027-01-22")

    def test_price_unavailable_without_quote(self):
        record = construct_order("EURUSD", DAY, intent(), broker_config=BROKER, quote=None, at=AT)
        self.assertEqual(record["status"], "price_unavailable")
        self.assertIn("quote_unavailable", record["reason_codes"])
        self.assertIsNone(record["entry"])
        self.assertIsNone(record["stop"])
        self.assertIsNone(record["lots"])

    def test_broker_config_unavailable(self):
        record = construct_order("EURUSD", DAY, intent(), broker_config=None, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "broker_config_unavailable")
        self.assertIn("broker_config_unavailable", record["reason_codes"])

    def test_lot_below_min(self):
        it = intent(size={"notional": 50.0, "lots": None})
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "lot_below_min")
        self.assertIn("lot_below_min", record["reason_codes"])

    def test_lot_above_max_capped_still_planned(self):
        it = intent(size={"notional": 0.0, "lots": 500.0})
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "planned")
        self.assertEqual(record["lots"], 200.0)
        self.assertIn("lot_above_max", record["reason_codes"])

    def test_stop_unavailable_without_stop_bps(self):
        it = intent(invalidation={"return_pct": -1.0})
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "stop_unavailable")
        self.assertIsNone(record["stop"])

    def test_expiry_missing(self):
        it = intent(expiry={"rule": "hold"})
        it.pop("days", None)
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "expiry_missing")
        self.assertIsNone(record["expiry"])

    def test_invalid_direction(self):
        it = intent(direction="flat")
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "intent_invalid")
        self.assertIn("direction_invalid", record["reason_codes"])

    def test_instrument_mismatch(self):
        it = intent(instrument="XAUUSD")
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "intent_invalid")
        self.assertIn("instrument_mismatch", record["reason_codes"])

    def test_take_profit_optional(self):
        it = intent(take_profit_bps=50.0)
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "planned")
        self.assertEqual(record["take_profit"]["price"], 1.09053)

    def test_limit_order_uses_limit_price(self):
        it = intent(entry={"type": "limit", "price": 1.0840})
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "planned")
        self.assertEqual(record["order_type"], "limit")
        self.assertEqual(record["entry"]["price"], 1.0840)
        self.assertLess(record["stop"]["price"], 1.0840)

    def test_limit_without_price_rejected(self):
        it = intent(entry={"type": "limit"})
        record = construct_order("EURUSD", DAY, it, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["status"], "intent_invalid")
        self.assertIn("order_type_invalid", record["reason_codes"])


class TestIdentity(unittest.TestCase):
    def test_order_id_is_deterministic(self):
        a = order_id_for("EURUSD", intent(), DAY)
        b = order_id_for("EURUSD", intent(), DAY)
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("ord-"))
        self.assertEqual(len(a), 20)

    def test_order_id_changes_with_direction_and_day(self):
        base = order_id_for("EURUSD", intent(), DAY)
        self.assertNotEqual(base, order_id_for("EURUSD", intent(direction="short"), DAY))
        self.assertNotEqual(base, order_id_for("EURUSD", intent(), "2026-12-25"))
        self.assertNotEqual(base, order_id_for("EURUSD", intent(strategy_id="S_other"), DAY))

    def test_intent_ref_matches_pretrade_convention(self):
        self.assertEqual(intent_ref("EURUSD", intent(), DAY), "EURUSD|1w|S_1w|long|2026-12-24")

    def test_digest_changes_with_plan_fields(self):
        r1 = construct_order("EURUSD", DAY, intent(), broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        q2 = dict(QUOTE_EUR, ask=1.0855)
        r2 = construct_order("EURUSD", DAY, intent(), broker_config=BROKER, quote=q2, at=AT)
        self.assertNotEqual(r1["digest"], r2["digest"])
        self.assertEqual(r1["order_id"], r2["order_id"])


class TestOrderPlans(unittest.TestCase):
    def test_no_trade_yields_no_intents(self):
        records = order_plans("EURUSD", DAY, decision=decision([], decision="no_trade"),
                              broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "no_intents")
        self.assertEqual(records[0]["order_id"], f"no_intents-EURUSD-{DAY}")
        self.assertEqual(records[0]["reason_codes"], ["no_intent"])
        self.assertIsNone(records[0]["lots"])

    def test_missing_decision_is_unavailable(self):
        records = order_plans("EURUSD", DAY, decision=None, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(records[0]["status"], "unavailable")
        self.assertFalse(records[0]["available"])
        self.assertEqual(records[0]["reason_codes"], ["intent_unavailable"])

    def test_stale_decision_is_unavailable(self):
        stale = decision([intent()], as_of="2026-12-10")
        records = order_plans("EURUSD", DAY, decision=stale, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(records[0]["status"], "unavailable")
        self.assertIn("intent_stale", records[0]["reason_codes"])

    def test_future_decision_is_unavailable(self):
        future = decision([intent()], as_of="2026-12-30")
        records = order_plans("EURUSD", DAY, decision=future, broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(records[0]["status"], "unavailable")
        self.assertIn("intent_future", records[0]["reason_codes"])

    def test_propose_intents_become_plans(self):
        intents = [intent(), intent(horizon="1m", strategy_id="S_1m")]
        records = order_plans("EURUSD", DAY, decision=decision(intents),
                              broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r["status"] == "planned" for r in records))
        self.assertNotEqual(records[0]["order_id"], records[1]["order_id"])

    def test_proposed_intent_without_quote_is_price_unavailable(self):
        records = order_plans("EURUSD", DAY, decision=decision([intent()]),
                              broker_config=BROKER, quote=None, at=AT)
        self.assertEqual(records[0]["status"], "price_unavailable")


class TestSchema(unittest.TestCase):
    def test_planned_record_validates(self):
        record = construct_order("EURUSD", DAY, intent(), broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        validated = validate(stamp(record, ORDER_PLAN))
        self.assertEqual(validated["schema"], ORDER_PLAN)
        self.assertEqual(validated["schema_version"], 1)

    def test_no_intents_record_validates(self):
        record = order_plans("EURUSD", DAY, decision=decision([]), broker_config=BROKER,
                             quote=QUOTE_EUR, at=AT)[0]
        validated = validate(stamp(record, ORDER_PLAN))
        self.assertEqual(validated["schema"], ORDER_PLAN)

    def test_unavailable_record_validates(self):
        record = order_plans("EURUSD", DAY, decision=None, broker_config=BROKER,
                             quote=QUOTE_EUR, at=AT)[0]
        validated = validate(stamp(record, ORDER_PLAN))
        self.assertEqual(validated["schema"], ORDER_PLAN)

    def test_missing_key_fails_validation(self):
        record = construct_order("EURUSD", DAY, intent(), broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        record.pop("digest")
        with self.assertRaises(ValueError):
            validate(stamp(record, ORDER_PLAN))

    def test_plan_is_readable_by_pretrade_shape(self):
        record = construct_order("EURUSD", DAY, intent(), broker_config=BROKER, quote=QUOTE_EUR, at=AT)
        self.assertEqual(record["entry"]["price"], 1.0851)
        self.assertEqual(record["stop"]["price"], 1.07425)
        self.assertEqual(record["side"], "long")
        self.assertEqual(record["order_id"], order_id_for("EURUSD", intent(), DAY))


class TestRealCaptures(unittest.TestCase):
    DAY = "2026-12-24"

    def _read(self, relative):
        return json.loads((APEX / relative).read_text(encoding="utf-8"))

    def _records(self, instrument):
        decision = self._read(
            f"07_strategy/10_decision_gate/decision/{instrument}/{self.DAY}.json"
        )
        broker = self._read("01_integrity/07_instrument_intel/instruments/brokers/exness.json")
        cost = None
        cost_path = APEX / "07_strategy/06_cost_model/cost" / instrument / "2026-12-20.json"
        if cost_path.exists():
            cost = self._read(f"07_strategy/06_cost_model/cost/{instrument}/2026-12-20.json")
        return order_plans(instrument, self.DAY, decision=decision, broker_config=broker,
                           quote=None, cost=cost, at=None)

    def test_real_captures_exist(self):
        for instrument in ("EURUSD", "XAUUSD"):
            self.assertTrue(
                (APEX / f"07_strategy/10_decision_gate/decision/{instrument}/{self.DAY}.json").exists()
            )
        self.assertTrue(
            (APEX / "01_integrity/07_instrument_intel/instruments/brokers/exness.json").exists()
        )

    def test_real_intents_are_empty_so_status_is_no_intents(self):
        for instrument in ("EURUSD", "XAUUSD"):
            records = self._records(instrument)
            self.assertEqual(len(records), 1, instrument)
            record = records[0]
            self.assertEqual(record["status"], "no_intents", instrument)
            self.assertEqual(record["reason_codes"], ["no_intent"], instrument)
            self.assertTrue(record["available"], instrument)
            self.assertIsNone(record["lots"], instrument)
            self.assertEqual(record["broker_symbol"], None, instrument)

    def test_real_records_validate_against_schema(self):
        for instrument in ("EURUSD", "XAUUSD"):
            record = self._records(instrument)[0]
            validated = validate(stamp(record, ORDER_PLAN))
            self.assertEqual(validated["schema"], ORDER_PLAN)
            self.assertIn(record["order_id"], f"no_intents-{instrument}-{self.DAY}")

    def test_no_intents_writes_no_order_record(self):
        folder = APEX / "08_risk_execution" / "03_order_construction" / "orders" / self.DAY
        if folder.exists():
            for instrument in ("EURUSD", "XAUUSD"):
                self.assertFalse((folder / f"no_intents-{instrument}-{self.DAY}.json").exists())


if __name__ == "__main__":
    unittest.main()
