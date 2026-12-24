"""Entry point: dollar cycle aur funding spread state.

Run from the apex/ workspace root:

    python _tools/run_funding.py --date 2026-12-19

SOFR vs EFFR spread, uska apna percentile, aur broad dollar ka regime. Basis aur
reserves capture nahi hue — record wohi likhta hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import FUNDING_STATE, publish_one  # noqa: E402
from risk_appetite import parse_fred  # noqa: E402
from dollar_funding import FundingSpec, funding_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"


def fred(name):
    return parse_fred(json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8")))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Dollar and funding state")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    state = funding_state(
        args.date, fred("sofr"), fred("fedfunds"), fred("dxy"), FundingSpec()
    )
    out = APEX / "04_rates" / "08_dollar_funding" / "funding" / f"{args.date}.json"
    publish_one(state, FUNDING_STATE, out)

    if not state["available"]:
        print(f"  unavailable: {state['reason']}")
        return 0

    policy = state["policy_rate"]
    market = state["market_rate"]
    spread = state["spread"]
    dollar = state["dollar"]
    print(
        f"  as of {state['as_of']} | policy {policy['value']}% ({policy['change_bp']:+.1f}bp 3m) | "
        f"SOFR {market['value']}%"
    )
    print(
        f"  spread {spread['value_bp']:+.2f}bp | p{spread['percentile']:.2f} "
        f"of {spread['history_months']} months | {spread['regime']} "
        f"(episodes {state['episodes']['count']}, threshold {state['episodes']['threshold_bp']:+.2f}bp)"
    )
    print(
        f"  dollar {dollar['level']} ({dollar['regime']}, 3m {dollar['change_3m_pct']:+.2f}%)"
    )
    print(f"  cycle: {state['cycle']['label']} — {state['cycle']['why']}")
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
