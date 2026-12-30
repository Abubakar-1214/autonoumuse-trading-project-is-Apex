"""Entry point: 08.06 trade lifecycle state machine.

Run from the apex/ workspace root:

    python _tools/run_trade_lifecycle.py --date 2026-12-29
    python _tools/run_trade_lifecycle.py --date 2026-12-29 --events path/to/events.jsonl

Reads (all optional; an absent source contributes no event):
  07.10 decisions      07_strategy/10_decision_gate/decision/<instrument>/<date>.json  (summary)
  08.03 order plans    08_risk_execution/03_order_construction/orders/<date>/*.json    (order_planned)
  08.01 pretrade       08_risk_execution/01_pre_trade_risk/pretrade/<date>/*.json     (pretrade_verdict)
  08.04 confirmations  08_risk_execution/04_order_routing/confirmations/*.json        (confirmation)
  08.04 routing        08_risk_execution/04_order_routing/routing/<date>/*.json       (routing)
  08.05 fills          08_risk_execution/05_fill_tracking/fills/<date>.jsonl          (fill)
  event feed           --events <jsonl> (each line: {type, ts, order_id, ...})
  existing states      08_risk_execution/06_trade_lifecycle/state/<order_id>.json
  broker config        01_integrity/07_instrument_intel/instruments/brokers/exness.json

Writes:
  08_risk_execution/06_trade_lifecycle/state/<order_id>.json   (apex.trade.lifecycle/v1)
  08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json  (apex.trade.record/v1)
  08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl             (lifecycle_transition)

Exit codes: 0 ok; 2 source/state/audit unusable — nothing written (fail-closed).
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from audit_ledger import AuditError, append_events  # noqa: E402
from records import TRADE_LIFECYCLE, TRADE_RECORD, publish_one, validate  # noqa: E402
from trade_lifecycle import (  # noqa: E402
    LifecycleSpec,
    apply_event,
    audit_events,
    event_from_confirmation,
    event_from_fill,
    event_from_order_plan,
    event_from_pretrade,
    event_from_routing,
    flatten_transitions,
    normalise_event,
    sort_events,
    trade_record,
)

COMPONENT = APEX / "08_risk_execution" / "06_trade_lifecycle"
LAYER = APEX / "08_risk_execution"
DECISION_DIR = APEX / "07_strategy" / "10_decision_gate" / "decision"
INSTRUMENTS = ("EURUSD", "XAUUSD")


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


def load_broker():
    return read_json(APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json")


def _json_records(folder, day):
    folder = Path(folder)
    if not folder.exists():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        record = read_json(path)
        if isinstance(record, dict):
            out.append((path, record))
    return out


def collect_events(day, feed_path):
    """(events, counts, problem). Absent sources contribute nothing."""
    events = []
    counts = {"plans": 0, "pretrade": 0, "confirmations": 0, "routing": 0, "fills": 0, "feed": 0}

    for _, plan in _json_records(LAYER / "03_order_construction" / "orders" / day, day):
        event = event_from_order_plan(plan)
        if event is not None:
            events.append(event)
            counts["plans"] += 1

    for _, record in _json_records(LAYER / "01_pre_trade_risk" / "pretrade" / day, day):
        event = event_from_pretrade(record)
        if event is not None:
            events.append(event)
            counts["pretrade"] += 1

    for _, record in _json_records(LAYER / "04_order_routing" / "confirmations", day):
        event = event_from_confirmation(record)
        if event is not None:
            events.append(event)
            counts["confirmations"] += 1

    for _, record in _json_records(LAYER / "04_order_routing" / "routing" / day, day):
        event = event_from_routing(record)
        if event is not None:
            events.append(event)
            counts["routing"] += 1

    fills_path = LAYER / "05_fill_tracking" / "fills" / f"{day}.jsonl"
    if fills_path.exists():
        try:
            for raw in fills_path.read_text(encoding="utf-8").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                event = event_from_fill(json.loads(raw))
                if event is not None:
                    events.append(event)
                    counts["fills"] += 1
        except (OSError, ValueError) as exc:
            return [], counts, f"fills file unreadable: {exc}"

    if feed_path:
        path = Path(feed_path)
        if not path.exists():
            return [], counts, f"--events file not found: {path}"
        try:
            for raw in path.read_text(encoding="utf-8").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                event = json.loads(raw)
                events.append(event)
                counts["feed"] += 1
        except (OSError, ValueError) as exc:
            return [], counts, f"--events feed unreadable: {exc}"

    return events, counts, None


def load_states(state_dir):
    """(states by order_id, problem). A corrupt state file fails closed."""
    folder = Path(state_dir)
    states = {}
    if not folder.exists():
        return states, None
    for path in sorted(folder.glob("*.json")):
        record = read_json(path)
        if not isinstance(record, dict):
            return {}, f"state file unreadable: {path}"
        try:
            validate(record)
        except ValueError as exc:
            return {}, f"state file invalid ({path.name}): {exc}"
        if record["schema"] != TRADE_LIFECYCLE:
            return {}, f"state file {path.name} has schema {record['schema']!r}"
        order_id = record.get("order_id")
        if not order_id:
            return {}, f"state file {path.name} has no order_id"
        states[order_id] = record
    return states, None


def instrument_summary(day):
    rows = []
    for instrument in INSTRUMENTS:
        _, decision = latest_dated(DECISION_DIR / instrument, day)
        if isinstance(decision, dict):
            intents = decision.get("intents") if isinstance(decision.get("intents"), list) else []
            rows.append(
                {
                    "instrument": instrument,
                    "decision": decision.get("decision"),
                    "intents": len(intents),
                }
            )
        else:
            rows.append({"instrument": instrument, "decision": None, "intents": None})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description="08.06 trade lifecycle state machine")
    ap.add_argument("--date", default=_date.today().isoformat())
    ap.add_argument("--events", default=None, help="JSONL feed of lifecycle events")
    ap.add_argument("--state-dir", default=None, help="override state directory")
    ap.add_argument("--trades-dir", default=None, help="override trades directory")
    ap.add_argument("--audit-dir", default=None, help="override 08.10 audit ledger directory")
    ap.add_argument("--no-audit", action="store_true", help="do not append lifecycle_transition audit events")
    args = ap.parse_args(argv)

    state_dir = Path(args.state_dir) if args.state_dir else COMPONENT / "state"
    trades_dir = Path(args.trades_dir) if args.trades_dir else COMPONENT / "trades"
    audit_dir = Path(args.audit_dir) if args.audit_dir else LAYER / "10_audit" / "audit"

    spec = LifecycleSpec()
    broker = load_broker()

    summaries = instrument_summary(args.date)

    events, counts, problem = collect_events(args.date, args.events)
    if problem:
        print(f"ERROR: {problem} — nothing written (fail-closed)")
        return 2

    states, problem = load_states(state_dir)
    if problem:
        print(f"ERROR: {problem} — nothing written (fail-closed)")
        return 2

    by_order = {}
    unparsed = 0
    for event in events:
        norm, err = normalise_event(event, spec)
        if err is not None:
            unparsed += 1
            continue
        by_order.setdefault(norm["order_id"], []).append(norm)

    print(f"08.06 trade lifecycle — date {args.date}")
    for row in summaries:
        plan_count = sum(1 for order_events in by_order.values() if any(e.get("instrument") == row["instrument"] for e in order_events))
        print(
            f"  {row['instrument']}: decision {row['decision']} | intents {row['intents']} | "
            f"events {plan_count if plan_count else 0}"
        )
    print(
        f"  sources: plans {counts['plans']} | pretrade {counts['pretrade']} | "
        f"confirmations {counts['confirmations']} | routing {counts['routing']} | fills {counts['fills']} | feed {counts['feed']}"
    )

    applied_total = rejected_total = duplicate_total = states_written = trades_written = audit_written = 0
    pending = []

    for order_id in sorted(by_order):
        state = states.get(order_id)
        transitions = []
        for event in sort_events(by_order[order_id]):
            state, transition = apply_event(state, event, broker_config=broker, spec=spec)
            transitions.append(transition)
        transitions = flatten_transitions(transitions)
        if state is None:
            for transition in transitions:
                if transition.get("status") == "rejected":
                    rejected_total += 1
            continue
        applied = [t for t in transitions if t.get("status") == "applied"]
        rejected = [t for t in transitions if t.get("status") == "rejected"]
        duplicate = [t for t in transitions if t.get("status") == "duplicate"]
        applied_total += len(applied)
        rejected_total += len(rejected)
        duplicate_total += len(duplicate)
        for row in transitions:
            if row.get("status") == "rejected":
                print(f"    {order_id}: rejected {row.get('type')} ({row.get('reason')}) — {row.get('detail')}")
            if row.get("status") == "duplicate":
                print(f"    {order_id}: duplicate {row.get('type')} ({row.get('reason')})")
        pending.append((order_id, state, applied))

    if not pending:
        print(
            f"orders seen: 0 | applied 0 | rejected {rejected_total} | duplicate 0 | "
            f"states written 0 | trades written 0 | audit events 0"
        )
        if unparsed:
            print(f"  {unparsed} event(s) were not usable (invalid envelope) and were ignored")
        print("no orders on disk — every 07.10 decision is no_trade with intents [] (nothing to transition)")
        return 0

    # Audit first: a broken ledger must block the state commit (fail-closed).
    all_audit = []
    for order_id, state, applied in pending:
        all_audit.extend(audit_events(applied, spec))
    if all_audit and not args.no_audit:
        try:
            written = append_events(audit_dir, all_audit)
        except AuditError as exc:
            print(f"ERROR: audit append rejected — {exc} (fail-closed: lifecycle state not written)")
            return 2
        audit_written = len(written)

    for order_id, state, applied in pending:
        if not applied and order_id in states:
            continue
        out_state = state_dir / f"{order_id}.json"
        publish_one(state, TRADE_LIFECYCLE, out_state)
        states_written += 1
        record = trade_record(state, broker_config=broker, spec=spec)
        out_trade = None
        if record is not None:
            trades_dir = Path(trades_dir)
            out_trade = trades_dir / f"{record['trade_id']}.json"
            publish_one(record, TRADE_RECORD, out_trade)
            trades_written += 1
        print(
            f"  {order_id}: state {state['state']} | applied {len(applied)} | "
            f"trade {state.get('trade_id') or '-'}{' -> ' + str(out_trade) if out_trade else ''}"
        )

    print(
        f"orders seen: {len(pending)} | applied {applied_total} | rejected {rejected_total} | "
        f"duplicate {duplicate_total} | states written {states_written} | trades written {trades_written} | "
        f"audit events {audit_written}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
