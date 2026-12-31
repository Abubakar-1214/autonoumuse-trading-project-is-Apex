"""Entry point: 10.03 secrets governance — reference inventory, rotation, leak scan, report.

Run from the apex/ workspace root:

    python _tools/run_secrets_governance.py --date 2026-12-30
    python _tools/run_secrets_governance.py --date 2026-12-30 --secrets path/to/refs.json
    python _tools/run_secrets_governance.py --date 2026-12-30 --rotation path/to/rotations.json
    python _tools/run_secrets_governance.py --date 2026-12-30 --out-dir some/tmp/dir

Reads:
  00.10 ops control plane  00_acquisition/10_ops_control_plane/secrets.yaml       (vault:// refs)
  00.01 source approvals   00_acquisition/01_source_registry/sources/*.md         (auth: env: refs)
  record folders           audit ledger, 08/09/10 records, 07 decisions           (leak scan targets)
  explicit feeds           --secrets <json> (references only), --rotation <json> (rotation events)
  existing records         secrets/refs/*.json, secrets/rotations/*.json

Writes (under --out-dir, default the component folder):
  10_governance/03_secrets_governance/secrets/refs/<secret_id>.json     (apex.secret.ref/v1, create-only)
  10_governance/03_secrets_governance/secrets/rotations/<id>.json       (apex.secret.rotation/v1, create-only)
  10_governance/03_secrets_governance/secrets/inventory.json            (apex.secret.ref/v1 list snapshot)
  10_governance/03_secrets_governance/secrets/report/<date>.json        (apex.secret.report/v1)

Exit codes: 0 ok; 1 source broken / immutable conflict — nothing written;
2 unusable input (bad feed, value-shaped key, invalid reference) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from secrets_governance import (  # noqa: E402
    SecretError,
    apply_rotations,
    build_ref,
    build_report,
    build_rotation,
    canonical_json,
    check_ref_conflicts,
    discover_config_refs,
    load_egress_allowlist,
    load_existing_refs,
    load_rotations,
    record_ref,
    record_rotation,
    scan_records,
    stable_ref_fields,
    write_inventory,
    write_report,
)

COMPONENT = APEX / "10_governance" / "03_secrets_governance"


def load_feed(path, label):
    if not path:
        return [], None
    source = Path(path)
    if not source.exists():
        return None, f"--{label} feed not found: {source}"
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"--{label} feed unreadable: {exc}"
    stripped = text.strip()
    if not stripped:
        return [], None
    try:
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            items = parsed if isinstance(parsed, list) else [parsed]
        elif stripped.startswith("{"):
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
                items = parsed["items"]
            elif isinstance(parsed, dict) and isinstance(parsed.get("secrets"), list):
                items = parsed["secrets"]
            elif isinstance(parsed, dict) and isinstance(parsed.get("rotations"), list):
                items = parsed["rotations"]
            else:
                items = [parsed]
        else:
            items = [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        return None, f"--{label} feed unreadable: {exc}"
    return items, None


def main(argv=None):
    ap = argparse.ArgumentParser(description="10.03 secrets governance — references only, leak scan, rotation status")
    ap.add_argument("--date", default=_date.today().isoformat(), help="as_of date (YYYY-MM-DD)")
    ap.add_argument("--out-dir", default=None, help="override component folder (secrets/ lives inside)")
    ap.add_argument("--secrets", default=None, help="JSON/JSONL reference feed (references only, never values)")
    ap.add_argument("--rotation", default=None, help="JSON/JSONL rotation events feed")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    secrets_dir = out_dir / "secrets"

    secret_feed, problem = load_feed(args.secrets, "secrets")
    if problem:
        print(f"ERROR: {problem} — nothing written")
        return 2
    rotation_feed, problem = load_feed(args.rotation, "rotation")
    if problem:
        print(f"ERROR: {problem} — nothing written")
        return 2

    try:
        observed = discover_config_refs(APEX, args.date)
    except SecretError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    feed_refs = []
    try:
        for item in secret_feed:
            feed_refs.append(build_ref(item, args.date, origin="feed"))
    except SecretError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2

    try:
        existing_refs = load_existing_refs(secrets_dir / "refs")
    except SecretError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    combined_new = observed + feed_refs
    conflicts = check_ref_conflicts(existing_refs, combined_new)
    merged_new = {}
    for ref in combined_new:
        current = merged_new.get(ref["secret_id"])
        if current is not None and canonical_json(stable_ref_fields(current)) != canonical_json(stable_ref_fields(ref)):
            conflicts.append(f"secret {ref['secret_id']} supplied twice with different content")
            continue
        merged_new.setdefault(ref["secret_id"], ref)
    if conflicts:
        for conflict in conflicts:
            print(f"ERROR: {conflict} — nothing written")
        return 1

    merged_refs = dict(existing_refs)
    for secret_id, ref in merged_new.items():
        merged_refs.setdefault(secret_id, ref)

    try:
        existing_rotations = load_rotations(secrets_dir / "rotations")
    except SecretError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    new_rotations = []
    try:
        for item in rotation_feed:
            new_rotations.append(build_rotation(item, args.date, set(merged_refs)))
    except SecretError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2

    conflicts = []
    for rotation in new_rotations:
        current = existing_rotations.get(rotation["rotation_id"])
        if current is None:
            continue
        a = {k: v for k, v in current.items() if k not in ("schema", "schema_version")}
        b = {k: v for k, v in rotation.items() if k not in ("schema", "schema_version")}
        if canonical_json(a) != canonical_json(b):
            conflicts.append(f"rotation {rotation['rotation_id']} already exists with different content")
    if conflicts:
        for conflict in conflicts:
            print(f"ERROR: {conflict} — nothing written")
        return 1

    all_rotations = dict(existing_rotations)
    for rotation in new_rotations:
        all_rotations.setdefault(rotation["rotation_id"], rotation)

    refs = apply_rotations(
        sorted(merged_refs.values(), key=lambda record: record["secret_id"]),
        all_rotations,
        args.date,
    )

    leak_scan = scan_records(APEX, args.date)
    egress = load_egress_allowlist(APEX)
    report = build_report(args.date, refs, all_rotations, egress, leak_scan, len(feed_refs))

    try:
        written_refs, duplicate_refs = 0, 0
        for ref in refs:
            outcome = record_ref(secrets_dir / "refs", ref)
            if outcome == "written":
                written_refs += 1
            else:
                duplicate_refs += 1
        written_rotations, duplicate_rotations = 0, 0
        for rotation in all_rotations.values():
            outcome = record_rotation(secrets_dir / "rotations", rotation)
            if outcome == "written":
                written_rotations += 1
            else:
                duplicate_rotations += 1
    except SecretError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    inventory_path = write_inventory(secrets_dir / "inventory.json", refs)
    report_path = secrets_dir / "report" / f"{args.date}.json"
    write_report(report_path, report)

    print(
        f"secrets governance: {len(refs)} ref(s) ({report['references_observed']} observed, "
        f"{report['references_feed']} feed) | +{written_refs} ref file(s) written ({duplicate_refs} existing) "
        f"| {report['rotation_records']} rotation record(s) (+{written_rotations}, {duplicate_rotations} existing)"
    )
    print(
        f"  status: {report['status']} ({report['reason'] or 'inventory present'}) "
        f"| rotation_due: {len(report['rotation_due'])} | leak scan: {len(leak_scan['findings'])} finding(s) "
        f"in {leak_scan['scanned']} file(s) / {leak_scan['records_scanned']} record(s)"
    )
    for ref in refs:
        print(
            f"  ref {ref['name']} -> {ref['reference']} origin={ref.get('origin')} "
            f"status={ref['status']} owner={ref.get('owner')} next_due={ref.get('next_rotation_due')}"
        )
    for check in report["checks"]:
        print(f"  check {check['name']}: {check['status']} — {check['detail']}")
    print(f"  inventory: {inventory_path}")
    print(f"  report: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
