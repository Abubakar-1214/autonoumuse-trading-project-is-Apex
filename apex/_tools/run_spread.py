"""Entry point: spread state for one instrument.

Run from the apex/ workspace root:

    python _tools/run_spread.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json

Reads the broker spec for point size and contract size, so the answer is in
price units and account currency, not in broker points.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "02_microstructure" / "05_spread_state"))

sys.path.insert(0, str(APEX / "_shared"))

from mt5_connector import Mt5Connector
from spread import SpreadSpec, analyse, cost_table
from records import SPREAD_REPORT, publish_one

BROKER_SPECS = (
    APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
)


def load_spec(instrument, broker_file=BROKER_SPECS):
    doc = json.loads(Path(broker_file).read_text(encoding="utf-8"))
    entry = doc["symbols"].get(instrument.upper())
    if entry is None:
        raise SystemExit(f"no broker spec for {instrument!r} in {broker_file}")
    return SpreadSpec.from_broker_spec(entry["broker_symbol"], entry), entry


def bars_from_fixture(path, instrument, broker_symbol):
    raw = Path(path).read_bytes()
    connector = Mt5Connector(instrument, broker_symbol=broker_symbol, fixture=raw)
    return connector.parse(raw)["bars"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Spread state for one instrument")
    ap.add_argument("--instrument", default="XAUUSD")
    ap.add_argument("--fixture", type=Path, required=True)
    ap.add_argument("--widen-factor", type=float, default=2.0)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    spec, broker_entry = load_spec(args.instrument)
    bars = bars_from_fixture(args.fixture, args.instrument, broker_entry["broker_symbol"])

    report = analyse(bars, spec, widen_factor=args.widen_factor)
    report["broker"] = {
        "broker_symbol": broker_entry["broker_symbol"],
        "digits": broker_entry["digits"],
        "point": broker_entry["point"],
    }
    report["cost_table"] = cost_table(report)
    report["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")

    out_root = args.out or APEX / "02_microstructure" / "05_spread_state"
    day = bars[-1]["time"][:10] if bars else "unknown"
    target = out_root / "spread" / args.instrument.upper() / f"{day}.json"
    publish_one(report, SPREAD_REPORT, target)

    printable = dict(report)
    printable["rows"] = report["rows"][:3]
    printable["widenings"] = report["widenings"][:3]
    print(json.dumps(printable, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
