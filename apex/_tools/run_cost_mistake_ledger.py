"""Entry point: 09.08 cost and mistake ledger — realised cost vs model, mistakes, attribution.

Run from the apex/ workspace root:

    python _tools/run_cost_mistake_ledger.py
    python _tools/run_cost_mistake_ledger.py --date 2026-12-29
    python _tools/run_cost_mistake_ledger.py --date 2026-12-29 --out some/tmp/dir
    python _tools/run_cost_mistake_ledger.py --costs manual_costs.json --mistakes manual_mistakes.json
    python _tools/run_cost_mistake_ledger.py --date 2026-12-29 --dry-run

Reads (every source is sliced at --date; future records are ignored):
  08.05 fills        08_risk_execution/05_fill_tracking/fills/<date>.jsonl
  08.06 trades       08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json
  08.04 routing      08_risk_execution/04_order_routing/routing/<date>/<order_id>.json
  08.07 recon        08_risk_execution/07_position_reconciliation/recon/<date>.json
  08.10 audit        08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl
  07.06 cost model   07_strategy/06_cost_model/cost/<instrument>/<date>.json
  06.02 regime       06_forecasting/02_market_regime/regime/<instrument>/*.json
  01.07 instruments  01_integrity/07_instrument_intel/instruments/registry.json
  09.08 existing     ledger/<yyyy-mm>.jsonl, mistakes/<yyyy-mm>.jsonl (idempotent resume)

Writes (default output dir 09_learning_eval/08_cost_mistake_ledger):
  ledger/<yyyy-mm>.jsonl         apex.cost.ledger/v1 (append-only)
  mistakes/<yyyy-mm>.jsonl       apex.mistake.log/v1 (append-only)
  attribution/<date>.json        apex.attribution.report/v1

Exit codes: 0 ok; 2 unusable input (bad --date / unreadable manual feed) — nothing written.
"""

import argparse
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from cost_mistake_ledger import (  # noqa: E402
    LedgerSpec,
    build_ledger,
    default_as_of,
    load_feed,
    write_ledger,
)


def parse_day(value):
    text = str(value)[:10]
    try:
        _date.fromisoformat(text)
    except ValueError:
        return None
    return text


def describe(outcome):
    report = outcome["report"]
    ledger = report["ledger"]
    mistakes = report["mistakes"]
    total = report["total"]
    lines = [
        f"cost & mistake ledger | as_of {report['as_of']}",
        f"status: {report['status']} | available={report['available']}",
        f"cost entries: {ledger['entries']} (new {len(outcome['cost_entries'])}, duplicated {outcome['skipped_cost']}) "
        f"| by_mode={ledger['by_mode']}",
        f"  realized_mean_bps={ledger['realized_mean_bps']} | model_mean_bps={ledger['model_mean_bps']} "
        f"| variance_mean_bps={ledger['variance_mean_bps']} (n={ledger['variance_n']}) "
        f"| fee_basis_unavailable={ledger['fee_basis_unavailable']}",
        f"mistakes: {mistakes['entries']} (new {len(outcome['mistake_entries'])}, duplicated {outcome['skipped_mistakes']}) "
        f"| by_category={mistakes['by_category']} | by_severity={mistakes['by_severity']} | open={mistakes['open']}",
        f"attribution: trades={total['trades']} | net_bps={total['net_bps']} | gross_bps={total['gross_bps']} "
        f"| net_currency={total['net_currency']} | reconciliation_error_bps={report['reconciliation_error_bps']}",
    ]
    by_strategy = report["by_strategy"]["buckets"]
    if by_strategy:
        for label, block in by_strategy.items():
            lines.append(
                f"  strategy {label}: trades={block['trades']} net_bps={block['net_bps']} net_currency={block['net_currency']}"
            )
    else:
        lines.append(f"  by_strategy: unavailable ({report['by_strategy']['reason']})")
    regime = report["by_regime"]
    lines.append(
        f"  by_regime: available={regime['available']} buckets={list((regime['buckets'] or {}).keys())} "
        f"| reason={regime['reason']}"
    )
    by_cost = report["by_cost"]
    lines.append(
        f"  by_cost: available={by_cost['available']} | entries={by_cost['entries']} "
        f"| realized_cost_bps={by_cost['realized_cost_bps']} | model_cost_bps={by_cost['model_cost_bps']} "
        f"| fee_bps_recorded={by_cost['fee_bps_recorded']}"
    )
    by_risk = report["by_risk"]
    lines.append(
        f"  by_risk: available={by_risk['available']} | trades_with_risk={by_risk['trades_with_risk']} "
        f"| r_multiple_mean={by_risk['r_multiple_mean']} | reason={by_risk['reason']}"
    )
    lines.append(f"  reason: {report['reason']}")
    problems = report["inputs"]["manual_problems"]
    if problems:
        lines.append(f"  manual problems: {problems}")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description="09.08 cost and mistake ledger")
    parser.add_argument("--date", default=None, help="as-of date (default: latest on-disk data date <= today)")
    parser.add_argument("--out", default=None, help="output directory (default: component dir)")
    parser.add_argument("--costs", default=None, help="manual cost feed JSON")
    parser.add_argument("--mistakes", default=None, help="manual mistake feed JSON")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    for label, path in (("--costs", args.costs), ("--mistakes", args.mistakes)):
        if path is None:
            continue
        rows, problem = load_feed(path)
        if problem:
            print(f"unusable input: {label} {problem} ({path})")
            return 2

    as_of = parse_day(args.date) if args.date else default_as_of(APEX)
    if as_of is None:
        print(f"unusable input: bad --date {args.date!r} (expected YYYY-MM-DD)")
        return 2

    spec = LedgerSpec()
    outcome = build_ledger(APEX, as_of, spec=spec, cost_feed=args.costs, mistake_feed=args.mistakes)
    for line in describe(outcome):
        print(line)

    if args.dry_run:
        print("dry-run: nothing written")
        return 0

    result = write_ledger(APEX, outcome, out_dir=Path(args.out) if args.out else None, spec=spec)
    print(
        f"wrote: cost {result['cost']['entries']} entr{'y' if result['cost']['entries'] == 1 else 'ies'} "
        f"| mistakes {result['mistakes']['entries']} | attribution "
        f"{Path(result['report']['path']).name} "
        f"({'written' if result['report']['written'] else 'duplicate skipped'})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
