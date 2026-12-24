"""Entry point: poll one FRED series into raw landing.

Run from the apex/ workspace root:

    python _tools/run_fred.py --series DGS10 --fixture tests/fixtures/fred_dgs10.json
    FRED_API_KEY=... python _tools/run_fred.py --series DGS10 --cycles 3 --interval 60

A fixture run needs no key and no network. The fixture is the exact bytes a real
response would carry, so the whole pipeline below the HTTP call is real.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

from base import FileStateStore
from fred import FredConnector
from landing import RawLanding
from poller import run_poll, summarise


def main(argv=None):
    ap = argparse.ArgumentParser(description="Poll a FRED series into raw landing")
    ap.add_argument("--series", default="DGS10")
    ap.add_argument("--fixture", type=Path, help="path to saved FRED JSON response")
    ap.add_argument("--cycles", type=int, default=1)
    ap.add_argument("--interval", type=float, default=0.0)
    ap.add_argument("--landing-root", type=Path, default=None)
    ap.add_argument("--state-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    landing_root = args.landing_root or APEX / "00_acquisition" / "04_raw_landing"
    state_dir = args.state_dir or APEX / "00_acquisition" / "03_api_polling" / "state"

    fixture = None
    if args.fixture:
        fixture = args.fixture.read_bytes()

    connector = FredConnector(series_id=args.series, fixture=fixture)
    landing = RawLanding(landing_root)
    state = FileStateStore(state_dir / f"fred_{args.series}.json")

    reports = run_poll(
        connector, landing, state, cycles=args.cycles, interval_seconds=args.interval
    )

    summary = summarise(reports)
    print(json.dumps({"summary": summary, "runs": reports}, indent=2, default=str))
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
