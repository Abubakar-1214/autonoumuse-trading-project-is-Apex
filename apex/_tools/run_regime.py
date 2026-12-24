"""Entry point: market regime per pair.

Run from the apex/ workspace root:

    python _tools/run_regime.py --date 2026-12-20

Trend/range efficiency ratio + vol percentile, sirf online features se.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from market_regime import RegimeSpec, market_regime_state  # noqa: E402
from records import REGIME_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Market regime")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = RegimeSpec()
    for pair, fixture in PAIRS.items():
        state = market_regime_state(pair, bars(fixture), args.date, spec)
        out = APEX / "06_forecasting" / "02_market_regime" / "regime" / pair / f"{args.date}.json"
        publish_one(state, REGIME_STATE, out)

        if not state["available"]:
            print(f"  {pair}: unavailable — {state['reason']}")
            continue
        features = state["features"]
        transitions = state["transitions"]
        print(
            f"  {pair}: {state['regime']} | ER {features['efficiency_ratio']} | "
            f"vol {features['vol_ann_pct']}% | last change {transitions['last_change_bars_ago']} bars ago"
        )
        print(
            f"        transitions {transitions['count']}/{transitions['bars']} bars "
            f"(flip rate {transitions['flip_rate']}) | spells {transitions['spells']} | "
            f"alert {transitions['transition_alert']}"
        )
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
