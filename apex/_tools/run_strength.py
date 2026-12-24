"""Entry point: relative currency strength vector (EUR, USD) + coverage + guard.

Run from the apex/ workspace root:

    python _tools/run_strength.py --date 2026-12-20

Strength vector jitne pairs capture hue hain un par banta hai; coverage khud batati hai
kaunse pairs maujood nahi aur kyun gold/broad-dollar vector mein nahi aate.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import STRENGTH_STATE, publish_one  # noqa: E402
from currency_strength import StrengthSpec, currency_strength_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long"}
RISK = APEX / "04_rates" / "09_risk_appetite" / "risk"

EXCLUDED = [
    {
        "name": "XAUUSD",
        "kind": "metal",
        "reason": "gold currency nahi — metal pair strength vector mein nahi jata",
    },
    {
        "name": "DTWEXBGS",
        "kind": "basket_index",
        "reason": "FRED broad trade-weighted dollar index (monthly); ek basket hai, currency pair nahi — EURUSD ke saath milane se weights double count hote hain",
    },
]


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def risk_state(as_of):
    if not RISK.exists():
        return None
    candidates = sorted(path for path in RISK.glob("*.json") if path.stem <= as_of)
    if not candidates:
        return None
    return json.loads(candidates[-1].read_text(encoding="utf-8"))


def describe(state):
    if not state["available"]:
        print(f"  unavailable — {state['reason']}")
        return
    coverage = state["coverage"]
    print(
        f"  as of {state['as_of']} | data through {state['data_through']} | "
        f"{state['observations']} bars {state['period'][0]} -> {state['period'][1]}"
    )
    print(
        f"  currencies {', '.join(state['currencies'])} | pairs {', '.join(coverage['pairs_available'])} | "
        f"cross_section {coverage['cross_section']} | missing {coverage['pairs_missing_count']}/{coverage['universe_pairs']} pairs"
    )
    for horizon, data in state["horizons"].items():
        ranking = " > ".join(data["ranking"])
        vector = "  ".join(
            f"{currency} {item['strength_pct']:+.3f}% (#{item['rank']})"
            for currency, item in data["vector"].items()
        )
        stability = data["stability"]
        stable = (
            f"same order {stability['same_order_share']:.2f}, flips {stability['flips']}/{stability['window']}"
            if stability.get("available")
            else f"unavailable — {stability.get('reason')}"
        )
        print(f"    {horizon:3s} ({data['days']:2d}d) {vector} | rank {ranking} | spread {data['dispersion_pct']:.3f}% | residual {data['residual_pct']:.4f}")
        print(f"        stability: {stable}")
    guard = state["guard"]
    print(
        f"  guard: rank {guard['independent_rank']} | redundant {guard['redundant_pairs']} | "
        f"duplicates {len(guard['duplicates'])} | exposure "
        + ", ".join(
            f"{currency} deg {row['degree']} total {row['total_weight']}"
            for currency, row in guard["exposure"].items()
        )
    )
    for item in state.get("excluded", []):
        print(f"  excluded: {item['name']} ({item['kind']}) — {item['reason']}")
    context = state.get("context", {})
    if context.get("available"):
        print(f"  context: risk appetite {context['appetite']} (agreement {context['agreement']}) as of {context['as_of']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Relative currency strength vector")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = StrengthSpec()
    pair_bars = {pair: bars(fixture) for pair, fixture in PAIRS.items()}
    state = currency_strength_state(
        pair_bars, args.date, spec, excluded=EXCLUDED, risk=risk_state(args.date)
    )
    out = APEX / "06_forecasting" / "06_currency_strength" / "strength" / f"{args.date}.json"
    publish_one(state, STRENGTH_STATE, out)
    describe(state)
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
