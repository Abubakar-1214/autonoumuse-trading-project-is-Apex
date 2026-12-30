"""Entry point: pre-trade risk governor — 08.01.

Run from the apex/ workspace root:

    python _tools/run_pre_trade_risk.py --date 2026-12-24
    python _tools/run_pre_trade_risk.py --date 2026-12-24 --at 2026-12-24T12:00:00Z

Reads (latest record dated on or before --date):
  07.10 decision     decision/<instrument>/<date>.json      (trade intents; empty today)
  07.09 limits       limits/<date>.json                     (policy, pinned by digest)
  07.06 cost model   cost/<instrument>/<date>.json          (spread context)
  01.07 broker cfg   instruments/brokers/exness.json        (volume min/step/max, contract size)
  01.09 events       events/<yyyy-mm-dd>.jsonl              (news blackout)
  01.08 calendar     trading_calendar.fx_market_open        (week session)
  08.08 kill switch  state/kill_switch.json                 (missing -> fail closed)
  08.09 mode gate    state/mode.json                        (missing -> fail closed)
  08.02 margin       margin/<date>.json                     (missing -> margin_unavailable)
  08.03 order plans  orders/<date>/*.json                   (missing -> price_stop/lot_size unavailable)

Account equity / positions / open orders come from the live MT5 bridge and are
not captured on disk. Optional files via --account / --positions / --open-orders
are read if a capture exists; otherwise the checks stay `unavailable` and the
verdict fails closed.

Only evaluated (order) records are written; a `no_intents` / `unavailable` outcome
is printed and nothing is approved.

Writes: 08_risk_execution/01_pre_trade_risk/pretrade/<date>/<order_id>.json
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from pre_trade_risk import RiskGovernorPolicy, RiskGovernorSpec, pretrade_records  # noqa: E402
from records import PRETRADE_RISK, publish_one  # noqa: E402

INSTRUMENTS = ("EURUSD", "XAUUSD")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def latest_dated(folder, day):
    """(date, record) of the newest record dated on or before `day`."""
    if not folder.exists():
        return None, None
    dated = []
    for path in sorted(folder.glob("*.json")):
        if path.stem <= day:
            dated.append((path.stem, path))
    if not dated:
        return None, None
    stem, path = dated[-1]
    try:
        return stem, _read(path)
    except (OSError, ValueError):
        return stem, None


def load_broker():
    path = APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
    if not path.exists():
        return None
    try:
        return _read(path)
    except (OSError, ValueError):
        return None


def load_events():
    folder = APEX / "01_integrity" / "09_event_news" / "events"
    if not folder.exists():
        return None
    events = []
    for path in sorted(folder.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    return events


def load_state(relative):
    path = APEX / relative
    if not path.exists():
        return None
    try:
        return _read(path)
    except (OSError, ValueError):
        return None


def load_order_plans(folder):
    if not folder.exists():
        return []
    plans = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = _read(path)
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict):
            plans.append(payload)
    return plans


def load_prior_pretrade(folder):
    """Earlier evaluated orders on this date (one active order per intent)."""
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        try:
            payload = _read(path)
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("status") == "evaluated":
            records.append(payload)
    return records


def load_optional(path):
    if not path:
        return None
    from pathlib import Path

    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = APEX / path
    if not candidate.exists():
        return None
    try:
        return _read(candidate)
    except (OSError, ValueError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pre-trade risk governor — 08.01")
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument("--at", default=None, help="evaluation instant (ISO); default 12:00 UTC on --date")
    ap.add_argument("--account", default=None, help="optional account snapshot JSON path")
    ap.add_argument("--positions", default=None, help="optional open positions JSON path")
    ap.add_argument("--open-orders", default=None, help="optional open orders JSON path")
    args = ap.parse_args(argv)

    policy = RiskGovernorPolicy()
    spec = RiskGovernorSpec()

    _, limits = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", args.date)
    broker = load_broker()
    events = load_events()
    kill_switch = load_state("08_risk_execution/08_kill_switch/state/kill_switch.json")
    mode = load_state("08_risk_execution/09_mode_gate/state/mode.json")
    margin = load_state(f"08_risk_execution/02_stress_margin/margin/{args.date}.json")
    order_plans = load_order_plans(APEX / "08_risk_execution" / "03_order_construction" / "orders" / args.date)
    account = load_optional(args.account)
    positions = load_optional(args.positions)
    open_orders = load_optional(args.open_orders)

    out_folder = APEX / "08_risk_execution" / "01_pre_trade_risk" / "pretrade" / args.date
    decisions = {}
    costs = {}
    for instrument in INSTRUMENTS:
        _, decisions[instrument] = latest_dated(
            APEX / "07_strategy" / "10_decision_gate" / "decision" / instrument, args.date
        )
        _, costs[instrument] = latest_dated(
            APEX / "07_strategy" / "06_cost_model" / "cost" / instrument, args.date
        )

    written = []
    for instrument in INSTRUMENTS:
        prior = load_prior_pretrade(out_folder)
        records = pretrade_records(
            instrument,
            args.date,
            decision=decisions[instrument],
            limits=limits,
            account=account,
            positions=positions,
            open_orders=open_orders,
            prior_orders=prior,
            broker_config=broker,
            cost=costs[instrument],
            events=events,
            quote=None,
            kill_switch=kill_switch,
            mode=mode,
            margin=margin,
            order_plans=order_plans,
            at=args.at,
            policy=policy,
            spec=spec,
        )
        for record in records:
            print(
                f"{record['instrument']}: status {record['status']} | verdict {record['verdict']} | "
                f"order_id {record['order_id']} | reasons {record['reason_codes']} | "
                f"approved_lots {record['approved_lots']} | checks {len(record['checks'])}"
            )
            for row in record["checks"]:
                print(
                    f"    {row['name']:<16} {row['status']:<11} reason={row['reason']} :: {row['detail']}"
                )
            if record["status"] != "evaluated":
                print("    not written: no order to check (nothing approved)")
                continue
            out = out_folder / f"{record['order_id']}.json"
            publish_one(record, PRETRADE_RISK, out)
            written.append(out)
            print(f"    written {out}")
    print(f"records written: {len(written)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
