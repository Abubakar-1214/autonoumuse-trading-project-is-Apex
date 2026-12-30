"""Tests for 09_learning_eval/05_decay_monitor.

Key facts pinned here:

    * today 07.04 library is empty -> status no_strategies, 0 monitors, no number invented
    * a strategy with no validation / trade / calibration history -> no_history
    * fewer than max(min_observations, 2 * short window) observations -> insufficient_history
    * decaying needs two consecutive short windows below baseline (or above the calibration
      threshold); one bad window is not decay
    * a decaying monitor carries an advisory handoff pointer to 06_retraining_queue and
      nothing else — no queue file, no retire, no live change
    * point-in-time: future strategy / validation / calibration / trade records are ignored
    * mode split: live trades come from the 08.09 mode at as_of only
    * same input twice -> duplicate write skipped; monitor history accumulates across dates
    * run tool works on the real tree and exits 2 on unusable input
"""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date as _date, timedelta
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "05_decay_monitor"))

from records import (  # noqa: E402
    DECAY_MONITOR,
    DECAY_REPORT,
    SCHEMAS,
    stamp,
    validate,
)
from decay_monitor import (  # noqa: E402
    DecaySpec,
    build_decay,
    default_as_of,
    write_decay,
)

AS_OF = "2026-12-29"

LIBRARY_DIR = Path("07_strategy/04_strategy_library/library")
VALIDATION_DIR = Path("07_strategy/02_research_protocol/validation")
CALIBRATION_DIR = Path("06_forecasting/09_calibration/forecast")
TRADES_DIR = Path("08_risk_execution/06_trade_lifecycle/trades")
MODE_STATE = Path("08_risk_execution/09_mode_gate/state/mode.json")
TRACK_RECORD_DIR = Path("09_learning_eval/07_track_record/track_record")


def write_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def days_from(start, count):
    base = _date.fromisoformat(start)
    return [(base + timedelta(days=index)).isoformat() for index in range(count)]


class Tree:
    """A minimal apex-like tree for synthetic tests."""

    def __init__(self, root):
        self.root = Path(root)
        self.out = self.root / "out"

    def add_strategy(
        self,
        strategy_id="strat-a",
        hypothesis_ids=("h-a",),
        instrument="EURUSD",
        horizon="1m",
        created_as_of="2026-12-01",
        state="active",
        version=1,
        state_history=None,
    ):
        doc = {
            "id": strategy_id,
            "version": version,
            "hypothesis_ids": list(hypothesis_ids),
            "instrument": instrument,
            "horizon": horizon,
            "horizon_days": 21,
            "state": state,
            "state_reason": "synthetic",
            "created_as_of": created_as_of,
        }
        if state_history is not None:
            doc["state_history"] = state_history
        write_json(self.root / LIBRARY_DIR / f"{strategy_id}.json", doc)

    def add_library_index(self, as_of="2026-12-29", total=0, library_state="empty"):
        write_json(
            self.root / LIBRARY_DIR / "index.json",
            {"as_of": as_of, "total": total, "library_state": library_state},
        )

    def add_validation(
        self,
        hypothesis_id="h-a",
        day="2026-12-20",
        net_pct=0.25,
        hit_rate=0.55,
        base_pct=0.0,
        available=True,
        n=400,
    ):
        metrics = (
            {"available": True, "n": n, "mean_net_pct": net_pct, "hit_rate_net": hit_rate}
            if available
            else {"available": False, "reason": "no_data"}
        )
        doc = {
            "hypothesis_id": hypothesis_id,
            "instrument": "EURUSD",
            "horizon": "1m",
            "as_of": day,
            "available": available,
            "verdict": "rejected" if available else "unavailable",
            "metrics": metrics,
            "baselines": {
                "available": available,
                "random_walk": {"mean_net_pct": base_pct, "hit_rate": 0.5},
            },
        }
        write_json(self.root / VALIDATION_DIR / hypothesis_id / f"{day}.json", doc)

    def add_calibration(self, pair="EURUSD", day="2026-12-20", horizon="1m", error=0.03, available=True):
        doc = {
            "pair": pair,
            "as_of": day,
            "available": available,
            "horizons": {
                horizon: {
                    "days": 21,
                    "calibration": {
                        "available": available,
                        "calibration_error": error,
                        "n": 1000,
                        "brier": {"skill_vs_random_walk": -0.01},
                    },
                }
            },
        }
        write_json(self.root / CALIBRATION_DIR / pair / f"{day}.json", doc)

    def add_trade(
        self,
        trade_id,
        closed_at="2026-12-01T10:00:00Z",
        net_bps=0.0,
        strategy_id="strat-a",
        mode="paper",
        entry_price=1.0,
        lots=1.0,
        contract_size=100000.0,
    ):
        notional = entry_price * lots * contract_size
        net = net_bps * notional / 10000.0
        doc = {
            "trade_id": trade_id,
            "order_id": f"ord-{trade_id}",
            "instrument": "EURUSD",
            "direction": "long",
            "strategy_id": strategy_id,
            "mode": mode,
            "entry": {"price": entry_price, "lots": lots},
            "lots": lots,
            "closed_lots": lots,
            "pnl": {"gross": net, "net": net, "fees_total": 0.0, "currency": "USD", "contract_size": contract_size},
            "state": "closed",
            "opened_at": "2026-11-01T10:00:00Z",
            "closed_at": closed_at,
        }
        write_json(self.root / TRADES_DIR / f"{trade_id}.json", doc)

    def add_trades(self, count, net_bps, start="2026-11-01", prefix="tr", **kwargs):
        for index, day in enumerate(days_from(start, count)):
            self.add_trade(
                f"{prefix}-{index:03d}",
                closed_at=f"{day}T10:00:00Z",
                net_bps=net_bps,
                **kwargs,
            )

    def add_mode(self, mode="paper", as_of="2026-12-29T10:00:00Z"):
        write_json(
            self.root / MODE_STATE,
            {"as_of": as_of, "available": True, "mode": mode, "live_allowed": False},
        )

    def add_track_record(self, day="2026-12-29", status="no_track_record"):
        write_json(self.root / TRACK_RECORD_DIR / f"{day}.json", {"as_of": day, "status": status})


