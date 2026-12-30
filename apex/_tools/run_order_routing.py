"""Entry point: 08.04 order routing — HITL confirmation + MT5 bridge, paper first.

Run from the apex/ workspace root:

    python _tools/run_order_routing.py --date 2026-12-24
    python _tools/run_order_routing.py --date 2026-12-24 --quote quote.json
    python _tools/run_order_routing.py --confirm --order-id ord-... --confirmed-by abubakar --note "ok"
    python _tools/run_order_routing.py --probe-mt5

Reads (missing -> fail-closed):
  08.03 order plans    ../03_order_construction/orders/<date>/<order_id>.json
  08.01 pre-trade      ../01_pre_trade_risk/pretrade/<date>/<order_id>.json
  HITL confirmation    confirmations/<order_id>.json
  08.09 mode state     ../09_mode_gate/state/mode.json
  08.08 kill switch    ../08_kill_switch/state/kill_switch.json
  01.07 broker config  ../../01_integrity/07_instrument_intel/instruments/brokers/exness.json
  live quote           --quote JSON {instrument: {bid, ask, time}}
  prior route          routing/<date>/<order_id>.json          (idempotency)

Writes:
  confirmations/<order_id>.json   (only via --confirm — a person's HITL record)
  routing/<date>/<order_id>.json  (apex.order.routing/v1) — only for an order plan
  audit events via 08.10 ledger   (send_attempt before any send, broker_response after)

Today the 07.10 decisions are `no_trade` with `intents: []`, so no order plan exists
and the run prints `no approved order plans` — nothing is routed.
"""

import argparse
import json
import sys
from datetime import date as _date, datetime, timezone
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from audit_ledger import append_event  # noqa: E402
from broker_bridge import MT5Bridge  # noqa: E402
from mode_gate import ModeGateSpec, gate_state  # noqa: E402
from order_routing import (  # noqa: E402
    LIVE_MODES,
    PAPER,
    RoutingPolicy,
    RoutingSpec,
    make_confirmation,
    plan_digest,
    route_order,
)
from records import ORDER_CONFIRMATION, ORDER_ROUTING, publish_one  # noqa: E402

UTC = timezone.utc
LAYER = APEX / "08_risk_execution"
COMPONENT = LAYER / "04_order_routing"
AUDIT_DIR = LAYER / "10_audit" / "audit"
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


def load_quotes(path):
    if not path:
        return {}
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    if "bid" in payload or "ask" in payload:
        return {"*": payload}
    return payload


def load_account(day):
    _, limits = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", day)
    if not isinstance(limits, dict) or not isinstance(limits.get("account"), dict):
        return None
    account = dict(limits["account"])
    account.setdefault("as_of", limits.get("as_of"))
    return account


def load_margin(day):
    _, record = latest_dated(LAYER / "02_stress_margin" / "margin", day)
    if not isinstance(record, dict):
        return None
    out = {"available": record.get("available"), "as_of": record.get("as_of")}
    account = record.get("account")
    if isinstance(account, dict):
        out["equity"] = account.get("equity")
    return out


def load_library():
    return read_json(APEX / "07_strategy" / "04_strategy_library" / "library" / "index.json")


def probe_mt5(now_iso):
    """Read-only terminal_info probe. Failure -> None (fail-closed)."""
    bridge = MT5Bridge()
    try:
        status = bridge.terminal_status()
    finally:
        bridge.shutdown()
    if not isinstance(status, dict) or not status.get("available"):
        return None
    return {
        "trade_allowed": bool(status.get("trade_allowed", False)),
        "connected": bool(status.get("connected", False)),
        "observed_at": now_iso,
        "source": "mt5.terminal_info",
    }


