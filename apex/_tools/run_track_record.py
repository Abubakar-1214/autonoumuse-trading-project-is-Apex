"""Entry point: 09.07 paper / live track record — fills, trades, equity by mode.

Run from the apex/ workspace root:

    python _tools/run_track_record.py
    python _tools/run_track_record.py --date 2026-12-29
    python _tools/run_track_record.py --date 2026-12-29 --min-trades 30
    python _tools/run_track_record.py --date 2026-12-29 --out some/tmp/dir
    python _tools/run_track_record.py --date 2026-12-29 --dry-run

Reads (every source is sliced at --date; future records are ignored):
  08.05 fills        08_risk_execution/05_fill_tracking/fills/<date>.jsonl
  08.06 trades       08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json
  08.06 states       08_risk_execution/06_trade_lifecycle/state/<order_id>.json
  08.07 account      08_risk_execution/07_position_reconciliation/recon/account/<date>.json
  08.09 mode         08_risk_execution/09_mode_gate/state/mode.json
  08.10 audit        08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl
  07.10 decisions    07_strategy/10_decision_gate/decision/<instrument>/<date>.json
  07.04 library      07_strategy/04_strategy_library/library/index.json
  09.03 replays      09_learning_eval/03_backtest_replay/replays/<replay_id>.json

Writes (default output dir 09_learning_eval/07_track_record):
  track_record/<date>.json               apex.trackrecord.day/v1
  strategies/<strategy_id>.<mode>.json   apex.trackrecord.strategy/v1 (only when trades exist)
  index.json                             apex.trackrecord.index/v1

Exit codes: 0 ok; 2 unusable input (bad --date / --min-trades) — nothing written.
"""

import argparse
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from track_record import (  # noqa: E402
    TrackRecordSpec,
    build_track_record,
    default_as_of,
    write_track_record,
)


def parse_day(value):
    text = str(value)[:10]
    try:
        _date.fromisoformat(text)
    except ValueError:
        return None
    return text


def _mode_line(label, counts):
    return f"  {label}: " + " | ".join(f"{mode} {counts.get(mode, 0)}" for mode in ("paper", "micro_live", "live"))


def describe(outcome):
    record = outcome["record"]
    counts = record["counts"]
    equity = record["equity"]
    live = record["live_trades_completed"]
    mode_state = record["mode_state"]
    decisions = record["decisions"]
    audit = record["audit"]
    lines = [
        f"track record | as_of {record['as_of']} | min_trades={record['spec']['min_trades']} "
        f"| mode={record.get('mode')} ({mode_state.get('reason') or 'from 08.09'})",
        f"status: {record['status']} | available={record['available']}",
        _mode_line("fills", counts["fills"]),
        _mode_line("trades", counts["trades"]),
        _mode_line("closed", counts["closed_trades"]),
        _mode_line("open positions", record["open_positions"]),
    ]
    realized = record["realized_pnl"]
    if realized is None:
        lines.append("  realized_pnl: null (no closed trades)")
    else:
        parts = []
        for mode in ("paper", "micro_live", "live"):
            block = realized.get(mode) or {}
            if block.get("available"):
                parts.append(f"{mode} net {block.get('net')} gross {block.get('gross')} {block.get('currency')} n={block.get('closed_trades')}")
            else:
                parts.append(f"{mode} unavailable ({block.get('reason')})")
        lines.append("  realized_pnl: " + " | ".join(parts))
    if equity.get("available"):
        lines.append(
            f"  equity: value={equity.get('value')} {equity.get('currency')} | points={equity.get('points')} "
            f"| peak={equity.get('peak_equity')} | drawdown_pct={equity.get('drawdown_pct')} "
            f"| reason={equity.get('reason')}"
        )
    else:
        lines.append(f"  equity: unavailable ({equity.get('reason')})")
    lines.append(
        f"  live_trades_completed: micro_live {live['micro_live']} | live {live['live']} | total {live['total']} "
        f"| live_track_record={record['live_track_record']}"
    )
    strategies = outcome.get("strategies") or []
    lines.append(f"  strategies: {len(strategies)}")
    for rec in strategies:
        lines.append(
            f"    {rec['strategy_id']} [{rec['mode']}]: status={rec['status']} | n_trades={rec['n_trades']} "
            f"| sample_ok={rec['sample_ok']} | metrics={rec['net_edge_bps']}/{rec['hit_rate']}"
        )
    comparison = record["backtest_comparison"]
    if comparison.get("available"):
        lines.append(f"  backtest_comparison: {len(comparison.get('strategies') or [])} strategy delta(s)")
    else:
        lines.append(f"  backtest_comparison: unavailable ({comparison.get('reason')})")
    lines.append(
        f"  decisions: {decisions['records']} record(s) | intents={decisions['intents']} "
        f"| by_decision={decisions['by_decision']}"
    )
    lines.append(
        f"  audit: {audit['events']} event(s) | fill_events={audit['fill_events']} "
        f"| trade_events={audit['trade_events']}"
    )
    lines.append(f"  reason: {record['reason']}")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description="09.07 paper / live track record")
    parser.add_argument("--date", default=None, help="as-of date (default: latest on-disk data date <= today)")
    parser.add_argument("--min-trades", type=int, default=30, help="minimum closed trades before performance metrics")
    parser.add_argument("--out", default=None, help="output directory (default: component dir)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    if args.min_trades < 1:
        print("unusable input: --min-trades must be >= 1")
        return 2
    as_of = parse_day(args.date) if args.date else default_as_of(APEX)
    if as_of is None:
        print(f"unusable input: bad --date {args.date!r} (expected YYYY-MM-DD)")
        return 2

    spec = TrackRecordSpec(min_trades=args.min_trades)
    outcome = build_track_record(APEX, as_of, spec=spec)
    for line in describe(outcome):
        print(line)

    if args.dry_run:
        print("dry-run: nothing written")
        return 0

    result = write_track_record(APEX, outcome, out_dir=Path(args.out) if args.out else None, spec=spec)
    day = result["day"]
    print(
        f"wrote: {Path(day['path']).name} ({'written' if day['written'] else 'duplicate skipped'}) "
        f"| strategies {len(result['strategies'])} | index.json "
        f"({'written' if result['index']['written'] else 'duplicate skipped'})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
