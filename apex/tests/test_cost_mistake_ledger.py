"""Tests for 09_learning_eval/08_cost_mistake_ledger.

Sab se ahem baatein:

    * 0 fills -> status no_fills, 0 cost entries, 0 mistakes, attribution unavailable
    * missing commission/swap stays null (`fee_basis` unavailable); zero is never assumed
    * realized cost = slippage + commission bps; model cost = 07.06 base round-trip / legs
    * deterministic entry_id / mistake_id; same input twice never appends twice
    * append-only: an existing ledger line is never rewritten; correction uses supersedes
    * mistakes: rejected / blocked route, orphan fill, recon mismatch, audit failure events;
      category whitelist enforced
    * attribution: strategy / regime (open-date, point-in-time) / timing / cost / risk buckets
      reconcile to the total net P&L in bps (reconciliation_error_bps)
    * no look-ahead: future fill, route, recon, audit event, trade, model, regime ignored
    * run tool on the real tree (--out tmp) and a real capture run
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "08_cost_mistake_ledger"))

from records import (  # noqa: E402
    ATTRIBUTION_REPORT,
    COST_LEDGER,
    MISTAKE_LOG,
    SCHEMAS,
    validate,
)
from cost_mistake_ledger import (  # noqa: E402
    LedgerSpec,
    build_attribution,
    build_cost_entry,
    build_ledger,
    build_manual_cost_entry,
    build_manual_mistake,
    load_cost_models,
    load_fills,
    load_regime_history,
    model_cost_for,
    regime_at,
    write_ledger,
)

AS_OF = "2026-12-29"


# ------------------------------------------------------------------ fixtures


def write_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [row if isinstance(row, str) else json.dumps(row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_fill(
    fill_id="fill-1",
    order_id="ord-1",
    deal_time="2026-12-01T10:00:00Z",
    mode="paper",
    instrument="EURUSD",
    lots=1.0,
    price=1.10,
    commission=-1.0,
    swap=0.0,
    slippage_bps=5.0,
    orphan=False,
    flags=None,
):
    return {
        "fill_id": fill_id,
        "order_id": order_id,
        "mode": mode,
        "instrument": instrument,
        "side": "long",
        "lots": lots,
        "price": price,
        "commission": commission,
        "swap": swap,
        "deal_time": deal_time,
        "deal_entry": "in",
        "slippage_bps": slippage_bps,
        "fill_basis": "simulated_quote",
        "orphan": orphan,
        "flags": list(flags or []),
    }


def make_cost_model_legacy(instrument="EURUSD", as_of="2026-12-20", round_trip=2.0, legs=2):
    return {
        "instrument": instrument,
        "as_of": as_of,
        "available": True,
        "base": {
            "spread_bps": 1.0,
            "slippage_bps": 1.0,
            "commission_bps": 0.0,
            "round_trip_ex_carry_bps": round_trip,
            "min_edge_ex_carry_bps": round_trip * 1.25,
            "legs": legs,
        },
        "spec": {"legs": legs},
        "schema": "apex.cost.model/v1",
        "schema_version": 1,
    }


def make_trade(
    trade_id="tr-1",
    order_id="ord-1",
    strategy_id="strat-a",
    instrument="EURUSD",
    direction="long",
    entry_price=1.0,
    closed_lots=1.0,
    contract_size=100000.0,
    gross=100.0,
    fees_total=10.0,
    net=90.0,
    entry_ts="2026-12-01T10:00:00Z",
    closed_ts="2026-12-02T10:00:00Z",
    state="closed",
    stop=None,
    mode="paper",
):
    return {
        "trade_id": trade_id,
        "order_id": order_id,
        "instrument": instrument,
        "direction": direction,
        "strategy_id": strategy_id,
        "intent_ref": None,
        "mode": mode,
        "entry": {"price": entry_price, "lots": closed_lots, "value": entry_price * closed_lots},
        "stop": stop,
        "take_profit": None,
        "invalidation": None,
        "expiry": None,
        "fills": [],
        "exits": [],
        "lots": closed_lots,
        "remaining_lots": 0.0,
        "closed_lots": closed_lots,
        "exit_price": 1.1 if closed_ts else None,
        "exit_reason": "take_profit" if closed_ts else None,
        "pnl": {
            "gross": gross,
            "net": net,
            "fees_total": fees_total,
            "currency": "USD",
            "contract_size": contract_size,
            "pct_notional": None,
            "pct_equity": None,
            "equity_available": False,
            "unavailable_reason": None,
        },
        "fees": {"commission": None, "swap": None, "total": fees_total, "available": True},
        "state": state,
        "opened_at": entry_ts,
        "closed_at": closed_ts,
    }


def make_routing(order_id="ord-1", status="rejected", evaluated_at="2026-12-01T10:00:00Z", blocked_by=None, instrument="EURUSD"):
    return {
        "order_id": order_id,
        "instrument": instrument,
        "mode": "paper",
        "status": status,
        "blocked_by": list(blocked_by or []),
        "evaluated_at": evaluated_at,
    }


def write_fill(root, fill, day=None):
    day = day or str(fill["deal_time"])[:10]
    write_jsonl(Path(root) / "08_risk_execution/05_fill_tracking/fills" / f"{day}.jsonl", [fill])


def write_cost_model(root, instrument="EURUSD", as_of="2026-12-20", **kwargs):
    path = Path(root) / "07_strategy/06_cost_model/cost" / instrument / f"{as_of}.json"
    write_json(path, make_cost_model_legacy(instrument=instrument, as_of=as_of, **kwargs))
    return path


def write_trade(root, trade):
    path = Path(root) / "08_risk_execution/06_trade_lifecycle/trades" / f"{trade['trade_id']}.json"
    write_json(path, trade)
    return path


def write_regime(root, instrument="EURUSD", rows=None):
    path = Path(root) / "06_forecasting/02_market_regime/regime" / instrument / "2026-12-20.json"
    write_json(
        path,
        {
            "pair": instrument,
            "as_of": "2026-12-20",
            "available": True,
            "regime": "trend_stressed",
            "history": rows or [],
        },
    )
    return path


def write_instrument_registry(root, instruments=None):
    rows = instruments or [
        {"symbol": "EURUSD", "contract_size": "100000"},
        {"symbol": "XAUUSD", "contract_size": "100"},
    ]
    path = Path(root) / "01_integrity/07_instrument_intel/instruments/registry.json"
    write_json(path, {"account_currency": "USD", "instruments": rows})
    return path


class TempRoot(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


# ------------------------------------------------------------------ schema


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        for schema in (COST_LEDGER, MISTAKE_LOG, ATTRIBUTION_REPORT):
            self.assertIn(schema, SCHEMAS)
        self.assertIn("entry_id", SCHEMAS[COST_LEDGER])
        self.assertIn("mistake_id", SCHEMAS[MISTAKE_LOG])
        self.assertIn("reconciliation_error_bps", SCHEMAS[ATTRIBUTION_REPORT])

    def test_cost_entry_validates(self):
        entry = build_cost_entry(
            make_fill(),
            trades_by_order={},
            cost_models={},
            sizes={"EURUSD": 100000.0},
            apex_root=Path("."),
        )
        entry["schema"] = COST_LEDGER
        validate(entry)


# --------------------------------------------------------------- cost entries


class CostEntryTests(TempRoot):
    def _fill_entry(self, fill=None, model_round_trip=2.0):
        write_instrument_registry(self.root)
        write_fill(self.root, fill or make_fill(deal_time="2026-12-21T10:00:00Z"))
        model_path = write_cost_model(self.root, round_trip=model_round_trip)
        fills, info = load_fills(self.root, AS_OF)
        self.assertEqual(info["problems"], [])
        self.assertEqual(len(fills), 1)
        models = load_cost_models(self.root, AS_OF)
        entry = build_cost_entry(
            fills[0],
            trades_by_order={},
            cost_models=models,
            sizes={"EURUSD": 100000.0},
            apex_root=self.root,
        )
        self.assertEqual(Path(model_path).name, "2026-12-20.json")
        self.assertEqual(Path(model_path).parent.name, "EURUSD")
        return entry

    def test_realized_vs_model(self):
        entry = self._fill_entry()
        self.assertEqual(entry["entry_id"][:5], "cost-")
        self.assertEqual(entry["mode"], "paper")
        self.assertEqual(entry["components"]["slippage_bps"], 5.0)
        self.assertIsNone(entry["components"]["spread_bps"])
        self.assertIsNone(entry["components"]["impact_bps"])
        self.assertEqual(entry["components"]["commission"], -1.0)
        self.assertEqual(entry["components"]["commission_bps"], 0.0909)
        self.assertEqual(entry["realized_cost_bps"], 5.0909)
        self.assertEqual(entry["model_cost_bps"], 1.0)
        self.assertEqual(entry["variance_bps"], 4.0909)
        self.assertEqual(entry["fee_basis"], "known")
        self.assertEqual(entry["model_source"], "07_strategy/06_cost_model/cost/EURUSD/2026-12-20.json")

    def test_missing_commission_is_null_not_zero(self):
        fill = make_fill(commission=None)
        write_instrument_registry(self.root)
        write_fill(self.root, fill)
        write_cost_model(self.root)
        fills, _ = load_fills(self.root, AS_OF)
        entry = build_cost_entry(
            fills[0],
            trades_by_order={},
            cost_models=load_cost_models(self.root, AS_OF),
            sizes={"EURUSD": 100000.0},
            apex_root=self.root,
        )
        self.assertIsNone(entry["components"]["commission"])
        self.assertIsNone(entry["components"]["commission_bps"])
        self.assertEqual(entry["component_basis"]["commission"], "unavailable")
        self.assertIsNone(entry["realized_cost_bps"])
        self.assertIsNone(entry["variance_bps"])
        self.assertEqual(entry["fee_basis"], "unavailable")
        self.assertEqual(entry["reason"], "commission_unavailable_or_notional_unknown")

    def test_missing_slippage_is_null(self):
        fill = make_fill(slippage_bps=None)
        write_instrument_registry(self.root)
        write_fill(self.root, fill)
        write_cost_model(self.root)
        fills, _ = load_fills(self.root, AS_OF)
        entry = build_cost_entry(
            fills[0],
            trades_by_order={},
            cost_models=load_cost_models(self.root, AS_OF),
            sizes={"EURUSD": 100000.0},
            apex_root=self.root,
        )
        self.assertIsNone(entry["realized_cost_bps"])
        self.assertIsNone(entry["variance_bps"])
        self.assertEqual(entry["reason"], "slippage_unavailable")

    def test_model_not_applied_before_its_date(self):
        fill = make_fill(deal_time="2026-12-01T10:00:00Z")
        write_instrument_registry(self.root)
        write_fill(self.root, fill)
        write_cost_model(self.root, as_of="2026-12-20")
        fills, _ = load_fills(self.root, AS_OF)
        entry = build_cost_entry(
            fills[0],
            trades_by_order={},
            cost_models=load_cost_models(self.root, AS_OF),
            sizes={"EURUSD": 100000.0},
            apex_root=self.root,
        )
        self.assertIsNone(entry["model_cost_bps"])
        self.assertIsNone(entry["model_source"])
        self.assertIsNone(entry["variance_bps"])
        self.assertEqual(entry["realized_cost_bps"], 5.0909)
        self.assertEqual(entry["reason"], "model_cost_unavailable")

    def test_model_uses_latest_prior_record(self):
        write_cost_model(self.root, as_of="2026-12-01", round_trip=2.0)
        write_cost_model(self.root, as_of="2026-12-10", round_trip=4.0)
        models = load_cost_models(self.root, AS_OF)
        chosen = model_cost_for(models, "EURUSD", "2026-12-15")
        self.assertEqual(chosen["as_of"], "2026-12-10")
        self.assertEqual(chosen["model_cost_bps"], 2.0)
        self.assertIsNone(model_cost_for(models, "EURUSD", "2026-11-30"))

    def test_future_fill_ignored(self):
        write_fill(self.root, make_fill(deal_time="2026-12-10T10:00:00Z"))
        fills, _ = load_fills(self.root, "2026-12-05")
        self.assertEqual(fills, [])

    def test_duplicate_fill_is_one_entry(self):
        write_fill(self.root, make_fill())
        write_cost_model(self.root)
        outcome = build_ledger(self.root, AS_OF)
        self.assertEqual(len(outcome["cost_entries"]), 1)
        # same input again with the ledger file on disk -> skipped
        write_ledger(self.root, outcome)
        again = build_ledger(self.root, AS_OF)
        self.assertEqual(again["cost_entries"], [])
        self.assertEqual(again["skipped_cost"], 1)

    def test_deterministic_entry_id(self):
        write_fill(self.root, make_fill())
        outcome = build_ledger(self.root, AS_OF)
        first = outcome["cost_entries"][0]["entry_id"]
        # a second independent root, same fill -> same id
        with tempfile.TemporaryDirectory() as tmp:
            root2 = Path(tmp)
            write_fill(root2, make_fill())
            second = build_ledger(root2, AS_OF)["cost_entries"][0]["entry_id"]
        self.assertEqual(first, second)


class ManualCostTests(TempRoot):
    def test_manual_row_uses_provided_fields(self):
        entry, problem = build_manual_cost_entry(
            {
                "ts": "2026-12-03T10:00:00Z",
                "instrument": "EURUSD",
                "mode": "live",
                "components": {"slippage_bps": 2.5, "commission": -2.0, "swap": 0.0},
                "lots": 1.0,
                "price": 1.1,
                "realized_cost_bps": 3.0,
                "supersedes": "cost-old",
            },
            cost_models={},
            sizes={"EURUSD": 100000.0},
            apex_root=self.root,
        )
        self.assertIsNone(problem)
        self.assertEqual(entry["realized_cost_bps"], 3.0)
        self.assertEqual(entry["supersedes"], "cost-old")
        self.assertEqual(entry["source"], "manual")
        self.assertEqual(entry["mode"], "live")
        self.assertEqual(entry["components"]["commission_bps"], 0.1818)

    def test_manual_row_rejects_bad_mode(self):
        entry, problem = build_manual_cost_entry(
            {"ts": "2026-12-03T10:00:00Z", "instrument": "EURUSD", "mode": "ghost"},
            cost_models={},
            sizes={},
            apex_root=self.root,
        )
        self.assertIsNone(entry)
        self.assertEqual(problem["reason"], "mode_invalid")

    def test_correction_appends_and_keeps_original(self):
        write_fill(self.root, make_fill())
        first = build_ledger(self.root, AS_OF)
        write_ledger(self.root, first)
        original_id = first["cost_entries"][0]["entry_id"]
        ledger_path = self.root / "09_learning_eval/08_cost_mistake_ledger/ledger/2026-12.jsonl"
        original_line = ledger_path.read_text(encoding="utf-8").splitlines()[0]

        feed = self.root / "correction.json"
        write_json(
            feed,
            [
                {
                    "ts": "2026-12-05T10:00:00Z",
                    "instrument": "EURUSD",
                    "mode": "paper",
                    "components": {"slippage_bps": 9.0, "commission": 0.0, "swap": 0.0},
                    "realized_cost_bps": 9.0,
                    "supersedes": original_id,
                }
            ],
        )
        second = build_ledger(self.root, AS_OF, cost_feed=feed)
        self.assertEqual(len(second["cost_entries"]), 1)
        write_ledger(self.root, second)
        lines = ledger_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], original_line)
        self.assertEqual(json.loads(lines[1])["supersedes"], original_id)


# ------------------------------------------------------------------ mistakes


class MistakeTests(TempRoot):
    def test_scan_routing_rejected_and_blocked(self):
        write_json(
            self.root / "08_risk_execution/04_order_routing/routing/2026-12-01/ord-1.json",
            make_routing(order_id="ord-1", status="rejected", blocked_by=["broker_rejected"]),
        )
        write_json(
            self.root / "08_risk_execution/04_order_routing/routing/2026-12-01/ord-2.json",
            make_routing(order_id="ord-2", status="blocked", blocked_by=["kill_switch_armed"]),
        )
        write_json(
            self.root / "08_risk_execution/04_order_routing/routing/2026-12-01/ord-3.json",
            make_routing(order_id="ord-3", status="simulated"),
        )
        outcome = build_ledger(self.root, AS_OF)
        by_ref = {row["ref"]["id"]: row for row in outcome["mistake_entries"]}
        self.assertEqual(set(by_ref), {"ord-1", "ord-2"})
        self.assertEqual(by_ref["ord-1"]["category"], "execution")
        self.assertEqual(by_ref["ord-1"]["severity"], "medium")
        self.assertEqual(by_ref["ord-2"]["category"], "process")
        self.assertEqual(by_ref["ord-2"]["severity"], "low")
        self.assertEqual(by_ref["ord-1"]["status"], "open")
        self.assertIsNone(by_ref["ord-1"]["lesson"])

    def test_scan_orphan_fill(self):
        write_fill(self.root, make_fill(orphan=True, order_id=None))
        outcome = build_ledger(self.root, AS_OF)
        mistakes = outcome["mistake_entries"]
        self.assertEqual(len(mistakes), 1)
        self.assertEqual(mistakes[0]["category"], "execution")
        self.assertEqual(mistakes[0]["severity"], "high")
        self.assertIn("orphan fill", mistakes[0]["description"])

    def test_scan_recon_mismatch_but_not_no_book(self):
        write_json(
            self.root / "08_risk_execution/07_position_reconciliation/recon/2026-12-02.json",
            {"as_of": "2026-12-02", "status": "mismatch", "mode": "paper", "mismatch_count": 2, "mismatches": []},
        )
        write_json(
            self.root / "08_risk_execution/07_position_reconciliation/recon/2026-12-03.json",
            {"as_of": "2026-12-03", "status": "no_book", "mode": "paper", "mismatch_count": 0, "mismatches": []},
        )
        outcome = build_ledger(self.root, AS_OF)
        mistakes = outcome["mistake_entries"]
        self.assertEqual(len(mistakes), 1)
        self.assertEqual(mistakes[0]["category"], "process")
        self.assertEqual(mistakes[0]["severity"], "high")
        self.assertEqual(mistakes[0]["ref"]["id"], "2026-12-02")

    def test_scan_audit_failure_events(self):
        events = [
            {"event_id": "e1", "ts": "2026-12-01T10:00:00Z", "type": "error", "mode": "paper", "payload": {"detail": "boom"}},
            {"event_id": "e2", "ts": "2026-12-01T10:01:00Z", "type": "confirmation_rejected", "mode": "paper", "payload": {}},
            {"event_id": "e3", "ts": "2026-12-01T10:02:00Z", "type": "kill_switch_armed", "mode": "paper", "payload": {}},
            {"event_id": "e4", "ts": "2026-12-01T10:03:00Z", "type": "broker_response", "mode": "live", "payload": {"status": "rejected"}},
            {"event_id": "e5", "ts": "2026-12-01T10:04:00Z", "type": "intent_seen", "mode": "paper", "payload": {"decision": "no_trade"}},
            {"event_id": "e6", "ts": "2026-12-01T10:05:00Z", "type": "reconciliation", "mode": "paper", "payload": {"mismatch_count": 1}},
        ]
        write_jsonl(self.root / "08_risk_execution/10_audit/audit/2026-12.jsonl", events)
        outcome = build_ledger(self.root, AS_OF)
        mistakes = {row["ref"]["id"]: row for row in outcome["mistake_entries"]}
        self.assertEqual(set(mistakes), {"e1", "e2", "e3", "e4", "e6"})
        self.assertEqual(mistakes["e1"]["category"], "process")
        self.assertEqual(mistakes["e2"]["category"], "human")
        self.assertEqual(mistakes["e3"]["category"], "risk")
        self.assertEqual(mistakes["e3"]["severity"], "high")
        self.assertEqual(mistakes["e4"]["category"], "execution")
        self.assertEqual(mistakes["e6"]["category"], "process")

    def test_future_audit_event_ignored(self):
        write_jsonl(
            self.root / "08_risk_execution/10_audit/audit/2026-12.jsonl",
            [{"event_id": "e9", "ts": "2026-12-20T10:00:00Z", "type": "error", "payload": {}}],
        )
        outcome = build_ledger(self.root, "2026-12-05")
        self.assertEqual(outcome["mistake_entries"], [])

    def test_manual_mistake_whitelist(self):
        good, problem = build_manual_mistake(
            {
                "ts": "2026-12-04T10:00:00Z",
                "category": "model",
                "severity": "high",
                "description": "stale forecast used",
                "evidence": {"ref": "06.09"},
                "loss_bps": 12.5,
                "lesson": "check as_of",
            }
        )
        self.assertIsNone(problem)
        self.assertEqual(good["status"], "open")
        self.assertEqual(good["loss_bps"], 12.5)
        self.assertEqual(good["lesson"], "check as_of")

        bad, problem = build_manual_mistake(
            {"ts": "2026-12-04T10:00:00Z", "category": "vibe", "severity": "low", "description": "x"}
        )
        self.assertIsNone(bad)
        self.assertEqual(problem["reason"], "category_not_whitelisted")

    def test_manual_mistake_dedupe(self):
        feed = self.root / "mistakes.json"
        write_json(
            feed,
            [{"ts": "2026-12-04T10:00:00Z", "category": "data", "severity": "low", "description": "gap in bars"}],
        )
        first = build_ledger(self.root, AS_OF, mistake_feed=feed)
        self.assertEqual(len(first["mistake_entries"]), 1)
        write_ledger(self.root, first)
        second = build_ledger(self.root, AS_OF, mistake_feed=feed)
        self.assertEqual(second["mistake_entries"], [])
        self.assertEqual(second["skipped_mistakes"], 1)


# --------------------------------------------------------------- attribution


class AttributionTests(TempRoot):
    def _two_trades(self, regime_rows=None):
        write_trade(
            self.root,
            make_trade(
                trade_id="tr-1",
                order_id="ord-1",
                strategy_id="strat-a",
                gross=100.0,
                fees_total=10.0,
                net=90.0,
                stop={"price": 0.9995, "bps": 5.0},
            ),
        )
        write_trade(
            self.root,
            make_trade(
                trade_id="tr-2",
                order_id="ord-2",
                strategy_id="strat-b",
                gross=-50.0,
                fees_total=5.0,
                net=-55.0,
                entry_ts="2026-11-28T10:00:00Z",
                closed_ts="2026-11-28T12:00:00Z",
                stop=None,
            ),
        )
        write_regime(
            self.root,
            rows=regime_rows
            if regime_rows is not None
            else [
                {"date": "2026-11-27", "regime": "range_calm"},
                {"date": "2026-12-01", "regime": "trend_stressed"},
            ],
        )

    def test_status_no_fills_when_empty(self):
        outcome = build_ledger(self.root, AS_OF)
        report = outcome["report"]
        self.assertEqual(report["status"], "no_fills")
        self.assertFalse(report["available"])
        self.assertEqual(outcome["cost_entries"], [])
        self.assertEqual(outcome["mistake_entries"], [])
        self.assertIsNone(report["total"]["net_bps"])
        self.assertIsNone(report["reconciliation_error_bps"])

    def test_fills_without_closed_trades(self):
        write_fill(self.root, make_fill())
        outcome = build_ledger(self.root, AS_OF)
        report = outcome["report"]
        self.assertEqual(report["status"], "no_closed_trades")
        self.assertFalse(report["available"])
        self.assertEqual(report["by_strategy"]["buckets"], {})
        self.assertEqual(report["by_risk"]["reason"], "no_closed_trades")
        self.assertTrue(report["by_cost"]["available"] is False)

    def test_full_attribution_and_reconciliation(self):
        self._two_trades()
        outcome = build_ledger(self.root, AS_OF)
        report = outcome["report"]
        self.assertEqual(report["status"], "reporting")
        self.assertTrue(report["available"])
        self.assertEqual(report["total"]["trades"], 2)
        self.assertEqual(report["total"]["net_bps"], 3.5)
        self.assertEqual(report["total"]["gross_bps"], 5.0)
        self.assertEqual(report["total"]["net_currency"], 35.0)
        self.assertEqual(report["reconciliation_error_bps"], 0.0)

        by_strategy = report["by_strategy"]["buckets"]
        self.assertEqual(by_strategy["strat-a"]["net_bps"], 9.0)
        self.assertEqual(by_strategy["strat-b"]["net_bps"], -5.5)

        self.assertEqual(report["by_regime"]["buckets"]["trend_stressed"]["trades"], 1)
        self.assertEqual(report["by_regime"]["buckets"]["range_calm"]["trades"], 1)
        self.assertTrue(report["by_regime"]["available"])

        self.assertEqual(report["by_timing"]["buckets"]["1_to_3_days"]["trades"], 1)
        self.assertEqual(report["by_timing"]["buckets"]["same_day"]["trades"], 1)

        risk = report["by_risk"]
        self.assertTrue(risk["available"])
        self.assertEqual(risk["trades_with_risk"], 1)
        self.assertEqual(risk["trades_missing_risk"], 1)
        self.assertEqual(risk["r_multiple_mean"], 1.8)
        self.assertEqual(risk["buckets"], {"gt_1R": 1})

        self.assertEqual(report["by_cost"]["fee_bps_trades"], 2)
        self.assertEqual(report["by_cost"]["fee_bps_recorded"], 1.5)

    def test_regime_after_open_is_not_used(self):
        self._two_trades(regime_rows=[{"date": "2026-12-05", "regime": "trend_calm"}])
        outcome = build_ledger(self.root, AS_OF)
        report = outcome["report"]
        self.assertEqual(report["by_regime"]["buckets"]["unassigned"]["trades"], 2)
        self.assertFalse(report["by_regime"]["available"])
        self.assertEqual(report["by_regime"]["reason"], "no_regime_record_before_open")

    def test_attribution_links_cost_entries(self):
        self._two_trades()
        write_instrument_registry(self.root)
        write_fill(self.root, make_fill(order_id="ord-1", fill_id="fill-a", deal_time="2026-12-01T10:00:00Z"))
        write_cost_model(self.root, as_of="2026-12-01", round_trip=2.0)
        outcome = build_ledger(self.root, AS_OF)
        by_cost = outcome["report"]["by_cost"]
        self.assertTrue(by_cost["available"])
        self.assertEqual(by_cost["entries"], 1)
        self.assertEqual(by_cost["trades_with_cost"], 1)
        self.assertEqual(by_cost["trades_missing_cost"], 1)
        self.assertEqual(by_cost["realized_cost_bps"], 5.0909)
        self.assertEqual(by_cost["model_cost_bps"], 1.0)

    def test_regime_at_picks_latest_prior(self):
        write_regime(
            self.root,
            rows=[{"date": "2026-11-01", "regime": "a"}, {"date": "2026-12-01", "regime": "b"}],
        )
        history = load_regime_history(self.root, AS_OF)
        self.assertEqual(regime_at(history, "EURUSD", "2026-12-02"), "b")
        self.assertIsNone(regime_at(history, "EURUSD", "2026-10-01"))

    def test_future_trade_closed_after_as_of_not_closed(self):
        self._two_trades()
        outcome = build_ledger(self.root, "2026-12-01")
        report = outcome["report"]
        # tr-2 closed 11-28 <= as_of counts; tr-1 closed 12-02 is still open on 12-01
        self.assertEqual(report["total"]["trades"], 1)
        self.assertEqual(report["by_strategy"]["buckets"]["strat-b"]["net_bps"], -5.5)


# ------------------------------------------------------------------ write/IO


class WriteTests(TempRoot):
    def test_write_creates_month_files_and_report(self):
        write_instrument_registry(self.root)
        write_fill(self.root, make_fill())
        write_cost_model(self.root)
        outcome = build_ledger(self.root, AS_OF)
        result = write_ledger(self.root, outcome)
        self.assertTrue(result["written"])
        ledger_path = self.root / "09_learning_eval/08_cost_mistake_ledger/ledger/2026-12.jsonl"
        report_path = self.root / "09_learning_eval/08_cost_mistake_ledger/attribution" / f"{AS_OF}.json"
        self.assertTrue(ledger_path.exists())
        self.assertTrue(report_path.exists())
        lines = ledger_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        entry = json.loads(lines[0])
        self.assertEqual(entry["schema"], COST_LEDGER)
        validate(entry)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], ATTRIBUTION_REPORT)
        validate(report)
        self.assertFalse((self.root / "09_learning_eval/08_cost_mistake_ledger/mistakes/2026-12.jsonl").exists())

    def test_rewrite_report_is_duplicate_skipped(self):
        write_instrument_registry(self.root)
        write_fill(self.root, make_fill())
        write_cost_model(self.root)
        outcome = build_ledger(self.root, AS_OF)
        write_ledger(self.root, outcome)
        again = build_ledger(self.root, AS_OF)
        result = write_ledger(self.root, again)
        self.assertFalse(result["written"])
        self.assertFalse(result["report"]["written"])
        report = json.loads(
            (self.root / "09_learning_eval/08_cost_mistake_ledger/attribution" / f"{AS_OF}.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(report["ledger"]["entries"], 1)

    def test_existing_ledger_lines_survive(self):
        ledger_dir = self.root / "09_learning_eval/08_cost_mistake_ledger/ledger"
        write_jsonl(
            ledger_dir / "2026-11.jsonl",
            [
                {
                    "entry_id": "cost-old",
                    "ts": "2026-11-15T10:00:00Z",
                    "schema": COST_LEDGER,
                    "components": {},
                }
            ],
        )
        write_fill(self.root, make_fill())
        outcome = build_ledger(self.root, AS_OF)
        write_ledger(self.root, outcome)
        nov_lines = (ledger_dir / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(nov_lines), 1)
        self.assertEqual(json.loads(nov_lines[0])["entry_id"], "cost-old")


# ------------------------------------------------------------------ run tool


class RunToolTests(unittest.TestCase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(APEX / "_tools" / "run_cost_mistake_ledger.py"), *args],
            capture_output=True,
            text=True,
            cwd=str(APEX),
        )

    def test_bad_date_exits_2(self):
        result = self._run("--date", "not-a-date")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unusable input", result.stdout)

    def test_real_tree_out_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run("--date", AS_OF, "--out", tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("status: no_fills", result.stdout)
            self.assertIn("cost entries: 0", result.stdout)
            self.assertIn("mistakes: 0", result.stdout)
            report_path = Path(tmp) / "attribution" / f"{AS_OF}.json"
            self.assertTrue(report_path.exists())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], ATTRIBUTION_REPORT)
            self.assertEqual(report["status"], "no_fills")
            self.assertFalse(report["available"])
            self.assertIsNone(report["total"]["net_bps"])
            self.assertFalse((Path(tmp) / "ledger" / "2026-12.jsonl").exists())

            again = self._run("--date", AS_OF, "--out", tmp)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn("duplicate skipped", again.stdout)

    def test_manual_feeds_via_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            costs = tmp_path / "costs.json"
            mistakes = tmp_path / "mistakes.json"
            write_json(
                costs,
                [
                    {
                        "ts": "2026-12-03T10:00:00Z",
                        "instrument": "EURUSD",
                        "mode": "paper",
                        "components": {"slippage_bps": 2.0, "commission": 0.0, "swap": 0.0},
                        "realized_cost_bps": 2.0,
                    }
                ],
            )
            write_json(
                mistakes,
                [{"ts": "2026-12-03T10:00:00Z", "category": "process", "severity": "low", "description": "late review"}],
            )
            out = tmp_path / "out"
            result = self._run("--date", AS_OF, "--out", str(out), "--costs", str(costs), "--mistakes", str(mistakes))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("cost entries: 1", result.stdout)
            self.assertIn("mistakes: 1", result.stdout)
            self.assertTrue((out / "ledger" / "2026-12.jsonl").exists())
            self.assertTrue((out / "mistakes" / "2026-12.jsonl").exists())

            costs_bad = tmp_path / "missing.json"
            bad = self._run("--date", AS_OF, "--out", str(out), "--costs", str(costs_bad))
            self.assertEqual(bad.returncode, 2)

    def test_real_capture_2026_12_29(self):
        outcome = build_ledger(APEX, AS_OF)
        report = outcome["report"]
        self.assertEqual(report["status"], "no_fills")
        self.assertFalse(report["available"])
        self.assertEqual(outcome["cost_entries"], [])
        self.assertEqual(outcome["mistake_entries"], [])
        self.assertEqual(report["ledger"]["entries"], 0)
        self.assertEqual(report["mistakes"]["entries"], 0)
        self.assertIsNone(report["reconciliation_error_bps"])
        self.assertEqual(report["by_risk"]["available"], False)
        self.assertGreaterEqual(report["inputs"]["audit_events"], 3)
        self.assertEqual(report["inputs"]["cost_models"], {"EURUSD": "2026-12-20", "XAUUSD": "2026-12-20"})


if __name__ == "__main__":
    unittest.main()
