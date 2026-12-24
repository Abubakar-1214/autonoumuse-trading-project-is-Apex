"""Entry point: realized vol, regime aur jump risk per instrument.

Run from the apex/ workspace root:

    python _tools/run_vol.py --date 2026-12-19

EURUSD aur XAUUSD ke daily bars par. VIX sirf reference ke tor par jata hai — FX
implied vol ka source nahi hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import VOL_STATE, publish_one  # noqa: E402
from risk_appetite import parse_fred  # noqa: E402
from volatility import VolSpec, vol_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
INSTRUMENTS = {
    "EURUSD": "mt5_eurusd_d1_long",
    "XAUUSD": "mt5_xauusd_d1",
}


def bars(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Realized volatility and jump risk")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    vix_rows = parse_fred(json.loads((FIXTURES / "fred_vix.json").read_text(encoding="utf-8")))
    reference = {
        "name": "VIX",
        "value": vix_rows[-1][1] if vix_rows else None,
        "period": vix_rows[-1][0] if vix_rows else None,
    }

    spec = VolSpec()
    for instrument, fixture in INSTRUMENTS.items():
        state = vol_state(instrument, bars(fixture), args.date, implied_reference=reference, spec=spec)
        out = APEX / "04_rates" / "06_volatility" / "vol" / instrument / f"{args.date}.json"
        publish_one(state, VOL_STATE, out)

        if not state["available"]:
            print(f"  {instrument}: unavailable — {state['reason']}")
            continue
        realized = state["realized"]
        jumps = state["jumps"]
        print(
            f"  {instrument}: vol {realized['short']}% ({realized['short_window']}d) vs "
            f"{realized['long']}% ({realized['long_window']}d) | {state['regime']} "
            f"p{realized['history_percentile']:.2f} | {state['expansion']['label']} "
            f"x{state['expansion']['ratio']}"
        )
        print(
            f"        jumps {jumps['count']} ({jumps['per_year']}/yr, z>{jumps['threshold_z']}) "
            f"carrying {jumps['share_of_variance']:.1%} of variance"
        )
        if jumps["biggest"]:
            top = jumps["biggest"][0]
            print(f"        biggest {top['date']} {top['return_pct']:+.2f}% (z {top['z']})")
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
