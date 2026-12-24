"""Entry point: corporate hedging windows.

Run from the apex/ workspace root:

    python _tools/run_hedging.py --date 2026-12-20

Euro-area goods & services balance ka monthly seasonal profile. Capture purani hai to
verdict `stale_input` — chhupata nahi.
"""

import argparse
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from hedging import HedgingSpec, hedging_state, parse_bop  # noqa: E402
from records import HEDGING_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Corporate hedging windows")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    rows = parse_bop((FIXTURES / "ecb_bop_gs.csv").read_text(encoding="utf-8"))
    state = hedging_state(args.date, rows, HedgingSpec())
    out = APEX / "05_positioning" / "03_corporate_hedging" / "hedging" / "EUR" / f"{args.date}.json"
    publish_one(state, HEDGING_STATE, out)

    if not state["available"]:
        print(f"  unavailable: {state['reason']}")
        return 0

    print(
        f"  EUR as of {state['as_of']} | {state['observations']} months "
        f"{state['source_period']} | stale {state['staleness_days']}d -> {state['verdict']}"
    )
    for row in sorted(state["profile"], key=lambda item: abs(item["mean_eur_mn"]), reverse=True)[:4]:
        print(
            f"    month {row['month']:02d}: mean {row['mean_eur_mn']:+12,.1f} EUR mn "
            f"(n {row['observations']}, sd {row['stdev_eur_mn']})"
        )
    print(f"  windows: {[row['month'] for row in state['windows']]}")
    print(f"  biggest/smallest ratio: {state['spread']['ratio']}")
    print(f"  direction: {state['direction']['confidence']} confidence — {state['direction']['why_low']}")
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
