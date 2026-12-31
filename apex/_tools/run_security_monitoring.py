"""Entry point: 10.09 security monitoring — cyber alerts + threat report + tasks.

Run from the apex/ workspace root:

    python _tools/run_security_monitoring.py --date 2026-12-30
    python _tools/run_security_monitoring.py --date 2026-12-30 --finding findings.json
    python _tools/run_security_monitoring.py --date 2026-12-30 --out <dir> --dry-run

Reads:
  08.10 audit ledger        08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl   (verified, read-only)
  10.02 access log + report 10_governance/02_access_control/access/log/<date>.jsonl, report/<date>.json
  10.03 secrets report      10_governance/03_secrets_governance/secrets/report/<date>.json
  10.01 registry index      10_governance/01_model_registry/registry/index.json + entries/<entry_id>.json
  10.08 change records      10_governance/08_change_management/changes/ (when present)
  08.07 recon + account     08_risk_execution/07_position_reconciliation/recon/<date>.json, recon/account/<date>.json
  findings feed (optional)  --finding <json|jsonl>  (manual security finding / vulnerability)
  existing alerts + tasks   10_governance/09_security_monitoring/security/alerts/<date>.jsonl, security/tasks/<task_id>.json

Writes (default output root 10_governance/09_security_monitoring):
  security/alerts/<date>.jsonl        apex.security.alert/v1  (append-only)
  security/tasks/<task_id>.json       apex.security.task/v1   (create-only)
  security/report/<date>.json         apex.security.report/v1

Exit codes: 0 ok; 1 unreadable input / rule violation; 2 unusable feed or arguments.
"""

import argparse
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from security_monitoring import (  # noqa: E402
    SecurityError,
    date_part,
    default_as_of,
    load_findings,
    run_monitoring,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description="10.09 security monitoring")
    parser.add_argument("--date", default=None, help="as-of date YYYY-MM-DD (default: latest date in inputs)")
    parser.add_argument(
        "--finding",
        action="append",
        default=None,
        help="findings feed json/jsonl (repeatable): {kind, severity, title?, evidence_refs[], source_ref?}",
    )
    parser.add_argument("--out", default=None, help="output root (default: component dir)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    as_of = date_part(args.date) if args.date else default_as_of(APEX)
    if as_of is None:
        print("as_of unknown: koi dated input nahi mila — --date do")
        return 2

    findings = None
    if args.finding:
        findings = []
        for path in args.finding:
            try:
                findings.extend(load_findings(Path(path), as_of))
            except SecurityError as exc:
                print(f"findings feed unusable: {exc}")
                return 2

    write = not args.dry_run
    out_root = Path(args.out) if args.out else None
    try:
        result = run_monitoring(APEX, as_of, write=write, out_root=out_root, findings=findings)
    except SecurityError as exc:
        print(f"security monitoring failed: {exc}")
        return 1

    report = result["report"]
    print(f"security monitoring | as_of {as_of} | engine 10.09 | observe-and-alert only")
    print("checks: " + " | ".join(f"{check['name']} {check['status']}" for check in report["checks"]))
    for check in report["checks"]:
        if check["status"] != "pass":
            print(f"  {check['name']}: {check['reason']}")
    counts = report["alerts"]
    by_severity = " ".join(f"{key}={value}" for key, value in counts["by_severity"].items()) or "-"
    by_kind = " ".join(f"{key}={value}" for key, value in counts["by_kind"].items()) or "-"
    print(
        f"alerts: total {counts['total']} | new {counts['new']} | open {counts['open']} "
        f"| triaged {counts['triaged']} | closed {counts['closed']} | severity {by_severity} | kind {by_kind}"
    )
    for alert in result["new_alerts"]:
        print(
            f"  new alert {alert['alert_id']} | {alert['severity']} | {alert['kind']} | {alert['title']} "
            f"| task {alert['remediation']['task_id']} owner {alert['remediation']['owner']} "
            f"due {alert['remediation']['due']}"
        )
    print(
        f"status: {report['status']} | open_alerts {report['open_alerts']} | tasks {len(report['tasks'])}"
    )
    if report["reason"]:
        print(f"  reason: {report['reason']}")
    if write:
        print(
            f"written {result['written']} alert(s) | duplicates {result['duplicates']} "
            f"| report {result['report_path']}"
        )
    else:
        print("dry-run: nothing written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
