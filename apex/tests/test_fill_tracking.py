"""Tests for 08_risk_execution/05_fill_tracking.

Sab se ahem baatein:

    * pure Python, deterministic, zero LLM
    * MT5 deal -> fill record: fill_id unique, symbol mapped via broker config,
      commission/swap missing stays null (never zero)
    * slippage sign: positive = cost (buy filled higher, sell filled lower);
      no requested price -> null with a reason
    * partial fills accumulate; filled only when cumulative entry lots reach
      order lots within one broker volume_step; unknown order lots never "filled"
    * idempotent: same deal twice -> one fill; existing fill log resumes
    * deals unavailable with expected orders -> status deals_unavailable,
      orders unknown (fail-closed); no orders + no deals -> no_fills
    * orphan / unlinked deals kept and flagged, never dropped
    * execution quality: slippage stats, cost model comparison, rejects, latency
    * today's real captures have no fills -> no_fills, 0 records written
    * records validate against apex.fill.* schemas
"""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "05_fill_tracking"))

from records import (  # noqa: E402
    FILL_QUALITY,
    FILL_RECORD,
    FILL_REPORT,
    stamp,
    validate,
)
from fill_tracking import (  # noqa: E402
    FillTrackingPolicy,
    FillTrackingSpec,
    aggregate_orders,
    build_fill,
    build_report,
    canonical_instrument,
    execution_quality,
    link_order,
    load_fill_log,
    normalize_order,
    order_report,
    slippage_bps,
)

