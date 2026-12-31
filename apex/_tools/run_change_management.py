"""Entry point: 10.08 change management.

Run from the apex/ workspace root:

    python _tools/run_change_management.py --date 2026-12-30
    python _tools/run_change_management.py --date 2026-12-30 --change path/to/changes.json
    python _tools/run_change_management.py --date 2026-12-30 --change req.json --approval apv.json
    python _tools/run_change_management.py --date 2026-12-30 --verification ver.json
    python _tools/run_change_management.py --date 2026-12-30 --freeze freeze.json
    python _tools/run_change_management.py --date 2026-12-30 --out-dir some/tmp/dir --dry-run

Reads:
  09.06 retraining candidates / promotions  09_learning_eval/06_retraining_queue/candidates, promotions
  07.04 strategy library index              07_strategy/04_strategy_library/library/index.json
  09.01 experiment registry                 09_learning_eval/01_experiment_registry/experiments/<id>.json
  08.09 mode state                          08_risk_execution/09_mode_gate/state/mode.json
  08.10 audit ledger                        08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl
  10.01 registry index                      10_governance/01_model_registry/registry/index.json
  10.04 compliance report                   10_governance/04_policy_compliance/policy/report/<date>.json
  10.10 governance sign-offs                10_governance/10_governance_board/board/signoffs/<id>.json
  freeze config (optional)                  changes/freeze.json
  feeds (optional)                          --change, --approval, --verification, --freeze
  existing records                          changes/<change_id>.json, changes/verifications/<change_id>.json

Writes (under --out-dir, default the component folder):
  10_governance/08_change_management/changes/<change_id>.json               apex.change.record/v1  (create-only)
  10_governance/08_change_management/changes/verifications/<change_id>.json  apex.change.verification/v1  (create-only)
  10_governance/08_change_management/changes/index.json                      apex.change.index/v1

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

from change_management import (  # noqa: E402
    ChangeConflict,
    ChangeError,
    ChangeFeedError,
    load_feed_items,
    run_change_management,
)


def _load_freeze_feed(path):
    if not path:
        return None
    source = Path(path)
    if not source.exists():
        raise ChangeFeedError(f"--freeze feed not found: {source}")
    try:
        import json

        doc = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ChangeFeedError(f"--freeze feed unreadable: {exc}") from exc
    if not isinstance(doc, dict):
        raise ChangeFeedError("--freeze feed must be a JSON object")
    return doc


def main(argv=None):
    parser = argparse.ArgumentParser(description="10.08 change management")
    parser.add_argument("--date", default=_date.today().isoformat(), help="as-of date YYYY-MM-DD")
    parser.add_argument("--change", default=None, help="change request feed (JSON array / object / JSONL)")
    parser.add_argument("--approval", default=None, help="approval feed (JSON array / object / JSONL)")
    parser.add_argument("--verification", default=None, help="verification feed (JSON array / object / JSONL)")
    parser.add_argument("--freeze", default=None, help="freeze window config JSON")
    parser.add_argument("--out-dir", default=None, help="override component folder (changes/ lives inside)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    try:
        change_items = load_feed_items(args.change, "change")
        approval_items = load_feed_items(args.approval, "approval")
        verification_items = load_feed_items(args.verification, "verification")
        freeze_feed = _load_freeze_feed(args.freeze)
    except ChangeFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2

    out_root = Path(args.out_dir) if args.out_dir else None
    try:
        result = run_change_management(
            APEX,
            args.date,
            write=not args.dry_run,
            out_root=out_root,
            change_feed_items=change_items,
            approval_feed_items=approval_items,
            verification_feed_items=verification_items,
            freeze_feed=freeze_feed,
        )
    except ChangeFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2
    except ChangeConflict as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1
    except ChangeError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    index = result["index"]
    counts = index["counts"]
    freeze = index["freeze"]
    print(f"change management | as_of {result['as_of']} | engine 10.08 | advisory-only")
    print(
        f"index: status {index['status']} | total {counts['total']} "
        f"| requested {counts['requested']} | approved {counts['approved']} "
        f"| rejected {counts['rejected']} | blocked {counts['blocked']} "
        f"| applied {counts['applied']} | rolled_back {counts['rolled_back']} "
        f"| pending_approval {len(index['pending_approval'])} "
        f"| failed_verification {len(index['failed_verification'])} "
        f"| freeze {freeze['status']}"
    )
    for change in index["changes"]:
        approval = change["approval_decision"] or "none"
        print(
            f"  {change['kind']} {change['risk_level']} | {change['requested_at']} "
            f"| status {change['status']} | approval {approval} "
            f"| review_due {change['review_due']} | {change['change_id']} | {change['summary']}"
        )
    sources = " | ".join(
        f"{row['name']} {row['status']}" for row in index.get("sources_checked", [])
    )
    print(f"sources: {sources}")
    if args.dry_run:
        print("dry-run: nothing written")
    else:
        print(
            f"written changes {result['written_changes']} "
            f"(duplicates {result['duplicate_changes']}) | written verifications "
            f"{result['written_verifications']} (duplicates {result['duplicate_verifications']}) "
            f"| index {result['index_path']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
