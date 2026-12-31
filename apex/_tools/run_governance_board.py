"""Entry point: 10.10 governance board, sign-off and autonomy level.

Run from the apex/ workspace root:

    python _tools/run_governance_board.py --date 2026-12-30
    python _tools/run_governance_board.py --date 2026-12-30 --signoff path/to/signoffs.json
    python _tools/run_governance_board.py --date 2026-12-30 --autonomy path/to/transition.json
    python _tools/run_governance_board.py --date 2026-12-30 --reconstruct dec-68105da64e4c20b9
    python _tools/run_governance_board.py --date 2026-12-30 --out-dir some/tmp/dir --dry-run

Reads:
  10.01 registry index          10_governance/01_model_registry/registry/index.json
  10.02 access report           10_governance/02_access_control/access/report/<date>.json
  10.03 secrets report          10_governance/03_secrets_governance/secrets/report/<date>.json
  10.04 compliance report       10_governance/04_policy_compliance/policy/report/<date>.json
  10.05 incident index          10_governance/05_incident_log/incidents/index.json
  10.06 health report           10_governance/06_observability_tracing/observability/health/<date>.json
  10.07 restart auth            10_governance/07_backup_dr/dr/restart_auth/<date>.json
  10.08 change index            10_governance/08_change_management/changes/index.json
  10.09 security report         10_governance/09_security_monitoring/security/report/<date>.json
  08.09 mode state              08_risk_execution/09_mode_gate/state/mode.json
  08.08 kill switch state       08_risk_execution/08_kill_switch/state/kill_switch.json
  08.10 audit ledger            08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl
  07.04 strategy library        07_strategy/04_strategy_library/library/index.json
  07.10 decision records        07_strategy/10_decision_gate/decision/<instrument>/<date>.json
  09.01 decision episodes       09_learning_eval/01_experiment_registry/episodes/<episode_id>.json
  feeds (optional)              --signoff <json/jsonl>, --autonomy <json/jsonl>
  existing board records        board/signoffs/, board/autonomy/, board/reconstructions/

Writes (under --out-dir, default the component folder):
  10_governance/10_governance_board/board/reviews/<date>.json                 apex.governance.review/v1
  10_governance/10_governance_board/board/signoffs/<signoff_id>.json           apex.governance.signoff/v1  (create-only)
  10_governance/10_governance_board/board/autonomy/<transition_id>.json        apex.governance.autonomy/v1  (create-only)
  10_governance/10_governance_board/board/reconstructions/<decision_id>.json   apex.governance.reconstruction/v1  (create-only)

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

from governance_board import (  # noqa: E402
    GovernanceConflict,
    GovernanceError,
    GovernanceFeedError,
    load_feed_items,
    run_governance_board,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description="10.10 governance board, sign-off and autonomy level")
    parser.add_argument("--date", default=_date.today().isoformat(), help="as-of date YYYY-MM-DD")
    parser.add_argument("--signoff", default=None, help="sign-off feed (JSON array / object / JSONL)")
    parser.add_argument("--autonomy", default=None, help="autonomy transition feed (JSON array / object / JSONL)")
    parser.add_argument("--reconstruct", action="append", default=None, help="limit reconstruction to a decision id")
    parser.add_argument("--out-dir", default=None, help="override component folder (board/ lives inside)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    try:
        signoff_items = load_feed_items(args.signoff, "signoff")
    except GovernanceFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2
    try:
        autonomy_items = load_feed_items(args.autonomy, "autonomy")
    except GovernanceFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2

    out_root = Path(args.out_dir) if args.out_dir else None
    try:
        result = run_governance_board(
            APEX,
            args.date,
            write=not args.dry_run,
            out_root=out_root,
            signoff_feed_items=signoff_items,
            autonomy_feed_items=autonomy_items,
            reconstruct_ids=args.reconstruct,
        )
    except GovernanceFeedError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2
    except GovernanceConflict as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1
    except GovernanceError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    review = result["review"]
    counts = review["counts"]
    print(f"governance board | as_of {result['as_of']} | engine 10.10 | authorize only, never executes")
    print(
        f"verdict {review['verdict']} | autonomy {review['autonomy_level']} "
        f"(source {review['autonomy']['source']}, observed_mode {review['autonomy']['observed_mode']}, "
        f"next {review['autonomy']['next_stage']}) | signoffs {counts['signoffs']} "
        f"| transitions {counts['transitions']} | evidence_digest {review['evidence_digest']}"
    )
    for check in review["checks"]:
        suffix = f" ({check['reason']})" if check["reason"] else ""
        print(f"  {check['name']}: {check['status']}{suffix}" + (f" — {check['detail']}" if check.get("detail") else ""))
    print(f"open conditions ({len(review['open_conditions'])}): {', '.join(review['open_conditions']) or 'none'}")
    for rec in result["reconstructions"]:
        print(
            f"  reconstruction {rec['decision_id']} | {rec.get('instrument')} | completeness {rec['completeness']} "
            f"| gaps {rec['gaps'] or 'none'}"
        )
    if args.dry_run:
        print("dry-run: nothing written")
    else:
        print(
            f"written signoffs {result['written_signoffs']} (duplicates {result['duplicate_signoffs']}) "
            f"| transitions {result['written_transitions']} (duplicates {result['duplicate_transitions']}) "
            f"| reconstructions {result['written_reconstructions']} (duplicates {result['duplicate_reconstructions']}) "
            f"| review {result['review_path']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
