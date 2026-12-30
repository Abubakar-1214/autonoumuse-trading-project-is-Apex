"""Tests for 09_learning_eval/07_track_record.

Sab se ahem baatein:

    * 0 fills / 0 trades -> status no_track_record, realized_pnl None, available False
    * mode split: paper, micro_live, live counters alag; paper + live kabhi combined nahi
    * minimum sample: n_trades < min_trades -> insufficient_sample, charon metrics None
    * equity: 1 point -> peak/drawdown None; >= 2 points -> computed; 0 points -> unavailable
    * point-in-time: future fill / trade close / snapshot / replay / mode state ignore hote
    * backtest comparison: sample_ok + same-strategy replay -> delta; warna unavailable
    * schema + index + write dedupe
    * run tool (real tree, --out tmp) + real capture (2026-12-29 data)
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "07_track_record"))

from records import (  # noqa: E402
    SCHEMAS,
    TRACKRECORD_DAY,
    TRACKRECORD_INDEX,
    TRACKRECORD_STRATEGY,
    validate,
)
from track_record import (  # noqa: E402
    TrackRecordSpec,
    build_index,
    build_track_record,
    compare_backtest,
    default_as_of,
    equity_block,
    load_account_snapshots,
    load_fills,
    load_mode_state,
    load_replays,
    load_trades,
    realized_pnl_block,
    write_track_record,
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
    deal_time="2026-12-01T10:00:00Z",
    mode="paper",
    deal_entry="in",
    slippage_bps=5.0,
    order_id="ord-1",
    instrument="EURUSD",
):
    return {
        "fill_id": fill_id,
        "order_id": order_id,
        "mode": mode,
        "instrument": instrument,
        "side": "long",
        "lots": 1.0,
        "price": 1.1,
        "commission": -1.0,
        "swap": 0.0,
        "deal_time": deal_time,
        "deal_entry": deal_entry,
        "slippage_bps": slippage_bps,
        "fill_basis": "simulated_quote",
        "orphan": False,
    }


def make_trade(
    trade_id="tr-1",
    strategy_id="strat-a",
    mode="paper",
    opened_at="2026-12-01T10:00:00Z",
    closed_at="2026-12-02T10:00:00Z",
    state="closed",
    entry_price=1.0,
    closed_lots=1.0,
    contract_size=100000.0,
    gross=100.0,
    fees_total=0.0,
    net=100.0,
    currency="USD",
    fill_ids=("fill-1",),
):
    return {
        "trade_id": trade_id,
        "order_id": "ord-1",
        "instrument": "EURUSD",
        "direction": "long",
        "strategy_id": strategy_id,
        "mode": mode,
        "entry": {"price": entry_price, "lots": closed_lots, "value": entry_price * closed_lots, "fills": len(fill_ids)},
        "fills": [{"fill_id": fid, "lots": 1.0, "price": entry_price, "ts": opened_at} for fid in fill_ids],
        "exits": [],
        "lots": closed_lots,
        "remaining_lots": 0.0 if closed_at else closed_lots,
        "closed_lots": closed_lots,
        "exit_price": 1.1 if closed_at else None,
        "exit_reason": "take_profit" if closed_at else None,
        "pnl": {
            "gross": gross,
            "net": net,
            "fees_total": fees_total,
            "currency": currency,
            "contract_size": contract_size,
        },
        "state": state,
        "opened_at": opened_at,
        "closed_at": closed_at,
    }


def make_snapshot(as_of="2026-12-29T23:59:59Z", equity=1000.0, currency="USD", available=True):
    return {
        "as_of": as_of,
        "available": available,
        "currency": currency,
        "equity": equity,
    }


def make_mode(mode="paper", as_of="2026-12-29T10:00:00+00:00", live_allowed=False):
    return {"as_of": as_of, "available": True, "mode": mode, "live_allowed": live_allowed}


class Tree:
    """A throwaway apex-shaped directory with the sources the component reads."""

    def __init__(self, tmp):
        self.root = Path(tmp)
        self.fills = self.root / "08_risk_execution/05_fill_tracking/fills"
        self.trades = self.root / "08_risk_execution/06_trade_lifecycle/trades"
        self.states = self.root / "08_risk_execution/06_trade_lifecycle/state"
        self.accounts = self.root / "08_risk_execution/07_position_reconciliation/recon/account"
        self.audit = self.root / "08_risk_execution/10_audit/audit"
        self.decisions = self.root / "07_strategy/10_decision_gate/decision"
        self.library = self.root / "07_strategy/04_strategy_library/library"
        self.replays = self.root / "09_learning_eval/03_backtest_replay/replays"
        self.mode_path = self.root / "08_risk_execution/09_mode_gate/state/mode.json"
        self.out = self.root / "out"

    def add_fill_rows(self, date, rows):
        write_jsonl(self.fills / f"{date}.jsonl", rows)

    def add_trade(self, trade):
        write_json(self.trades / f"{trade['trade_id']}.json", trade)

    def add_state(self, order_id, doc):
        write_json(self.states / f"{order_id}.json", doc)

    def add_account(self, date, doc):
        write_json(self.accounts / f"{date}.json", doc)

    def set_mode(self, doc):
        write_json(self.mode_path, doc)

    def add_replay(self, replay_id, doc):
        write_json(self.replays / f"{replay_id}.json", doc)

    def add_library(self, index, specs=None):
        write_json(self.library / "index.json", index)
        for spec in specs or []:
            write_json(self.library / f"{spec['id']}.json", spec)


# ------------------------------------------------------------- schema tests


class TestSchemaRegistration(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertEqual(TRACKRECORD_DAY, "apex.trackrecord.day/v1")
        self.assertEqual(TRACKRECORD_STRATEGY, "apex.trackrecord.strategy/v1")
        self.assertEqual(TRACKRECORD_INDEX, "apex.trackrecord.index/v1")
        for schema in (TRACKRECORD_DAY, TRACKRECORD_STRATEGY, TRACKRECORD_INDEX):
            self.assertIn(schema, SCHEMAS)

    def test_day_record_validates_with_real_data(self):
        outcome = build_track_record(APEX, AS_OF)
        record = outcome["record"]
        record["schema"] = TRACKRECORD_DAY
        record["schema_version"] = 1
        self.assertIs(validate(record), record)
        self.assertEqual(record["schema"], TRACKRECORD_DAY)

    def test_strategy_record_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade())
            outcome = build_track_record(tree.root, AS_OF)
            self.assertEqual(len(outcome["strategies"]), 1)
            rec = dict(outcome["strategies"][0])
            rec["schema"] = TRACKRECORD_STRATEGY
            rec["schema_version"] = 1
            validate(rec)
            self.assertEqual(rec["schema"], TRACKRECORD_STRATEGY)

    def test_missing_required_key_rejected(self):
        outcome = build_track_record(APEX, AS_OF)
        record = dict(outcome["record"])
        record.pop("counts")
        record["schema"] = TRACKRECORD_DAY
        record["schema_version"] = 1
        with self.assertRaises(ValueError):
            validate(record)


# ------------------------------------------------------------ real captures


class TestRealCapture(unittest.TestCase):
    def test_real_day_record_is_no_track_record(self):
        outcome = build_track_record(APEX, AS_OF)
        record = outcome["record"]
        self.assertEqual(outcome["status"], "no_track_record")
        self.assertEqual(record["status"], "no_track_record")
        self.assertFalse(record["available"])
        self.assertIsNone(record["realized_pnl"])
        self.assertEqual(record["mode"], "paper")
        for metric in ("fills", "trades", "closed_trades", "open_trades"):
            self.assertEqual(record["counts"][metric], {"paper": 0, "micro_live": 0, "live": 0})
        self.assertEqual(record["live_trades_completed"], {"micro_live": 0, "live": 0, "total": 0})
        self.assertFalse(record["live_track_record"])
        self.assertEqual(record["by_strategy"], [])
        self.assertEqual(outcome["strategies"], [])
        self.assertIn("no track record", record["reason"])

    def test_real_equity_single_point(self):
        outcome = build_track_record(APEX, AS_OF)
        equity = outcome["record"]["equity"]
        self.assertTrue(equity["available"])
        self.assertEqual(equity["value"], 5826362.0)
        self.assertEqual(equity["currency"], "USD")
        self.assertEqual(equity["basis"], "account_snapshot")
        self.assertEqual(equity["points"], 1)
        self.assertIsNone(equity["peak_equity"])
        self.assertIsNone(equity["drawdown_pct"])
        self.assertEqual(equity["reason"], "need_at_least_2_equity_points")

    def test_real_decisions_and_audit(self):
        record = build_track_record(APEX, AS_OF)["record"]
        self.assertEqual(record["decisions"]["records"], 2)
        self.assertEqual(record["decisions"]["intents"], 0)
        self.assertEqual(record["decisions"]["by_decision"], {"no_trade": 2})
        self.assertGreaterEqual(record["audit"]["events"], 3)
        self.assertEqual(record["audit"]["fill_events"], 0)
        self.assertEqual(record["audit"]["trade_events"], 0)

    def test_real_as_of_before_snapshot_ignores_future_sources(self):
        record = build_track_record(APEX, "2026-12-24")["record"]
        self.assertFalse(record["equity"]["available"])
        self.assertEqual(record["equity"]["reason"], "no_account_snapshot")
        self.assertIsNone(record["mode"])
        self.assertFalse(record["mode_state"]["available"])
        self.assertEqual(record["mode_state"]["reason"], "mode_state_after_as_of")
        self.assertEqual(record["decisions"]["records"], 2)
        # only the two 2026-12-24 intent_seen events are on or before 2026-12-24;
        # the mode_change and reconciliation events are dated 2026-12-29
        self.assertEqual(record["audit"]["events"], 2)

    def test_real_library_empty_and_comparison_unavailable(self):
        record = build_track_record(APEX, AS_OF)["record"]
        self.assertEqual(record["library"]["state"], "empty")
        self.assertEqual(record["library"]["total"], 0)
        self.assertEqual(record["backtest_comparison"], {"available": False, "reason": "no_strategy_history"})

    def test_real_default_as_of_is_latest_data_date(self):
        day = default_as_of(APEX, today="2026-12-29")
        self.assertEqual(day, "2026-12-29")
        self.assertGreaterEqual(default_as_of(APEX, today="2026-12-28"), "2026-12-24")

    def test_real_day_record_deterministic(self):
        first = build_track_record(APEX, AS_OF)["record"]
        second = build_track_record(APEX, AS_OF)["record"]
        self.assertEqual(first, second)


# ------------------------------------------------------------------ counts


class TestCountsAndModeSplit(unittest.TestCase):
    def test_zero_activity_no_track_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            outcome = build_track_record(tree.root, AS_OF)
            record = outcome["record"]
            self.assertEqual(record["status"], "no_track_record")
            self.assertFalse(record["available"])
            self.assertIsNone(record["realized_pnl"])
            self.assertFalse(record["equity"]["available"])
            self.assertEqual(record["equity"]["points"], 0)

    def test_mode_split_never_mixed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_fill_rows("2026-12-01", [make_fill("fill-1", mode="paper"), make_fill("fill-2", mode="live")])
            tree.add_fill_rows("2026-12-02", [make_fill("fill-3", mode="live", order_id="ord-2")])
            tree.add_trade(make_trade("tr-1", mode="paper", fill_ids=("fill-1",)))
            tree.add_trade(make_trade("tr-2", mode="live", fill_ids=("fill-2",), opened_at="2026-12-01T11:00:00Z", closed_at="2026-12-02T11:00:00Z"))
            tree.add_trade(
                make_trade(
                    "tr-3",
                    mode="live",
                    closed_at=None,
                    state="open",
                    gross=None,
                    net=None,
                    fees_total=None,
                    fill_ids=("fill-3",),
                    opened_at="2026-12-03T11:00:00Z",
                )
            )
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["status"], "insufficient_sample")
            self.assertTrue(record["available"])
            self.assertEqual(record["counts"]["fills"], {"paper": 1, "micro_live": 0, "live": 2})
            self.assertEqual(record["counts"]["trades"], {"paper": 1, "micro_live": 0, "live": 2})
            self.assertEqual(record["counts"]["closed_trades"], {"paper": 1, "micro_live": 0, "live": 1})
            self.assertEqual(record["open_positions"], {"paper": 0, "micro_live": 0, "live": 1})
            self.assertEqual(record["live_trades_completed"], {"micro_live": 0, "live": 1, "total": 1})
            self.assertTrue(record["live_track_record"])
            realized = record["realized_pnl"]
            self.assertEqual(realized["paper"]["closed_trades"], 1)
            self.assertEqual(realized["paper"]["net"], 100.0)
            self.assertEqual(realized["live"]["closed_trades"], 1)
            self.assertEqual(realized["live"]["net"], 100.0)
            self.assertFalse(realized["micro_live"]["available"])
            self.assertEqual(realized["micro_live"]["reason"], "no_closed_trades")

    def test_invalid_mode_not_counted_anywhere(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_fill_rows("2026-12-01", [make_fill("fill-1", mode="demo")])
            trade = make_trade("tr-1")
            trade["mode"] = "demo"
            tree.add_trade(trade)
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["status"], "no_track_record")
            self.assertEqual(record["counts"]["fills"], {"paper": 0, "micro_live": 0, "live": 0})
            self.assertEqual(record["data_quality"]["fills_without_mode"], 1)
            self.assertEqual(record["data_quality"]["trades_without_mode"], 1)
            self.assertEqual(record["data_quality"]["fill_problems"][0]["reason"], "mode_invalid")
            self.assertEqual(record["data_quality"]["trade_problems"][0]["reason"], "mode_invalid")

    def test_fill_problem_lines_are_reported_not_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            good = make_fill("fill-ok")
            no_id = make_fill("x")
            no_id.pop("fill_id")
            no_time = make_fill("fill-no-time")
            no_time.pop("deal_time")
            tree.add_fill_rows("2026-12-01", [good, "{not json", no_id, no_time])
            fills, meta = load_fills(tree.root, AS_OF)
            self.assertEqual([f["fill_id"] for f in fills], ["fill-ok"])
            reasons = sorted(p["reason"] for p in meta["problems"])
            self.assertEqual(reasons, ["deal_time_missing", "fill_id_missing", "invalid_json"])
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(len(record["data_quality"]["fill_problems"]), 3)

    def test_missing_mode_marks_fill_but_keeps_it_out_of_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            fill = make_fill("fill-1")
            fill["mode"] = None
            tree.add_fill_rows("2026-12-01", [fill])
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["counts"]["fills"], {"paper": 0, "micro_live": 0, "live": 0})
            self.assertEqual(record["data_quality"]["fills_without_mode"], 1)
            self.assertEqual(record["status"], "no_track_record")


# ------------------------------------------------------------ realized pnl


class TestRealizedPnl(unittest.TestCase):
    def test_missing_fees_keep_net_null_never_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            trade = make_trade("tr-1", gross=100.0, fees_total=None, net=None)
            tree.add_trade(trade)
            record = build_track_record(tree.root, AS_OF)["record"]
            realized = record["realized_pnl"]
            self.assertTrue(realized["paper"]["available"])
            self.assertEqual(realized["paper"]["gross"], 100.0)
            self.assertIsNone(realized["paper"]["fees_total"])
            self.assertIsNone(realized["paper"]["net"])

    def test_currency_mix_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1", currency="USD"))
            tree.add_trade(make_trade("tr-2", currency="EUR", opened_at="2026-12-01T11:00:00Z", closed_at="2026-12-03T11:00:00Z", fill_ids=("fill-2",)))
            record = build_track_record(tree.root, AS_OF)["record"]
            paper = record["realized_pnl"]["paper"]
            self.assertFalse(paper["available"])
            self.assertEqual(paper["reason"], "mixed_currency")
            self.assertIsNone(paper["net"])
            self.assertEqual(paper["closed_trades"], 2)

    def test_no_closed_trades_none(self):
        self.assertIsNone(realized_pnl_block([], TrackRecordSpec()))

    def test_open_trade_not_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1", closed_at="2026-12-30T10:00:00Z", state="open", net=None, gross=None, fees_total=None))
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["status"], "insufficient_sample")
            self.assertEqual(record["counts"]["closed_trades"], {"paper": 0, "micro_live": 0, "live": 0})
            self.assertEqual(record["open_positions"], {"paper": 1, "micro_live": 0, "live": 0})
            self.assertIsNone(record["realized_pnl"])


# ------------------------------------------------------------------ equity


class TestEquity(unittest.TestCase):
    def test_no_snapshots(self):
        block = equity_block([])
        self.assertFalse(block["available"])
        self.assertEqual(block["points"], 0)
        self.assertEqual(block["reason"], "no_account_snapshot")

    def test_one_point_no_drawdown(self):
        snaps = [{"date": AS_OF, "as_of": AS_OF + "T23:59:59Z", "equity": 5000.0, "currency": "USD", "available": True, "source": "x"}]
        block = equity_block(snaps)
        self.assertTrue(block["available"])
        self.assertEqual(block["points"], 1)
        self.assertEqual(block["value"], 5000.0)
        self.assertIsNone(block["peak_equity"])
        self.assertIsNone(block["drawdown_pct"])
        self.assertEqual(block["reason"], "need_at_least_2_equity_points")

    def test_two_points_compute_drawdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_account("2026-12-28", make_snapshot("2026-12-28T23:59:59Z", 1000.0))
            tree.add_account("2026-12-29", make_snapshot("2026-12-29T23:59:59Z", 900.0))
            block = build_track_record(tree.root, AS_OF)["record"]["equity"]
            self.assertEqual(block["points"], 2)
            self.assertEqual(block["value"], 900.0)
            self.assertEqual(block["peak_equity"], 1000.0)
            self.assertEqual(block["drawdown_pct"], 10.0)
            self.assertIsNone(block["reason"])

    def test_future_snapshot_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_account("2026-12-28", make_snapshot("2026-12-28T23:59:59Z", 1000.0))
            tree.add_account("2026-12-30", make_snapshot("2026-12-30T23:59:59Z", 500.0))
            snaps = load_account_snapshots(tree.root, AS_OF)
            self.assertEqual([s["date"] for s in snaps], ["2026-12-28"])
            block = equity_block(snaps)
            self.assertEqual(block["points"], 1)
            self.assertEqual(block["value"], 1000.0)


# --------------------------------------------------------- strategy metrics


class TestStrategyMetrics(unittest.TestCase):
    def _tree_with_three_trades(self, min_trades=3):
        tmp = tempfile.TemporaryDirectory()
        tree = Tree(tmp.name)
        trades = [
            make_trade("tr-1", gross=100.0, net=100.0, fees_total=0.0, closed_at="2026-12-02T10:00:00Z", fill_ids=("fill-1",)),
            make_trade("tr-2", gross=-200.0, net=-200.0, fees_total=0.0, closed_at="2026-12-03T10:00:00Z", fill_ids=("fill-2",), opened_at="2026-12-01T11:00:00Z"),
            make_trade("tr-3", gross=300.0, net=300.0, fees_total=0.0, closed_at="2026-12-04T10:00:00Z", fill_ids=("fill-3",), opened_at="2026-12-01T12:00:00Z"),
        ]
        for trade in trades:
            tree.add_trade(trade)
        tree.add_fill_rows(
            "2026-12-01",
            [
                make_fill("fill-1", slippage_bps=4.0),
                make_fill("fill-2", slippage_bps=5.0, order_id="ord-2"),
                make_fill("fill-3", slippage_bps=6.0, order_id="ord-3"),
                make_fill("fill-out", deal_entry="out", slippage_bps=99.0, order_id="ord-1"),
            ],
        )
        return tmp, tree

    def test_metrics_computed_when_sample_ok(self):
        tmp, tree = self._tree_with_three_trades()
        try:
            outcome = build_track_record(tree.root, AS_OF, spec=TrackRecordSpec(min_trades=3))
            record = outcome["record"]
            self.assertEqual(record["status"], "reporting")
            self.assertTrue(record["available"])
            self.assertEqual(len(outcome["strategies"]), 1)
            strat = outcome["strategies"][0]
            self.assertEqual(strat["strategy_id"], "strat-a")
            self.assertEqual(strat["mode"], "paper")
            self.assertEqual(strat["n_trades"], 3)
            self.assertTrue(strat["sample_ok"])
            self.assertEqual(strat["status"], "reporting")
            self.assertIsNone(strat["metrics_reason"])
            # per-trade net bps: +10, -20, +30 over notional 100000
            self.assertEqual(strat["net_edge_bps"], 6.6667)
            self.assertEqual(strat["hit_rate"], 0.6667)
            self.assertEqual(strat["max_drawdown_bps"], 20.0)
            self.assertEqual(strat["avg_slippage_bps"], 5.0)
            self.assertEqual(strat["evidence"]["fills_count"], 3)
            self.assertEqual(strat["evidence"]["closed_trade_ids"], ["tr-1", "tr-2", "tr-3"])
            self.assertEqual(strat["evidence"]["notional"], 300000.0)
        finally:
            tmp.cleanup()

    def test_below_min_sample_metrics_null(self):
        tmp, tree = self._tree_with_three_trades()
        try:
            outcome = build_track_record(tree.root, AS_OF, spec=TrackRecordSpec(min_trades=30))
            strat = outcome["strategies"][0]
            self.assertEqual(outcome["record"]["status"], "insufficient_sample")
            self.assertFalse(strat["sample_ok"])
            self.assertEqual(strat["status"], "insufficient_sample")
            self.assertEqual(strat["metrics_reason"], "insufficient_sample")
            for key in ("net_edge_bps", "hit_rate", "max_drawdown_bps", "avg_slippage_bps"):
                self.assertIsNone(strat[key])
        finally:
            tmp.cleanup()

    def test_pnl_unavailable_blocks_net_metrics(self):
        tmp, tree = self._tree_with_three_trades()
        try:
            trade = make_trade("tr-2", gross=-200.0, net=None, fees_total=None, closed_at="2026-12-03T10:00:00Z", fill_ids=("fill-2",))
            tree.add_trade(trade)
            strat = build_track_record(tree.root, AS_OF, spec=TrackRecordSpec(min_trades=3))["strategies"][0]
            self.assertEqual(strat["status"], "reporting")
            self.assertEqual(strat["metrics_reason"], "pnl_unavailable")
            self.assertIsNone(strat["net_edge_bps"])
            self.assertIsNone(strat["hit_rate"])
            self.assertIsNone(strat["max_drawdown_bps"])
        finally:
            tmp.cleanup()

    def test_slippage_missing_metric_reason(self):
        tmp, tree = self._tree_with_three_trades()
        try:
            for name in tree.fills.glob("*.jsonl"):
                name.unlink()
            strat = build_track_record(tree.root, AS_OF, spec=TrackRecordSpec(min_trades=3))["strategies"][0]
            self.assertEqual(strat["status"], "reporting")
            self.assertIsNone(strat["avg_slippage_bps"])
            self.assertEqual(strat["metrics_reason"], "slippage_unavailable")
            self.assertEqual(strat["net_edge_bps"], 6.6667)
        finally:
            tmp.cleanup()

    def test_strategy_mode_separation_two_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1", mode="paper"))
            tree.add_trade(make_trade("tr-2", mode="live", opened_at="2026-12-01T11:00:00Z", closed_at="2026-12-03T11:00:00Z", fill_ids=("fill-2",)))
            outcome = build_track_record(tree.root, AS_OF, spec=TrackRecordSpec(min_trades=30))
            pairs = sorted((r["strategy_id"], r["mode"]) for r in outcome["strategies"])
            self.assertEqual(pairs, [("strat-a", "live"), ("strat-a", "paper")])
            result = write_track_record(tree.root, outcome, out_dir=tree.out)
            paths = sorted(Path(item["path"]).name for item in result["strategies"])
            self.assertEqual(paths, ["strat-a.live.json", "strat-a.paper.json"])

    def test_unassigned_strategy_bucket(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1", strategy_id=None))
            outcome = build_track_record(tree.root, AS_OF)
            self.assertEqual(outcome["strategies"][0]["strategy_id"], "unassigned")

    def test_library_spec_without_trades_no_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.set_mode(make_mode("paper", as_of="2026-12-28T10:00:00+00:00"))
            tree.add_library({"library_state": "specs"}, [{"id": "strat-x", "instrument": "EURUSD"}])
            outcome = build_track_record(tree.root, AS_OF)
            self.assertEqual(len(outcome["strategies"]), 1)
            strat = outcome["strategies"][0]
            self.assertEqual(strat["strategy_id"], "strat-x")
            self.assertEqual(strat["mode"], "paper")
            self.assertEqual(strat["status"], "no_history")
            self.assertEqual(strat["n_trades"], 0)
            self.assertFalse(strat["sample_ok"])
            self.assertIsNone(strat["net_edge_bps"])

    def test_library_spec_already_traded_not_duplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.set_mode(make_mode("paper", as_of="2026-12-28T10:00:00+00:00"))
            tree.add_trade(make_trade("tr-1"))
            tree.add_library({"library_state": "specs"}, [{"id": "strat-a", "instrument": "EURUSD"}])
            outcome = build_track_record(tree.root, AS_OF)
            self.assertEqual(len(outcome["strategies"]), 1)
            self.assertEqual(outcome["strategies"][0]["status"], "insufficient_sample")


# ----------------------------------------------------- backtest comparison


class TestBacktestComparison(unittest.TestCase):
    def test_compare_delta(self):
        replays = [
            {"replay_id": "r1", "strategy_id": "strat-a", "as_of": "2026-12-05", "net_edge_bps": 4.0, "hypothesis_id": None, "source": "x"}
        ]
        result = compare_backtest("strat-a", True, 6.6667, replays)
        self.assertTrue(result["available"])
        self.assertEqual(result["delta_bps"], 2.6667)
        self.assertTrue(result["live_better"])
        self.assertEqual(result["replay_id"], "r1")

    def test_compare_unavailable_reasons(self):
        self.assertEqual(compare_backtest("strat-a", False, None, [])["reason"], "insufficient_sample")
        self.assertEqual(compare_backtest("strat-a", True, 5.0, [])["reason"], "no_replay_for_strategy")

    def test_comparison_uses_point_in_time_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            for idx, day in enumerate(("2026-12-02", "2026-12-03", "2026-12-04"), start=1):
                tree.add_trade(
                    make_trade(
                        f"tr-{idx}",
                        gross=[100.0, -200.0, 300.0][idx - 1],
                        net=[100.0, -200.0, 300.0][idx - 1],
                        fees_total=0.0,
                        closed_at=f"{day}T10:00:00Z",
                        fill_ids=(f"fill-{idx}",),
                        opened_at="2026-12-01T10:00:00Z",
                    )
                )
            tree.add_fill_rows(
                "2026-12-01",
                [
                    make_fill("fill-1", slippage_bps=5.0),
                    make_fill("fill-2", slippage_bps=5.0, order_id="ord-2"),
                    make_fill("fill-3", slippage_bps=5.0, order_id="ord-3"),
                ],
            )
            tree.add_replay(
                "r1",
                {
                    "replay_id": "r1",
                    "strategy_id": "strat-a",
                    "hypothesis_id": None,
                    "as_of": "2026-12-05",
                    "status": "completed",
                    "metrics": {"net_edge_bps": 4.0},
                },
            )
            tree.add_replay(
                "r2",
                {
                    "replay_id": "r2",
                    "strategy_id": "strat-a",
                    "hypothesis_id": None,
                    "as_of": "2026-12-31",
                    "status": "completed",
                    "metrics": {"net_edge_bps": 999.0},
                },
            )
            # r2 is after as_of -> ignored
            replays = load_replays(tree.root, AS_OF)
            self.assertEqual([r["replay_id"] for r in replays], ["r1"])
            outcome = build_track_record(tree.root, AS_OF, spec=TrackRecordSpec(min_trades=3))
            strat = outcome["strategies"][0]
            comparison = strat["evidence"]["backtest_comparison"]
            self.assertTrue(comparison["available"])
            self.assertEqual(comparison["delta_bps"], 2.6667)
            day_cmp = outcome["record"]["backtest_comparison"]
            self.assertTrue(day_cmp["available"])
            self.assertEqual(len(day_cmp["strategies"]), 1)

    def test_comparison_unavailable_without_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            for idx, day in enumerate(("2026-12-02", "2026-12-03", "2026-12-04"), start=1):
                tree.add_trade(
                    make_trade(
                        f"tr-{idx}",
                        closed_at=f"{day}T10:00:00Z",
                        fill_ids=(f"fill-{idx}",),
                        opened_at="2026-12-01T10:00:00Z",
                    )
                )
            tree.add_fill_rows(
                "2026-12-01",
                [make_fill(f"fill-{idx}", slippage_bps=5.0, order_id=f"ord-{idx}") for idx in (1, 2, 3)],
            )
            outcome = build_track_record(tree.root, AS_OF, spec=TrackRecordSpec(min_trades=3))
            self.assertEqual(
                outcome["record"]["backtest_comparison"],
                {"available": False, "reason": "no_replay_for_strategy"},
            )


# ------------------------------------------------------------------ point in time


class TestPointInTime(unittest.TestCase):
    def test_future_fill_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_fill_rows("2026-12-01", [make_fill("fill-1", deal_time="2026-12-01T10:00:00Z")])
            tree.add_fill_rows("2026-12-30", [make_fill("fill-2", deal_time="2026-12-30T10:00:00Z")])
            fills, _meta = load_fills(tree.root, AS_OF)
            self.assertEqual([f["fill_id"] for f in fills], ["fill-1"])
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["counts"]["fills"]["paper"], 1)

    def test_trade_opened_after_as_of_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1", opened_at="2026-12-30T10:00:00Z", closed_at="2026-12-31T10:00:00Z"))
            record = build_track_record(tree.root, "2026-12-29")["record"]
            self.assertEqual(record["status"], "no_track_record")
            self.assertEqual(record["counts"]["trades"], {"paper": 0, "micro_live": 0, "live": 0})

    def test_trade_closed_after_as_of_is_open_at_as_of(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1", opened_at="2026-12-20T10:00:00Z", closed_at="2026-12-30T10:00:00Z"))
            record = build_track_record(tree.root, "2026-12-29")["record"]
            self.assertEqual(record["counts"]["closed_trades"]["paper"], 0)
            self.assertEqual(record["counts"]["open_trades"]["paper"], 1)
            self.assertIsNone(record["realized_pnl"])
            # on 2026-12-30 the same trade is closed
            later = build_track_record(tree.root, "2026-12-30")["record"]
            self.assertEqual(later["counts"]["closed_trades"]["paper"], 1)
            self.assertEqual(later["counts"]["open_trades"]["paper"], 0)
            self.assertIsNotNone(later["realized_pnl"])

    def test_future_mode_state_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.set_mode(make_mode("live", as_of="2026-12-30T10:00:00+00:00"))
            info = load_mode_state(tree.root, AS_OF)
            self.assertFalse(info["available"])
            self.assertIsNone(info["mode"])
            self.assertEqual(info["reason"], "mode_state_after_as_of")

    def test_future_replay_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_replay(
                "r-later",
                {
                    "replay_id": "r-later",
                    "strategy_id": "strat-a",
                    "as_of": "2026-12-30",
                    "status": "completed",
                    "metrics": {"net_edge_bps": 10.0},
                },
            )
            self.assertEqual(load_replays(tree.root, AS_OF), [])


# --------------------------------------------------------- open positions


class TestOpenPositions(unittest.TestCase):
    def test_lifecycle_state_counts_open_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_state(
                "ord-1",
                {
                    "order_id": "ord-1",
                    "trade_id": "tr-9",
                    "state": "open",
                    "as_of": "2026-12-28T10:00:00Z",
                    "order": {"mode": "paper"},
                    "trade": {"trade_id": "tr-9"},
                },
            )
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["open_positions"], {"paper": 1, "micro_live": 0, "live": 0})
            self.assertEqual(record["status"], "insufficient_sample")

    def test_lifecycle_state_after_as_of_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_state(
                "ord-1",
                {
                    "order_id": "ord-1",
                    "trade_id": "tr-9",
                    "state": "open",
                    "as_of": "2026-12-30T10:00:00Z",
                    "order": {"mode": "paper"},
                    "trade": {"trade_id": "tr-9"},
                },
            )
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["open_positions"], {"paper": 0, "micro_live": 0, "live": 0})

    def test_state_and_trade_same_trade_not_double_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-9", closed_at=None, state="open", opened_at="2026-12-27T10:00:00Z"))
            tree.add_state(
                "ord-1",
                {
                    "order_id": "ord-1",
                    "trade_id": "tr-9",
                    "state": "open",
                    "as_of": "2026-12-28T10:00:00Z",
                    "order": {"mode": "paper"},
                    "trade": {"trade_id": "tr-9"},
                },
            )
            record = build_track_record(tree.root, AS_OF)["record"]
            self.assertEqual(record["open_positions"], {"paper": 1, "micro_live": 0, "live": 0})


# ------------------------------------------------------------------- writing


class TestWriteAndIndex(unittest.TestCase):
    def test_write_and_duplicate_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1"))
            outcome = build_track_record(tree.root, AS_OF)
            first = write_track_record(tree.root, outcome, out_dir=tree.out)
            self.assertTrue(first["day"]["written"])
            self.assertTrue(first["index"]["written"])
            self.assertTrue(first["strategies"][0]["written"])
            day_path = Path(first["day"]["path"])
            self.assertEqual(day_path.name, f"{AS_OF}.json")
            day_doc = json.loads(day_path.read_text(encoding="utf-8"))
            self.assertEqual(day_doc["schema"], TRACKRECORD_DAY)
            validate(day_doc)
            index_doc = json.loads(Path(first["index"]["path"]).read_text(encoding="utf-8"))
            self.assertEqual(index_doc["schema"], TRACKRECORD_INDEX)
            validate(index_doc)
            self.assertEqual(index_doc["counts"]["days"], 1)
            self.assertEqual(index_doc["counts"]["strategies"], 1)
            self.assertEqual(index_doc["records"][0]["status"], "insufficient_sample")
            self.assertEqual(index_doc["strategies"][0]["mode"], "paper")

            second = write_track_record(tree.root, outcome, out_dir=tree.out)
            self.assertFalse(second["day"]["written"])
            self.assertTrue(second["day"]["duplicate"])
            self.assertFalse(second["index"]["written"])
            self.assertTrue(second["strategies"][0]["duplicate"])
            self.assertFalse(second["written"])

    def test_index_aggregates_multiple_days_and_live_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_trade(make_trade("tr-1", mode="live", closed_at="2026-12-28T10:00:00Z"))
            outcome = build_track_record(tree.root, AS_OF)
            write_track_record(tree.root, outcome, out_dir=tree.out)
            # a second, earlier day record without the live trade
            early = build_track_record(tree.root, "2026-12-27")
            write_track_record(tree.root, early, out_dir=tree.out)
            index = build_index(tree.out, as_of=AS_OF)
            self.assertEqual(index["counts"]["days"], 2)
            self.assertEqual(index["counts"]["statuses"].get("insufficient_sample"), 2)
            self.assertTrue(index["live_track_record"])
            self.assertEqual(index["latest"]["as_of"], AS_OF)
            self.assertEqual(index["latest"]["live_trades_completed"]["total"], 1)
            self.assertEqual([r["as_of"] for r in index["records"]], ["2026-12-27", AS_OF])


# -------------------------------------------------------------------- run tool


class TestRunTool(unittest.TestCase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(APEX / "_tools" / "run_track_record.py"), *args],
            cwd=str(APEX),
            capture_output=True,
            text=True,
        )

    def test_run_tool_real_no_track_record(self):
        result = self._run("--date", AS_OF, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("status: no_track_record | available=False", result.stdout)
        self.assertIn("realized_pnl: null", result.stdout)
        self.assertIn("paper 0 | micro_live 0 | live 0", result.stdout)
        self.assertIn("value=5826362.0 USD | points=1", result.stdout)
        self.assertIn("live_track_record=False", result.stdout)
        self.assertIn("dry-run: nothing written", result.stdout)

    def test_run_tool_writes_to_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run("--date", AS_OF, "--out", tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((Path(tmp) / "track_record" / f"{AS_OF}.json").exists())
            index = json.loads((Path(tmp) / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["latest"]["status"], "no_track_record")
            again = self._run("--date", AS_OF, "--out", tmp)
            self.assertEqual(again.returncode, 0)
            self.assertIn("duplicate skipped", again.stdout)

    def test_run_tool_bad_date(self):
        result = self._run("--date", "not-a-date")
        self.assertEqual(result.returncode, 2)
        self.assertIn("bad --date", result.stdout)

    def test_run_tool_bad_min_trades(self):
        result = self._run("--date", AS_OF, "--min-trades", "0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--min-trades", result.stdout)


if __name__ == "__main__":
    unittest.main()