def find_plan(order_id, day):
    path = LAYER / "03_order_construction" / "orders" / day / f"{order_id}.json"
    if path.exists():
        return read_json(path)
    orders = LAYER / "03_order_construction" / "orders"
    if not orders.exists():
        return None
    for folder in sorted(orders.iterdir(), reverse=True):
        if not folder.is_dir() or folder.name > day:
            continue
        candidate = folder / f"{order_id}.json"
        if candidate.exists():
            return read_json(candidate)
    return None


def decision_for(instrument, day):
    _, decision = latest_dated(APEX / "07_strategy" / "10_decision_gate" / "decision" / instrument, day)
    return decision


def run_confirm(args):
    policy = RoutingPolicy()
    spec = RoutingSpec()
    day = args.date or datetime.now(UTC).date().isoformat()
    plan = find_plan(args.order_id, day)
    if not isinstance(plan, dict) and not args.order_digest:
        print(f"confirm rejected: order plan {args.order_id!r} not found on or before {day}")
        return 1
    digest = args.order_digest or plan_digest(plan)
    try:
        record = make_confirmation(
            digest,
            args.confirmed_by,
            args.at or datetime.now(UTC).replace(microsecond=0).isoformat(),
            decision=args.decision,
            expires_at=args.expires_at,
            note=args.note or "",
            mode=None,
            order_id=args.order_id,
            spec=None,
        )
    except ValueError as exc:
        print(f"confirm rejected: {exc}")
        return 1
    record["spec"] = {"ttl_minutes": policy.confirmation_ttl_minutes, "policy_digest": policy.digest()}
    record["spec"].update({"owner": spec.to_dict()["owner"]})
    out = COMPONENT / "confirmations" / f"{args.order_id}.json"
    publish_one(record, ORDER_CONFIRMATION, out)
    print(
        f"confirmation written: {out} | decision {record['decision']} | confirmed_by {record['confirmed_by']} | "
        f"order_digest {record['order_digest']} | expires {record['expires_at']} | digest {record['digest']}"
    )
    return 0


