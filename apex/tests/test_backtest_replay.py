"""Tests for 09_learning_eval/03_backtest_replay.

Sab se ahem baatein:

    * deterministic: same input -> same replay_id, same record, same events
    * point-in-time: as_of ke baad ke bars badalne se pehle ka replay nahi badalta;
      signal_at sirf rows[:i+1] dekhta hai (online)
    * purged walk-forward: har trade ka exit usi fold ke test window ke andar,
      exit_index == entry_index + horizon
    * cost 07.06 se: per-side round-trip bps; missing / stale / future -> unavailable
      (zero cost se replay nahi)
    * look-ahead audit checks: ek fail -> status unavailable
    * drawdown limit loop rok deta hai (event: drawdown_limit)
    * synthetic scenario sirf simulated: true + assumption ke saath
    * real captures: library khali (no_strategies); hypothesis replay 07.02 ke
      validation numbers se parity exact
"""

import json
import math
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "03_backtest_replay"))
sys.path.insert(0, str(APEX / "07_strategy" / "02_research_protocol"))
sys.path.insert(0, str(APEX / "06_forecasting" / "04_trend_momentum"))
sys.path.insert(0, str(APEX / "06_forecasting" / "02_market_regime"))

from records import BACKTEST_EVENT, BACKTEST_REPLAY, SCHEMAS, stamp, validate  # noqa: E402
from backtest_replay import (  # noqa: E402
    EVENT_TYPES,
    ReplaySpec,
    ReplayStrategy,
    audit_checks,
    default_as_of,
    load_cost,
    load_library,
    normalise_direction,
    replay_hypothesis,
    replay_library,
    replay_strategy,
    run_replay,
    strategy_from_record,
    write_replay,
)
from research_protocol import signal_directions  # noqa: E402
from trend_momentum import TrendSpec, rows_from_bars  # noqa: E402

AS_OF = "2026-12-20"


def make_bars(n=520, start="2020-01-01", scale=1.0):
    """Deterministic synthetic daily bars: drift + two sine waves."""
    day0 = date.fromisoformat(start)
    bars = []
    for i in range(n):
        price = scale * 1.10 * (1.0 + 0.0004 * i + 0.004 * math.sin(i / 9.0) + 0.0008 * math.sin(i / 2.3))
        day = day0 + timedelta(days=i)
        bars.append(
            {
                "time": day.isoformat() + "T00:00:00Z",
                "open": price,
                "high": price * 1.004,
                "low": price * 0.996,
                "close": price,
                "spread": 10,
                "tick_volume": 1000,
            }
        )
    return bars


def make_cost_model(instrument="EURUSD", day=AS_OF, long_bps=5.0, short_bps=2.0):
    def sides(long_value, short_value):
        return {
            "long": {
                "spread_bps": 1.0,
                "slippage_bps": 1.0,
                "commission_bps": 0.0,
                "carry_bps": long_value - 2.0,
                "round_trip_bps": long_value,
                "safety_margin_bps": round(long_value * 0.25, 4),
                "min_edge_bps": round(long_value * 1.25, 4),
            },
            "short": {
                "spread_bps": 1.0,
                "slippage_bps": 1.0,
                "commission_bps": 0.0,
                "carry_bps": short_value - 2.0,
                "round_trip_bps": short_value,
                "safety_margin_bps": round(short_value * 0.25, 4),
                "min_edge_bps": round(short_value * 1.25, 4),
            },
        }

    return {
        "schema": "apex.cost.model/v1",
        "instrument": instrument,
        "as_of": day,
        "available": True,
        "estimated": True,
        "thin_evidence": False,
        "data_through": day,
        "horizons": {
            "1w": {"days": 5, "nights": 7.0, "sides": sides(long_bps, short_bps)},
            "1m": {"days": 21, "nights": 29.4, "sides": sides(long_bps, short_bps)},
            "3m": {"days": 63, "nights": 88.2, "sides": sides(long_bps, short_bps)},
        },
    }


