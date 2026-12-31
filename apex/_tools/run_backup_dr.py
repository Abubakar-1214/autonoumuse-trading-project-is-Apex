"""Entry point: 10.07 backup and disaster recovery — manifests, restore tests,
recovery plan and safe-restart authorization.

Run from the apex/ workspace root:

    python _tools/run_backup_dr.py --date 2026-12-30
    python _tools/run_backup_dr.py --date 2026-12-30 --backup path/to/manifest_feed.json
    python _tools/run_backup_dr.py --date 2026-12-30 --restore path/to/restore_feed.json
    python _tools/run_backup_dr.py --date 2026-12-30 --plan path/to/plan_feed.json
    python _tools/run_backup_dr.py --date 2026-12-30 --approve path/to/approval.json
    python _tools/run_backup_dr.py --date 2026-12-30 --out <dir> --dry-run

Reads:
  08.10 audit ledger       08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl
  08.09 mode gate state    08_risk_execution/09_mode_gate/state/mode.json
  08.08 kill switch state  08_risk_execution/08_kill_switch/state/kill_switch.json
  08.07 reconciliation     08_risk_execution/07_position_reconciliation/recon/<date>.json
  state inventory          json / jsonl state files listed in backup_dr.STATE_SOURCES
  feeds (optional)         --backup / --restore / --plan / --approve json or jsonl

Writes (default output root 10_governance/07_backup_dr):
  backup/manifests/<backup_id>.json      apex.backup.manifest/v1      (create-only)
  backup/restore_tests/<test_id>.json    apex.backup.restore_test/v1  (create-only)
  dr/plans/<plan_id>.json                apex.dr.plan/v1              (create-only)
  dr/restart_auth/<date>.json            apex.dr.restart_auth/v1      (daily report)

Exit codes: 0 ok; 1 conflict/unreadable; 2 unusable feed or arguments.
"""

import argparse
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from backup_dr import (  # noqa: E402
    BackupConflict,
    BackupError,
    BackupFeedError,
    date_part,
    default_as_of,
    load_feed_items,
    run_backup_dr,
)


def _single(path, label):
    items = load_feed_items(path, label)
    if len(items) != 1:
        raise BackupFeedError(f"--{label} expects exactly one object, got {len(items)}")
    return items[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description="10.07 backup and disaster recovery")
    parser.add_argument("--date", default=None, help="as-of date YYYY-MM-DD (default: latest dated input)")
    parser.add_argument("--backup", default=None, help="backup manifest feed (json / jsonl)")
    parser.add_argument("--restore", default=None, help="restore test feed (json / jsonl)")
    parser.add_argument("--plan", default=None, help="recovery plan feed (json / jsonl)")
    parser.add_argument("--approve", default=None, help="human restart approval json")
    parser.add_argument("--out", default=None, help="output root (default: component dir)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    as_of = date_part(args.date) if args.date else default_as_of(APEX)
    if as_of is None:
        print("as_of unknown: koi dated input nahi mila — --date do")
        return 2

    try:
        backup_items = load_feed_items(args.backup, "backup") if args.backup else []
        restore_items = load_feed_items(args.restore, "restore") if args.restore else []
        plan_items = load_feed_items(args.plan, "plan") if args.plan else []
        approval = _single(args.approve, "approve") if args.approve else None
    except BackupFeedError as exc:
        print(f"feed unusable: {exc}")
        return 2

    write = not args.dry_run
    out_root = Path(args.out) if args.out else None
    try:
        result = run_backup_dr(
            APEX,
            as_of,
            write=write,
            out_root=out_root,
            backup_feed_items=backup_items,
            restore_feed_items=restore_items,
            plan_feed_items=plan_items,
            approval=approval,
        )
    except BackupFeedError as exc:
        print(f"feed unusable: {exc}")
        return 2
    except BackupConflict as exc:
        print(f"conflict: {exc}")
        return 1
    except BackupError as exc:
        print(f"backup_dr failed: {exc}")
        return 1

    summary = result["summary"]
    auth = result["restart_auth"]
    inventory = summary["state_inventory"]
    print(f"backup dr | as_of {as_of} | engine 10.07 | authorize-only")
    print(
        f"backups: status {summary['status']} | manifests {summary['backups']} "
        f"(verified {summary['backups_verified']}, failed {summary['backups_failed']}) "
        f"| restore_tests {summary['restore_tests']} | last_restore_test {summary['last_restore_test']} "
        f"| restore_test_pass_rate {summary['restore_test_pass_rate']}"
    )
    print(
        f"plan: {summary['plan']} | rpo_target {summary['rpo_target']} | rto_target {summary['rto_target']}"
    )
    print(f"state inventory: {inventory['files']} files | {inventory['bytes']} bytes")
    for check in auth["checks"]:
        state = "pass" if check["passed"] else f"fail ({check['reason']})"
        print(f"  check {check['name']}: {state}")
    blocked = ", ".join(auth["blocked_by"]) if auth["blocked_by"] else "-"
    print(
        f"restart: status {auth['status']} | passed {auth['passed_count']}/{auth['check_count']} "
        f"| blocked_by {blocked} | authorized_by {auth['authorized_by']}"
    )
    if write:
        written = result["written"]
        duplicates = result["duplicates"]
        print(
            f"written manifests {written['manifests']} (duplicates {duplicates['manifests']}) "
            f"| restore_tests {written['restore_tests']} (duplicates {duplicates['restore_tests']}) "
            f"| plans {written['plans']} (duplicates {duplicates['plans']}) "
            f"| restart_auth {result['paths']['restart_auth']}"
        )
    else:
        print("dry-run: nothing written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
