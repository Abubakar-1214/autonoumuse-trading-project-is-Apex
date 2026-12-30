"""Entry point: 08.08 kill switch — manual + automatic trip, human-only disarm.

Run from the apex/ workspace root:

    python _tools/run_kill_switch.py --date 2026-12-29

Reads (all optional; missing inputs are unverified, never invented):
  manual arm/disarm  08_risk_execution/08_kill_switch/state/kill_switch_manual.json
  prior state        08_risk_execution/08_kill_switch/state/kill_switch.json
  account snapshot   08_risk_execution/08_kill_switch/state/account_snapshot.json
  08.02 margin       ../02_stress_margin/margin/<date>.json            (latest <= --date)
  08.07 recon        ../07_position_reconciliation/recon/<date>.json   (latest <= --date)
  08.01 pretrade     ../01_pre_trade_risk/pretrade/<date>/*.json       (broker rejects)
  07.09 risk limits  ../07_strategy/09_risk_limits/limits/<date>.json  (latest <= --date)

Writes:
  08_risk_execution/08_kill_switch/state/kill_switch.json
  08_risk_execution/08_kill_switch/audit/<yyyy-mm>.jsonl
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from kill_switch import (  # noqa: E402
    KillSwitchSpec,
    append_audit,
    kill_switch_state,
    read_state,
    state_digest,
)
from records import KILLSWITCH_STATE, publish_one  # noqa: E402

COMPONENT = APEX / "08_risk_execution" / "08_kill_switch"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _load_optional(path):
    if not path.exists():
        return None
    try:
        return _read(path)
    except (OSError, ValueError):
        return None


def latest_dated(folder, day, prefix=""):
    """(date, record) of the newest record dated on or before `day`."""
    if not folder.exists():
        return None, None
    dated = []
    for path in sorted(folder.glob(f"{prefix}*.json")):
        stem = path.stem
        if stem <= day:
            dated.append((stem, path))
    if not dated:
        return None, None
    stem, path = dated[-1]
    try:
        return stem, _read(path)
    except (OSError, ValueError):
        return stem, None


def load_pretrade(day):
    folder = APEX / "08_risk_execution" / "01_pre_trade_risk" / "pretrade" / day
    if not folder.exists():
        return None
    records = []
    for path in sorted(folder.glob("*.json")):
        try:
            record = _read(path)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def load_previous(state_path):
    """(previous_payload, error). Corrupt/tampered prior state is never overwritten."""
    if not state_path.exists():
        return None, None
    try:
        record = _read(state_path)
    except (OSError, ValueError) as exc:
        return None, f"prior state unreadable ({exc})"
    if not isinstance(record, dict):
        return None, "prior state is not a JSON object"
    if state_digest(record) != record.get("digest"):
        return None, "prior state digest mismatch (corrupt or tampered)"
    return record, None


def load_mode():
    path = APEX / "08_risk_execution" / "09_mode_gate" / "state" / "mode.json"
    record = _load_optional(path)
    if isinstance(record, dict) and record.get("mode"):
        return record["mode"]
    return "paper"


def describe(state, events, written, audit_path):
    print(
        f"{state['as_of']}: status {state['status']} | armed {state['armed']} | "
        f"trigger {state['trigger']} | actor {state['actor']} | sequence {state['sequence']} | "
        f"cancel_open_orders {state['cancel_open_orders']}"
    )
    print(f"  reason: {state['reason']}")
    print(f"  unverified_triggers: {state['unverified_triggers']}")
    for row in state["triggers"]:
        print(
            f"    {row['name']}: {row['status']} | value {row['value']} | "
            f"threshold {row['threshold']} | {row['detail']}"
        )
    print(f"  thresholds source: {state['spec']['thresholds_source']} | digest {state['digest']}")
    if events:
        for event in events:
            print(f"  audit {event['type']} by {event['actor']} at {event['ts']}")
    else:
        print("  audit: no change")
    print(f"  audit file: {audit_path} (+{len(written)} line(s))")
    print(f"  written {COMPONENT / 'state' / 'kill_switch.json'}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="08.08 kill switch — manual + automatic trip")
    ap.add_argument("--date", default=_date.today().isoformat())
    ap.add_argument("--now", default=None, help="ISO timestamp of this evaluation (default <date>T23:59:59Z)")
    ap.add_argument("--state", default=None, help="override state file path")
    ap.add_argument("--manual", default=None, help="override manual record path")
    ap.add_argument("--account", default=None, help="override account snapshot path")
    ap.add_argument("--audit-dir", default=None, help="override audit directory")
    args = ap.parse_args(argv)

    now = args.now or f"{args.date}T23:59:59Z"
    state_path = Path(args.state) if args.state else COMPONENT / "state" / "kill_switch.json"
    manual_path = Path(args.manual) if args.manual else COMPONENT / "state" / "kill_switch_manual.json"
    account_path = Path(args.account) if args.account else COMPONENT / "state" / "account_snapshot.json"
    audit_dir = Path(args.audit_dir) if args.audit_dir else COMPONENT / "audit"

    previous, error = load_previous(state_path)
    if error:
        print(f"ERROR: {error} — refusing to overwrite; fix or remove the state file by hand")
        return 2

    manual = _load_optional(manual_path)
    account = _load_optional(account_path)
    _, recon = latest_dated(APEX / "08_risk_execution" / "07_position_reconciliation" / "recon", args.date)
    _, margin = latest_dated(APEX / "08_risk_execution" / "02_stress_margin" / "margin", args.date)
    _, policy = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", args.date)
    pretrade = load_pretrade(args.date)

    spec = KillSwitchSpec()
    payload, events = kill_switch_state(
        as_of=args.date,
        now=now,
        previous=previous,
        manual=manual,
        account=account,
        recon=recon,
        margin=margin,
        pretrade_records=pretrade,
        policy=policy,
        spec=spec,
    )

    publish_one(payload, KILLSWITCH_STATE, state_path)

    month = str(now)[:7]
    audit_path = audit_dir / f"{month}.jsonl"
    written = append_audit(audit_path, events, mode=load_mode()) if events else []

    describe(payload, events, written, audit_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