def print_record(record):
    print(
        f"{record['order_id']}: status {record['status']} | mode {record['mode']} | "
        f"blocked_by {record['blocked_by']} | fill {record['fill_ref']['fill_id'] if record['fill_ref'] else None}"
    )
    for row in record["checks"]:
        print(
            f"    {row['name']:<16} {row['status']:<11} reason={row['reason']} :: {row['detail']}"
        )
    audit = record.get("audit") or {}
    if audit.get("attempt_event_id") or audit.get("response_event_id"):
        print(
            f"    audit: attempt {audit.get('attempt_event_id')} | response {audit.get('response_event_id')}"
            + (f" | errors {audit['errors']}" if audit.get("errors") else "")
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description="08.04 order routing — HITL confirmation + MT5 bridge")
    ap.add_argument("--date", default=None, help="data date (default: today UTC)")
    ap.add_argument("--at", default=None, help="evaluation instant ISO (default: 12:00 UTC on --date)")
    ap.add_argument("--order-id", default=None, help="route only this order plan")
    ap.add_argument("--quote", default=None, help="quote JSON {instrument: {bid, ask, time}}")
    ap.add_argument("--probe-mt5", action="store_true", help="read-only terminal_info probe for live gate")
    ap.add_argument("--confirm", action="store_true", help="write a human HITL confirmation record")
    ap.add_argument("--confirmed-by", default=None, help="human actor id for --confirm")
    ap.add_argument("--decision", default="approve", choices=("approve", "reject"))
    ap.add_argument("--expires-at", default=None)
    ap.add_argument("--note", default="")
    ap.add_argument("--order-digest", default=None, help="override plan digest for --confirm")
    args = ap.parse_args(argv)

    if args.confirm:
        if not args.order_id or not args.confirmed_by:
            print("--confirm needs --order-id and --confirmed-by")
            return 2
        return run_confirm(args)

    day = args.date or datetime.now(UTC).date().isoformat()
    at = args.at or f"{day}T12:00:00Z"
    policy = RoutingPolicy()
    spec = RoutingSpec()

    orders_dir = LAYER / "03_order_construction" / "orders" / day
    plans = []
    if orders_dir.exists():
        for path in sorted(orders_dir.glob("*.json")):
            plan = read_json(path)
            if isinstance(plan, dict) and plan.get("status") == "planned":
                plans.append(plan)
    if args.order_id:
        plans = [plan for plan in plans if plan.get("order_id") == args.order_id]

    if not plans:
        print(f"no approved order plans for {day} — nothing to route")
        for instrument in INSTRUMENTS:
            decision = decision_for(instrument, day)
            if isinstance(decision, dict):
                print(
                    f"  07.10 {instrument} {decision.get('as_of')}: decision {decision.get('decision')} | "
                    f"intents {len(decision.get('intents') or [])} | reason {decision.get('reason')}"
                )
            else:
                print(f"  07.10 {instrument}: no decision record on or before {day}")
        return 0

    broker_config = load_broker()
    quotes = load_quotes(args.quote)
    kill_switch = read_json(LAYER / "08_kill_switch" / "state" / "kill_switch.json")
    mode_state = read_json(LAYER / "09_mode_gate" / "state" / "mode.json")
    mode = mode_state.get("mode") if isinstance(mode_state, dict) and mode_state.get("mode") in ("paper", "micro_live", "live") else PAPER
    print(f"mode: {mode} | plans to route: {len(plans)}")

    def audit_append(event):
        append_event(
            AUDIT_DIR,
            type=event["type"],
            ts=event["ts"],
            actor=event["actor"],
            payload=event["payload"],
            order_id=event.get("order_id"),
            trade_id=event.get("trade_id"),
            mode=event["mode"],
            event_id=event.get("event_id"),
        )

    written = 0
    for plan in plans:
        order_id = plan.get("order_id")
        instrument = plan.get("instrument")
        pre_trade = read_json(LAYER / "01_pre_trade_risk" / "pretrade" / day / f"{order_id}.json")
        confirmation = read_json(COMPONENT / "confirmations" / f"{order_id}.json")
        prior = read_json(COMPONENT / "routing" / day / f"{order_id}.json")
        quote = quotes.get(instrument) if instrument in quotes else quotes.get("*")

        effective_mode_state = mode_state
        bridge = None
        if mode in LIVE_MODES:
            decision = decision_for(instrument, day)
            broker_status = None
            if args.probe_mt5:
                broker_status = probe_mt5(at)
            elif isinstance(mode_state, dict) and isinstance(mode_state.get("evidence"), dict):
                broker_status = mode_state["evidence"].get("broker")
            effective_mode_state = gate_state(
                at,
                mode_record={"mode": mode, "arm": mode_state.get("arm") if isinstance(mode_state, dict) else None},
                arm=mode_state.get("arm") if isinstance(mode_state, dict) else None,
                request={
                    "order_digest": plan_digest(plan),
                    "lots": plan.get("lots"),
                    "intent_decision": decision.get("decision") if isinstance(decision, dict) else None,
                },
                confirmation=confirmation,
                kill_switch=kill_switch,
                library=load_library(),
                broker_status=broker_status,
                account=load_account(day),
                margin=load_margin(day),
                evidence=None,
                spec=ModeGateSpec(),
            )
            bridge = MT5Bridge()

        record = route_order(
            plan,
            pre_trade,
            confirmation,
            effective_mode_state,
            kill_switch,
            quote=quote,
            broker_config=broker_config,
            prior_route=prior,
            bridge=bridge,
            audit_append=audit_append,
            as_of=day,
            at=at,
            policy=policy,
            spec=spec,
        )
        if bridge is not None:
            bridge.shutdown()
        out = COMPONENT / "routing" / day / f"{order_id}.json"
        publish_one(record, ORDER_ROUTING, out)
        written += 1
        print_record(record)
        print(f"    written {out}")
    print(f"routing records written: {written}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
