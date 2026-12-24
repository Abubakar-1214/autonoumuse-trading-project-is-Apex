"""Entry point: crowding state per pair.

Run from the apex/ workspace root:

    python _tools/run_crowding.py --date 2026-12-19

Positioning state (COT) + realized vol + price response. Score vulnerability hai,
timing nahi — record yeh farq khud likhta hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "01_public_positioning"))

from records import CROWDING_STATE, publish_one  # noqa: E402
from crowding import CrowdingSpec, crowding_state  # noqa: E402
from public_positioning import PositioningSpec, positioning_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {
    "EURUSD": ("EUR_FX", "cftc_cot_eurfx_history", "mt5_eurusd_d1_long"),
    "XAUUSD": ("GOLD", "cftc_cot_gold_history", "mt5_xauusd_d1"),
}


def load_records(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document["observations"] if isinstance(document, dict) else document


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Crowding state")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    spec = CrowdingSpec()
    for pair, (contract, cot_fixture, bar_fixture) in PAIRS.items():
        positioning = positioning_state(
            contract, load_records(cot_fixture), args.date, PositioningSpec()
        )
        state = crowding_state(pair, positioning, bars(bar_fixture), args.date, spec)
        out = APEX / "05_positioning" / "10_crowding" / "crowding" / pair / f"{args.date}.json"
        publish_one(state, CROWDING_STATE, out)

        if not state["available"]:
            print(f"  {pair}: unavailable — {state['reason']}")
            continue
        positioning_row = state["positioning"]
        print(
            f"  {pair}: score {state['score']:.2f} -> {state['label']} | "
            f"driver {positioning_row['driver_category']} p{positioning_row['percentile']:.2f} "
            f"({positioning_row['net_side']}, {positioning_row['net']:+d}) | "
            f"price {state['price']['change_pct']:+.2f}% ({state['price']['window_weeks']}w) | "
            f"vol p{state['volatility']['history_percentile']:.2f}"
        )
        print(
            f"        parts {state['vulnerability']['parts']} | trapped {state['price']['trapped']} | "
            f"squeeze {state['scenarios']['squeeze_side']}"
        )
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
