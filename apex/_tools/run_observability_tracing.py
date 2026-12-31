"""Entry point: 10.06 observability and tracing — run traces + trace index + health report.

Run from the apex/ workspace root:

    python _tools/run_observability_tracing.py --date 2026-12-30
    python _tools/run_observability_tracing.py --runs path/to/run_feed.jsonl
    python _tools/run_observability_tracing.py --date 2026-12-30 --out <dir> --dry-run

Reads:
  08.10 audit ledger       08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl  (verified, read-only)
  agent decision briefs    agents/records/decision_brief/<pair>/<date>.json
  08.07 reconciliation     08_risk_execution/07_position_reconciliation/recon/<date>.json + recon/account/<date>.json
  08.09 mode gate state    08_risk_execution/09_mode_gate/state/mode.json
  08.08 kill switch state  08_risk_execution/08_kill_switch/state/kill_switch.json
  09.02 eval runs          09_learning_eval/02_evaluation_harness/evals/<date>.json
  09.08 cost ledger        09_learning_eval/08_cost_mistake_ledger/ledger/<yyyy-mm>.jsonl
  run feed (optional)      --runs <jsonl>  (AgentOS / scheduler records with timing and cost)

Writes (default output root 10_governance/06_observability_tracing):
  tracing/runs/<run_id>.json                  apex.trace.run/v1  (create-only)
  tracing/index.json                          apex.trace.index/v1
  observability/health/<date>.json           apex.obs.health/v1

Exit codes: 0 ok; 1 conflict/unreadable; 2 unusable feed or arguments.
"""

import argparse
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from observability_tracing import (  # noqa: E402
    TraceConflict,
    TraceError,
    date_part,
    default_as_of,
    feed_runs,
    run_tracing,
)


def describe_run(run):
    calls = run["telemetry"]["tool_calls"]
    return (
        f"  {run['kind']} | {run['actor']} | {run['started_at']} | status {run['status']} "
        f"| steps {len(run['steps'])} | duration_ms {run['duration_ms']} | tool_calls {calls} "
        f"| {run['run_id']} | {run['source']}"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description="10.06 observability and tracing")
    parser.add_argument("--date", default=None, help="as-of date YYYY-MM-DD (default: latest date in inputs)")
    parser.add_argument("--runs", default=None, help="run feed jsonl (AgentOS / scheduler records)")
    parser.add_argument("--out", default=None, help="output root (default: component dir)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    as_of = date_part(args.date) if args.date else default_as_of(APEX)
    if as_of is None:
        print("as_of unknown: koi dated input nahi mila — --date do")
        return 2

    if args.runs:
        try:
            feed_runs(Path(args.runs), as_of)
        except TraceError as exc:
            print(f"run feed unusable: {exc}")
            return 2

    write = not args.dry_run
    out_root = Path(args.out) if args.out else None
    try:
        result = run_tracing(APEX, as_of, write=write, out_root=out_root, runs_feed=args.runs)
    except TraceConflict as exc:
        print(f"conflict: {exc}")
        return 1
    except TraceError as exc:
        print(f"tracing failed: {exc}")
        return 1

    index = result["index"]
    health = result["health"]
    print(f"observability tracing | as_of {as_of} | engine 10.06 | observe-only")
    for run in result["runs"]:
        print(describe_run(run))
    counts = index["counts"]
    telemetry = index["telemetry"]
    by_kind = " ".join(f"{key}={value}" for key, value in counts["by_kind"].items()) or "-"
    by_status = " ".join(f"{key}={value}" for key, value in counts["by_status"].items()) or "-"
    print(
        f"index: status {index['status']} | runs {counts['total']} | kind {by_kind} | status {by_status} "
        f"| latency {telemetry['latency']} | cost {telemetry['cost']} | tool_calls {telemetry['tool_calls']}"
    )
    checks = " | ".join(f"{check['name']} {check['status']}" for check in health["checks"])
    print(f"health: status {health['status']} | {checks}")
    if health["reason"]:
        print(f"  reason: {health['reason']}")
    if write:
        print(
            f"written {result['written']} | duplicates {result['duplicates']} "
            f"| index {result['index_path']} | health {result['health_path']}"
        )
    else:
        print("dry-run: nothing written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