# --------------------------------------------------------------------- schemas


class TestSchemas(unittest.TestCase):
    def test_decay_schemas_registered(self):
        self.assertIn(DECAY_REPORT, SCHEMAS)
        self.assertIn(DECAY_MONITOR, SCHEMAS)
        for key in ("as_of", "available", "status", "counts", "monitors", "sources", "handoff", "reason", "spec", "limits"):
            self.assertIn(key, SCHEMAS[DECAY_REPORT])
        for key in ("monitor_id", "strategy_id", "basis", "status", "metrics", "baseline", "delta_vs_baseline", "handoff"):
            self.assertIn(key, SCHEMAS[DECAY_MONITOR])

    def test_digest_is_stable(self):
        self.assertEqual(DecaySpec().digest(), DecaySpec().digest())
        self.assertNotEqual(DecaySpec(min_observations=20).digest(), DecaySpec().digest())


# ------------------------------------------------------------ real capture


class TestRealCapture(unittest.TestCase):
    def test_real_tree_no_strategies(self):
        outcome = build_decay(APEX, AS_OF)
        report = outcome["report"]
        self.assertEqual(report["status"], "no_strategies")
        self.assertFalse(report["available"])
        self.assertEqual(report["counts"]["strategies"], 0)
        self.assertEqual(report["counts"]["monitored"], 0)
        self.assertEqual(report["counts"]["stable"], 0)
        self.assertEqual(report["counts"]["decaying"], 0)
        self.assertEqual(report["monitors"], [])
        self.assertEqual(report["signals"], [])
        self.assertEqual(report["handoff"]["items"], [])
        self.assertIn("nothing to monitor", report["reason"])

        sources = report["sources"]
        self.assertEqual(sources["library"]["records"], 0)
        self.assertEqual(sources["library"]["library_state"], "empty")
        self.assertEqual(sources["validation_history"]["records"], 33)
        self.assertEqual(sources["validation_history"]["hypotheses"], 33)
        self.assertEqual(sources["validation_history"]["usable_hypotheses"], 18)
        self.assertEqual(sources["validation_history"]["dates"], ["2026-12-20"])
        self.assertEqual(sources["calibration_history"]["records"], 2)
        self.assertEqual(sources["calibration_history"]["pairs"], ["EURUSD", "XAUUSD"])
        self.assertEqual(sources["calibration_history"]["dates"], ["2026-12-20"])
        self.assertEqual(sources["trades"]["records"], 0)
        self.assertFalse(sources["trades"]["available"])
        self.assertEqual(sources["fills"]["records"], 0)
        self.assertEqual(sources["track_record"]["status"], "no_track_record")
        self.assertFalse(sources["drift_alerts"]["available"])
        self.assertIn("mode", sources)

    def test_real_report_validates(self):
        outcome = build_decay(APEX, AS_OF)
        record = validate(stamp(outcome["report"], DECAY_REPORT))
        self.assertEqual(record["schema"], DECAY_REPORT)
        self.assertEqual(record["schema_version"], 1)

    def test_default_as_of_reads_latest_real_date(self):
        as_of = default_as_of(APEX, today="2026-12-30")
        self.assertGreaterEqual(as_of, "2026-12-29")
        self.assertLessEqual(as_of, "2026-12-30")


