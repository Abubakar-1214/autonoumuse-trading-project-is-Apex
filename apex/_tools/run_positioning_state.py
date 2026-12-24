"""Entry point: public positioning state from the CFTC COT captures.

Run from the apex/ workspace root:

    python _tools/run_positioning_state.py --date 2026-12-19

Report date ek Tuesday hai; release uske 3 din baad. Lag record ke andar aata hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import POSITIONING_STATE, publish_one  # noqa: E402
from public_positioning import PositioningSpec, positioning_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
CONTRACTS = {
    "EUR_FX": "cftc_cot_eurfx_history",
    "GOLD": "cftc_cot_gold_history",
}


def load_records(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document["observations"] if isinstance(document, dict) else document


def main(argv=None):
    ap = argparse.ArgumentParser(description="Public positioning state")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    spec = PositioningSpec()
    for contract, fixture in CONTRACTS.items():
        state = positioning_state(contract, load_records(fixture), args.date, spec)
        out = APEX / "05_positioning" / "01_public_positioning" / "positioning" / contract / f"{args.date}.json"
        publish_one(state, POSITIONING_STATE, out)

        if not state["available"]:
            print(f"  {contract}: unavailable — {state['reason']}")
            continue
        print(
            f"  {contract}: report {state['report_date']} ({state['report_format']}, "
            f"lag {state['lag_days']}d, {state['history_weeks']}w, OI {state['open_interest']})"
        )
        for row in state["categories"]:
            print(
                f"    {row['category']:16s} net {row['net']:>8} "
                f"({row['net_pct_of_open_interest']:+.2f}% OI) p{row['percentile']:.2f} "
                f"4w {row['change_weeks'] if row['change_weeks'] is None else format(row['change_weeks'], '+d'):>7} "
                f"-> {row['crowding']}"
            )
        print(f"    crowded: {state['crowded_categories'] or 'none'}")
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