def library_spec(strategy_id="sid-1", hypothesis_id="hyp-1", instrument="EURUSD", horizon="1w", rule="momentum_persistence", direction="two_sided"):
    return {
        "id": strategy_id,
        "hypothesis_ids": [hypothesis_id],
        "instrument": instrument,
        "horizon": horizon,
        "horizon_days": {"1w": 5, "1m": 21, "3m": 63}[horizon],
        "direction_rule": direction,
        "entry_rule": {"type": "bar_close", "signal_rule": rule},
        "state": "active",
    }


def build_apex(tmp, bars=None, cost_day=AS_OF, instruments=("EURUSD",), library_specs=None, cost_record=None):
    root = Path(tmp)
    bars = bars if bars is not None else make_bars()
    fixtures = root / "tests" / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    names = {"EURUSD": "mt5_eurusd_d1_long.json", "XAUUSD": "mt5_xauusd_d1.json"}
    for instrument in instruments:
        (fixtures / names[instrument]).write_text(
            json.dumps({"bar_count": len(bars), "bars": bars}), encoding="utf-8"
        )
        if cost_day:
            folder = root / "07_strategy" / "06_cost_model" / "cost" / instrument
            folder.mkdir(parents=True, exist_ok=True)
            record = cost_record if cost_record is not None else make_cost_model(instrument, cost_day)
            (folder / f"{cost_day}.json").write_text(json.dumps(record), encoding="utf-8")
    library = root / "07_strategy" / "04_strategy_library" / "library"
    library.mkdir(parents=True, exist_ok=True)
    (library / "index.json").write_text(
        json.dumps({"as_of": AS_OF, "total": len(library_specs or []), "library_state": "empty" if not library_specs else "specs"}),
        encoding="utf-8",
    )
    for spec in library_specs or []:
        (library / f"{spec['id']}.json").write_text(json.dumps(spec), encoding="utf-8")
    return root


SMALL_SPEC = ReplaySpec(horizons={"1w": 5, "1m": 21, "3m": 63}, train_bars=120, n_folds=3, min_bars=150)


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(BACKTEST_REPLAY, SCHEMAS)
        self.assertIn(BACKTEST_EVENT, SCHEMAS)
        self.assertEqual(BACKTEST_REPLAY, "apex.backtest.replay/v1")
        self.assertEqual(BACKTEST_EVENT, "apex.backtest.event/v1")

    def test_event_schema_requires_line_fields(self):
        for key in ("replay_id", "seq", "ts", "type", "payload"):
            self.assertIn(key, SCHEMAS[BACKTEST_EVENT])

    def test_replay_schema_requires_contract_keys(self):
        for key in (
            "replay_id",
            "as_of",
            "strategy_id",
            "instrument",
            "data_snapshot",
            "config",
            "cost_assumption",
            "metrics",
            "baselines",
            "checks",
            "reproducible",
            "simulated",
            "status",
        ):
            self.assertIn(key, SCHEMAS[BACKTEST_REPLAY])


class StrategyBindingTests(unittest.TestCase):
    def test_library_spec_binds(self):
        strategy, why = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
        self.assertIsNone(why)
        self.assertEqual(strategy.strategy_id, "sid-1")
        self.assertEqual(strategy.hypothesis_id, "hyp-1")
        self.assertEqual(strategy.rule, "momentum_persistence")
        self.assertEqual(strategy.horizon, "1w")
        self.assertEqual(strategy.horizon_days, 5)
        self.assertEqual(strategy.direction, "both")

    def test_compact_spec_binds(self):
        doc = {"id": "x", "instrument": "XAUUSD", "horizon": "1m", "rule": "reversal", "direction": "down"}
        strategy, why = strategy_from_record(doc, "spec_file", SMALL_SPEC)
        self.assertIsNone(why)
        self.assertEqual(strategy.direction, "short")
        self.assertEqual(strategy.horizon_days, 21)

    def test_unsupported_rule_rejected(self):
        doc = {"id": "x", "instrument": "EURUSD", "horizon": "1w", "rule": "carry_premium"}
        strategy, why = strategy_from_record(doc, "spec_file", SMALL_SPEC)
        self.assertIsNone(strategy)
        self.assertIn("daily-bar executable", why)

    def test_direction_aliases(self):
        self.assertEqual(normalise_direction("two_sided"), "both")
        self.assertEqual(normalise_direction("long_only"), "long")
        self.assertEqual(normalise_direction("up"), "long")
        self.assertEqual(normalise_direction("down"), "short")
        self.assertIsNone(normalise_direction("sideways"))


class ReplayEngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = build_apex(self._tmp.name)
        self.strategy, why = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
        self.assertIsNone(why)

    def tearDown(self):
        self._tmp.cleanup()

    def test_replay_completes_and_validates(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        self.assertEqual(outcome["status"], "completed")
        record = outcome["record"]
        validate(stamp(record, BACKTEST_REPLAY))
        self.assertGreater(record["metrics"]["n_trades"], 0)
        self.assertTrue(record["checks"]["ok"])
        self.assertTrue(record["reproducible"])
        self.assertFalse(record["simulated"])
        self.assertEqual(record["replay_id"], record["replay_id"][:16])
        for event in outcome["events"]:
            stamped = validate(stamp({"replay_id": record["replay_id"], **event}, BACKTEST_EVENT))
            self.assertIn(stamped["type"], EVENT_TYPES)

    def test_events_sequence_and_order(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        events = outcome["events"]
        self.assertEqual([event["seq"] for event in events], list(range(1, len(events) + 1)))
        self.assertEqual(events[-1]["type"], "check")
        self.assertTrue(any(event["type"] == "entry" for event in events))
        self.assertTrue(any(event["type"] == "exit" for event in events))
        entries = [event for event in events if event["type"] == "entry"]
        exits = [event for event in events if event["type"] == "exit"]
        self.assertEqual(len(entries), len(exits))
        self.assertEqual(len(entries), outcome["record"]["metrics"]["n_trades"])

    def test_deterministic_same_record_and_events(self):
        first = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        second = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        self.assertEqual(first["record"], second["record"])
        self.assertEqual(first["events"], second["events"])
        self.assertEqual(first["record"]["replay_id"], second["record"]["replay_id"])

    def test_different_input_changes_replay_id(self):
        first = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        other = ReplaySpec(train_bars=150, n_folds=3, min_bars=150, horizons={"1w": 5, "1m": 21, "3m": 63})
        second = run_replay(self.root, self.strategy, AS_OF, spec=other)
        self.assertNotEqual(first["record"]["replay_id"], second["record"]["replay_id"])

    def test_trades_inside_purged_fold_windows(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        record = outcome["record"]
        folds = {fold["fold"]: fold for fold in record["config"]["folds"]}
        horizon = record["horizon_days"]
        for trade in record["trades"]:
            self.assertEqual(trade["exit_index"], trade["entry_index"] + horizon)
            fold = folds[trade["fold"]]
            self.assertGreaterEqual(trade["entry_index"], fold["test_start_index"])
            self.assertLessEqual(trade["exit_index"], fold["test_end_index"])
            self.assertGreaterEqual(trade["entry_index"], fold["signal_start_index"])
            self.assertLessEqual(trade["entry_index"], fold["signal_end_index"])

    def test_single_position_no_overlap(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        trades = outcome["record"]["trades"]
        for previous, current in zip(trades, trades[1:]):
            self.assertGreater(current["entry_index"], previous["exit_index"])

    def test_cost_applied_per_side(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        record = outcome["record"]
        long_costs = {trade["cost_bps"] for trade in record["trades"] if trade["side"] == "long"}
        short_costs = {trade["cost_bps"] for trade in record["trades"] if trade["side"] == "short"}
        self.assertTrue(long_costs.issubset({5.0}))
        self.assertTrue(short_costs.issubset({2.0}))
        self.assertEqual(record["cost_assumption"]["sides_bps"], {"long": 5.0, "short": 2.0})

    def test_net_equals_gross_minus_cost(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        for trade in outcome["record"]["trades"]:
            self.assertAlmostEqual(trade["net_bps"], trade["gross_bps"] - trade["cost_bps"], places=3)

    def test_equity_final_equals_total_net(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        record = outcome["record"]
        self.assertAlmostEqual(record["equity_curve"]["final_bps"], record["metrics"]["total_net_bps"], places=2)
        self.assertAlmostEqual(record["metrics"]["max_drawdown_bps"], record["equity_curve"]["max_drawdown_bps"], places=4)
        self.assertEqual(record["equity_curve"]["points"], len(record["equity_curve"]["series"]))

    def test_drawdown_limit_stops_loop(self):
        loose = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        tight_spec = ReplaySpec(
            horizons={"1w": 5, "1m": 21, "3m": 63},
            train_bars=120,
            n_folds=3,
            min_bars=150,
            drawdown_limit_bps=10.0,
        )
        capped = run_replay(self.root, self.strategy, AS_OF, spec=tight_spec)
        self.assertLess(capped["record"]["metrics"]["n_trades"], loose["record"]["metrics"]["n_trades"])
        self.assertTrue(capped["record"]["drawdown_limit_hit"])
        types = [event["type"] for event in capped["events"]]
        self.assertIn("drawdown_limit", types)
        limit_event = next(event for event in capped["events"] if event["type"] == "drawdown_limit")
        self.assertGreaterEqual(limit_event["payload"]["drawdown_bps"], 10.0)

    def test_as_of_trims_future_bars(self):
        bars = make_bars()
        cutoff_day = bars[400]["time"][:10]
        # same data, but with very different future bars
        altered = [dict(bar) for bar in bars]
        for i in range(401, len(altered)):
            altered[i]["close"] = float(altered[i]["close"]) * 3.0
            altered[i]["high"] = float(altered[i]["high"]) * 3.0
            altered[i]["low"] = float(altered[i]["low"]) * 3.0
        with tempfile.TemporaryDirectory() as tmp_a, tempfile.TemporaryDirectory() as tmp_b:
            root_a = build_apex(tmp_a, bars=bars, cost_day=cutoff_day)
            root_b = build_apex(tmp_b, bars=altered, cost_day=cutoff_day)
            first = run_replay(root_a, self.strategy, cutoff_day, spec=SMALL_SPEC)
            second = run_replay(root_b, self.strategy, cutoff_day, spec=SMALL_SPEC)
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["record"]["trades"], second["record"]["trades"])
        self.assertEqual(first["record"]["replay_id"], second["record"]["replay_id"])
        self.assertEqual(first["record"]["data_snapshot"]["last_date"], cutoff_day)

    def test_signal_is_online(self):
        bars = make_bars()
        rows = rows_from_bars(bars)
        cutoff = 350
        directions_full = signal_directions(rows, "momentum_persistence", TrendSpec())
        truncated = rows_from_bars(bars[: cutoff + 1])
        directions_short = signal_directions(truncated, "momentum_persistence", TrendSpec())
        self.assertEqual(directions_full[: cutoff + 1], directions_short)

    def test_audit_catches_out_of_window_trade(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        record = outcome["record"]
        rows = rows_from_bars(make_bars(), AS_OF)
        folds = record["config"]["folds"]
        trades = [dict(trade) for trade in record["trades"]]
        bad = dict(trades[0])
        bad["exit_index"] = folds[0]["test_end_index"] + 1
        trades[0] = bad
        cost_block = load_cost(self.root, "EURUSD", "1w", AS_OF, SMALL_SPEC)
        checks = audit_checks(
            rows, trades, folds, record["horizon_days"], "momentum_persistence", TrendSpec(), cost_block, AS_OF, None
        )
        self.assertFalse(checks["ok"])
        self.assertIn("outcome_in_window", checks["failed"])

    def test_audit_catches_non_online_signal(self):
        outcome = run_replay(self.root, self.strategy, AS_OF, spec=SMALL_SPEC)
        record = outcome["record"]
        rows = rows_from_bars(make_bars(), AS_OF)
        trades = [dict(trade) for trade in record["trades"]]
        bad = dict(trades[0])
        bad["side"] = "short" if bad["side"] == "long" else "long"
        trades[0] = bad
        cost_block = load_cost(self.root, "EURUSD", "1w", AS_OF, SMALL_SPEC)
        checks = audit_checks(
            rows, trades, record["config"]["folds"], record["horizon_days"], "momentum_persistence", TrendSpec(), cost_block, AS_OF, None
        )
        self.assertFalse(checks["ok"])
        self.assertIn("online_signal", checks["failed"])


class UnavailablePathTests(unittest.TestCase):
    def test_cost_missing_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_apex(tmp, cost_day=None)
            with tempfile.TemporaryDirectory() as out:
                result = replay_library(root, AS_OF, spec=SMALL_SPEC, write=False)
                self.assertEqual(result["status"], "no_strategies")
            strategy, _ = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
            outcome = run_replay(root, strategy, AS_OF, spec=SMALL_SPEC)
            self.assertEqual(outcome["status"], "unavailable")
            self.assertIn("cost", outcome["reason"])
            record = outcome["record"]
            validate(stamp(record, BACKTEST_REPLAY))
            self.assertEqual(record["status"], "unavailable")
            self.assertFalse(record["cost_assumption"]["available"])
            self.assertFalse(record["metrics"].get("available", True))

    def test_cost_stale_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_apex(tmp)
            strategy, _ = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
            outcome = run_replay(root, strategy, "2027-01-05", spec=SMALL_SPEC)
        self.assertEqual(outcome["status"], "unavailable")
        self.assertIn("stale", outcome["reason"])

    def test_cost_after_as_of_not_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_apex(tmp, cost_day="2026-12-20")
            block = load_cost(root, "EURUSD", "1w", "2026-12-19", SMALL_SPEC)
        self.assertFalse(block["available"])

    def test_cost_missing_horizon_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = make_cost_model()
            record["horizons"].pop("1w")
            root = build_apex(tmp, cost_record=record)
            block = load_cost(root, "EURUSD", "1w", AS_OF, SMALL_SPEC)
        self.assertFalse(block["available"])
        self.assertIn("horizon", block["reason"])

    def test_insufficient_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_apex(tmp, bars=make_bars(n=80))
            strategy, _ = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
            outcome = run_replay(root, strategy, AS_OF, spec=SMALL_SPEC)
        self.assertEqual(outcome["status"], "insufficient_history")
        self.assertIsNone(outcome["record"])

    def test_no_bars_before_first_bar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_apex(tmp)
            strategy, _ = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
            outcome = run_replay(root, strategy, "2019-01-01", spec=SMALL_SPEC)
        self.assertEqual(outcome["status"], "no_bars")
        self.assertIsNone(outcome["record"])

    def test_simulated_scenario_labelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_apex(tmp)
            strategy, _ = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
            outcome = run_replay(
                root,
                strategy,
                AS_OF,
                spec=SMALL_SPEC,
                bars=make_bars(),
                simulated=True,
                assumption="synthetic wave, unit test",
            )
        self.assertEqual(outcome["status"], "completed")
        self.assertTrue(outcome["record"]["simulated"])
        self.assertEqual(outcome["record"]["assumption"], "synthetic wave, unit test")


class LibraryAndWriteTests(unittest.TestCase):
    def test_empty_library_no_strategies(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            root = build_apex(tmp)
            result = replay_library(root, AS_OF, spec=SMALL_SPEC, write=True, out_dir=out)
            self.assertEqual(result["status"], "no_strategies")
            files = [path.name for path in Path(out).glob("*.json")]
            self.assertEqual(files, ["index.json"])
            index = json.loads((Path(out) / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["total"], 0)
            self.assertEqual(index["library_state"], "empty")

    def test_library_replay_writes_record_events_index(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            root = build_apex(tmp, library_specs=[library_spec()])
            result = replay_library(root, AS_OF, spec=SMALL_SPEC, write=True, out_dir=out)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["written"], 1)
            record_file = next(path for path in Path(out).glob("*.json") if path.name != "index.json")
            record = json.loads(record_file.read_text(encoding="utf-8"))
            validate(record)
            self.assertEqual(record["schema"], BACKTEST_REPLAY)
            events_file = Path(out) / record["replay_id"] / "events.jsonl"
            self.assertTrue(events_file.exists())
            lines = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
            self.assertGreater(len(lines), 0)
            for line in lines:
                validate(line)
                self.assertEqual(line["schema"], BACKTEST_EVENT)
                self.assertEqual(line["replay_id"], record["replay_id"])
            index = json.loads((Path(out) / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["total"], 1)
            self.assertEqual(index["by_status"], {"completed": 1})

    def test_second_run_is_duplicate_skip(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            root = build_apex(tmp, library_specs=[library_spec()])
            first = replay_library(root, AS_OF, spec=SMALL_SPEC, write=True, out_dir=out)
            second = replay_library(root, AS_OF, spec=SMALL_SPEC, write=True, out_dir=out)
            self.assertEqual(first["written"], 1)
            self.assertEqual(second["written"], 0)
            self.assertEqual(second["duplicates"], 1)

    def test_write_replay_dedupe_returns_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            root = build_apex(tmp)
            strategy, _ = strategy_from_record(library_spec(), "strategy_library", SMALL_SPEC)
            outcome = run_replay(root, strategy, AS_OF, spec=SMALL_SPEC)
            first = write_replay(root, outcome["record"], outcome["events"], out_dir=out)
            second = write_replay(root, outcome["record"], outcome["events"], out_dir=out)
            self.assertTrue(first["written"])
            self.assertTrue(second["duplicate"])
            self.assertFalse(second["written"])


class RunToolTests(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, str(APEX / "_tools" / "run_backtest_replay.py"), *args],
            cwd=str(APEX),
            capture_output=True,
            text=True,
            timeout=180,
        )

    def test_library_default_no_strategies(self):
        with tempfile.TemporaryDirectory() as out:
            result = self.run_tool("--date", AS_OF, "--out", out)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("no_strategies", result.stdout)
            index = json.loads((Path(out) / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["total"], 0)

    def test_hypothesis_replay_real_data(self):
        with tempfile.TemporaryDirectory() as out:
            result = self.run_tool(
                "--hypothesis",
                "eurusd_1w_momentum_persistence_two_sided",
                "--date",
                AS_OF,
                "--out",
                out,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("completed", result.stdout)
            self.assertIn("matches=True", result.stdout)
            records = [path for path in Path(out).glob("*.json") if path.name != "index.json"]
            self.assertEqual(len(records), 1)
            record = json.loads(records[0].read_text(encoding="utf-8"))
            validate(record)
            self.assertEqual(record["status"], "completed")
            self.assertTrue(record["checks"]["ok"])
            self.assertTrue(record["parity"]["matches"])

    def test_strategy_spec_and_scenario_via_tool(self):
        with tempfile.TemporaryDirectory() as out, tempfile.TemporaryDirectory() as work:
            spec_path = Path(work) / "spec.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "id": "unit_spec",
                        "instrument": "EURUSD",
                        "horizon": "1w",
                        "rule": "momentum_persistence",
                        "direction": "two_sided",
                    }
                ),
                encoding="utf-8",
            )
            scenario_path = Path(work) / "scenario.json"
            scenario_path.write_text(
                json.dumps(
                    {
                        "simulated": True,
                        "assumption": "unit test shock — 3x future path",
                        "bars": make_bars(),
                    }
                ),
                encoding="utf-8",
            )
            result = self.run_tool(
                "--strategy", str(spec_path), "--scenario", str(scenario_path), "--date", AS_OF, "--out", out
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            records = [path for path in Path(out).glob("*.json") if path.name != "index.json"]
            self.assertEqual(len(records), 1)
            record = json.loads(records[0].read_text(encoding="utf-8"))
            self.assertTrue(record["simulated"])
            self.assertEqual(record["assumption"], "unit test shock — 3x future path")

    def test_scenario_without_simulated_label_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            spec_path = Path(work) / "spec.json"
            spec_path.write_text(
                json.dumps(
                    {"id": "unit_spec", "instrument": "EURUSD", "horizon": "1w", "rule": "momentum_persistence"}
                ),
                encoding="utf-8",
            )
            scenario_path = Path(work) / "scenario.json"
            scenario_path.write_text(json.dumps({"assumption": "x", "bars": make_bars()}), encoding="utf-8")
            result = self.run_tool(
                "--strategy", str(spec_path), "--scenario", str(scenario_path), "--date", AS_OF, "--dry-run"
            )
        self.assertEqual(result.returncode, 2)
        self.assertIn("simulated: true", result.stdout)


class RealCaptureTests(unittest.TestCase):
    def test_library_empty_today(self):
        index, specs = load_library(APEX)
        self.assertEqual(specs, [])
        result = replay_library(APEX, AS_OF, spec=SMALL_SPEC, write=False)
        self.assertEqual(result["status"], "no_strategies")
        self.assertEqual(result["outcomes"], [])

    def test_default_as_of_is_data_date(self):
        self.assertEqual(default_as_of(APEX, "2026-12-29"), "2026-12-20")

    def test_eurusd_1w_momentum_parity_with_07_02(self):
        result = replay_hypothesis(
            APEX, "eurusd_1w_momentum_persistence_two_sided", AS_OF, write=False
        )
        self.assertEqual(result["status"], "completed")
        record = result["outcome"]["record"]
        self.assertTrue(record["checks"]["ok"])
        parity = record["parity"]
        self.assertTrue(parity["matches"])
        self.assertEqual(parity["protocol"]["n"], 634)
        self.assertAlmostEqual(parity["protocol"]["mean_net_pct"], -0.0301, places=4)
        self.assertEqual(parity["validation"]["n"], 634)
        self.assertEqual(record["cost_assumption"]["sides_bps"], {"long": 5.7408, "short": 2.0})
        self.assertGreater(record["metrics"]["n_trades"], 0)
        self.assertLessEqual(record["metrics"]["n_trades"], 634)
        self.assertEqual(record["data_snapshot"]["rows"], 1500)
        self.assertEqual(record["data_snapshot"]["first_date"], "2022-03-02")
        self.assertEqual(record["data_snapshot"]["last_date"], "2026-12-18")

    def test_xauusd_1m_momentum_parity_with_07_02(self):
        result = replay_hypothesis(
            APEX, "xauusd_1m_momentum_persistence_two_sided", AS_OF, write=False
        )
        self.assertEqual(result["status"], "completed")
        record = result["outcome"]["record"]
        parity = record["parity"]
        self.assertTrue(parity["matches"])
        self.assertEqual(parity["protocol"]["n"], 719)
        self.assertAlmostEqual(parity["protocol"]["mean_net_pct"], 0.9368, places=4)
        self.assertEqual(record["cost_assumption"]["sides_bps"], {"long": 38.7808, "short": 1.1312})
        self.assertEqual(record["horizon_days"], 21)
        self.assertTrue(record["checks"]["ok"])

    def test_blocked_or_unsupported_hypothesis_unavailable(self):
        result = replay_hypothesis(APEX, "eurusd_1m_carry_premium_down", AS_OF, write=False)
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("daily-bar executable", result["reason"])

    def test_unknown_hypothesis_unavailable(self):
        result = replay_hypothesis(APEX, "does_not_exist", AS_OF, write=False)
        self.assertEqual(result["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
