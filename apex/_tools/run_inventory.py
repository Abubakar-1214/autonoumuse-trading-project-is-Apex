"""Entry point: inferred dealer inventory pressure for one instrument.

Run from the apex/ workspace root:

    python _tools/run_inventory.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json

Writes one record per window to pressure/<date>.jsonl. Every record carries its
alternative explanations and states that the inventory figure is inferred.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from mt5_connector import Mt5Connector  # noqa: E402
from inventory import PressureSpec, run  # noqa: E402
from records import INVENTORY_PRESSURE, publish, stamp  # noqa: E402

BROKER_SPECS = (
    APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
)


def broker_entry(instrument, broker_file=BROKER_SPECS):
    doc = json.loads(Path(broker_file).read_text(encoding="utf-8"))
    entry = doc["symbols"].get(instrument.upper())
    if entry is None:
        raise SystemExit(f"no broker spec for {instrument!r} in {broker_file}")
    return entry


def bars_from_fixture(path, instrument, broker_symbol):
    raw = Path(path).read_bytes()
    return Mt5Connector(instrument, broker_symbol=broker_symbol, fixture=raw).parse(raw)["bars"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Inferred dealer inventory pressure")
    ap.add_argument("--instrument", default="XAUUSD")
    ap.add_argument("--fixture", type=Path, required=True)
    ap.add_argument("--window-minutes", type=int, default=PressureSpec.window_minutes)
    ap.add_argument("--events", type=Path, default=None, help="JSON list of scheduled event times")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    entry = broker_entry(args.instrument)
    bars = bars_from_fixture(args.fixture, args.instrument, entry["broker_symbol"])
    events = json.loads(args.events.read_text(encoding="utf-8")) if args.events else None

    spec = PressureSpec(window_minutes=args.window_minutes)
    report = run(bars, args.instrument, spec, events=events)

    day = bars[-1]["time"][:10] if bars else "unknown"
    out_root = args.out or APEX / "02_microstructure" / "04_dealer_inventory" / "pressure"
    target = out_root / f"{day}.jsonl"
    publish([stamp(row, INVENTORY_PRESSURE) for row in report["rows"]], target)

    printable = dict(report)
    printable.pop("rows", None)
    printable["output"] = str(target)
    printable["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    print(json.dumps(printable, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
