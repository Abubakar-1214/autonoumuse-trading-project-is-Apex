"""Entry point: EURUSD ka cross-asset dependency state.

Run from the apex/ workspace root:

    python _tools/run_cross_asset.py --date 2026-12-19

Drivers: equities (S&P 500), credit spread, broad dollar, gold, aur US 10y.
Risk-off mahine VIX ke top quantile se aate hain — 09_risk_appetite ka wohi rule.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import CROSSASSET_STATE, publish_one  # noqa: E402
from risk_appetite import RiskSpec, monthly_from_bars, parse_fred, stress_months  # noqa: E402
from cross_asset import CrossAssetSpec, dependency  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIR = "EURUSD"


def fred(name):
    return parse_fred(json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8")))


def bars(name):
    document = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return monthly_from_bars(document.get("bars", []))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Cross-asset dependency state")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    vix = fred("vix")
    _, episodes = stress_months(vix, RiskSpec())
    stress = [month for episode in episodes for month in episode]

    fx = bars("mt5_eurusd_d1_long")
    drivers = {
        "equity": fred("sp500"),
        "credit": fred("credit"),
        "dollar": fred("dxy"),
        "gold": bars("mt5_xauusd_d1"),
        "us_10y": fred("dgs10_monthly"),
    }

    state = dependency(
        PAIR, fx, drivers, CrossAssetSpec(), stress_months=stress, as_of=args.date
    )

    out = APEX / "04_rates" / "07_cross_asset" / "dependency" / PAIR / f"{args.date}.json"
    publish_one(state, CROSSASSET_STATE, out)

    print(f"  {state['pair']} as of {state['as_of']} | {state['observations']} months {state['period']}")
    for row in state["drivers"]:
        if not row.get("available"):
            print(f"    {row['driver']:8s} unavailable: {row['reason']}")
            continue
        stability = row["stability"]
        print(
            f"    {row['driver']:8s} r {row['correlation']:+.3f} beta {row['beta']:+.3f} "
            f"| rolling +{stability['share_positive']:.2f}/-{stability['share_negative']:.2f} "
            f"flips {stability['flips']} | {row['label']}"
        )
    print(f"  usable drivers: {state['usable_drivers'] or 'none'}")
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
