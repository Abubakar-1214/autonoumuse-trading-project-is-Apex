"""Entry point: 10.05 incident and postmortem log.

Run from the apex/ workspace root:

    python _tools/run_incident_log.py --date 2026-12-30
    python _tools/run_incident_log.py --date 2026-12-30 --incident path/to/incidents.json
    python _tools/run_incident_log.py --date 2026-12-30 --postmortem path/to/postmortem.json
    python _tools/run_incident_log.py --date 2026-12-30 --out-dir some/tmp/dir --dry-run

Reads:
  08.08 kill switch state      08_risk_execution/08_kill_switch/state/kill_switch.json
  08.09 mode state             08_risk_execution/09_mode_gate/state/mode.json
  08.07 reconciliation         08_risk_execution/07_position_reconciliation/recon/<date>.json
  08.10 audit ledger           08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl
  10.06 observability health   10_governance/06_observability_tracing/observability/health/<date>.json
  09.04 drift alerts           09_learning_eval/04_drift_detection/alerts/<date>.jsonl (advisory only)
  feeds (optional)             --incident <json/jsonl>, --postmortem <json/jsonl>
  existing records             incidents/<incident_id>.json, incidents/<incident_id>.postmortem.json

Writes (under --out-dir, default the component folder):
  10_governance/05_incident_log/incidents/<incident_id>.json              apex.incident.record/v1  (create-only)
  10_governance/05_incident_log/incidents/<incident_id>.postmortem.json   apex.incident.postmortem/v1  (create-only)
  10_governance/05_incident_log/incidents/index.json                      apex.incident.index/v1

Exit codes: 0 ok; 1 conflict/unreadable source — nothing written;
2 unusable input (bad --date or feed) — nothing written.
"""

import argparse
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from incident_log import (  # noqa: E402
    IncidentConflict,
    IncidentError,
    IncidentFeedError,
    load_feed_items,
    run_incident_log,
)


def _fmt_metric(value):
    if value is None:
        return "null"
    return f"{value['mean_seconds']}s (n={value['samples']})"


def main(argv=None):
    parser = argparse.ArgumentParser(description="10.05 incident and postmortem log")
    parser.add_argument("--date", default=_date.today().isoformat(), help="as-of date YYYY-MM-DD")
    parser.add_argument("--incident", default=None, help="incident feed (JSON array / object / JSONL)")
    parser.add_argument("--postmortem", default=None, help="postmortem feed (JSON array / object / JSONL)")
    parser.add_argument("--out-dir", default=None, help="override component folder (incidents/ lives inside)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    try:
        incident_items = load_feed_items(args.incident, "incident")
    except IncidentFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2
    try:
        postmortem_items = load_feed_items(args.postmortem, "postmortem")
    except IncidentFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2

    out_root = Path(args.out_dir) if args.out_dir else None
    try:
        result = run_incident_log(
            APEX,
            args.date,
            write=not args.dry_run,
            out_root=out_root,
            incident_feed_items=incident_items,
            postmortem_feed_items=postmortem_items,
        )
    except IncidentFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2
    except IncidentConflict as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1
    except IncidentError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    index = result["index"]
    counts = index["counts"]
    print(f"incident log | as_of {result['as_of']} | engine 10.05 | advisory-only")
    print(
        f"index: status {index['status']} | incidents {counts['total']} "
        f"| severity {counts['by_severity']} | status {counts['by_status']} "
        f"| mttd {_fmt_metric(index['mttd'])} | mttr {_fmt_metric(index['mttr'])} "
        f"| recurrence {'null' if index['recurrence'] is None else index['recurrence']['count']} "
        f"| postmortem_due {len(index['postmortem_due'])} | runbooks {len(index['runbooks'])}"
    )
    for incident in index["incidents"]:
        print(
            f"  {incident['severity']} {incident['kind']} | {incident['detected_at']} "
            f"| status {incident['status']} | postmortem_required {incident['postmortem_required']} "
            f"| {incident['incident_id']} | {incident['summary']}"
        )
    sources = " | ".join(
        f"{row['name']} {row['status']}" for row in index.get("sources_checked", [])
    )
    print(f"sources: {sources}")
    if args.dry_run:
        print("dry-run: nothing written")
    else:
        print(
            f"written incidents {result['written_incidents']} "
            f"(duplicates {result['duplicate_incidents']}) | written postmortems "
            f"{result['written_postmortems']} (duplicates {result['duplicate_postmortems']}) "
            f"| index {result['index_path']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
