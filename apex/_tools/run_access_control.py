"""Entry point: 10.02 access control — roles, actors, grants, access log, report.

Run from the apex/ workspace root:

    python _tools/run_access_control.py --date 2026-12-30
    python _tools/run_access_control.py --date 2026-12-30 --grants path/to/grants.json
    python _tools/run_access_control.py --date 2026-12-30 --roles path/to/roles.json
    python _tools/run_access_control.py --date 2026-12-30 --out-dir some/tmp/dir

Reads:
  08.10 audit ledger      08_risk_execution/10_audit/audit/*.jsonl         (observed service actors + events)
  08.04 confirmations     08_risk_execution/04_order_routing/confirmations/*.json  (human actor evidence; none today)
  09.06 approvals         09_learning_eval/06_retraining_queue/approvals/*.json    (human actor evidence; none today)
  agent decision briefs   agents/records/decision_brief/<pair>/<date>.json (agent actor refs)
  08.09 mode state        08_risk_execution/09_mode_gate/state/mode.json  (live scope gate)
  explicit feeds          --roles <json> (role override/extension), --grants <json> (grant feed)
  existing records        access/grants/*.json, access/actors/*.json, access/log/<date>.jsonl

Writes (under --out-dir, default the component folder):
  10_governance/02_access_control/access/roles.json                (apex.access.role/v1 list)
  10_governance/02_access_control/access/actors/<actor>.json       (apex.access.actor/v1)
  10_governance/02_access_control/access/grants/<grant_id>.json    (apex.access.grant/v1, create-only)
  10_governance/02_access_control/access/log/<date>.jsonl          (apex.access.log/v1, append-only)
  10_governance/02_access_control/access/report/<date>.json        (apex.access.report/v1)

Exit codes: 0 ok; 1 source broken / immutable conflict — nothing written;
2 unusable input (bad feed, invalid role/grant) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from access_control import (  # noqa: E402
    AccessError,
    actor_kind,
    append_log,
    build_actor_record,
    build_grant,
    build_log_entry,
    build_roles,
    build_report,
    check_grant_conflicts,
    evaluate_access,
    grant_is_effective,
    load_existing_grants,
    load_mode_state,
    observe,
    parse_ts,
    record_actor,
    record_grant,
    roles_by_name,
    safe_filename,
    write_roles,
)

COMPONENT = APEX / "10_governance" / "02_access_control"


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
            elif isinstance(parsed, dict) and isinstance(parsed.get("roles"), list):
                items = parsed["roles"]
            elif isinstance(parsed, dict) and isinstance(parsed.get("grants"), list):
                items = parsed["grants"]
            else:
                items = [parsed]
        else:
            items = [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        return None, f"--{label} feed unreadable: {exc}"
    return items, None


def observe_grant_actor(observed, grant, actor_id):
    if actor_id in observed:
        return
    ts = grant.get("granted_at") or grant.get("expires_at")
    observed[actor_id] = {
        "actor_id": actor_id,
        "kind": actor_kind(actor_id),
        "first_seen": ts,
        "last_seen": ts,
        "source_refs": {f"access/grants/{grant['grant_id']}.json"},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="10.02 access control — default-deny roles, actors, grants, access log")
    ap.add_argument("--date", default=_date.today().isoformat(), help="as_of date (YYYY-MM-DD)")
    ap.add_argument("--out-dir", default=None, help="override component folder (access/ lives inside)")
    ap.add_argument("--roles", default=None, help="JSON/JSONL role feed (override/extension)")
    ap.add_argument("--grants", default=None, help="JSON/JSONL grant feed")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    access_dir = out_dir / "access"

    role_feed, problem = load_feed(args.roles, "roles")
    if problem:
        print(f"ERROR: {problem} — nothing written")
        return 2
    grant_feed, problem = load_feed(args.grants, "grants")
    if problem:
        print(f"ERROR: {problem} — nothing written")
        return 2

    try:
        roles = build_roles(args.date, role_feed)
    except AccessError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2
    role_map = roles_by_name(roles)

    try:
        observed, events = observe(APEX, args.date)
    except AccessError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    try:
        existing_grants = load_existing_grants(access_dir / "grants")
    except AccessError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    observed_kinds = {actor_id: record["kind"] for actor_id, record in observed.items()}
    new_grants = []
    for item in grant_feed:
        try:
            new_grants.append(build_grant(item, args.date, role_map, observed_kinds))
        except AccessError as exc:
            print(f"ERROR: {exc} — nothing written")
            return 2

    combined = dict(existing_grants)
    for grant in new_grants:
        current = combined.get(grant["grant_id"])
        if current is not None and json.dumps(current, sort_keys=True) != json.dumps(grant, sort_keys=True):
            print(f"ERROR: grant {grant['grant_id']} already exists with different content — nothing written")
            print("access/grants is create-only (existing records are never overwritten)")
            return 1
        combined.setdefault(grant["grant_id"], grant)
    conflicts = check_grant_conflicts(existing_grants, new_grants)
    if conflicts:
        for conflict in conflicts:
            print(f"ERROR: {conflict} — nothing written")
        return 1

    for grant in combined.values():
        observe_grant_actor(observed, grant, grant["actor_id"])
        observe_grant_actor(observed, grant, grant["granted_by"])
        if grant.get("revoked_by"):
            observe_grant_actor(observed, grant, grant["revoked_by"])

    grant_list = sorted(combined.values(), key=lambda record: record.get("grant_id") or "")
    actor_records = {}
    for actor_id in sorted(observed):
        source = observed[actor_id]
        actor_records[actor_id] = build_actor_record(
            actor_id,
            source["kind"],
            source["first_seen"],
            source["last_seen"],
            source["source_refs"],
            grant_list,
            args.date,
        )

    actor_dir = access_dir / "actors"
    for actor in actor_records.values():
        path = actor_dir / f"{safe_filename(actor['actor_id'])}.json"
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                print(f"ERROR: existing actor record unreadable: {path.name} — nothing written")
                return 1
            if existing.get("kind") != actor.get("kind"):
                print(f"ERROR: actor {actor['actor_id']} kind changed — nothing written")
                return 1

    mode_state = load_mode_state(APEX)
    decisions = []
    log_entries = []
    for event in events:
        actor = actor_records.get(event["actor"])
        verdict = evaluate_access(
            actor,
            event["action"],
            event["scope"],
            mode=event.get("mode", "paper"),
            as_of=args.date,
            grants=grant_list,
            mode_state=mode_state if event.get("mode") in ("micro_live", "live") else None,
        )
        decision = {
            "ts": event["ts"],
            "actor": event["actor"],
            "action": event["action"],
            "scope": event["scope"],
            "decision": verdict["decision"],
            "reason": verdict["reason"],
            "ref": event["ref"],
            "grant_id": verdict.get("grant_id"),
        }
        decisions.append(decision)
        log_entries.append(build_log_entry(event, verdict["decision"], verdict["reason"]))

    report = build_report(args.date, role_map, actor_records, combined, decisions, mode_state)

    write_roles(access_dir / "roles.json", roles)
    written_actors = {"written": 0, "updated": 0, "unchanged": 0}
    for actor in actor_records.values():
        outcome = record_actor(actor_dir, actor)
        written_actors[outcome] += 1
    written_grants, duplicate_grants = 0, 0
    for grant in combined.values():
        outcome = record_grant(access_dir / "grants", grant)
        if outcome == "written":
            written_grants += 1
        else:
            duplicate_grants += 1
    new_log_entries = append_log(access_dir / "log" / f"{args.date}.jsonl", log_entries)

    report_path = access_dir / "report" / f"{args.date}.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    allowed = sum(1 for decision in decisions if decision["decision"] == "allow")
    denied = sum(1 for decision in decisions if decision["decision"] == "deny")
    print(
        f"access control: {len(roles)} role(s) | {len(actor_records)} actor(s) observed "
        f"| +{written_grants} grant(s) written ({duplicate_grants} existing) "
        f"| {len(decisions)} decision(s): {allowed} allow / {denied} deny"
    )
    print(
        f"  status: {report['status']} | live_grants: {report['live_grants']} "
        f"| log: +{len(new_log_entries)} line(s) ({len(log_entries) - len(new_log_entries)} duplicate(s) skipped)"
    )
    for actor in actor_records.values():
        print(
            f"  actor {actor['actor_id']} kind={actor['kind']} roles={actor['roles'] or '[]'} "
            f"status={actor['status']} first={actor['first_seen']} last={actor['last_seen']}"
        )
    for check in report["checks"]:
        print(f"  check {check['name']}: {check['status']} — {check['detail']}")
    for decision in decisions:
        print(
            f"  {decision['decision']} {decision['actor']} {decision['action']} "
            f"scope={decision['scope']} reason={decision['reason']}"
        )
    print(f"  report: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
