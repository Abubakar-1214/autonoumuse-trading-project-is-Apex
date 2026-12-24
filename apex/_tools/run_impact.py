"""Entry point: the impact curve for one instrument.

Run from the apex/ workspace root:

    python _tools/run_impact.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json

Writes one curve per instrument to curves/<instrument>.json, tagged with the fact
that it was calibrated on bar volume and not on fills.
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
from impact import ImpactSpec, run  # noqa: E402
from records import IMPACT_CURVE, publish_one  # noqa: E402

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
    ap = argparse.ArgumentParser(description="Impact curve for one instrument")
    ap.add_argument("--instrument", default="XAUUSD")
    ap.add_argument("--fixture", type=Path, required=True)
    ap.add_argument("--buckets", default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    entry = broker_entry(args.instrument)
    bars = bars_from_fixture(args.fixture, args.instrument, entry["broker_symbol"])

    spec = ImpactSpec() if args.buckets is None else ImpactSpec(
        buckets=tuple(float(b) for b in args.buckets.split(","))
    )
    report = run(bars, args.instrument, spec)

    out_root = args.out or APEX / "02_microstructure" / "08_market_impact" / "curves"
    target = out_root / f"{args.instrument.upper()}.json"
    publish_one(report, IMPACT_CURVE, target)

    printable = dict(report)
    printable["output"] = str(target)
    printable["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    print(json.dumps(printable, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
