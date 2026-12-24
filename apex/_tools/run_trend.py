"""Entry point: trend, momentum aur reversal hypotheses per pair.

Run from the apex/ workspace root:

    python _tools/run_trend.py --date 2026-12-20

Teen alag hypotheses, har ek ka regime-conditioned evidence aur invalidation level.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import TREND_STATE, publish_one  # noqa: E402
from trend_momentum import TrendSpec, trend_momentum_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}
CROWDING = APEX / "05_positioning" / "10_crowding" / "crowding"


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def crowding_state(pair, as_of):
    folder = CROWDING / pair
    if not folder.exists():
        return None
    candidates = sorted(
        path for path in folder.glob("*.json") if path.stem <= as_of
    )
    if not candidates:
        return None
    return json.loads(candidates[-1].read_text(encoding="utf-8"))


def describe(pair, state):
    if not state["available"]:
        print(f"  {pair}: unavailable — {state['reason']}")
        return
    print(
        f"  {pair}: regime {state['regime']} | cost {state['cost_bps_round_trip']} bps round trip | "
        f"{state['observations']} bars {state['period'][0]} -> {state['period'][1]}"
    )
    for key, hypothesis in state["hypotheses"].items():
        invalidation = hypothesis["invalidation"]
        if hypothesis["state"] == "active":
            level = f"{invalidation['price']} ({invalidation['distance_atr']} ATR)"
        else:
            level = f"inactive — {invalidation['reason']}"
        print(f"    {key:22s} {hypothesis['direction']:5s} | invalidate {level}")
        for name, horizon in hypothesis["horizons"].items():
            evidence = horizon["this_regime"]
            if evidence.get("available"):
                print(
                    f"        {name:3s} this regime: n={evidence['n']} net hit {evidence['hit_rate_net']:.3f} "
                    f"vs base {evidence['baseline_up_rate']:.3f} | edge {evidence['edge_net']:+.3f} | "
                    f"mean net {evidence['mean_net_pct']:+.3f}%"
                )
            else:
                print(f"        {name:3s} this regime: unavailable — {evidence.get('reason')}")
    context = state["context"]
    if context.get("available"):
        print(
            f"    crowding: {context['label']} ({context['score']}) as of {context['as_of']} — "
            f"squeeze side {context['squeeze_side']} (context, not trigger)"
        )
    else:
        print(f"    crowding: unavailable — {context.get('reason')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trend, momentum and reversal hypotheses")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = TrendSpec()
    for pair, fixture in PAIRS.items():
        state = trend_momentum_state(
            pair, bars(fixture), args.date, spec, crowding=crowding_state(pair, args.date)
        )
        out = APEX / "06_forecasting" / "04_trend_momentum" / "trend" / pair / f"{args.date}.json"
        publish_one(state, TREND_STATE, out)
        describe(pair, state)
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