# ----------------------------------------------------- no history strategies


class TestStrategyHistory(unittest.TestCase):
    def test_no_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            self.assertEqual(outcome["report"]["status"], "no_history")
            self.assertEqual(outcome["report"]["counts"]["no_history"], 1)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["status"], "no_history")
            self.assertEqual(monitor["basis"]["primary"], "none")
            self.assertFalse(monitor["basis"]["available"])
            self.assertEqual(monitor["series"]["points"], 0)
            self.assertEqual(monitor["metrics"]["short"]["net_edge_bps"], None)
            self.assertIsNone(monitor["handoff"])
            self.assertIn("no validation history", monitor["reason"])
            validate(stamp(monitor, DECAY_MONITOR))

    def test_future_strategy_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy(created_as_of="2026-12-30")
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            self.assertEqual(outcome["report"]["status"], "no_strategies")
            self.assertEqual(outcome["monitors"], [])

    def test_retired_strategy_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_strategy(
                strategy_id="strat-b",
                state="retired",
                state_history=[{"as_of": "2026-12-10", "state": "retired", "reason": "manual"}],
            )
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            self.assertEqual(outcome["report"]["counts"]["strategies"], 2)
            self.assertEqual(outcome["report"]["counts"]["monitored"], 1)
            self.assertEqual(outcome["report"]["counts"]["retired_skipped"], 1)

    def test_state_history_governs_state_at_as_of(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy(
                state="retired",
                state_history=[
                    {"as_of": "2026-12-05", "state": "active", "reason": "initial"},
                    {"as_of": "2026-12-30", "state": "retired", "reason": "later"},
                ],
            )
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            self.assertEqual(len(outcome["monitors"]), 1)
            self.assertEqual(outcome["monitors"][0]["state"], "active")

    def test_single_validation_snapshot_is_insufficient_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_validation(day="2026-12-20", net_pct=0.25, hit_rate=0.55)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["basis"]["primary"], "validation")
            self.assertEqual(monitor["basis"]["series_points"], 1)
            self.assertEqual(monitor["status"], "insufficient_history")
            self.assertEqual(monitor["metrics"]["short"]["available"], False)
            self.assertIsNone(monitor["metrics"]["short"]["net_edge_bps"])
            self.assertIn("insufficient history", monitor["reason"])

    def test_unavailable_validation_record_is_no_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_validation(available=False)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["status"], "no_history")
            self.assertEqual(monitor["basis"]["primary"], "none")

    def test_validation_basis_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            for day in days_from("2026-10-01", 60):
                tree.add_validation(day=day, net_pct=0.25, hit_rate=0.55, base_pct=-0.05)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["basis"]["primary"], "validation")
            self.assertEqual(monitor["status"], "stable")
            short = monitor["metrics"]["short"]
            self.assertTrue(short["available"])
            self.assertAlmostEqual(short["net_edge_bps"], 25.0, places=2)
            self.assertAlmostEqual(short["baseline_net_edge_bps"], -5.0, places=2)
            self.assertAlmostEqual(short["delta_vs_baseline_bps"], 30.0, places=2)
            self.assertAlmostEqual(monitor["metrics"]["mid"]["net_edge_bps"], 25.0, places=2)
            self.assertEqual(monitor["metrics"]["long"]["available"], False)
            self.assertAlmostEqual(short["max_drawdown_bps"], 0.0, places=4)

    def test_calibration_error_attached_to_validation_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_validation(day="2026-12-20", net_pct=0.25, hit_rate=0.55)
            tree.add_calibration(day="2026-12-20", error=0.041)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["series"]["rows"][0]["calibration_error"], 0.041)


