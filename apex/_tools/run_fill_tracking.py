"""Entry point: fill tracking — 08.05.

Run from the apex/ workspace root:

    python _tools/run_fill_tracking.py --date 2026-12-24
    python _tools/run_fill_tracking.py --date 2026-12-24 --deals deals.json
    python _tools/run_fill_tracking.py --date 2026-12-24 --orders orders.json --deals deals.json

Reads:
  08.04 routing records   ../04_order_routing/routing/<date>/*.json   (expected orders)
  01.07 broker config     instruments/brokers/exness.json             (symbol map, volume_step)
  07.06 cost model        cost/<instrument>/<date>.json               (slippage benchmark)
  existing fills          ../05_fill_tracking/fills/<date>.jsonl      (idempotent resume)
  --deals JSON            optional MT5 history_deals_get capture (list, or {deals: [...]})
  --fills JSON            optional simulated / paper fills
  --orders JSON           optional extra order records (routing shape or {order_id, ...})

No deals capture exists on disk today (MT5 history_deals_get is live only), so:
  * no expected orders and no deals  -> status `no_fills`, nothing written
  * expected orders but no deals     -> status `deals_unavailable`, orders `unknown`
    (fail-closed for reconciliation — never claimed as "no fills")

Writes only when there is fill/order activity:
  fills/<date>.jsonl        append-only one fill line per unique fill_id
  fills/<order_id>.json     order aggregate
  fills/<date>.json         day fill report
  grades/<date>.json        execution quality (slippage, cost model, rejects)
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from fill_tracking import (  # noqa: E402
    FillTrackingPolicy,
    FillTrackingSpec,
    build_report,
    execution_quality,
    load_fill_log,
    order_report,
)
from records import FILL_QUALITY, FILL_RECORD, FILL_REPORT, publish_one, stamp, validate  # noqa: E402

INSTRUMENTS = ("EURUSD", "XAUUSD")
LAYER = APEX / "08_risk_execution" / "05_fill_tracking"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def latest_dated(folder, day):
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


def load_routing(day):
    folder = APEX / "08_risk_execution" / "04_order_routing" / "routing" / day
    if not folder.exists():
        return [], 0
    orders = []
    unreadable = 0
    for path in sorted(folder.glob("*.json")):
        try:
            record = _read(path)
        except (OSError, ValueError):
            unreadable += 1
            continue
        if isinstance(record, dict) and record.get("order_id"):
            orders.append(record)
    return orders, unreadable


def load_costs(day):
    costs = {}
    for instrument in INSTRUMENTS:
        _, record = latest_dated(
            APEX / "07_strategy" / "06_cost_model" / "cost" / instrument, day
        )
        if isinstance(record, dict):
            costs[instrument] = record
    return costs


def load_optional_list(path, key):
    """(list, note) from a JSON capture file; None when not supplied/unreadable."""
    if not path:
        return None, None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"could not read {path}: {exc}"
    if isinstance(payload, list):
        return payload, None
    if isinstance(payload, dict) and isinstance(payload.get(key), list):
        return payload[key], None
    return None, f"{path} is not a list or {{{key}: [...]}}"


def append_fill_lines(path, fills):
    if not fills:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with path.open("a", encoding="utf-8") as handle:
        for fill in fills:
            record = validate(stamp(fill, FILL_RECORD))
            handle.write(json.dumps(record) + "\n")
            written += 1
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fill tracking — 08.05")
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument("--deals", default=None, help="optional MT5 history_deals_get capture JSON")
    ap.add_argument("--fills", default=None, help="optional simulated/paper fill capture JSON")
    ap.add_argument("--orders", default=None, help="optional extra order records JSON")
    ap.add_argument("--at", default=None, help="evaluation instant (ISO); default 12:00 UTC on --date")
    args = ap.parse_args(argv)

    policy = FillTrackingPolicy()
    spec = FillTrackingSpec()
    broker = load_broker()
    costs = load_costs(args.date)
    routing_orders, routing_unreadable = load_routing(args.date)

    extra_orders, orders_note = load_optional_list(args.orders, "orders")
    all_orders = list(routing_orders)
    if extra_orders:
        all_orders.extend(extra_orders)

    deals, deals_note = load_optional_list(args.deals, "deals")
    paper_fills, fills_note = load_optional_list(args.fills, "fills")

    fills_dir = LAYER / "fills"
    existing = load_fill_log(fills_dir / f"{args.date}.jsonl")
    existing_ids = {f["fill_id"] for f in existing}

    report = build_report(
        args.date,
        deals=deals,
        orders=all_orders,
        fills=paper_fills,
        existing_fills=existing,
        broker_config=broker,
        costs=costs,
        policy=policy,
        spec=spec,
        at=args.at,
    )

    print(
        f"{args.date}: status {report['status']} | available {report['available']} | "
        f"fills {report['summary']['fills']} | orders {report['summary']['orders_in_report']} | "
        f"reason {report['reason']}"
    )
    if deals_note:
        print(f"  deals: {deals_note}")
    if orders_note:
        print(f"  orders: {orders_note}")
    if fills_note:
        print(f"  fills: {fills_note}")
    if routing_unreadable:
        print(f"  routing records unreadable: {routing_unreadable}")
    if deals is None:
        print("  deals source: unavailable (no capture; MT5 history_deals_get is live only)")
    for row in report["by_order"]:
        print(
            f"  order {row['order_id']}: {row['status']} | filled {row['filled_lots']} / "
            f"{row['order_lots']} lots | fills {row['fill_count']} | "
            f"slippage_bps {row['slippage_bps']} | flags {row['flags']}"
        )
    for fill in report["fills"]:
        print(
            f"  fill {fill['fill_id']}: order {fill['order_id']} | {fill['side']} "
            f"{fill['lots']} @ {fill['price']} ({fill['fill_basis']}/{fill['mode']}) | "
            f"slippage_bps {fill['slippage_bps']} | flags {fill['flags']}"
        )
    if report["rejected"]:
        print(f"  rejected inputs: {len(report['rejected'])}")
        for row in report["rejected"][:5]:
            print(f"    {row.get('source')}[{row.get('index')}]: {row.get('reason')} — {row.get('detail')}")

    written = []
    if report["fills"] or report["by_order"]:
        new_fills = [f for f in report["fills"] if f["fill_id"] not in existing_ids]
        log_path = fills_dir / f"{args.date}.jsonl"
        appended = append_fill_lines(log_path, new_fills)
        if appended:
            written.append(f"{log_path} (+{appended})")

        for row in report["by_order"]:
            if not row.get("order_id"):
                continue
            aggregate = order_report(row, report["fills"], args.date, policy=policy, spec=spec)
            out = fills_dir / f"{row['order_id']}.json"
            publish_one(aggregate, FILL_REPORT, out)
            written.append(str(out))

        day_report = fills_dir / f"{args.date}.json"
        publish_one(report, FILL_REPORT, day_report)
        written.append(str(day_report))

        quality = execution_quality(
            args.date,
            report["fills"],
            orders=all_orders,
            costs=costs,
            rejected=report["rejected"],
            policy=policy,
            spec=spec,
        )
        grade_path = LAYER / "grades" / f"{args.date}.json"
        publish_one(quality, FILL_QUALITY, grade_path)
        written.append(str(grade_path))

    print(f"records written: {len(written)}")
    for path in written:
        print(f"    written {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
