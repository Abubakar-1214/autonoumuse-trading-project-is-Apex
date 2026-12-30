"""Entry point: 08.07 position reconciliation — internal book vs broker positions.

Run from the apex/ workspace root:

    python _tools/run_position_reconciliation.py --date 2026-12-29
    python _tools/run_position_reconciliation.py --date 2026-12-29 --probe-mt5
    python _tools/run_position_reconciliation.py --date 2026-12-29 --broker-snapshot capture.json

Reads:
  08.06 trades    08_risk_execution/06_trade_lifecycle/trades/*.json
  08.05 fills     08_risk_execution/05_fill_tracking/fills/*.jsonl
  08.04 routing   08_risk_execution/04_order_routing/routing/<date>/*.json
  mode gate       08_risk_execution/09_mode_gate/state/mode.json
  01.07 broker    01_integrity/07_instrument_intel/instruments/brokers/exness.json
  MT5 bridge      --probe-mt5 live account_info / positions_get / orders_get
  snapshot file   --broker-snapshot <json>

Writes:
  08_risk_execution/07_position_reconciliation/recon/<date>.json
  08_risk_execution/07_position_reconciliation/recon/account/<date>.json
  (mismatch only) 08_risk_execution/08_kill_switch/state/kill_switch.json
  08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl  (reconciliation + trip events)
"""

import argparse
import json
import sys
from datetime import date as _date, datetime, timezone
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from position_reconciliation import ReconSpec, reconcile  # noqa: E402
from kill_switch import (  # noqa: E402
    KillSwitchSpec,
    kill_switch_state,
    state_digest as kill_switch_digest,
)
from audit_ledger import AuditError, append_event  # noqa: E402
from records import (  # noqa: E402
    ACCOUNT_SNAPSHOT,
    KILLSWITCH_STATE,
    POSITION_RECON,
    publish_one,
)

COMPONENT = APEX / "08_risk_execution" / "07_position_reconciliation"
COMPONENT_REF = "service:position_reconciliation"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _load_json(path):
    if path is None or not Path(path).exists():
        return None
    try:
        return _read(Path(path))
    except (OSError, ValueError):
        return None


def load_mode(path, override=None):
    if override:
        return override
    record = _load_json(path)
    if isinstance(record, dict) and isinstance(record.get("mode"), str):
        return record["mode"]
    return "paper"


def load_trades(folder):
    if not folder.exists():
        return []
    items = []
    for path in sorted(folder.glob("*.json")):
        try:
            record = _read(path)
        except (OSError, ValueError):
            record = None
        items.append((path.name, record))
    return items


