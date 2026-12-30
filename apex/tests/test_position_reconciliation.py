"""Tests for 08_risk_execution/07_position_reconciliation.

Sab se ahem baatein:

    * dono book khali -> no_book (clean nahi)
    * mismatch -> mismatches[] + alert + kill switch trip (reconciliation_mismatch)
    * broker unavailable -> unavailable, kabhi "flat" nahi
    * internal record unreadable -> unavailable, kabhi "no position" nahi
    * paper positions broker se compare nahi hoti
    * flat account par margin_level_pct null (MT5 0.0 undefined hai)
    * real capture: live broker flat, internal khali -> no_book + account snapshot
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "07_position_reconciliation"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "08_kill_switch"))

from records import (  # noqa: E402
    ACCOUNT_SNAPSHOT,
    KILLSWITCH_STATE,
    POSITION_RECON,
    SCHEMAS,
    publish_one,
    stamp,
    validate,
)
from position_reconciliation import (  # noqa: E402
    ReconSpec,
    account_snapshot,
    broker_book,
    compare_books,
    internal_book,
    internal_open_orders,
    lots_tolerance,
    read_record,
    reconcile,
    symbol_maps,
)
from kill_switch import KillSwitchSpec, kill_switch_state  # noqa: E402

AS_OF = "2026-12-29"
NOW = "2026-12-29T10:00:00Z"
SPEC = ReconSpec()

BROKER_CONFIG = {
    "broker": "exness",
    "symbols": {
        "EURUSD": {"broker_symbol": "EURUSDm", "volume_step": "0.01", "digits": 5, "contract_size": "100000"},
        "XAUUSD": {"broker_symbol": "XAUUSDm", "volume_step": "0.01", "digits": 3, "contract_size": "100"},
    },
}


def account_block(**overrides):
    record = {
        "equity": 10000.0,
        "balance": 9900.0,
        "margin": 0.0,
        "margin_free": 10000.0,
        "margin_level": 0.0,
        "leverage": 500,
        "currency": "USD",
        "profit": 100.0,
    }
    record.update(overrides)
    return record


def snapshot(positions=None, orders=None, account=None, as_of=NOW, connected=True, **overrides):
    record = {
        "as_of": as_of,
        "available": True,
        "source": "test.capture",
        "connected": connected,
        "account": account if account is not None else account_block(),
        "positions": [] if positions is None else positions,
        "orders": [] if orders is None else orders,
    }
    record.update(overrides)
    return record


def broker_position(ticket=101, symbol="EURUSDm", type=0, volume=0.10, price_open=1.0850):
    return {
        "ticket": ticket,
        "symbol": symbol,
        "type": type,
        "volume": volume,
        "price_open": price_open,
    }


def trade(trade_id="t1", instrument="EURUSD", direction="long", lots=0.10, entry=1.0850,
          state="open", mode="live", **extra):
    record = {
        "trade_id": trade_id,
        "instrument": instrument,
        "direction": direction,
        "lots": lots,
        "entry": entry,
        "state": state,
        "mode": mode,
    }
    record.update(extra)
    return record


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(POSITION_RECON, SCHEMAS)
        self.assertIn(ACCOUNT_SNAPSHOT, SCHEMAS)
        for key in ("as_of", "available", "status", "mode", "account", "internal", "broker",
                    "matches", "mismatches", "tolerances", "reason", "spec", "limits"):
            self.assertIn(key, SCHEMAS[POSITION_RECON])
        for key in ("equity", "balance", "margin_used", "free_margin", "margin_level_pct",
                    "day_pnl_pct", "drawdown_pct", "peak_equity", "positions_count"):
            self.assertIn(key, SCHEMAS[ACCOUNT_SNAPSHOT])

    def test_clean_record_validates(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live", trades=[trade()], broker_snapshot=snapshot(positions=[broker_position()]),
            broker_config=BROKER_CONFIG, spec=SPEC,
        )
        validated = validate(stamp(record, POSITION_RECON))
        self.assertEqual(validated["schema"], POSITION_RECON)
        self.assertEqual(validated["status"], "clean")

    def test_unavailable_record_validates(self):
        record = reconcile(as_of=AS_OF, now=NOW, broker_snapshot=None, broker_config=BROKER_CONFIG, spec=SPEC)
        validate(stamp(record, POSITION_RECON))
        validate(stamp(record["account"], ACCOUNT_SNAPSHOT))
        self.assertEqual(record["status"], "unavailable")
        self.assertFalse(record["available"])


class SymbolTests(unittest.TestCase):
    def test_symbol_maps_broker_suffix(self):
        to_broker, to_canonical = symbol_maps(BROKER_CONFIG)
        self.assertEqual(to_broker["EURUSD"], "EURUSDm")
        self.assertEqual(to_canonical["EURUSDM"], "EURUSD")
        self.assertEqual(to_canonical["XAUUSDM"], "XAUUSD")
        self.assertEqual(to_canonical["EURUSD"], "EURUSD")

    def test_unknown_symbol_not_mapped(self):
        _, to_canonical = symbol_maps(BROKER_CONFIG)
        self.assertIsNone(to_canonical.get("GBPUSDM"))

    def test_missing_broker_config_has_no_mapping(self):
        to_broker, to_canonical = symbol_maps(None)
        self.assertEqual(to_broker, {})
        self.assertEqual(to_canonical, {})

    def test_lot_tolerance_half_step(self):
        self.assertAlmostEqual(lots_tolerance("EURUSD", BROKER_CONFIG, SPEC), 0.005)
        self.assertAlmostEqual(lots_tolerance("UNKNOWN", BROKER_CONFIG, SPEC), 0.005)


class InternalBookTests(unittest.TestCase):
    def test_weighted_entry_and_aggregation(self):
        book = internal_book(
            [trade("t1", lots=0.10, entry=1.0850), trade("t2", lots=0.30, entry=1.0890)],
            [], BROKER_CONFIG, "live", SPEC,
        )
        self.assertTrue(book["available"])
        self.assertEqual(len(book["live_positions"]), 1)
        row = book["live_positions"][0]
        self.assertEqual(row["instrument"], "EURUSD")
        self.assertEqual(row["direction"], "long")
        self.assertAlmostEqual(row["lots"], 0.40)
        self.assertAlmostEqual(row["entry"], (0.10 * 1.0850 + 0.30 * 1.0890) / 0.40, places=8)
        self.assertEqual(sorted(row["trade_ids"]), ["t1", "t2"])

    def test_closed_trades_ignored(self):
        book = internal_book(
            [trade("t1", state="closed"), trade("t2", state="stopped_out"), trade("t3", state="open")],
            [], BROKER_CONFIG, "live", SPEC,
        )
        self.assertTrue(book["available"])
        self.assertEqual(book["open_trades"], 1)
        self.assertEqual(book["live_positions"][0]["trade_ids"], ["t3"])

    def test_paper_and_live_split(self):
        book = internal_book(
            [trade("t1", mode="paper"), trade("t2", mode="live")],
            [], BROKER_CONFIG, "paper", SPEC,
        )
        self.assertEqual(len(book["paper_positions"]), 1)
        self.assertEqual(len(book["live_positions"]), 1)
        self.assertEqual(book["paper_positions"][0]["trade_ids"], ["t1"])

    def test_missing_mode_defaults_to_gate_mode(self):
        record = trade()
        record.pop("mode")
        book = internal_book([record], [], BROKER_CONFIG, "micro_live", SPEC)
        self.assertEqual(len(book["live_positions"]), 1)

    def test_broker_symbol_in_internal_trade_normalised(self):
        record = trade()
        record["instrument"] = "EURUSDm"
        book = internal_book([record], [], BROKER_CONFIG, "live", SPEC)
        self.assertEqual(book["live_positions"][0]["instrument"], "EURUSD")

    def test_unknown_state_is_unreadable(self):
        book = internal_book([trade(state="weird_state")], [], BROKER_CONFIG, "live", SPEC)
        self.assertFalse(book["available"])
        self.assertIn("unknown trade state", book["reason"])

    def test_missing_lots_is_unreadable(self):
        record = trade()
        record.pop("lots")
        book = internal_book([record], [], BROKER_CONFIG, "live", SPEC)
        self.assertFalse(book["available"])
        self.assertIn("lots", book["reason"])

    def test_missing_entry_is_unreadable(self):
        record = trade()
        record.pop("entry")
        book = internal_book([record], [], BROKER_CONFIG, "live", SPEC)
        self.assertFalse(book["available"])
        self.assertIn("entry", book["reason"])

    def test_unmapped_instrument_is_unreadable(self):
        record = trade(instrument="GBPUSD")
        book = internal_book([record], [], BROKER_CONFIG, "live", SPEC)
        self.assertFalse(book["available"])
        self.assertIn("unmapped", book["reason"])

    def test_unparseable_record_is_unreadable(self):
        book = internal_book([("broken.json", None)], [], BROKER_CONFIG, "live", SPEC)
        self.assertFalse(book["available"])
        self.assertIn("unreadable", book["reason"])

    def test_fills_without_trades_make_book_unverifiable(self):
        book = internal_book([], [{"fill_id": "f1"}], BROKER_CONFIG, "paper", SPEC)
        self.assertFalse(book["available"])
        self.assertIn("without lifecycle trade records", book["reason"])

    def test_fills_with_closed_trade_do_not_break(self):
        book = internal_book([trade(state="closed")], [{"fill_id": "f1"}], BROKER_CONFIG, "live", SPEC)
        self.assertTrue(book["available"])
        self.assertEqual(book["fills_seen"], 1)
        self.assertEqual(book["live_positions"], [])

    def test_remaining_lots_wins_over_lots(self):
        record = trade()
        record["remaining_lots"] = 0.04
        book = internal_book([record], [], BROKER_CONFIG, "live", SPEC)
        self.assertAlmostEqual(book["live_positions"][0]["lots"], 0.04)

    def test_nested_entry_dict_supported(self):
        record = {
            "trade_id": "t9", "instrument": "XAUUSD", "direction": "short", "state": "open",
            "mode": "live", "entry": {"lots": 0.20, "avg_price": 2050.5},
        }
        book = internal_book([record], [], BROKER_CONFIG, "live", SPEC)
        self.assertTrue(book["available"])
        self.assertEqual(book["live_positions"][0]["lots"], 0.20)
        self.assertEqual(book["live_positions"][0]["direction"], "short")


class BrokerBookTests(unittest.TestCase):
    def test_missing_snapshot_unavailable(self):
        book = broker_book(None, BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertIn("no broker snapshot", book["reason"])

    def test_marked_unavailable(self):
        book = broker_book({"available": False, "reason": "bridge down"}, BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertEqual(book["reason"], "bridge down")

    def test_disconnected_unavailable(self):
        book = broker_book(snapshot(connected=False), BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertIn("not connected", book["reason"])

    def test_positions_missing_never_assumed_flat(self):
        snap = snapshot()
        snap.pop("positions")
        book = broker_book(snap, BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertIn("cannot assume flat", book["reason"])

    def test_stale_snapshot_refused(self):
        book = broker_book(snapshot(as_of="2026-12-29T07:00:00Z"), BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertIn("stale", book["reason"])

    def test_future_snapshot_refused(self):
        book = broker_book(snapshot(as_of="2026-12-29T11:00:00Z"), BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertIn("future", book["reason"])

    def test_position_mapping_and_aggregation(self):
        book = broker_book(
            snapshot(positions=[broker_position(ticket=1, volume=0.10, price_open=1.0850),
                                broker_position(ticket=2, volume=0.20, price_open=1.0870),
                                broker_position(ticket=3, symbol="XAUUSDm", type=1, volume=0.05, price_open=2050.0)]),
            BROKER_CONFIG, NOW, SPEC,
        )
        self.assertTrue(book["available"])
        self.assertEqual(book["positions_count"], 3)
        by_key = {(row["instrument"], row["direction"]): row for row in book["positions"]}
        eur = by_key[("EURUSD", "long")]
        self.assertAlmostEqual(eur["lots"], 0.30)
        self.assertAlmostEqual(eur["entry"], (0.10 * 1.0850 + 0.20 * 1.0870) / 0.30, places=8)
        self.assertEqual(sorted(eur["tickets"]), ["1", "2"])
        self.assertEqual(by_key[("XAUUSD", "short")]["lots"], 0.05)

    def test_unmapped_symbol_recorded_not_guessed(self):
        book = broker_book(
            snapshot(positions=[broker_position(symbol="GBPUSDm", ticket=9)]), BROKER_CONFIG, NOW, SPEC
        )
        self.assertTrue(book["available"])
        self.assertEqual(book["positions"], [])
        self.assertEqual(len(book["unmapped"]), 1)
        self.assertEqual(book["unmapped"][0]["symbol"], "GBPUSDm")

    def test_malformed_position_row_unavailable(self):
        book = broker_book(snapshot(positions=[{"symbol": "EURUSDm", "ticket": 1}]), BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertIn("malformed", book["reason"])

    def test_missing_position_entry_unavailable(self):
        row = broker_position()
        row.pop("price_open")
        book = broker_book(snapshot(positions=[row]), BROKER_CONFIG, NOW, SPEC)
        self.assertFalse(book["available"])
        self.assertIn("entry price", book["reason"])

    def test_orders_parsed(self):
        book = broker_book(
            snapshot(orders=[{"ticket": 77, "symbol": "EURUSDm", "type": 2, "volume_current": 0.1}]),
            BROKER_CONFIG, NOW, SPEC,
        )
        self.assertTrue(book["orders_available"])
        self.assertEqual(book["orders"][0]["ticket"], "77")
        self.assertEqual(book["orders"][0]["instrument"], "EURUSD")


class AccountSnapshotTests(unittest.TestCase):
    def test_flat_account_margin_level_is_null_not_zero(self):
        account = account_snapshot(snapshot(), NOW, SPEC)
        self.assertTrue(account["available"])
        self.assertEqual(account["equity"], 10000.0)
        self.assertEqual(account["balance"], 9900.0)
        self.assertIsNone(account["margin_level_pct"])
        self.assertIn("undefined", account["margin_level_basis"])
        self.assertEqual(account["floating_pnl"], 100.0)

    def test_margin_level_reported_when_margin_in_use(self):
        account = account_snapshot(
            snapshot(account=account_block(equity=10000.0, margin=1000.0, margin_level=1000.0)), NOW, SPEC
        )
        self.assertEqual(account["margin_level_pct"], 1000.0)
        self.assertEqual(account["margin_level_basis"], "reported by broker")

    def test_margin_level_computed_when_not_reported(self):
        account = account_snapshot(
            snapshot(account=account_block(equity=10000.0, margin=1000.0, margin_level=0.0)), NOW, SPEC
        )
        self.assertAlmostEqual(account["margin_level_pct"], 1000.0)
        self.assertIn("computed", account["margin_level_basis"])

    def test_day_pnl_and_drawdown_not_invented(self):
        account = account_snapshot(snapshot(), NOW, SPEC)
        self.assertIsNone(account["day_pnl_pct"])
        self.assertIsNone(account["drawdown_pct"])
        self.assertIsNone(account["peak_equity"])

    def test_capture_fields_passed_through(self):
        account = account_snapshot(
            snapshot(account=account_block(day_pnl_pct=-1.5, drawdown_pct=3.2, peak_equity=10500.0)), NOW, SPEC
        )
        self.assertEqual(account["day_pnl_pct"], -1.5)
        self.assertEqual(account["drawdown_pct"], 3.2)
        self.assertEqual(account["peak_equity"], 10500.0)

    def test_missing_equity_unavailable(self):
        account = account_snapshot(snapshot(account=account_block(equity=None)), NOW, SPEC)
        self.assertFalse(account["available"])
        self.assertIn("equity/balance", account["reason"])

    def test_missing_account_unavailable(self):
        snap = snapshot()
        snap["account"] = None
        account = account_snapshot(snap, NOW, SPEC)
        self.assertFalse(account["available"])
        self.assertIn("account_info missing", account["reason"])

    def test_no_snapshot_unavailable(self):
        account = account_snapshot(None, NOW, SPEC)
        self.assertFalse(account["available"])

    def test_counts(self):
        account = account_snapshot(
            snapshot(positions=[broker_position()], orders=[{"ticket": 1}]), NOW, SPEC
        )
        self.assertEqual(account["positions_count"], 1)
        self.assertEqual(account["orders_count"], 1)

    def test_no_account_identity_leaks(self):
        account = account_snapshot(snapshot(account=account_block(login=123456, server="X")), NOW, SPEC)
        self.assertNotIn("login", account)
        self.assertNotIn("server", account)


class CompareTests(unittest.TestCase):
    def _expected(self, **overrides):
        row = {"instrument": "EURUSD", "direction": "long", "lots": 0.10, "entry": 1.0850,
               "trade_ids": ["t1"], "tickets": []}
        row.update(overrides)
        return [row]

    def _actual(self, **overrides):
        row = {"instrument": "EURUSD", "direction": "long", "lots": 0.10, "entry": 1.0850,
               "trade_ids": [], "tickets": ["101"]}
        row.update(overrides)
        return [row]

    def test_match(self):
        matches, mismatches = compare_books(self._expected(), self._actual(), [], BROKER_CONFIG, SPEC)
        self.assertEqual(len(matches), 1)
        self.assertEqual(mismatches, [])
        self.assertEqual(matches[0]["linked_by"], "instrument+direction")

    def test_lots_within_tolerance_matches(self):
        matches, mismatches = compare_books(self._expected(), self._actual(lots=0.102), [], BROKER_CONFIG, SPEC)
        self.assertEqual(len(matches), 1)
        self.assertEqual(mismatches, [])

    def test_lots_mismatch(self):
        _, mismatches = compare_books(self._expected(), self._actual(lots=0.12), [], BROKER_CONFIG, SPEC)
        self.assertEqual(mismatches[0]["kind"], "lots_mismatch")
        self.assertAlmostEqual(mismatches[0]["diff_lots"], 0.02)
        self.assertEqual(mismatches[0]["instrument"], "EURUSD")

    def test_entry_within_tolerance_matches(self):
        entry = 1.0850 * (1 + 3.0 / 10000.0)
        matches, mismatches = compare_books(self._expected(), self._actual(entry=entry), [], BROKER_CONFIG, SPEC)
        self.assertEqual(len(matches), 1)
        self.assertEqual(mismatches, [])

    def test_entry_mismatch(self):
        entry = 1.0850 * (1 + 10.0 / 10000.0)
        _, mismatches = compare_books(self._expected(), self._actual(entry=entry), [], BROKER_CONFIG, SPEC)
        self.assertEqual(mismatches[0]["kind"], "entry_mismatch")
        self.assertGreater(mismatches[0]["entry_diff_bps"], 5.0)

    def test_missing_at_broker(self):
        _, mismatches = compare_books(self._expected(), [], [], BROKER_CONFIG, SPEC)
        self.assertEqual(mismatches[0]["kind"], "missing_at_broker")
        self.assertAlmostEqual(mismatches[0]["diff_lots"], -0.10)

    def test_unknown_at_broker(self):
        _, mismatches = compare_books([], self._actual(), [], BROKER_CONFIG, SPEC)
        self.assertEqual(mismatches[0]["kind"], "unknown_at_broker")
        self.assertAlmostEqual(mismatches[0]["diff_lots"], 0.10)

    def test_direction_split_reports_two_mismatches(self):
        _, mismatches = compare_books(self._expected(), self._actual(direction="short"), [], BROKER_CONFIG, SPEC)
        kinds = sorted(row["kind"] for row in mismatches)
        self.assertEqual(kinds, ["missing_at_broker", "unknown_at_broker"])

    def test_ticket_mismatch(self):
        _, mismatches = compare_books(
            self._expected(tickets=["555"]), self._actual(tickets=["101"]), [], BROKER_CONFIG, SPEC
        )
        self.assertEqual(mismatches[0]["kind"], "ticket_mismatch")

    def test_shared_ticket_matches(self):
        matches, mismatches = compare_books(
            self._expected(tickets=["101"]), self._actual(tickets=["101"]), [], BROKER_CONFIG, SPEC
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["linked_by"], "broker_ticket")
        self.assertEqual(mismatches, [])

    def test_unmapped_symbol_mismatch(self):
        _, mismatches = compare_books(
            [], [], [{"symbol": "GBPUSDm", "direction": "long", "lots": 0.05, "entry": 1.2, "ticket": "8"}],
            BROKER_CONFIG, SPEC,
        )
        self.assertEqual(mismatches[0]["kind"], "unmapped_broker_symbol")
        self.assertEqual(mismatches[0]["instrument"], "GBPUSDm")


class ReconcileTests(unittest.TestCase):
    def test_no_broker_snapshot_is_unavailable(self):
        record = reconcile(as_of=AS_OF, now=NOW, broker_snapshot=None, broker_config=BROKER_CONFIG, spec=SPEC)
        self.assertEqual(record["status"], "unavailable")
        self.assertFalse(record["available"])
        self.assertIn("broker unavailable", record["reason"])
        self.assertEqual(record["mismatches"], [])
        self.assertFalse(record["alert"]["raised"])

    def test_unreadable_internal_is_unavailable(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live", trades=[trade(state="weird")],
            broker_snapshot=snapshot(), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "unavailable")
        self.assertIn("internal book unavailable", record["reason"])

    def test_both_books_empty_is_no_book(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="paper",
            broker_snapshot=snapshot(), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "no_book")
        self.assertTrue(record["available"])
        self.assertEqual(record["mismatch_count"], 0)
        self.assertFalse(record["alert"]["raised"])

    def test_matching_live_position_is_clean(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live", trades=[trade()],
            broker_snapshot=snapshot(positions=[broker_position()]), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "clean")
        self.assertEqual(len(record["matches"]), 1)
        self.assertEqual(record["mismatches"], [])

    def test_paper_position_clean_when_broker_flat(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="paper", trades=[trade(mode="paper")],
            broker_snapshot=snapshot(), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "clean")
        self.assertEqual(len(record["internal"]["paper_positions"]), 1)
        self.assertEqual(record["broker"]["positions"], [])

    def test_paper_position_does_not_mask_unknown_broker_position(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="paper", trades=[trade(mode="paper")],
            broker_snapshot=snapshot(positions=[broker_position()]), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "mismatch")
        self.assertEqual(record["mismatches"][0]["kind"], "unknown_at_broker")

    def test_mismatch_sets_alert_and_count(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live",
            broker_snapshot=snapshot(positions=[broker_position()]), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "mismatch")
        self.assertTrue(record["available"])
        self.assertEqual(record["mismatch_count"], 1)
        self.assertTrue(record["alert"]["raised"])
        self.assertEqual(record["alert"]["trigger"], "reconciliation_mismatch")
        self.assertEqual(record["alert"]["severity"], "critical")

    def test_unknown_broker_order_is_mismatch(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live",
            broker_snapshot=snapshot(orders=[{"ticket": 900, "symbol": "EURUSDm", "type": 2, "volume_current": 0.1}]),
            broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "mismatch")
        self.assertEqual(record["mismatches"][0]["kind"], "unknown_order_at_broker")

    def test_matching_internal_sent_order_explains_broker_order(self):
        routing = [{
            "order_id": "o1", "instrument": "EURUSD", "status": "sent", "mode": "live",
            "response": {"ticket": 900},
        }]
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live", routing_orders=routing,
            broker_snapshot=snapshot(orders=[{"ticket": 900, "symbol": "EURUSDm", "type": 2, "volume_current": 0.1}]),
            broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertEqual(record["status"], "clean")
        self.assertEqual(record["mismatches"], [])

    def test_internal_open_orders_only_live_sent(self):
        orders = internal_open_orders([
            {"order_id": "a", "status": "sent", "mode": "live", "response": {"ticket": 1}},
            {"order_id": "b", "status": "sent", "mode": "paper", "response": {"ticket": 2}},
            {"order_id": "c", "status": "blocked", "mode": "live"},
        ])
        self.assertEqual([row["order_id"] for row in orders], ["a"])
        self.assertEqual(orders[0]["ticket"], "1")

    def test_digest_changes_with_status(self):
        clean = reconcile(
            as_of=AS_OF, now=NOW, mode="live", trades=[trade()],
            broker_snapshot=snapshot(positions=[broker_position()]), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        mismatch = reconcile(
            as_of=AS_OF, now=NOW, mode="live",
            broker_snapshot=snapshot(positions=[broker_position()]), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        self.assertNotEqual(clean["digest"], mismatch["digest"])
        self.assertEqual(len(clean["digest"]), 16)

    def test_read_record_roundtrip_and_tamper(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, broker_snapshot=snapshot(), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "recon.json"
            publish_one(record, POSITION_RECON, path)
            loaded = read_record(path)
            self.assertEqual(loaded["status"], "no_book")
            loaded["status"] = "clean"
            path.write_text(json.dumps(loaded), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_record(path)


class KillSwitchIntegrationTests(unittest.TestCase):
    def test_mismatch_record_trips_kill_switch(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live",
            broker_snapshot=snapshot(positions=[broker_position()]), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        state, events = kill_switch_state(
            as_of=AS_OF, now=NOW, recon=record, account=record["account"], spec=KillSwitchSpec()
        )
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "reconciliation_mismatch")
        self.assertEqual(state["status"], "armed")
        self.assertTrue(any(event["type"] == "kill_switch_armed" for event in events))

    def test_clean_record_does_not_trip_kill_switch(self):
        record = reconcile(
            as_of=AS_OF, now=NOW, mode="live", trades=[trade()],
            broker_snapshot=snapshot(positions=[broker_position()]), broker_config=BROKER_CONFIG, spec=SPEC,
        )
        state, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, recon=record, account=record["account"], spec=KillSwitchSpec()
        )
        self.assertFalse(state["armed"])
        self.assertEqual(state["status"], "clear")


class RunToolTests(unittest.TestCase):
    def _run(self, tmp, extra):
        tmp = Path(tmp)
        snapshot_path = tmp / "snapshot.json"
        snapshot_path.write_text(json.dumps(snapshot(positions=extra.get("positions", []),
                                                     orders=extra.get("orders", []))), encoding="utf-8")
        command = [
            sys.executable,
            str(APEX / "_tools" / "run_position_reconciliation.py"),
            "--date", AS_OF,
            "--now", NOW,
            "--broker-snapshot", str(snapshot_path),
            "--mode", "live",
            "--mode-state", str(tmp / "no_mode.json"),
            "--trades-dir", str(tmp / "trades"),
            "--fills-dir", str(tmp / "fills"),
            "--routing-dir", str(tmp / "routing"),
            "--recon-dir", str(tmp / "recon"),
            "--audit-dir", str(tmp / "audit"),
            "--kill-state", str(tmp / "kill_switch.json"),
        ]
        result = subprocess.run(command, capture_output=True, text=True, cwd=str(APEX))
        return result, tmp

    def test_no_book_run_writes_recon_and_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, tmp = self._run(tmp, {})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            recon = json.loads((tmp / "recon" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(recon["schema"], POSITION_RECON)
            self.assertEqual(recon["status"], "no_book")
            account = json.loads((tmp / "recon" / "account" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(account["schema"], ACCOUNT_SNAPSHOT)
            self.assertTrue(account["available"])
            self.assertEqual(account["equity"], 10000.0)
            self.assertFalse((tmp / "kill_switch.json").exists())
            lines = (tmp / "audit" / "2026-12.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["type"], "reconciliation")

    def test_mismatch_run_trips_kill_switch_and_audits(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, tmp = self._run(tmp, {"positions": [broker_position()]})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            recon = json.loads((tmp / "recon" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(recon["status"], "mismatch")
            state = json.loads((tmp / "kill_switch.json").read_text(encoding="utf-8"))
            self.assertTrue(state["armed"])
            self.assertEqual(state["trigger"], "reconciliation_mismatch")
            self.assertEqual(state["schema"], KILLSWITCH_STATE)
            lines = (tmp / "audit" / "2026-12.jsonl").read_text(encoding="utf-8").splitlines()
            types = [json.loads(line)["type"] for line in lines]
            self.assertIn("reconciliation", types)
            self.assertIn("kill_switch_armed", types)


class RealCaptureTests(unittest.TestCase):
    DAY = "2026-12-29"

    def _record_file(self):
        return APEX / "08_risk_execution" / "07_position_reconciliation" / "recon" / f"{self.DAY}.json"

    def test_no_snapshot_gives_unavailable(self):
        record = reconcile(
            as_of=self.DAY, now=f"{self.DAY}T23:59:59Z", broker_snapshot=None,
            broker_config=None, spec=SPEC,
        )
        self.assertEqual(record["status"], "unavailable")
        self.assertFalse(record["available"])

    def test_real_broker_config_maps_symbols(self):
        path = APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        to_broker, to_canonical = symbol_maps(config)
        self.assertEqual(to_broker.get("EURUSD"), "EURUSDm")
        self.assertEqual(to_broker.get("XAUUSD"), "XAUUSDm")
        self.assertEqual(to_canonical.get("EURUSDM"), "EURUSD")

    def test_real_capture_record_if_present(self):
        path = self._record_file()
        if not path.exists():
            self.skipTest("real capture not generated yet")
        record = read_record(path)
        self.assertEqual(record["schema"], POSITION_RECON)
        self.assertIn(record["status"], ("no_book", "clean", "mismatch", "unavailable"))
        self.assertEqual(record["as_of"], self.DAY)
        self.assertIn(record["mode"], ("paper", "micro_live", "live"))
        self.assertEqual(record["mismatch_count"], len(record["mismatches"]))
        self.assertEqual(record["alert"]["raised"], record["status"] == "mismatch")
        validate(stamp(record, POSITION_RECON))
        account_file = APEX / "08_risk_execution" / "07_position_reconciliation" / "recon" / "account" / f"{self.DAY}.json"
        if record["broker"]["available"]:
            self.assertTrue(account_file.exists())
            account = json.loads(account_file.read_text(encoding="utf-8"))
            validate(stamp(account, ACCOUNT_SNAPSHOT))
            if record["status"] == "no_book":
                self.assertTrue(account["available"])
                self.assertEqual(account["positions_count"], 0)
                self.assertIsNone(account["margin_level_pct"])
                self.assertIsNone(account["day_pnl_pct"])
                self.assertGreater(account["equity"], 0)


if __name__ == "__main__":
    unittest.main()