# ----------------------------------------------------------- decay rule tests


class TestDecayRule(unittest.TestCase):
    def build(self, tree, as_of=AS_OF, spec=None):
        return build_decay(tree.root, as_of, spec=spec, out_dir=tree.out)

    def test_two_consecutive_losing_windows_decays(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, -10.0)
            outcome = self.build(tree)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["basis"]["primary"], "live_trades")
            self.assertEqual(monitor["status"], "decaying")
            self.assertAlmostEqual(monitor["metrics"]["short"]["net_edge_bps"], -10.0, places=2)
            self.assertAlmostEqual(monitor["metrics"]["short"]["delta_vs_baseline_bps"], -10.0, places=2)
            self.assertEqual(monitor["decay_rule"]["consecutive_below_baseline"], 2)
            self.assertEqual(monitor["decay_rule"]["triggered_by"], "net_edge_vs_baseline")
            self.assertIsNotNone(monitor["handoff"])
            self.assertEqual(monitor["handoff"]["target"], "06_retraining_queue")
            self.assertTrue(monitor["handoff"]["advisory"])
            self.assertTrue(monitor["handoff"]["note"].startswith("advisory pointer only"))
            self.assertEqual(outcome["report"]["status"], "decaying")
            self.assertEqual(len(outcome["report"]["handoff"]["items"]), 1)
            self.assertEqual(len(outcome["report"]["signals"]), 1)
            self.assertEqual(outcome["report"]["signals"][0]["signal_id"], "decay_strat-a")
            self.assertEqual(outcome["report"]["signals"][0]["triggered_by"], "net_edge_vs_baseline")
            validate(stamp(monitor, DECAY_MONITOR))

    def test_two_consecutive_winning_windows_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, 10.0)
            outcome = self.build(tree)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["status"], "stable")
            self.assertIsNone(monitor["handoff"])
            self.assertEqual(monitor["decay_rule"]["triggered_by"], None)
            self.assertEqual(outcome["report"]["status"], "stable")

    def test_one_bad_window_only_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(20, 10.0, start="2026-10-01", prefix="win")
            tree.add_trades(20, -10.0, start="2026-11-15", prefix="lose")
            outcome = self.build(tree)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["status"], "stable")
            self.assertEqual(monitor["decay_rule"]["consecutive_below_baseline"], 1)
            self.assertIsNone(monitor["decay_rule"]["triggered_by"])
            self.assertIsNone(monitor["handoff"])

    def test_recovery_after_bad_window_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(20, -10.0, start="2026-10-01", prefix="lose")
            tree.add_trades(20, 10.0, start="2026-11-15", prefix="win")
            outcome = self.build(tree)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["status"], "stable")
            self.assertEqual(monitor["decay_rule"]["consecutive_below_baseline"], 0)

    def test_below_min_observations_is_insufficient_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(39, -10.0)
            outcome = self.build(tree)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["status"], "insufficient_history")
            self.assertEqual(monitor["basis"]["series_points"], 39)
            self.assertTrue(monitor["metrics"]["short"]["available"])
            self.assertFalse(monitor["metrics"]["mid"]["available"])
            self.assertIsNone(monitor["metrics"]["mid"]["net_edge_bps"])
            self.assertIsNone(monitor["handoff"])

    def test_min_observations_override_delays_decay(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, -10.0)
            outcome = self.build(tree, spec=DecaySpec(min_observations=60))
            self.assertEqual(outcome["monitors"][0]["status"], "insufficient_history")

    def test_delta_vs_previous_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(20, 10.0, start="2026-10-01", prefix="win")
            tree.add_trades(20, -10.0, start="2026-11-15", prefix="lose")
            outcome = self.build(tree)
            monitor = outcome["monitors"][0]
            delta = monitor["delta_vs_previous"]
            self.assertTrue(delta["available"])
            self.assertAlmostEqual(delta["current_net_edge_bps"], -10.0, places=2)
            self.assertAlmostEqual(delta["previous_net_edge_bps"], 10.0, places=2)
            self.assertAlmostEqual(delta["delta_bps"], -20.0, places=2)
            self.assertIsNone(delta["reason"])

    def test_calibration_decay_two_consecutive_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            for day in days_from("2026-10-01", 40):
                tree.add_calibration(day=day, error=0.08)
            outcome = self.build(tree)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["basis"]["primary"], "calibration")
            self.assertEqual(monitor["status"], "decaying")
            self.assertEqual(monitor["decay_rule"]["triggered_by"], "calibration_error")
            self.assertEqual(monitor["decay_rule"]["consecutive_calibration_exceeded"], 2)
            self.assertIsNone(monitor["metrics"]["short"]["net_edge_bps"])
            self.assertAlmostEqual(monitor["metrics"]["short"]["calibration_error"], 0.08, places=6)

    def test_calibration_below_threshold_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            for day in days_from("2026-10-01", 40):
                tree.add_calibration(day=day, error=0.02)
            outcome = self.build(tree)
            self.assertEqual(outcome["monitors"][0]["status"], "stable")

    def test_basis_priority_prefers_live_trades_then_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_validation(day="2026-12-20", net_pct=0.25, hit_rate=0.55)
            tree.add_calibration(day="2026-12-20", error=0.02)
            outcome = self.build(tree)
            self.assertEqual(outcome["monitors"][0]["basis"]["primary"], "validation")
            tree.add_trades(40, 10.0)
            outcome = self.build(tree)
            self.assertEqual(outcome["monitors"][0]["basis"]["primary"], "live_trades")

    def test_missing_pnl_trade_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, 10.0)
            bad = tree.root / TRADES_DIR / "tr-bad.json"
            write_json(
                bad,
                {
                    "trade_id": "tr-bad",
                    "strategy_id": "strat-a",
                    "mode": "paper",
                    "closed_at": "2026-12-20T10:00:00Z",
                    "entry": {"price": 1.0},
                    "closed_lots": 1.0,
                    "pnl": {"net": None, "contract_size": 100000.0},
                },
            )
            outcome = self.build(tree)
            self.assertEqual(outcome["monitors"][0]["basis"]["series_points"], 40)