def load_fills(folder):
    if not folder.exists():
        return []
    items = []
    for path in sorted(folder.glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            items.append((path.name, None))
            continue
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                record = None
            items.append((f"{path.name}:{number}", record))
    for path in sorted(folder.glob("*.json")):
        try:
            record = _read(path)
        except (OSError, ValueError):
            record = None
        items.append((path.name, record))
    return items


def load_routing(folder, day):
    if not folder.exists():
        return []
    items = []
    dated = [path for path in sorted(folder.glob("*/")) if path.name <= day]
    targets = [dated[-1]] if dated else []
    if not targets and (folder / day).exists():
        targets = [folder / day]
    for target in targets:
        for path in sorted(target.glob("*.json")):
            try:
                record = _read(path)
            except (OSError, ValueError):
                record = None
            items.append((path.name, record))
    return items


def latest_dated(folder, day):
    if not folder.exists():
        return None
    dated = [path for path in sorted(folder.glob("*.json")) if path.stem <= day]
    if not dated:
        return None
    return _load_json(dated[-1])


def probe_mt5(now_iso):
    """Read-only snapshot of the local MT5 terminal; None on any failure."""
    try:
        import MetaTrader5 as mt5
    except Exception:
        return None
    try:
        if not mt5.initialize():
            return None
        terminal = mt5.terminal_info()
        account = mt5.account_info()
        positions = mt5.positions_get()
        orders = mt5.orders_get()
    except Exception:
        return None
    finally:
        try:
            mt5.shutdown()
        except Exception:
            pass
    return {
        "as_of": now_iso,
        "available": True,
        "source": "mt5.live",
        "connected": bool(getattr(terminal, "connected", False)) if terminal is not None else False,
        "account": account._asdict() if account is not None else None,
        "positions": [row._asdict() for row in positions] if positions is not None else None,
        "orders": [row._asdict() for row in orders] if orders is not None else [],
    }


def load_previous_kill_state(path):
    if not path.exists():
        return None, None
    try:
        record = _read(path)
    except (OSError, ValueError) as exc:
        return None, f"kill switch state unreadable ({exc})"
    if not isinstance(record, dict):
        return None, "kill switch state is not a JSON object"
    if kill_switch_digest(record) != record.get("digest"):
        return None, "kill switch state digest mismatch (corrupt or tampered)"
    return record, None


def describe(record, paths, events_written, audit_failed):
    account = record["account"]
    broker = record["broker"]
    internal = record["internal"]
    print(
        f"{record['as_of']}: status {record['status']} | available {record['available']} | "
        f"mode {record['mode']} | mismatches {record['mismatch_count']} | matches {len(record['matches'])}"
    )
    print(f"  reason: {record['reason']}")
    print(
        f"  internal: available {internal['available']} | trades {internal['trades_seen']} | "
        f"fills {internal['fills_seen']} | live positions {len(internal['live_positions'])} | "
        f"paper positions {len(internal['paper_positions'])}"
    )
    print(
        f"  broker: available {broker['available']} | source {broker['source']} | "
        f"as_of {broker['as_of']} | positions {broker['positions_count']} | "
        f"orders {broker['orders_count']} | reason {broker['reason']}"
    )
    if account["available"]:
        print(
            f"  account: equity {account['equity']} {account['currency']} | balance {account['balance']} | "
            f"margin_used {account['margin_used']} | free_margin {account['free_margin']} | "
            f"margin_level_pct {account['margin_level_pct']} ({account['margin_level_basis']}) | "
            f"leverage {account['leverage']} | day_pnl_pct {account['day_pnl_pct']} | "
            f"drawdown_pct {account['drawdown_pct']}"
        )
    else:
        print(f"  account: available False | {account['reason']}")
    for row in record["matches"]:
        print(
            f"    match {row['instrument']} {row['direction']} lots {row['actual_lots']} "
            f"entry {row['actual_entry']} ({row['entry_diff_bps']} bps) linked_by {row['linked_by']}"
        )
    for row in record["mismatches"]:
        print(
            f"    MISMATCH {row['kind']} {row['instrument']} {row['direction']} :: {row['basis']}"
        )
    print(f"  alert: raised {record['alert']['raised']} | trigger {record['alert']['trigger']} | digest {record['digest']}")
    print(f"  written {paths['recon']}")
    if paths.get("account"):
        print(f"  written {paths['account']}")
    for line in events_written:
        print(f"  audit {line.get('type')} seq {line.get('seq')} actor {line.get('actor')}")
    if not events_written:
        print("  audit: no event written")
    if audit_failed:
        print("  AUDIT FAILED — ledger not extended (fail-closed)")


def main(argv=None):
    ap = argparse.ArgumentParser(description="08.07 position reconciliation — internal book vs broker")
    ap.add_argument("--date", default=_date.today().isoformat())
    ap.add_argument("--now", default=None, help="evaluation instant (ISO); default <date>T23:59:59Z")
    ap.add_argument("--probe-mt5", action="store_true", help="read account/positions/orders from the live MT5 terminal")
    ap.add_argument("--broker-snapshot", default=None, help="JSON snapshot file: {as_of, connected, account, positions, orders}")
    ap.add_argument("--mode", default=None, help="override mode (default: mode gate state, else paper)")
    ap.add_argument("--mode-state", default=None)
    ap.add_argument("--broker-config", default=None)
    ap.add_argument("--trades-dir", default=None)
    ap.add_argument("--fills-dir", default=None)
    ap.add_argument("--routing-dir", default=None)
    ap.add_argument("--recon-dir", default=None)
    ap.add_argument("--audit-dir", default=None)
    ap.add_argument("--kill-state", default=None)
    args = ap.parse_args(argv)

    now = args.now or f"{args.date}T23:59:59Z"
    recon_dir = Path(args.recon_dir) if args.recon_dir else COMPONENT / "recon"
    audit_dir = Path(args.audit_dir) if args.audit_dir else APEX / "08_risk_execution" / "10_audit" / "audit"
    kill_state_path = Path(args.kill_state) if args.kill_state else APEX / "08_risk_execution" / "08_kill_switch" / "state" / "kill_switch.json"
    trades_dir = Path(args.trades_dir) if args.trades_dir else APEX / "08_risk_execution" / "06_trade_lifecycle" / "trades"
    fills_dir = Path(args.fills_dir) if args.fills_dir else APEX / "08_risk_execution" / "05_fill_tracking" / "fills"
    routing_dir = Path(args.routing_dir) if args.routing_dir else APEX / "08_risk_execution" / "04_order_routing" / "routing"
    mode_state_path = Path(args.mode_state) if args.mode_state else APEX / "08_risk_execution" / "09_mode_gate" / "state" / "mode.json"
    broker_config_path = Path(args.broker_config) if args.broker_config else APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"

    broker_config = _load_json(broker_config_path)
    if broker_config is None:
        print(f"broker config missing/unreadable: {broker_config_path} — symbols stay unmapped (fail-closed)")

    snapshot = None
    if args.probe_mt5:
        snapshot = probe_mt5(now)
        if snapshot is None:
            print("mt5 probe unavailable — broker_unavailable (fail-closed)")
    elif args.broker_snapshot:
        snapshot = _load_json(Path(args.broker_snapshot))
        if snapshot is None:
            print(f"broker snapshot unreadable: {args.broker_snapshot} — broker_unavailable (fail-closed)")

    mode = load_mode(mode_state_path, args.mode)
    spec = ReconSpec()
    record = reconcile(
        as_of=args.date,
        now=now,
        mode=mode,
        trades=load_trades(trades_dir),
        fills=load_fills(fills_dir),
        routing_orders=load_routing(routing_dir, args.date),
        broker_snapshot=snapshot,
        broker_config=broker_config,
        spec=spec,
    )

    recon_path = recon_dir / f"{args.date}.json"
    publish_one(record, POSITION_RECON, recon_path)
    paths = {"recon": recon_path, "account": None}
    if record["broker"]["available"]:
        account_path = recon_dir / "account" / f"{args.date}.json"
        publish_one(record["account"], ACCOUNT_SNAPSHOT, account_path)
        paths["account"] = account_path

    events = [
        {
            "type": "reconciliation",
            "ts": now,
            "actor": COMPONENT_REF,
            "payload": {
                "as_of": record["as_of"],
                "status": record["status"],
                "mismatch_count": record["mismatch_count"],
                "mismatch_kinds": sorted({row["kind"] for row in record["mismatches"]}),
                "broker_available": record["broker"]["available"],
                "broker_source": record["broker"]["source"],
                "account_available": record["account"]["available"],
                "digest": record["digest"],
            },
        }
    ]

    if record["status"] == "mismatch":
        previous, error = load_previous_kill_state(kill_state_path)
        if error:
            print(f"ERROR: {error} — refusing to overwrite kill switch state; fix or remove it by hand")
            return 2
        margin = latest_dated(APEX / "08_risk_execution" / "02_stress_margin" / "margin", args.date)
        policy = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", args.date)
        ks_payload, ks_events = kill_switch_state(
            as_of=args.date,
            now=now,
            previous=previous,
            recon=record,
            account=record["account"],
            margin=margin,
            policy=policy,
            pretrade_records=None,
            spec=KillSwitchSpec(),
        )
        publish_one(ks_payload, KILLSWITCH_STATE, kill_state_path)
        events.extend(ks_events)
        print(
            f"  kill switch: armed {ks_payload['armed']} | trigger {ks_payload['trigger']} | "
            f"sequence {ks_payload['sequence']}"
        )

    written = []
    audit_failed = False
    try:
        for event in events:
            line = append_event(
                audit_dir,
                type=event["type"],
                ts=event["ts"],
                actor=event["actor"],
                payload=event.get("payload") or {},
                mode=mode,
            )
            if line is not None:
                written.append(line)
    except AuditError as exc:
        print(f"AUDIT ERROR: {exc}")
        audit_failed = True

    describe(record, paths, written, audit_failed)
    return 3 if audit_failed else 0


if __name__ == "__main__":
    sys.exit(main())
