"""Entry point: the liquidity map for the instruments we trade.

Run from the apex/ workspace root:

    python _tools/run_topology.py --instruments XAUUSD,EURUSD --date 2026-12-18

Writes map/<date>.json. An edge is `observed` only when data from that venue for
that instrument has actually landed; everything else is `assumed`.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import TOPOLOGY_MAP, publish_one  # noqa: E402
from topology import build, load_sources, load_venues, observed_sources  # noqa: E402

VENUES = APEX / "02_microstructure" / "03_liquidity_topology" / "venues"
SOURCES = APEX / "00_acquisition" / "01_source_registry" / "sources"
OBJECTS = APEX / "00_acquisition" / "04_raw_landing" / "objects"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Liquidity topology map")
    ap.add_argument("--instruments", default="XAUUSD,EURUSD")
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--max-age-days", type=int, default=30)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    instruments = [i.strip().upper() for i in args.instruments.split(",") if i.strip()]
    report = build(
        load_sources(SOURCES),
        load_venues(VENUES),
        instruments,
        observed_sources(OBJECTS),
        args.date,
        args.max_age_days,
    )

    out_root = args.out or APEX / "02_microstructure" / "03_liquidity_topology" / "map"
    target = publish_one(report, TOPOLOGY_MAP, out_root / f"{args.date}.json")

    print(f"{report['headline']}")
    for instrument, row in report["instruments"].items():
        print(
            f"  {instrument}: {row['verdict']} "
            f"(tradable {row['tradable_venues']}, reference {row['reference_only']})"
        )
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
