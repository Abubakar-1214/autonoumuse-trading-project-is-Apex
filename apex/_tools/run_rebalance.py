"""Entry point: month-end rebalancing pressure.

Run from the apex/ workspace root:

    python _tools/run_rebalance.py --date 2026-12-19

Sawal ek hi hai: month ke dauran equity kahan gayi, aur month-end window mein EURUSD
kya kiya. Flow nazar nahi aata — price ka jawab nazar aata hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import REBALANCE_STATE, publish_one  # noqa: E402
from risk_appetite import parse_fred  # noqa: E402
from rebalance import RebalanceSpec, rebalance_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"


def bars(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Month-end rebalancing pressure")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    equity = parse_fred(json.loads((FIXTURES / "fred_sp500.json").read_text(encoding="utf-8")))
    spec = RebalanceSpec()
    state = rebalance_state("EURUSD", bars("mt5_eurusd_d1_long"), equity, args.date, spec)
    out = APEX / "05_positioning" / "05_month_end_rebalance" / "rebalance" / f"{args.date}.json"
    publish_one(state, REBALANCE_STATE, out)

    if not state["available"]:
        print(f"  unavailable: {state['reason']}")
        return 0

    print(
        f"  {state['pair']} as of {state['as_of']} | {state['months']} months {state['period']} | "
        f"tail {state['tail_days']} days"
    )
    print(
        f"  beta {state['beta']} | halves {state['halves_beta']} | "
        f"mean equity {state['mean_equity_return']:+.2f}% -> tail FX {state['mean_tail_return']:+.3f}% "
        f"| effect {state['effect_bp']:.2f}bp"
    )
    print(f"  verdict {state['label']}: {state['why']}")
    for row in state["recent"]:
        print(f"    {row['month']} equity {row['equity']:+.2f}% -> tail EURUSD {row['fx_tail']:+.3f}%")
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
