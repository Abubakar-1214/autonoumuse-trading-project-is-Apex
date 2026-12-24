"""Entry point: seasonality report for EURUSD aur gold.

Run from the apex/ workspace root:

    python _tools/run_seasonality.py --date 2026-12-19

Har bucket ka mean, z, p aur dono halves ka number — aur verdict jo teen filters
(multiple-testing, walk-forward, cost) ke baad aata hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import SEASONAL_STATE, publish_one  # noqa: E402
from seasonality import SeasonalitySpec, seasonality_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
INSTRUMENTS = {
    "EURUSD": "mt5_eurusd_d1_long",
    "XAUUSD": "mt5_xauusd_d1",
}


def bars(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Seasonality report")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    spec = SeasonalitySpec()
    for instrument, fixture in INSTRUMENTS.items():
        state = seasonality_state(instrument, bars(fixture), args.date, spec)
        out = APEX / "05_positioning" / "06_seasonality" / "seasonal" / instrument / f"{args.date}.json"
        publish_one(state, SEASONAL_STATE, out)

        if not state["available"]:
            print(f"  {instrument}: unavailable — {state['reason']}")
            continue
        print(
            f"  {instrument}: {state['observations']} days {state['period']} | "
            f"{state['tests']} tests | threshold p < {state['corrected_threshold']:.5f} | cost {state['cost_bp']}bp"
        )
        for row in state["patterns"]:
            if row["verdict"] != "insignificant":
                print(
                    f"    {row['family']:10s} {row['bucket']:12s} {row['mean_bp']:+.3f}bp "
                    f"n{row['observations']:>4} p{row['p']:.4f} "
                    f"halves {row['first_half_bp']}/{row['second_half_bp']} -> {row['verdict']}"
                )
        print(f"    edges: {state['edges_found'] or 'none'}")
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