# -------------------------------------------------------------- point-in-time


class TestPointInTime(unittest.TestCase):
    def test_future_trades_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, 10.0, start="2026-10-01", prefix="hist")
            # future losing trades after as_of must not change the verdict
            tree.add_trades(40, -50.0, start="2026-12-30", prefix="future")
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["status"], "stable")
            self.assertEqual(monitor["basis"]["series_points"], 40)

    def test_future_validation_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            for day in days_from("2026-11-01", 20):
                tree.add_validation(day=day, net_pct=0.25)
            for day in days_from("2026-12-30", 20):
                tree.add_validation(day=day, net_pct=-5.0)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["basis"]["series_points"], 20)
            self.assertEqual(monitor["status"], "insufficient_history")

    def test_future_calibration_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            for day in days_from("2026-10-01", 20):
                tree.add_calibration(day=day, error=0.02)
            for day in days_from("2026-12-30", 20):
                tree.add_calibration(day=day, error=0.09)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            self.assertEqual(outcome["monitors"][0]["basis"]["series_points"], 20)

    def test_mode_split_ignores_live_trades_when_paper(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, 10.0, prefix="paper-win", mode="paper")
            tree.add_trades(40, -10.0, prefix="live-lose", mode="live")
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertEqual(monitor["mode"], "paper")
            self.assertEqual(monitor["basis"]["series_points"], 40)
            self.assertEqual(monitor["status"], "stable")

    def test_mode_state_after_as_of_leaves_trades_unread(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_trades(40, 10.0)
            tree.add_mode("paper", as_of="2026-12-30T10:00:00Z")
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            monitor = outcome["monitors"][0]
            self.assertIsNone(monitor["mode"])
            self.assertEqual(monitor["basis"]["primary"], "none")
            self.assertEqual(monitor["status"], "no_history")

    def test_future_track_record_fact_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_track_record(day="2026-12-30", status="reporting")
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            self.assertFalse(outcome["report"]["sources"]["track_record"]["available"])


# ------------------------------------------------------------------- writing


class TestWrite(unittest.TestCase):
    def test_write_report_and_duplicate_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            first = write_decay(tree.root, outcome, out_dir=tree.out)
            self.assertTrue(first["report"]["written"])
            report_path = Path(first["report"]["path"])
            self.assertEqual(report_path.name, f"{AS_OF}.json")
            doc = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(doc["schema"], DECAY_REPORT)
            validate(doc)
            self.assertEqual(first["monitors"], [])

            second = write_decay(tree.root, outcome, out_dir=tree.out)
            self.assertFalse(second["report"]["written"])
            self.assertTrue(second["report"]["duplicate"])
            self.assertFalse(second["written"])

    def test_write_monitor_and_history_accumulates(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, -10.0)
            first = build_decay(tree.root, "2026-12-28", out_dir=tree.out)
            write_decay(tree.root, first, out_dir=tree.out)
            second = build_decay(tree.root, "2026-12-29", out_dir=tree.out)
            written = write_decay(tree.root, second, out_dir=tree.out)
            monitor_result = written["monitors"][0]
            self.assertTrue(monitor_result["written"])
            self.assertEqual(monitor_result["status"], "decaying")
            monitor_path = Path(monitor_result["path"])
            doc = json.loads(monitor_path.read_text(encoding="utf-8"))
            self.assertEqual(doc["schema"], DECAY_MONITOR)
            validate(doc)
            self.assertEqual([row["as_of"] for row in doc["history"]], ["2026-12-28", "2026-12-29"])
            self.assertEqual(doc["last_status"], "decaying")
            self.assertEqual(doc["updated_as_of"], "2026-12-29")
            self.assertIsNotNone(doc["handoff"])

            again = write_decay(tree.root, second, out_dir=tree.out)
            self.assertTrue(again["monitors"][0]["duplicate"])
            self.assertFalse(again["written"])

    def test_stable_monitor_handoff_is_null_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(tmp)
            tree.add_strategy()
            tree.add_mode("paper")
            tree.add_trades(40, 10.0)
            outcome = build_decay(tree.root, AS_OF, out_dir=tree.out)
            written = write_decay(tree.root, outcome, out_dir=tree.out)
            doc = json.loads(Path(written["monitors"][0]["path"]).read_text(encoding="utf-8"))
            self.assertIsNone(doc["handoff"])
            validate(doc)


# ------------------------------------------------------------------- run tool


class TestRunTool(unittest.TestCase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(APEX / "_tools" / "run_decay_monitor.py"), *args],
            cwd=str(APEX),
            capture_output=True,
            text=True,
        )

    def test_run_tool_real_no_strategies(self):
        result = self._run("--date", AS_OF, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("status: no_strategies | available=False", result.stdout)
        self.assertIn("library 0 spec(s) (empty)", result.stdout)
        self.assertIn("validation 33 record(s) over 1 date(s) [2026-12-20]", result.stdout)
        self.assertIn("calibration 2 record(s) over 1 date(s) [2026-12-20]", result.stdout)
        self.assertIn("trades 0 | fills 0 | track_record no_track_record", result.stdout)
        self.assertIn("dry-run: nothing written", result.stdout)

    def test_run_tool_writes_to_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run("--date", AS_OF, "--out", tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            report_path = Path(tmp) / "decay" / f"{AS_OF}.json"
            self.assertTrue(report_path.exists())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "no_strategies")
            again = self._run("--date", AS_OF, "--out", tmp)
            self.assertEqual(again.returncode, 0)
            self.assertIn("duplicate skipped", again.stdout)

    def test_run_tool_bad_inputs_exit_2(self):
        bad_date = self._run("--date", "not-a-date")
        self.assertEqual(bad_date.returncode, 2)
        self.assertIn("bad --date", bad_date.stdout)
        bad_min = self._run("--date", AS_OF, "--min-observations", "0")
        self.assertEqual(bad_min.returncode, 2)
        self.assertIn("--min-observations", bad_min.stdout)
        bad_threshold = self._run("--date", AS_OF, "--calibration-threshold", "0")
        self.assertEqual(bad_threshold.returncode, 2)
        self.assertIn("--calibration-threshold", bad_threshold.stdout)


if __name__ == "__main__":
    unittest.main()
