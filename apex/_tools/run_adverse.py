"""Entry point: post-fill markouts and a toxicity verdict per horizon.

Run from the apex/ workspace root:

    python _tools/run_adverse.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json

Writes one score per horizon to scores/<date>.jsonl. Every score says it came from
a quote-cross proxy on M1 bars, so nobody can mistake it for real fill data.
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
from adverse import MarkoutSpec, run  # noqa: E402
from records import ADVERSE_SCORE, publish, stamp  # noqa: E402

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
    ap = argparse.ArgumentParser(description="Post-fill markout / toxicity")
    ap.add_argument("--instrument", default="XAUUSD")
    ap.add_argument("--fixture", type=Path, required=True)
    ap.add_argument("--horizons", default="1,5,15")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    entry = broker_entry(args.instrument)
    bars = bars_from_fixture(args.fixture, args.instrument, entry["broker_symbol"])
    spec = MarkoutSpec(
        horizons=tuple(int(h) for h in args.horizons.split(",")),
        point=float(entry["point"]),
    )

    report = run(bars, args.instrument, spec)

    day = bars[-1]["time"][:10] if bars else "unknown"
    out_root = args.out or APEX / "02_microstructure" / "09_adverse_selection" / "scores"
    target = out_root / f"{day}.jsonl"
    records = [
        dict(
            score,
            instrument=report["instrument"],
            resolution=report["resolution"],
            fill_source=report["fill_source"],
            scope=report["scope"],
        )
        for score in report["scores"]
    ]
    publish([stamp(record, ADVERSE_SCORE) for record in records], target)

    printable = dict(report)
    printable["output"] = str(target)
    printable["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    print(json.dumps(printable, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