DAY = "2026-12-24"
TS_EPOCH = int(datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc).timestamp())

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
            "spread_points_observed": 6,
        },
        "XAUUSD": {
            "broker_symbol": "XAUUSDm",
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

ORDER_ID = "ord-abc123"


def order(**overrides):
    base = {
        "order_id": ORDER_ID,
        "instrument": "EURUSD",
        "broker_symbol": "EURUSDm",
        "side": "long",
        "lots": 0.05,
        "requested_price": 1.08510,
        "sent_at": "2026-12-24T11:59:59Z",
        "mode": "live",
        "status": "sent",
        "magic": 80404,
    }
    base.update(overrides)
    return base


def deal(**overrides):
    base = {
        "ticket": 100001,
        "order": 555001,
        "position_id": 444001,
        "time": TS_EPOCH,
        "type": 0,  # buy / long
        "entry": 0,  # in
        "magic": 80404,
        "volume": 0.02,
        "price": 1.08520,
        "commission": -0.10,
        "swap": 0.0,
        "fee": 0.0,
        "symbol": "EURUSDm",
        "comment": ORDER_ID,
    }
    base.update(overrides)
    return base


def paper_fill(**overrides):
    base = {
        "fill_id": "simfill-0001",
        "order_id": ORDER_ID,
        "fill_basis": "simulated_quote",
        "mode": "paper",
        "instrument": "EURUSD",
        "broker_symbol": "EURUSDm",
        "side": "long",
        "lots": 0.02,
        "price": 1.08510,
        "deal_time": "2026-12-24T12:00:01Z",
        "commission": None,
        "swap": None,
        "status": "filled",
    }
    base.update(overrides)
    return base


def cost_record(instrument="EURUSD", slippage_bps=1.0):
    return {
        "instrument": instrument,
        "as_of": "2026-12-20",
        "available": True,
        "base": {
            "spread_bps": 1.0,
            "slippage_bps": slippage_bps,
            "commission_bps": 0.0,
        },
    }


class SlippageTests(unittest.TestCase):
    def test_buy_filled_higher_is_positive_cost(self):
        self.assertGreater(slippage_bps(1.08520, 1.08510, "long"), 0)
        self.assertEqual(slippage_bps(1.08520, 1.08510, "long"), 0.9216)

    def test_buy_filled_lower_is_negative(self):
        self.assertLess(slippage_bps(1.08500, 1.08510, "long"), 0)

    def test_sell_filled_lower_is_positive_cost(self):
        self.assertGreater(slippage_bps(1.08500, 1.08510, "short"), 0)

    def test_sell_filled_higher_is_negative(self):
        self.assertLess(slippage_bps(1.08520, 1.08510, "short"), 0)

    def test_missing_or_invalid_price_is_none(self):
        self.assertIsNone(slippage_bps(None, 1.08510, "long"))
        self.assertIsNone(slippage_bps(1.08520, None, "long"))
        self.assertIsNone(slippage_bps(0, 1.08510, "long"))
        self.assertIsNone(slippage_bps(1.08520, 1.08510, None))


class DealNormalizationTests(unittest.TestCase):
    def _build(self, raw, orders=None):
        orders_map = {o["order_id"]: normalize_order(o, BROKER)[0] for o in (orders or [order()])}
        return build_fill(raw, orders_map, BROKER)

    def test_mt5_deal_maps_to_fill_record(self):
        fill, reject = self._build(deal())
        self.assertIsNone(reject)
        self.assertEqual(fill["fill_id"], "deal-100001")
        self.assertEqual(fill["order_id"], ORDER_ID)
        self.assertEqual(fill["instrument"], "EURUSD")
        self.assertEqual(fill["broker_symbol"], "EURUSDm")
        self.assertEqual(fill["side"], "long")
        self.assertEqual(fill["lots"], 0.02)
        self.assertEqual(fill["price"], 1.08520)
        self.assertEqual(fill["deal_entry"], "in")
        self.assertEqual(fill["fill_basis"], "broker_deal")
        self.assertEqual(fill["mode"], "live")
        self.assertEqual(fill["commission"], -0.10)
        self.assertEqual(fill["swap"], 0.0)
        self.assertEqual(fill["fee_basis"]["commission"], "provided")
        self.assertEqual(fill["slippage_bps"], 0.9216)
        self.assertEqual(fill["latency_ms"], 1000)
        self.assertTrue(fill["linked"])
        self.assertFalse(fill["orphan"])
        self.assertEqual(fill["deal_time"], "2026-12-24T12:00:00Z")

    def test_missing_commission_stays_null_not_zero(self):
        raw = deal()
        raw.pop("commission")
        raw.pop("swap")
        raw.pop("fee")
        fill, reject = self._build(raw)
        self.assertIsNone(reject)
        self.assertIsNone(fill["commission"])
        self.assertIsNone(fill["swap"])
        self.assertEqual(fill["fee_basis"]["commission"], "unavailable")
        self.assertEqual(fill["fee_basis"]["swap"], "unavailable")
        self.assertIn("fee_unavailable", fill["flags"])

    def test_explicit_zero_commission_is_provided(self):
        fill, _ = self._build(deal(commission=0.0))
        self.assertEqual(fill["commission"], 0.0)
        self.assertEqual(fill["fee_basis"]["commission"], "provided")

    def test_gold_symbol_maps_via_broker_config(self):
        fill, _ = self._build(deal(symbol="XAUUSDm", price=2650.5, comment="unknown"), orders=[
            order(order_id="other")
        ])
        self.assertEqual(fill["instrument"], "XAUUSD")
        self.assertEqual(fill["broker_symbol"], "XAUUSDm")

    def test_deal_time_missing_is_rejected(self):
        raw = deal()
        raw.pop("time")
        fill, reject = self._build(raw)
        self.assertIsNone(fill)
        self.assertEqual(reject["reason"], "deal_time_missing")

    def test_volume_invalid_is_rejected(self):
        fill, reject = self._build(deal(volume=0))
        self.assertIsNone(fill)
        self.assertEqual(reject["reason"], "volume_invalid")

    def test_price_invalid_is_rejected(self):
        fill, reject = self._build(deal(price=-1))
        self.assertIsNone(fill)
        self.assertEqual(reject["reason"], "price_invalid")

    def test_basis_unknown_is_rejected(self):
        fill, reject = self._build({"fill_id": "x", "price": 1.0, "lots": 0.01, "deal_time": "2026-12-24T12:00:00Z"})
        self.assertIsNone(fill)
        self.assertEqual(reject["reason"], "fill_basis_unknown")

    def test_paper_simulated_fill_is_tagged(self):
        fill, reject = self._build(paper_fill(), orders=[order(mode="paper")])
        self.assertIsNone(reject)
        self.assertEqual(fill["fill_basis"], "simulated_quote")
        self.assertEqual(fill["mode"], "paper")
        self.assertEqual(fill["slippage_bps"], 0.0)
        self.assertEqual(fill["commission"], None)
        self.assertEqual(fill["fill_id"], "simfill-0001")

    def test_exit_deal_has_no_entry_slippage(self):
        fill, _ = self._build(deal(entry=1, type=1))
        self.assertEqual(fill["deal_entry"], "out")
        self.assertIsNone(fill["slippage_bps"])
        self.assertEqual(fill["slippage_reason"], "not_entry_deal")

    def test_unknown_comment_order_is_orphan(self):
        fill, _ = self._build(deal(comment="ord-deadbeef"))
        self.assertEqual(fill["order_id"], "ord-deadbeef")
        self.assertTrue(fill["orphan"])
        self.assertEqual(fill["orphan_reason"], "orphan_fill")
        self.assertIn("orphan_fill", fill["flags"])
        self.assertIsNone(fill["slippage_bps"])
        self.assertEqual(fill["slippage_reason"], "requested_price_unavailable")

    def test_deal_without_reference_is_unlinked(self):
        fill, _ = self._build(deal(comment="", magic=1))
        self.assertIsNone(fill["order_id"])
        self.assertTrue(fill["orphan"])
        self.assertEqual(fill["orphan_reason"], "unlinked_fill")
        self.assertEqual(fill["link_basis"], "none")

    def test_magic_links_when_unique(self):
        fill, _ = self._build(deal(comment="", magic=80404))
        self.assertEqual(fill["order_id"], ORDER_ID)
        self.assertEqual(fill["link_basis"], "magic")
        self.assertFalse(fill["orphan"])

    def test_comment_with_ord_token_links(self):
        fill, _ = self._build(deal(comment=f"APEX {ORDER_ID} entry"))
        self.assertEqual(fill["order_id"], ORDER_ID)
        self.assertEqual(fill["link_basis"], "comment")

    def test_mode_mismatch_is_flagged(self):
        fill, _ = self._build(deal(mode="live"), orders=[order(mode="paper")])
        self.assertIn("mode_mismatch", fill["flags"])
        self.assertEqual(fill["mode"], "live")

    def test_sent_time_missing_makes_latency_null(self):
        fill, _ = self._build(deal(), orders=[order(sent_at=None)])
        self.assertIsNone(fill["latency_ms"])
        self.assertEqual(fill["latency_reason"], "sent_at_unavailable")

    def test_deal_before_send_is_flagged(self):
        fill, _ = self._build(deal(time=TS_EPOCH - 3600), orders=[order()])
        self.assertIsNone(fill["latency_ms"])
        self.assertEqual(fill["latency_reason"], "deal_before_send")
        self.assertIn("deal_before_send", fill["flags"])


class IdempotencyTests(unittest.TestCase):
    def test_same_deal_twice_is_one_fill(self):
        report = build_report(
            DAY, deals=[deal(), deal()], orders=[order()], broker_config=BROKER
        )
        self.assertEqual(report["summary"]["fills"], 1)
        self.assertEqual(report["summary"]["duplicates_skipped"], 1)

    def test_existing_fill_log_resumes_without_duplicating(self):
        first = build_report(DAY, deals=[deal()], orders=[order()], broker_config=BROKER)
        existing = first["fills"]
        second = build_report(
            DAY, deals=[deal()], orders=[order()], existing_fills=existing, broker_config=BROKER
        )
        self.assertEqual(second["summary"]["fills"], 1)
        self.assertEqual(second["summary"]["fills_new"], 0)
        self.assertEqual(second["summary"]["duplicates_skipped"], 1)
        self.assertEqual(second["fills"][0]["fill_id"], "deal-100001")

    def test_load_fill_log_reads_lines_and_ignores_junk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026-12-24.jsonl"
            lines = [
                json.dumps({"fill_id": "deal-1", "lots": 0.01}),
                "not json",
                "",
                json.dumps({"no_fill_id": True}),
                json.dumps({"fill_id": "deal-2", "lots": 0.02}),
            ]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            rows = load_fill_log(path)
            self.assertEqual([r["fill_id"] for r in rows], ["deal-1", "deal-2"])

    def test_missing_log_file_is_empty(self):
        self.assertEqual(load_fill_log(Path(tempfile.gettempdir()) / "nope-xyz.jsonl"), [])


class PartialFillTests(unittest.TestCase):
    def _report(self, deals, orders=None, **kwargs):
        return build_report(
            DAY,
            deals=deals,
            orders=orders if orders is not None else [order(lots=0.05)],
            broker_config=BROKER,
            **kwargs,
        )

    def test_two_partial_fills_accumulate(self):
        report = self._report(
            [deal(ticket=1, volume=0.02, price=1.08520),
             deal(ticket=2, volume=0.02, price=1.08530, time=TS_EPOCH + 5)]
        )
        row = report["by_order"][0]
        self.assertEqual(row["status"], "partial")
        self.assertEqual(row["filled_lots"], 0.04)
        self.assertEqual(row["remaining_lots"], 0.01)
        self.assertEqual(row["fill_count"], 2)
        self.assertAlmostEqual(row["avg_fill_price"], 1.08525, places=8)
        self.assertFalse(row["complete"])
        self.assertEqual(report["status"], "partial")

    def test_third_fill_completes_order(self):
        report = self._report(
            [deal(ticket=1, volume=0.02),
             deal(ticket=2, volume=0.02, time=TS_EPOCH + 5),
             deal(ticket=3, volume=0.01, time=TS_EPOCH + 10)]
        )
        row = report["by_order"][0]
        self.assertEqual(row["status"], "filled")
        self.assertTrue(row["complete"])
        self.assertEqual(row["filled_lots"], 0.05)
        self.assertEqual(row["remaining_lots"], 0.0)
        self.assertEqual(report["status"], "filled")

    def test_tolerance_zero_diff_is_filled(self):
        report = self._report([deal(volume=0.05)])
        self.assertEqual(report["by_order"][0]["status"], "filled")

    def test_overfill_is_flagged_not_clean(self):
        report = self._report([deal(volume=0.06)])
        row = report["by_order"][0]
        self.assertEqual(row["status"], "overfilled")
        self.assertEqual(row["overfill_lots"], 0.01)
        self.assertIn("overfill", row["flags"])
        self.assertFalse(row["complete"])
        self.assertEqual(report["status"], "partial")

    def test_unknown_order_lots_never_filled(self):
        unknown_lots = order()
        unknown_lots.pop("lots")
        report = self._report([deal(volume=0.02)], orders=[unknown_lots])
        row = report["by_order"][0]
        self.assertEqual(row["status"], "partial")
        self.assertFalse(row["complete"])
        self.assertIn("order_lots_unavailable", row["flags"])
        self.assertIsNone(row["remaining_lots"])

    def test_exit_only_deal_is_not_an_entry_fill(self):
        report = self._report([deal(entry=1, type=1)])
        row = report["by_order"][0]
        self.assertEqual(row["filled_lots"], 0.0)
        self.assertEqual(row["status"], "partial")
        self.assertIn("no_entry_fills", row["flags"])

    def test_expected_order_without_fill_is_pending(self):
        report = self._report(deals=[])
        row = report["by_order"][0]
        self.assertEqual(row["status"], "pending")
        self.assertFalse(row["unknown"])
        self.assertEqual(report["status"], "no_fills")

    def test_two_orders_one_pending_keeps_partial(self):
        orders = [order(order_id=ORDER_ID, lots=0.02),
                  order(order_id="ord-second", lots=0.02)]
        report = self._report([deal(volume=0.02)], orders=orders)
        statuses = {row["order_id"]: row["status"] for row in report["by_order"]}
        self.assertEqual(statuses[ORDER_ID], "filled")
        self.assertEqual(statuses["ord-second"], "pending")
        self.assertEqual(report["status"], "partial")

    def test_weighted_slippage_uses_lots(self):
        report = self._report([
            deal(ticket=1, volume=0.01, price=1.08520),
            deal(ticket=2, volume=0.04, price=1.08510, time=TS_EPOCH + 1),
        ])
        row = report["by_order"][0]
        self.assertAlmostEqual(row["slippage_bps"], 0.9216 / 5, places=4)

    def test_routing_record_shape_links_and_normalizes(self):
        routing = {
            "order_id": ORDER_ID,
            "instrument": "EURUSD",
            "mode": "live",
            "status": "sent",
            "evaluated_at": "2026-12-24T11:59:59Z",
            "request": {"volume": 0.05, "price": 1.08510, "type": 0, "symbol": "EURUSDm", "magic": 80404},
        }
        normalized, reason = normalize_order(routing, BROKER)
        self.assertIsNone(reason)
        self.assertEqual(normalized["side"], "long")
        self.assertEqual(normalized["lots"], 0.05)
        self.assertEqual(normalized["requested_price"], 1.08510)
        self.assertEqual(normalized["sent_at_basis"], "evaluated_at")
        report = build_report(DAY, deals=[deal(volume=0.05)], orders=[routing], broker_config=BROKER)
        self.assertEqual(report["status"], "filled")
        self.assertEqual(report["by_order"][0]["status"], "filled")


class DealsUnavailableTests(unittest.TestCase):
    def test_expected_order_without_deals_source_is_unknown(self):
        report = build_report(DAY, deals=None, orders=[order()], broker_config=BROKER)
        self.assertEqual(report["status"], "deals_unavailable")
        self.assertFalse(report["available"])
        self.assertEqual(report["fills"], [])
        row = report["by_order"][0]
        self.assertEqual(row["status"], "unknown")
        self.assertTrue(row["unknown"])
        self.assertIn("deals_unavailable", row["flags"])
        self.assertEqual(report["summary"]["unknown_orders"], 1)

    def test_no_orders_and_no_deals_is_no_fills(self):
        report = build_report(DAY, deals=None, orders=[], broker_config=BROKER)
        self.assertEqual(report["status"], "no_fills")
        self.assertFalse(report["available"])
        self.assertEqual(report["reason"], "no_orders_and_no_deals_source")
        self.assertEqual(report["fills"], [])
        self.assertEqual(report["by_order"], [])

    def test_empty_deals_capture_is_no_fills_available(self):
        report = build_report(DAY, deals=[], orders=[], broker_config=BROKER)
        self.assertEqual(report["status"], "no_fills")
        self.assertTrue(report["available"])
        self.assertEqual(report["reason"], "no_fills_recorded")

    def test_blocked_route_is_not_an_expected_order(self):
        blocked = {"order_id": ORDER_ID, "instrument": "EURUSD", "status": "blocked",
                   "request": {"volume": 0.05, "price": 1.08510, "side": "long"}}
        report = build_report(DAY, deals=None, orders=[blocked], broker_config=BROKER)
        self.assertEqual(report["status"], "no_fills")
        self.assertEqual(report["by_order"], [])


class ExecutionQualityTests(unittest.TestCase):
    def test_grade_covers_slippage_cost_and_latency(self):
        report = build_report(DAY, deals=[deal()], orders=[order()], broker_config=BROKER)
        quality = execution_quality(
            DAY, report["fills"], orders=[order()], costs={"EURUSD": cost_record()}
        )
        self.assertEqual(quality["status"], "graded")
        self.assertEqual(quality["fills"], 1)
        self.assertEqual(quality["slippage"]["n"], 1)
        self.assertEqual(quality["slippage"]["mean_bps"], 0.9216)
        self.assertTrue(quality["cost_vs_model"]["available"])
        self.assertEqual(quality["cost_vs_model"]["modeled_slippage_bps"]["EURUSD"], 1.0)
        self.assertEqual(quality["cost_vs_model"]["excess_bps"]["EURUSD"], -0.0784)
        self.assertEqual(quality["latency"]["median_ms"], 1000)
        self.assertEqual(quality["rejects"]["count"], 0)
        self.assertIn("EURUSD", quality["per_instrument"])
        self.assertTrue(quality["per_instrument"]["EURUSD"]["commission_complete"])
        self.assertEqual(quality["per_instrument"]["EURUSD"]["commission_total"], -0.1)

    def test_missing_commission_is_not_summed_as_zero(self):
        raw = deal()
        raw.pop("commission")
        raw.pop("swap")
        report = build_report(DAY, deals=[raw], orders=[order()], broker_config=BROKER)
        quality = execution_quality(DAY, report["fills"], orders=[order()], costs={"EURUSD": cost_record()})
        self.assertFalse(quality["per_instrument"]["EURUSD"]["commission_complete"])
        self.assertIsNone(quality["per_instrument"]["EURUSD"]["commission_total"])
        self.assertIsNone(quality["per_instrument"]["EURUSD"]["swap_total"])

    def test_missing_cost_model_is_unavailable(self):
        report = build_report(DAY, deals=[deal()], orders=[order()], broker_config=BROKER)
        quality = execution_quality(DAY, report["fills"], orders=[order()], costs={})
        self.assertFalse(quality["cost_vs_model"]["available"])
        self.assertEqual(quality["cost_vs_model"]["reason"], "cost_model_unavailable")
        self.assertEqual(quality["cost_vs_model"]["excess_bps"], {})

    def test_no_fills_grade_has_null_stats(self):
        quality = execution_quality(DAY, [], orders=[], costs={})
        self.assertEqual(quality["status"], "no_fills")
        self.assertEqual(quality["slippage"]["n"], 0)
        self.assertIsNone(quality["slippage"]["mean_bps"])
        self.assertEqual(quality["rejects"]["count"], 0)

    def test_rejected_route_and_bad_deal_are_counted(self):
        rejected = {
            "order_id": ORDER_ID,
            "instrument": "EURUSD",
            "status": "rejected",
            "request": {"volume": 0.05, "price": 1.08510, "side": "long"},
        }
        report = build_report(
            DAY, deals=[deal(volume=0)], orders=[rejected], broker_config=BROKER
        )
        quality = execution_quality(
            DAY, report["fills"], orders=[rejected], costs={}, rejected=report["rejected"]
        )
        self.assertEqual(quality["rejects"]["broker_rejects"], 1)
        self.assertEqual(quality["rejects"]["deal_rejects"], 1)
        self.assertEqual(quality["rejects"]["count"], 2)


class SchemaTests(unittest.TestCase):
    def test_report_validates(self):
        report = build_report(DAY, deals=[deal()], orders=[order()], broker_config=BROKER)
        validated = validate(stamp(report, FILL_REPORT))
        self.assertEqual(validated["schema"], FILL_REPORT)
        self.assertEqual(validated["schema_version"], 1)

    def test_fill_validates(self):
        report = build_report(DAY, deals=[deal()], orders=[order()], broker_config=BROKER)
        validated = validate(stamp(report["fills"][0], FILL_RECORD))
        self.assertEqual(validated["schema"], FILL_RECORD)

    def test_order_report_validates(self):
        report = build_report(DAY, deals=[deal(volume=0.02)], orders=[order()], broker_config=BROKER)
        record = order_report(report["by_order"][0], report["fills"], DAY)
        validated = validate(stamp(record, FILL_REPORT))
        self.assertEqual(validated["scope"], "order")
        self.assertEqual(validated["status"], "partial")

    def test_quality_validates(self):
        quality = execution_quality(DAY, [], orders=[], costs={})
        validated = validate(stamp(quality, FILL_QUALITY))
        self.assertEqual(validated["schema"], FILL_QUALITY)

    def test_unlinked_fill_validates_with_nullable_order_id(self):
        report = build_report(DAY, deals=[deal(comment="", magic=1)], orders=[], broker_config=BROKER)
        fill = report["fills"][0]
        self.assertIsNone(fill["order_id"])
        validate(stamp(fill, FILL_RECORD))

    def test_report_missing_key_fails(self):
        report = build_report(DAY, deals=[], orders=[], broker_config=BROKER)
        report.pop("summary")
        with self.assertRaises(ValueError):
            validate(stamp(report, FILL_REPORT))


class RunToolTests(unittest.TestCase):
    def test_default_run_on_real_data_writes_nothing(self):
        result = subprocess.run(
            [sys.executable, str(APEX / "_tools" / "run_fill_tracking.py"), "--date", DAY],
            cwd=str(APEX),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("status no_fills", result.stdout)
        self.assertIn("records written: 0", result.stdout)

    def test_run_with_deals_capture_writes_records(self):
        test_day = "2099-01-02"
        layer = APEX / "08_risk_execution" / "05_fill_tracking"
        with tempfile.TemporaryDirectory() as tmp:
            deals_path = Path(tmp) / "deals.json"
            orders_path = Path(tmp) / "orders.json"
            deals_path.write_text(json.dumps([deal(volume=0.05)]), encoding="utf-8")
            orders_path.write_text(json.dumps([order()]), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    str(APEX / "_tools" / "run_fill_tracking.py"),
                    "--date", test_day,
                    "--deals", str(deals_path),
                    "--orders", str(orders_path),
                ],
                cwd=str(APEX),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("status filled", result.stdout)
            fills_dir = layer / "fills"
            created = fills_dir / f"{test_day}.jsonl"
            day_report = fills_dir / f"{test_day}.json"
            aggregate = fills_dir / f"{ORDER_ID}.json"
            grade = layer / "grades" / f"{test_day}.json"
            for path in (created, day_report, aggregate, grade):
                self.assertTrue(path.exists(), str(path))
                path.unlink(missing_ok=True)
            for folder in (fills_dir, grade.parent):
                if folder.exists() and not any(folder.iterdir()):
                    folder.rmdir()


class RealCaptureTests(unittest.TestCase):
    DAY = "2026-12-24"

    def _read(self, relative):
        return json.loads((APEX / relative).read_text(encoding="utf-8"))

    def test_broker_config_maps_symbols(self):
        broker = self._read("01_integrity/07_instrument_intel/instruments/brokers/exness.json")
        self.assertEqual(canonical_instrument("EURUSDm", broker), "EURUSD")
        self.assertEqual(canonical_instrument("XAUUSDm", broker), "XAUUSD")
        self.assertEqual(broker["symbols"]["EURUSD"]["volume_step"], "0.01")

    def test_cost_models_exist_for_slippage_benchmark(self):
        for instrument in ("EURUSD", "XAUUSD"):
            path = APEX / f"07_strategy/06_cost_model/cost/{instrument}/2026-12-20.json"
            self.assertTrue(path.exists(), instrument)
            record = self._read(f"07_strategy/06_cost_model/cost/{instrument}/2026-12-20.json")
            self.assertEqual(record["schema"], "apex.cost.model/v1")

    def test_real_run_today_is_no_fills_with_zero_records(self):
        broker = self._read("01_integrity/07_instrument_intel/instruments/brokers/exness.json")
        costs = {
            instrument: self._read(
                f"07_strategy/06_cost_model/cost/{instrument}/2026-12-20.json"
            )
            for instrument in ("EURUSD", "XAUUSD")
        }
        report = build_report(
            self.DAY, deals=None, orders=[], broker_config=broker, costs=costs
        )
        self.assertEqual(report["status"], "no_fills")
        self.assertEqual(report["fills"], [])
        self.assertEqual(report["by_order"], [])
        validate(stamp(report, FILL_REPORT))
        quality = execution_quality(self.DAY, [], orders=[], costs=costs)
        validate(stamp(quality, FILL_QUALITY))
        self.assertEqual(quality["status"], "no_fills")

    def test_decision_records_have_no_intents_today(self):
        for instrument in ("EURUSD", "XAUUSD"):
            decision = self._read(
                f"07_strategy/10_decision_gate/decision/{instrument}/{self.DAY}.json"
            )
            self.assertEqual(decision["decision"], "no_trade")
            self.assertEqual(decision["intents"], [])


if __name__ == "__main__":
    unittest.main()
