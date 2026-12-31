"""Entry point: 10.04 policy compliance — obligations register + control checks.

Run from the apex/ workspace root:

    python _tools/run_policy_compliance.py --date 2026-12-30
    python _tools/run_policy_compliance.py --date 2026-12-30 --obligations path/to/obligations.json
    python _tools/run_policy_compliance.py --date 2026-12-30 --out-dir some/tmp/dir

Reads:
  policies              _shared/policies/security.md, _shared/policies/data-rights.md
  source approvals      00_acquisition/01_source_registry/sources/*.md
  entitlement ledger    01_integrity/10_entitlement_cost/ledger/*.jsonl
  08.09 mode state      08_risk_execution/09_mode_gate/state/mode.json
  08.10 audit ledger    08_risk_execution/10_audit/audit/*.jsonl   (hash chain verify, read-only)
  01.07 broker config   01_integrity/07_instrument_intel/instruments/brokers/exness.json
  10.10 signoffs        10_governance/10_governance_board/board/signoffs/*.json  (none today)
  obligations feed      --obligations <json> (array / object / JSONL / {"obligations": [...]})
  obligations register  policy/obligations.json (immutable merge; never overwritten)

Writes (under --out-dir, default the component folder):
  10_governance/04_policy_compliance/policy/obligations.json        (apex.compliance.obligation/v1 list)
  10_governance/04_policy_compliance/policy/checks/<date>.json      (apex.compliance.check/v1 list)
  10_governance/04_policy_compliance/policy/report/<date>.json      (apex.compliance.report/v1)

Exit codes: 0 ok; 1 conflict / unreadable existing record — nothing written;
2 unusable input (bad --date, bad --obligations feed) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from policy_compliance import (  # noqa: E402
    PolicyError,
    PolicyInputError,
    parse_day_str,
    run_compliance,
)

COMPONENT = APEX / "10_governance" / "04_policy_compliance"


def load_feed(path):
    if not path:
        return [], None
    source = Path(path)
    if not source.exists():
        return None, f"--obligations feed not found: {source}"
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"--obligations feed unreadable: {exc}"
    stripped = text.strip()
    if not stripped:
        return [], None
    try:
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            items = parsed if isinstance(parsed, list) else [parsed]
        elif stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                items = [json.loads(line) for line in stripped.splitlines() if line.strip()]
            else:
                if isinstance(parsed, dict) and isinstance(parsed.get("obligations"), list):
                    items = parsed["obligations"]
                else:
                    items = [parsed]
        else:
            items = [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        return None, f"--obligations feed unreadable: {exc}"
    return items, None


def describe(result):
    report = result["report"]
    print(
        f"policy compliance | as_of {report['as_of']} | status {report['status']} | "
        f"live_ready {str(report['live_ready']).lower()} | engine 10.04"
    )
    for check in result["checks"]:
        reason = f" — {check['reason']}" if check.get("reason") else ""
        print(f"  {check['name']}: {check['status']}{reason}")
    print(
        f"  obligations: {report['obligations_count']} | open_issues: {report['open_issues']} | "
        f"+{len(result['new_obligations'])} new"
    )
    print(f"  reason: {report['reason']}")
    print(f"  obligations: {result['obligations_path']}")
    print(f"  checks: {result['checks_path']}")
    print(f"  report: {result['report_path']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="10.04 policy compliance — obligations register + control checks")
    ap.add_argument("--date", default=_date.today().isoformat(), help="as-of date (YYYY-MM-DD)")
    ap.add_argument("--obligations", default=None, help="JSON/JSONL feed of obligation inputs")
    ap.add_argument("--out-dir", default=None, help="override component folder (policy/ lives inside)")
    args = ap.parse_args(argv)

    day_str = parse_day_str(args.date)
    if day_str is None:
        print(f"ERROR: invalid --date {args.date!r} — nothing written")
        return 2
    day = _date.fromisoformat(day_str)

    feed, feed_problem = load_feed(args.obligations)
    if feed_problem:
        print(f"ERROR: {feed_problem} — nothing written")
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    try:
        result = run_compliance(APEX, day, obligation_feed=feed, out_dir=out_dir)
    except PolicyInputError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2
    except PolicyError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    describe(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
