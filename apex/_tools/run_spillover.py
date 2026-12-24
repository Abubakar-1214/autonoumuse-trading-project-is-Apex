"""Entry point: contagion aur spillover table.

Run from the apex/ workspace root:

    python _tools/run_spillover.py --date 2026-12-19

Nodes: EURUSD, gold, S&P 500, VIX, broad dollar, US 10y. Sab monthly hain, is liye
transmission monthly hai — path-level contagion nahi.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import SPILLOVER_STATE, publish_one  # noqa: E402
from risk_appetite import monthly_from_bars, parse_fred  # noqa: E402
from spillover import SpilloverSpec, spillover_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"


def fred(name):
    return parse_fred(json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8")))


def bars(name):
    document = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return monthly_from_bars(document.get("bars", []))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Contagion and spillover")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    series = {
        "EURUSD": bars("mt5_eurusd_d1_long"),
        "GOLD": bars("mt5_xauusd_d1"),
        "SPX": fred("sp500"),
        "VIX": fred("vix"),
        "DXY": fred("dxy"),
        "UST10Y": fred("dgs10_monthly"),
    }

    state = spillover_state(args.date, series, SpilloverSpec())
    out = APEX / "05_positioning" / "09_contagion_spillover" / "spillover" / f"{args.date}.json"
    publish_one(state, SPILLOVER_STATE, out)

    if not state["available"]:
        print(f"  unavailable: {state['reason']}")
        return 0

    print(f"  as of {state['as_of']} | {state['observations']} months {state['period']}")
    print(f"  nodes: {', '.join(state['nodes'])}")
    for row in state["strong_links"]:
        overlap = " [definitional]" if row.get("definitional_overlap") else ""
        print(
            f"    {row['source']:7s} -> {row['target']:7s} shock_beta {row['shock_beta']:+.2f} "
            f"amp {row['amplification']} -> {row['label']}{overlap}"
        )
    print(f"  transmitters (sum |shock beta|): {state['transmitters'][:4]}")
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
