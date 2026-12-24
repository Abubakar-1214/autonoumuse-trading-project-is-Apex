"""Entry point: fixing window ka risk profile.

Run from the apex/ workspace root:

    python _tools/run_fixing.py --date 2026-12-20

M1 bars se har ghante ka variance share, aur fix windows (WM London 16:00 UTC, ECB
12:00 UTC) ka concentration + spread. Direction jaan bujh kar `null`.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from fixing_window import FixSpec, fixing_state  # noqa: E402
from records import FIXING_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fixing window profile")
    ap.add_argument("--date", default="2026-12-20")
    ap.add_argument("--pair", default="EURUSD")
    ap.add_argument("--fixture", default="mt5_eurusd_m1_long")
    args = ap.parse_args(argv)

    bars = json.loads((FIXTURES / f"{args.fixture}.json").read_text(encoding="utf-8")).get("bars", [])
    state = fixing_state(args.pair, bars, args.date, FixSpec())
    out = APEX / "05_positioning" / "04_fixing_window" / "fixing" / args.pair / f"{args.date}.json"
    publish_one(state, FIXING_STATE, out)

    if not state["available"]:
        print(f"  unavailable: {state['reason']}")
        return 0

    print(
        f"  {state['pair']} as of {state['as_of']} | {state['observations']} minute bars "
        f"over {state['days']} days {state['period']}"
    )
    for name, window in state["windows"].items():
        print(
            f"    {name:10s} {window['window']} | var share {window['variance_share']:.3f} "
            f"vs time {window['time_share']:.3f} -> concentration {window['concentration']} "
            f"| spread {window['mean_spread_points']}pt ({window['mean_spread_bp']}bp) "
            f"| {window['label']}"
        )
    busiest = sorted(state["hourly"], key=lambda row: row["variance_share"] or 0, reverse=True)[:3]
    print("    busiest hours: " + ", ".join(
        f"{row['hour_utc']:02d}:00 ({row['variance_share']:.3f})" for row in busiest
    ))
    print(f"    direction: {state['direction']['reason']}")
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
