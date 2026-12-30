"""Entry point: 08.09 mode gate — paper -> micro-live -> live.

Run from the apex/ workspace root:

    python _tools/run_mode_gate.py
    python _tools/run_mode_gate.py --probe-mt5
    python _tools/run_mode_gate.py --arm micro_live --armed-by <human id> --reason "paper evidence ok"
    python _tools/run_mode_gate.py --disarm --reason "back to paper"

Reads (all optional, missing -> fail-closed):
  08.08 kill switch   ../08_kill_switch/state/kill_switch.json
  07.04 library       ../../07_strategy/04_strategy_library/library/index.json
  07.09 limits        ../../07_strategy/09_risk_limits/limits/<date>.json (account block)
  08.02 margin        ../02_stress_margin/margin/<date>.json
  08.05 fills         ../05_fill_tracking/fills/<date>.jsonl       (promotion evidence)
  08.06 trades        ../06_trade_lifecycle/trades/<trade_id>.json (promotion evidence)
  08.07 recon         ../07_position_reconciliation/recon/<date>.json (promotion evidence)
  terminal status     --probe-mt5 (MetaTrader5 terminal_info().trade_allowed) or previous state

Writes: 08_risk_execution/09_mode_gate/state/mode.json (apex.mode.gate/v1)
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from mode_gate import (  # noqa: E402
    MODES,
    PAPER,
    ModeGateSpec,
    gate_state,
    make_arm,
)
from records import MODE_GATE, publish_one  # noqa: E402

UTC = timezone.utc
COMPONENT = APEX / "08_risk_execution" / "09_mode_gate"
STATE_PATH = COMPONENT / "state" / "mode.json"
LAYER = APEX / "08_risk_execution"


def read_json(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def latest_dated(folder, day, prefix=""):
    folder = Path(folder)
    if not folder.exists():
        return None, None
    dated = []
    for path in sorted(folder.glob(f"{prefix}*.json")):
        if path.stem <= day:
            dated.append((path.stem, path))
    if not dated:
        return None, None
    stem, path = dated[-1]
    return stem, read_json(path)


def load_kill_switch():
    return read_json(LAYER / "08_kill_switch" / "state" / "kill_switch.json")


def load_library():
    return read_json(APEX / "07_strategy" / "04_strategy_library" / "library" / "index.json")


def load_account(day):
    _, limits = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", day)
    if not isinstance(limits, dict):
        return None
    account = limits.get("account")
    if not isinstance(account, dict):
        return None
    out = dict(account)
    out.setdefault("as_of", limits.get("as_of"))
    return out


def load_margin(day):
    _, record = latest_dated(LAYER / "02_stress_margin" / "margin", day)
    if not isinstance(record, dict):
        return None
    out = {
        "available": record.get("available"),
        "as_of": record.get("as_of"),
    }
    account = record.get("account")
    if isinstance(account, dict):
        out["equity"] = account.get("equity")
    return out


def _iter_jsonl(folder):
    folder = Path(folder)
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.jsonl")):
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        except (OSError, ValueError):
            continue
    return records


def load_evidence(day, kill_switch):
    """Promotion counters. Missing source stays None — number invent nahi hota."""
    fills = _iter_jsonl(LAYER / "05_fill_tracking" / "fills")
    trades_dir = LAYER / "06_trade_lifecycle" / "trades"
    trades = []
    if trades_dir.exists():
        for path in sorted(trades_dir.glob("*.json")):
            record = read_json(path)
            if isinstance(record, dict):
                trades.append(record)

    paper_trades = None
    live_trades = None
    if fills:
        paper_trades = sum(1 for row in fills if row.get("mode") == "paper")
        live_trades = sum(1 for row in fills if row.get("mode") in ("micro_live", "live"))
    elif trades:
        paper_trades = sum(1 for row in trades if row.get("mode") == "paper")
        live_trades = sum(1 for row in trades if row.get("mode") in ("micro_live", "live"))

    _, recon = latest_dated(LAYER / "07_position_reconciliation" / "recon", day)
    recon_clean = None
    if isinstance(recon, dict):
        if isinstance(recon.get("mismatch"), bool):
            recon_clean = not recon["mismatch"]
        elif isinstance(recon.get("mismatches"), int):
            recon_clean = recon["mismatches"] == 0
        elif recon.get("status") == "match":
            recon_clean = True
        elif recon.get("status") == "mismatch":
            recon_clean = False

    trips = None
    if isinstance(kill_switch, dict):
        for key in ("trip_count", "trips"):
            value = kill_switch.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                trips = value
                break

    available = paper_trades is not None and recon_clean is not None and trips is not None
    return {
        "available": available,
        "paper_trades": paper_trades,
        "live_trades": live_trades,
        "kill_switch_trips": trips,
        "reconciliation_clean": recon_clean,
        "sources": {
            "fills": bool(fills),
            "trades": bool(trades),
            "recon": isinstance(recon, dict),
            "kill_switch": isinstance(kill_switch, dict),
        },
    }


def probe_mt5(now_iso):
    """Read-only terminal_info probe. Any failure -> None (fail-closed)."""
    try:
        import MetaTrader5 as mt5
    except Exception:
        return None
    try:
        if not mt5.initialize():
            return None
        info = mt5.terminal_info()
        mt5.shutdown()
    except Exception:
        try:
            mt5.shutdown()
        except Exception:
            pass
        return None
    if info is None:
        return None
    return {
        "trade_allowed": bool(getattr(info, "trade_allowed", False)),
        "connected": bool(getattr(info, "connected", False)),
        "observed_at": now_iso,
        "source": "mt5.terminal_info",
    }


def describe(state):
    print(
        f"  as_of {state['as_of']}: mode {state['mode']} | live_allowed {state['live_allowed']} | "
        f"mode_record_present {state['mode_record_present']} | "
        f"manual_approval_required {state['manual_approval_required']}"
    )
    for check in state["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        suffix = f" -> {check['reason']}" if check["reason"] else ""
        print(f"    [{mark}] {check['name']}: {check['detail']}{suffix}")
    print(f"    reason_codes: {', '.join(state['reason_codes']) or 'none'}")
    promo = state["promotion"]
    print(
        f"    promotion: {promo['stage']} -> {promo['next']} | eligible {promo['eligible']} | "
        f"blockers {promo['blockers']}"
    )
    counters = state["counters"]
    print(
        f"    counters: evidence_available {counters['evidence_available']} | "
        f"paper_trades {counters['paper_trades']} | live_trades {counters['live_trades_completed']} | "
        f"kill_switch_trips {counters['kill_switch_trips']}"
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description="08.09 mode gate — paper -> micro-live -> live")
    ap.add_argument("--date", default=None, help="data date for dated lookups (default: today UTC)")
    ap.add_argument("--as-of", default=None, help="evaluation timestamp (default: now UTC)")
    ap.add_argument("--arm", choices=MODES, help="human arm: set mode (paper / micro_live / live)")
    ap.add_argument("--armed-by", default=None, help="human actor id for --arm")
    ap.add_argument("--armed-at", default=None, help="arm timestamp (default: now UTC)")
    ap.add_argument("--reason", default="", help="arm / disarm reason")
    ap.add_argument("--max-lots-micro-live", type=float, default=None)
    ap.add_argument("--disarm", action="store_true", help="drop back to paper")
    ap.add_argument("--probe-mt5", action="store_true", help="read terminal_info().trade_allowed live")
    ap.add_argument("--order-digest", default=None, help="order digest for a live-send gate check")
    ap.add_argument("--lots", type=float, default=None)
    ap.add_argument("--intent-decision", default=None, help="07.10 decision for the order (propose / no_trade)")
    ap.add_argument("--confirmation", default=None, help="path to a 08.04 HITL confirmation record")
    args = ap.parse_args(argv)

    now = datetime.now(UTC).replace(microsecond=0)
    as_of = args.as_of or now.isoformat()
    day = args.date or as_of[:10]
    spec = ModeGateSpec()

    existing = read_json(STATE_PATH)
    if not isinstance(existing, dict):
        existing = None
    mode = existing.get("mode") if existing and existing.get("mode") in MODES else PAPER
    arm = existing.get("arm") if existing else None
    if not isinstance(arm, dict):
        arm = None

    if args.disarm:
        mode, arm = PAPER, None
        print("disarm: mode -> paper")
    elif args.arm:
        if args.arm == PAPER:
            mode, arm = PAPER, None
            print("arm: mode -> paper")
        else:
            try:
                arm = make_arm(
                    args.arm,
                    args.armed_by,
                    args.armed_at or now.isoformat(),
                    args.reason,
                    args.max_lots_micro_live,
                    spec,
                )
                mode = args.arm
                print(f"arm accepted: mode {mode} by {args.armed_by}")
            except ValueError as exc:
                print(f"arm rejected: {exc}; mode stays {mode}")

    if args.arm or args.disarm or existing is not None:
        mode_record = {"mode": mode, "arm": arm}
    else:
        mode_record = None

    kill_switch = load_kill_switch()
    library = load_library()
    account = load_account(day)
    margin = load_margin(day)
    evidence = load_evidence(day, kill_switch)

    broker_status = None
    if args.probe_mt5:
        broker_status = probe_mt5(now.isoformat())
        if broker_status is None:
            print("mt5 probe unavailable — trade_allowed unverified")
    if broker_status is None and existing is not None:
        prev_evidence = existing.get("evidence")
        if isinstance(prev_evidence, dict) and isinstance(prev_evidence.get("broker"), dict):
            broker_status = prev_evidence["broker"]

    request = None
    if args.order_digest or args.lots is not None or args.intent_decision:
        request = {
            "order_digest": args.order_digest,
            "lots": args.lots,
            "intent_decision": args.intent_decision,
        }
    confirmation = read_json(Path(args.confirmation)) if args.confirmation else None

    state = gate_state(
        as_of,
        mode_record=mode_record,
        arm=arm,
        request=request,
        confirmation=confirmation,
        kill_switch=kill_switch,
        library=library,
        broker_status=broker_status,
        account=account,
        margin=margin,
        evidence=evidence,
        spec=spec,
    )
    describe(state)
    publish_one(state, MODE_GATE, STATE_PATH)
    print(f"    written {STATE_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
