"""Entry point: 09.03 backtest replay — deterministic point-in-time replay on daily bars.

Run from the apex/ workspace root:

    python _tools/run_backtest_replay.py                       # library replay (0 specs today -> no_strategies)
    python _tools/run_backtest_replay.py --date 2026-12-20
    python _tools/run_backtest_replay.py --hypothesis eurusd_1w_momentum_persistence_two_sided --date 2026-12-20
    python _tools/run_backtest_replay.py --hypotheses all --date 2026-12-20
    python _tools/run_backtest_replay.py --strategy path/to/spec.json --date 2026-12-20
    python _tools/run_backtest_replay.py --strategy path/to/spec.json --scenario path/to/scenario.json
    python _tools/run_backtest_replay.py --drawdown-limit-bps 500 --date 2026-12-20

Reads:
  07.04 strategy library   07_strategy/04_strategy_library/library/index.json + library/<id>.json
  07.01 hypothesis registry 07_strategy/01_hypothesis_registry/registry/<hypothesis_id>.json
  07.02 validation         07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json
  07.06 cost model         07_strategy/06_cost_model/cost/<instrument>/<date>.json  (<= --date, max 7 din purana)
  daily bars               tests/fixtures/mt5_eurusd_d1_long.json, tests/fixtures/mt5_xauusd_d1.json
  scenario (optional)      --scenario <json> {simulated: true, assumption, bars} -> simulated replay
  provenance (optional)    01_integrity/05_point_in_time/vintages/mt5.<instrument>.json

Writes (default output dir 09_learning_eval/03_backtest_replay/replays):
  <replays>/<replay_id>.json             apex.backtest.replay/v1
  <replays>/<replay_id>/events.jsonl     apex.backtest.event/v1 (one event per line, seq 1..n)
  <replays>/index.json

Exit codes: 0 ok (completed / no_strategies); 1 look-ahead check failed; 2 input unusable.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from backtest_replay import (  # noqa: E402
    ReplaySpec,
    default_as_of,
    load_library,
    replay_hypotheses,
    replay_hypothesis,
    replay_library,
    replay_strategy,
    run_replay,
    strategy_from_record,
    write_replay,
)


def read_json(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def parse_limit(value):
    if value is None:
        return None
    return float(value)


def describe(outcome, indent="  "):
    record = outcome.get("record")
    status = outcome.get("status")
    strategy = outcome.get("strategy_id") or "-"
    instrument = outcome.get("instrument") or "-"
    lines = [f"{strategy} | {instrument} | {status}"]
    if outcome.get("reason") and status != "completed":
        lines.append(f"{indent}reason: {outcome['reason']}")
    if not record:
        return lines
    snapshot = record.get("data_snapshot") or {}
    cost = record.get("cost_assumption") or {}
    metrics = record.get("metrics") or {}
    parity = record.get("parity") or {}
    checks = record.get("checks") or {}
    lines.append(
        f"{indent}replay_id: {record.get('replay_id')} | horizon {record.get('horizon')} "
        f"({record.get('horizon_days')} bars) | rule {record.get('rule')} | direction {record.get('direction')}"
    )
    lines.append(
        f"{indent}data: {snapshot.get('rows')} rows {snapshot.get('first_date')} -> {snapshot.get('last_date')} "
        f"| sha256 {str(snapshot.get('sha256'))[:12]} | simulated={record.get('simulated')}"
    )
    if cost.get("available"):
        sides = cost.get("sides_bps") or {}
        side_text = " ".join(f"{side} {value:.3f} bps" for side, value in sides.items())
        lines.append(
            f"{indent}cost: {cost.get('record')} | {side_text} | estimated={cost.get('estimated')} "
            f"thin={cost.get('thin_evidence')}"
        )
    else:
        lines.append(f"{indent}cost: unavailable — {cost.get('reason')}")
    if metrics.get("n_trades") is not None:
        lines.append(
            f"{indent}trades: {metrics.get('n_trades')} | hit {metrics.get('hit_rate')} "
            f"| net edge {metrics.get('net_edge_bps')} bps | gross {metrics.get('gross_edge_bps')} bps "
            f"| cost {metrics.get('mean_cost_bps')} bps | sharpe(ann) {metrics.get('sharpe_annualised')} "
            f"| max dd {metrics.get('max_drawdown_bps')} bps"
        )
    if parity.get("available"):
        proto = parity.get("protocol") or {}
        published = parity.get("validation") or {}
        lines.append(
            f"{indent}parity 07.02: protocol n={proto.get('n')} mean={proto.get('mean_net_pct')}% "
            f"| validation n={published.get('n')} mean={published.get('mean_net_pct')}% "
            f"({parity.get('verdict')}) | matches={parity.get('matches')}"
        )
    elif parity.get("reason") or parity.get("protocol"):
        lines.append(f"{indent}parity 07.02: {parity.get('reason') or 'n/a'}")
    lines.append(f"{indent}checks: ok={checks.get('ok')} failed={checks.get('failed')}")
    return lines


def build_scenario(path):
    doc = read_json(path)
    if not isinstance(doc, dict):
        return None, None, "scenario file padha nahi ja saka"
    if doc.get("simulated") is not True:
        return None, None, "scenario must be labelled simulated: true (synthetic ko real nahi banate)"
    assumption = doc.get("assumption")
    if not isinstance(assumption, str) or not assumption.strip():
        return None, None, "scenario mein assumption (string) chahiye"
    bars = doc.get("bars")
    if not isinstance(bars, list) or not bars:
        return None, None, "scenario mein bars[] chahiye"
    meta = {
        "available": True,
        "path": f"scenario:{Path(path).name}",
        "sha256": __import__("hashlib").sha256(
            json.dumps(bars, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "bar_count": len(bars),
    }
    return bars, {"assumption": assumption, "meta": meta}, None


def main(argv=None):
    parser = argparse.ArgumentParser(description="09.03 backtest replay")
    parser.add_argument("--date", default=None, help="as-of date (default: data ka latest cost record date)")
    parser.add_argument("--hypothesis", action="append", default=[], help="replay this hypothesis id (repeatable)")
    parser.add_argument("--hypotheses", default=None, help="'all' or comma-separated hypothesis ids")
    parser.add_argument("--strategy", default=None, help="compact or library-shaped strategy spec json")
    parser.add_argument("--scenario", default=None, help="synthetic scenario json (simulated: true + assumption + bars)")
    parser.add_argument("--drawdown-limit-bps", default=None, help="stop trading after this realized drawdown (bps)")
    parser.add_argument("--train-bars", type=int, default=300)
    parser.add_argument("--n-folds", type=int, default=5)
    parser.add_argument("--out", default=None, help="output directory (default: component replays dir)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    as_of = args.date or default_as_of(APEX)
    spec = ReplaySpec(
        train_bars=args.train_bars,
        n_folds=args.n_folds,
        drawdown_limit_bps=parse_limit(args.drawdown_limit_bps),
    )
    out_dir = Path(args.out) if args.out else None
    write = not args.dry_run

    scenario_bars = None
    scenario_meta = None
    assumption = None
    if args.scenario:
        scenario_bars, scenario, error = build_scenario(args.scenario)
        if error:
            print(f"scenario unusable: {error}")
            return 2
        assumption = scenario["assumption"]
        scenario_meta = scenario["meta"]

    print(f"backtest replay | as_of {as_of} | engine 09.03 | drawdown_limit_bps={spec.drawdown_limit_bps}")

    hypothesis_ids = list(args.hypothesis) or None
    replay_all = False
    if args.hypotheses:
        if args.hypotheses.strip().lower() == "all":
            hypothesis_ids = None
            replay_all = True
        else:
            hypothesis_ids = (hypothesis_ids or []) + [
                item.strip() for item in args.hypotheses.split(",") if item.strip()
            ]

    if hypothesis_ids is not None or replay_all:
        results = replay_hypotheses(
            APEX, as_of, spec=spec, write=write, out_dir=out_dir, only=hypothesis_ids
        )
        failed = 0
        for result in results:
            outcome = result.get("outcome") or {"status": result.get("status"), "reason": result.get("reason")}
            for line in describe(outcome):
                print(line)
            if outcome.get("status") == "unavailable" and (outcome.get("record") or {}).get("checks", {}).get("ok") is False:
                failed += 1
        if args.hypotheses and args.hypotheses.strip().lower() == "all":
            completed = sum(1 for r in results if r["status"] == "completed")
            print(f"summary: {len(results)} hypotheses replayed | completed {completed} | "
                  f"{'written' if write else 'dry-run'}")
        return 1 if failed else 0

    if args.strategy:
        doc = read_json(args.strategy)
        if not isinstance(doc, dict):
            print(f"strategy spec padha nahi ja saka: {args.strategy}")
            return 2
        strategy, why = strategy_from_record(doc, "spec_file", spec)
        if strategy is None:
            print(f"strategy unusable: {why}")
            return 2
        outcome = run_replay(
            APEX,
            strategy,
            as_of,
            spec=spec,
            bars=scenario_bars,
            bar_meta=scenario_meta,
            simulated=scenario_bars is not None,
            assumption=assumption,
        )
        written = None
        if write and outcome.get("record") is not None:
            written = write_replay(APEX, outcome["record"], outcome.get("events", []), out_dir=out_dir)
        for line in describe(outcome):
            print(line)
        if written:
            print(f"  write: {'written' if written['written'] else 'duplicate skipped'} -> {written['path']}")
        if outcome["status"] == "completed":
            return 0
        if outcome["status"] == "unavailable":
            checks = (outcome.get("record") or {}).get("checks") or {}
            return 1 if checks.get("ok") is False else 0
        return 0 if outcome["status"] in ("no_bars", "insufficient_history") else 2

    result = replay_library(APEX, as_of, spec=spec, write=write, out_dir=out_dir)
    index, specs = load_library(APEX)
    library_state = index.get("library_state") or ("empty" if not specs else "specs")
    print(f"strategy library: {len(specs)} spec(s) | library_state={library_state}")
    if result["status"] == "no_strategies":
        print(f"no_strategies: {result['reason']}")
        return 0
    failed = 0
    for outcome in result["outcomes"]:
        for line in describe(outcome):
            print(line)
        checks = (outcome.get("record") or {}).get("checks") or {}
        if outcome.get("status") == "unavailable" and checks.get("ok") is False:
            failed += 1
    print(f"summary: {len(result['outcomes'])} spec(s) | written {result['written']} | duplicates {result['duplicates']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
