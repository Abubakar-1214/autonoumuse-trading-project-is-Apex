"""Entry point: lead-lag between the venues we can actually see.

Run from the apex/ workspace root:

    python _tools/run_discovery.py --date 2026-12-18

Builds every pair it can from local evidence — today that is the broker's EURUSD
daily close against the ECB reference fixing — and reports either a lead-lag or the
reason it cannot give one.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from mt5_connector import Mt5Connector  # noqa: E402
from records import LEADLAG_MAP, publish_one  # noqa: E402
from discovery import DiscoverySpec, run  # noqa: E402
from topology import coverage, load_venues, observed_sources, NO_TRADABLE_VENUE  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
VENUES = APEX / "02_microstructure" / "03_liquidity_topology" / "venues"
OBJECTS = APEX / "00_acquisition" / "04_raw_landing" / "objects"


def broker_daily(fixture, instrument="EURUSD", symbol="EURUSDm"):
    raw = Path(fixture).read_bytes()
    bars = Mt5Connector(instrument, broker_symbol=symbol, fixture=raw).parse(raw)["bars"]
    return {bar["time"][:10]: float(bar["close"]) for bar in bars}


def ecb_daily(fixture):
    series = {}
    with Path(fixture).open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            value, day = row.get("OBS_VALUE"), row.get("TIME_PERIOD")
            if value and day:
                series[day] = float(value)
    return series


def aligned(a, b):
    days = sorted(set(a) & set(b))
    return days, [a[d] for d in days], [b[d] for d in days]


def tradable_venue_count(instrument):
    table = coverage(load_venues(VENUES), [instrument], observed_sources(OBJECTS))
    row = table[instrument.upper()]
    return 0 if row["verdict"] == NO_TRADABLE_VENUE else row["tradable_venues"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lead-lag between available venues")
    ap.add_argument("--date", default="2026-12-18")
    ap.add_argument("--instrument", default="EURUSD")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    broker = broker_daily(FIXTURES / "mt5_eurusd_d1.json")
    fixing = ecb_daily(FIXTURES / "ecb_eurusd.csv")
    days, a_values, b_values = aligned(broker, fixing)

    pair = {
        "pair": f"broker_vs_ecb_fixing::{args.instrument}",
        "instrument": args.instrument.upper(),
        "a": "exness_daily_close",
        "b": "ecb_reference_fixing",
        "resolution": "daily",
        "tradable_venues": tradable_venue_count(args.instrument),
        "dates": days,
        "a_values": a_values,
        "b_values": b_values,
    }

    report = run([pair], DiscoverySpec())
    report["as_of"] = args.date
    report["evidence"] = {
        "broker_dates": len(broker),
        "fixing_dates": len(fixing),
        "overlapping_dates": len(days),
        "first": days[0] if days else None,
        "last": days[-1] if days else None,
    }

    out_root = args.out or APEX / "02_microstructure" / "07_price_discovery" / "leadlag"
    target = publish_one(report, LEADLAG_MAP, out_root / f"{args.date}.json")

    print(report["headline"])
    for result in report["pairs"]:
        print(f"  {result['pair']}: {result['verdict']} blockers={result['blockers']}")
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
