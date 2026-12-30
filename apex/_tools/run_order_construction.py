"""Entry point: order construction — 08.03.

Run from the apex/ workspace root:

    python _tools/run_order_construction.py --date 2026-12-24
    python _tools/run_order_construction.py --date 2026-12-24 --quote quote.json

Reads (latest record dated on or before --date):
  07.10 decision     decision/<instrument>/<date>.json      (trade intents; empty today)
  01.07 broker cfg   instruments/brokers/exness.json        (symbol, digits, contract, volume limits)
  07.06 cost model   cost/<instrument>/<date>.json          (context)
  01.08 calendar     trading_calendar.add_business_days     (expiry days)
  live quote         optional --quote JSON {instrument: {bid, ask, time}} (MT5 symbol_info_tick capture)

A trade intent carries stop_bps and notional, not a price. Without a quote the
entry price cannot be established, so a proposed intent comes back
`price_unavailable` and no plan is written — a price is never invented.

Only `planned` records are written:
  08_risk_execution/03_order_construction/orders/<date>/<order_id>.json
`no_intents` / `unavailable` / rejected outcomes are printed and nothing is
written.
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from order_construction import OrderConstructionPolicy, OrderConstructionSpec, order_plans  # noqa: E402
from records import ORDER_PLAN, publish_one  # noqa: E402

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


def load_quotes(path):
    if not path:
        return {}
    try:
        payload = json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    if "bid" in payload or "ask" in payload:
        return {"*": payload}
    return payload


def main(argv=None):
    ap = argparse.ArgumentParser(description="Order construction — 08.03")
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument("--at", default=None, help="evaluation instant (ISO); default 12:00 UTC on --date")
    ap.add_argument("--quote", default=None, help="optional quote JSON map {instrument: {bid, ask, time}}")
    ap.add_argument("--holidays", default=None, help="optional holiday JSON {currency: [yyyy-mm-dd]}")
    args = ap.parse_args(argv)

    policy = OrderConstructionPolicy()
    spec = OrderConstructionSpec()
    broker = load_broker()
    quotes = load_quotes(args.quote)
    holidays = None
    if args.holidays:
        try:
            holidays = json.loads(open(args.holidays, encoding="utf-8").read())
        except (OSError, ValueError):
            holidays = None

    out_folder = APEX / "08_risk_execution" / "03_order_construction" / "orders" / args.date
    written = []
    for instrument in INSTRUMENTS:
        _, decision = latest_dated(
            APEX / "07_strategy" / "10_decision_gate" / "decision" / instrument, args.date
        )
        _, cost = latest_dated(
            APEX / "07_strategy" / "06_cost_model" / "cost" / instrument, args.date
        )
        quote = quotes.get(instrument) if instrument in quotes else quotes.get("*")
        records = order_plans(
            instrument,
            args.date,
            decision=decision,
            broker_config=broker,
            quote=quote,
            cost=cost,
            at=args.at,
            policy=policy,
            spec=spec,
            holidays=holidays,
        )
        for record in records:
            print(
                f"{record['instrument']}: status {record['status']} | order_id {record['order_id']} | "
                f"side {record['side']} | broker_symbol {record['broker_symbol']} | lots {record['lots']} | "
                f"reasons {record['reason_codes']} | checks {len(record['checks'])}"
            )
            for row in record["checks"]:
                print(
                    f"    {row['name']:<10} {row['status']:<11} reason={row['reason']} :: {row['detail']}"
                )
            if record["status"] != "planned":
                print("    not written: no planned order")
                continue
            out = out_folder / f"{record['order_id']}.json"
            publish_one(record, ORDER_PLAN, out)
            written.append(out)
            print(f"    written {out}")
    print(f"records written: {len(written)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
