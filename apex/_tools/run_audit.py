"""Entry point: 08.10 audit ledger — append-only, hash-chained Layer 08 event log.

Run from the apex/ workspace root:

    python _tools/run_audit.py --date 2026-12-29
    python _tools/run_audit.py --verify
    python _tools/run_audit.py --date 2026-12-29 --events path/to/events.jsonl

Reads (all optional; an absent source contributes no event):
  07.10 decisions   07_strategy/10_decision_gate/decision/<instrument>/<date>.json  (latest <= --date)
  08.01 pretrade    08_risk_execution/01_pre_trade_risk/pretrade/<date>/*.json
  08.08 kill switch 08_risk_execution/08_kill_switch/state/kill_switch.json
  08.08 audit      08_risk_execution/08_kill_switch/audit/<yyyy-mm>.jsonl
  08.09 mode gate  08_risk_execution/09_mode_gate/state/mode.json
  event feed        --events <jsonl> (each line: {type, ts, actor, payload, ...})
  ledger tail      08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl

Writes:
  08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl  (apex.audit.event/v1, one event per line)

Exit codes: 0 ok; 1 verification failed; 2 ledger/source unusable — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from audit_ledger import (  # noqa: E402
    AuditError,
    append_events,
    ingest_decision,
    ingest_feed,
    ingest_kill_switch_audit,
    ingest_kill_switch_state,
    ingest_mode_state,
    ingest_pretrade,
    ledger_files,
    sort_events,
    verify_ledger,
)
from records import AUDIT_EVENT  # noqa: E402

COMPONENT = APEX / "08_risk_execution" / "10_audit"
LAYER = APEX / "08_risk_execution"
DECISION_DIR = APEX / "07_strategy" / "10_decision_gate" / "decision"


def read_json(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def latest_dated(folder, day):
    folder = Path(folder)
    if not folder.exists():
        return None, None
    dated = []
    for path in sorted(folder.glob("*.json")):
        if path.stem <= day:
            dated.append((path.stem, path))
    if not dated:
        return None, None
    stem, path = dated[-1]
    return stem, read_json(path)


def current_mode():
    record = read_json(LAYER / "09_mode_gate" / "state" / "mode.json")
    if isinstance(record, dict) and record.get("mode"):
        return record["mode"]
    return "paper"


def load_decisions(day, mode):
    events = []
    if not DECISION_DIR.exists():
        return events
    for instrument_dir in sorted(p for p in DECISION_DIR.iterdir() if p.is_dir()):
        _, record = latest_dated(instrument_dir, day)
        events.extend(ingest_decision(record, mode))
    return events


def load_pretrade(day, mode):
    events = []
    folder = LAYER / "01_pre_trade_risk" / "pretrade" / day
    if not folder.exists():
        return events
    for path in sorted(folder.glob("*.json")):
        events.extend(ingest_pretrade(read_json(path), mode))
    return events


def load_kill_switch_audit(day, mode):
    """(events, problem) — sibling 08.08 local audit lines, verified before ingest."""
    events = []
    folder = LAYER / "08_kill_switch" / "audit"
    if not folder.exists():
        return events, None
    try:
        from kill_switch import verify_audit
    except Exception:
        return [], "08.08 kill_switch module import failed — its audit log cannot be verified"
    for path in sorted(folder.glob("*.jsonl")):
        if path.stem > day[:7]:
            continue
        ok, lines, problem = verify_audit(path)
        if not ok:
            return [], f"08.08 audit chain broken in {path.name}: {problem}"
        events.extend(ingest_kill_switch_audit(lines, mode))
    return events, None


def load_feed(path, mode):
    if not path:
        return []
    folder = Path(path)
    if not folder.exists():
        print(f"WARNING: --events file not found: {folder}")
        return []
    records = []
    for raw in folder.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if raw:
            records.append(json.loads(raw))
    return ingest_feed(records, mode)


def collect(args, report):
    mode = current_mode()
    events = []
    events.extend(load_decisions(args.date, mode))
    events.extend(load_pretrade(args.date, mode))
    events.extend(load_kill_switch_state_event(mode))
    ks_events, problem = load_kill_switch_audit(args.date, mode)
    if problem:
        return None, mode, problem
    events.extend(ks_events)
    mode_state = read_json(LAYER / "09_mode_gate" / "state" / "mode.json")
    events.extend(ingest_mode_state(mode_state, last_mode=report["last_mode"], mode=mode))
    try:
        events.extend(load_feed(args.events, mode))
    except ValueError as exc:
        return None, mode, f"--events feed unreadable: {exc}"
    return events, mode, None


def load_kill_switch_state_event(mode):
    state = read_json(LAYER / "08_kill_switch" / "state" / "kill_switch.json")
    return ingest_kill_switch_state(state, mode)


def describe_verify(report):
    files = ", ".join(report["files"]) or "none"
    if report["events"]:
        print(
            f"verify: {'OK' if report['ok'] else 'FAILED'} | files {files} | events {report['events']} | "
            f"seq {report['first_seq']}..{report['last_seq']} | head {report['head_hash']}"
        )
    else:
        print(f"verify: {'OK' if report['ok'] else 'FAILED'} | files {files} | events 0 | head {report['head_hash']}")
    if report["types"]:
        print("  types: " + " ".join(f"{name}={count}" for name, count in report["types"].items()))
    if report["actor_kinds"]:
        print("  actors: " + " ".join(f"{name}={count}" for name, count in report["actor_kinds"].items()))
    for problem in report["problems"]:
        print(
            f"  PROBLEM {problem['code']} at {problem['file']} line {problem['line']}: {problem['detail']}"
        )


def describe_written(written, report_after, skipped):
    print(
        f"audit ledger: +{len(written)} event(s) written | {skipped} duplicate(s) skipped | "
        f"{report_after['events']} event(s) total"
    )
    for record in written:
        order = record.get("order_id") or "-"
        print(
            f"  [{record['seq']}] {record['ts']} {record['type']} order {order} "
            f"actor {record['actor']} mode {record['mode']}"
        )
    if written:
        print(f"  head: seq {report_after['last_seq']} | hash {report_after['head_hash']}")
    print(f"  ledger dir: {COMPONENT / 'audit'}")


def parse_expected(text):
    if not text:
        return None
    seq, _, head = text.partition(":")
    return {"seq": int(seq), "hash": head}


def main(argv=None):
    ap = argparse.ArgumentParser(description="08.10 audit ledger — append-only hash-chained Layer 08 event log")
    ap.add_argument("--date", default=_date.today().isoformat(), help="data date for dated lookups")
    ap.add_argument("--audit-dir", default=None, help="override audit ledger directory")
    ap.add_argument("--events", default=None, help="JSONL feed of extra events to ingest")
    ap.add_argument("--verify", action="store_true", help="only verify the ledger (no append)")
    ap.add_argument("--expect-head", default=None, help="seq:hash anchor the ledger head must match")
    args = ap.parse_args(argv)

    audit_dir = Path(args.audit_dir) if args.audit_dir else COMPONENT / "audit"
    expected = parse_expected(args.expect_head)

    if args.verify:
        report = verify_ledger(audit_dir, expected_head=expected)
        describe_verify(report)
        return 0 if report["ok"] else 1

    report = verify_ledger(audit_dir, expected_head=expected)
    if not report["ok"]:
        describe_verify(report)
        print("refusing to append: existing ledger does not verify (fail-closed)")
        return 2

    existing_ids = set(report["event_ids"])
    events, mode, problem = collect(args, report)
    if problem:
        print(f"ERROR: {problem} — nothing written (fail-closed)")
        return 2
    new_events = [event for event in events if event.get("event_id") not in existing_ids]
    skipped = len(events) - len(new_events)
    try:
        written = append_events(audit_dir, sort_events(new_events))
    except AuditError as exc:
        print(f"ERROR: audit write rejected — {exc} (fail-closed: order path must not send)")
        return 2

    after = verify_ledger(audit_dir)
    describe_written(written, after, skipped)
    describe_verify(after)
    return 0 if after["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
