"""Entry point: risk appetite aur safe-haven ranking.

Run from the apex/ workspace root:

    python _tools/run_risk.py --date 2026-12-19

FRED se VIX, credit spread, S&P 500 aur broad dollar; gold MT5 ke XAUUSD D1 bars se
(month-end closes par resample). Gold sirf ek broker ka hai, aur woh record mein likha
jata hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import RISK_STATE, publish_one  # noqa: E402
from risk_appetite import (  # noqa: E402
    RiskSpec,
    monthly_from_bars,
    parse_fred,
    risk_state,
)

FIXTURES = APEX / "tests" / "fixtures"


def fred(name):
    return parse_fred(json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8")))


def gold():
    document = json.loads((FIXTURES / "mt5_xauusd_d1.json").read_text(encoding="utf-8"))
    return monthly_from_bars(document.get("bars", []))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Risk appetite and haven ranking")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    spec = RiskSpec()
    state = risk_state(
        args.date,
        fred("vix"),
        fred("credit"),
        fred("sp500"),
        fred("dxy"),
        gold(),
        spec,
    )

    out = APEX / "04_rates" / "09_risk_appetite" / "risk" / f"{args.date}.json"
    publish_one(state, RISK_STATE, out)

    print(f"  as of {state['as_of']} | VIX {state['vix']}")
    print(f"  appetite {state['appetite']['label']} (agreement {state['appetite']['agreement']})")
    for component in state["components"]:
        print(f"    {component['name']:18s} {component['value']:>10} {component['regime']:>10s} -> {component['stance']}")

    haven = state["haven"]
    if not haven["ranked"]:
        print(f"  haven ranking WITHHELD: {haven['reason']}")
    else:
        print(f"  haven ranking ({haven['episodes']} episodes, {haven['months_compared']} months compared)")
        for row in haven["ranking"]:
            print(
                f"    {row['asset']:8s} score {row['score']:+.2f} "
                f"(stress {row['mean_stress']:+.2f} vs calm {row['mean_calm']:+.2f}) "
                f"hit {row['episode_hit_rate']:.2f} -> {row['label']}"
            )
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
