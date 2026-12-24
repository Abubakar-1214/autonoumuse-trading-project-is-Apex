"""Entry point: multi-timeframe state per pair.

Run from the apex/ workspace root:

    python _tools/run_timeframe.py --date 2026-12-20

Har horizon ka apna state aur unke darmiyan conflicts. Koi merged "overall trend" nahi.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from multi_timeframe import MTFSpec, multi_timeframe_state  # noqa: E402
from records import TIMEFRAME_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {
    "EURUSD": ("mt5_eurusd_d1_long", "mt5_eurusd_m1_long"),
    "XAUUSD": ("mt5_xauusd_d1", None),
}


def bars(fixture):
    if not fixture:
        return []
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Multi-timeframe market state")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = MTFSpec()
    for pair, (daily, intraday) in PAIRS.items():
        state = multi_timeframe_state(pair, bars(daily), args.date, spec, bars(intraday) or None)
        out = APEX / "06_forecasting" / "01_multi_timeframe" / "state" / pair / f"{args.date}.json"
        publish_one(state, TIMEFRAME_STATE, out)

        if not state["available"]:
            print(f"  {pair}: unavailable — {state['reason']}")
            continue
        print(f"  {pair}: {state['observations']} daily bars {state['period']}")
        for name, horizon in state["horizons"].items():
            if not horizon.get("available"):
                print(f"    {name:4s} unavailable: {horizon['reason']}")
                continue
            print(
                f"    {name:4s} {horizon['label']:5s} ret {horizon['return_pct']:+7.2f}% "
                f"vol {horizon['vol_ann_pct']:6.2f}% z {horizon['z']:+6.2f} | {horizon['period'][0]} -> {horizon['period'][1]}"
            )
        if state["conflicts"]:
            for clash in state["conflicts"]:
                print(f"    conflict {clash['between']}: {clash['labels']}")
        session = state["intraday"]
        if session.get("available"):
            print(f"    intraday {session['change_pct']:+.3f}% over {session['bars']} bars (thin {session['thin_evidence']})")
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
