"""Entry point: carry premium aur crash risk per pair.

Run from the apex/ workspace root:

    python _tools/run_carry_premium.py --date 2026-12-20

04_rates ke carry/forward aur volatility records + daily bars se carry state
(`06_forecasting/05_carry_premium/carry/<pair>/<date>.json`).
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import CARRY_PREMIUM_STATE, publish_one  # noqa: E402
from carry_premium import CarryPremiumSpec, carry_premium_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
FORWARD = APEX / "04_rates" / "03_fx_forward" / "forward"
VOL = APEX / "04_rates" / "06_volatility" / "vol"
OUT = APEX / "06_forecasting" / "05_carry_premium" / "carry"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}


def latest_record(root, pair, as_of):
    folder = root / pair
    if not folder.exists():
        return None
    candidates = sorted(path for path in folder.glob("*.json") if path.stem <= as_of)
    if not candidates:
        return None
    return json.loads(candidates[-1].read_text(encoding="utf-8"))


def _pct(value):
    return "unavailable" if value is None else f"{value:+.2f}%"


def _pct_year(value):
    return "unavailable" if value is None else f"{value:+.2f}%/yr"


def describe(state):
    if not state["available"]:
        print(f"  {state['pair']}: unavailable — {state['reason']}")
        return
    carry = state["carry"]
    net = state["net_carry"]
    cost = state["cost"]
    perf = state["performance"]
    crash = state["crash_risk"]
    print(
        f"  {state['pair']}: carry side {carry['side']} ({carry['basis']}) | "
        f"broker {_pct_year(net['broker_pct_per_year'])} vs rate diff {_pct_year(net['rate_differential_pct_per_year'])} | "
        f"verdict {state['verdict']['label']}"
    )
    print(
        f"        window {perf['window'][0]} -> {perf['window'][1]} | "
        f"price {perf['price_total_pct']:+.2f}% broker {perf['broker_total_pct']:+.2f}% "
        f"rate {_pct(perf['rate_total_pct'])} | hit {perf['hit_rate']:.3f} "
        f"skew {perf['skew']} | max DD {perf['max_drawdown_pct']:.2f}%"
    )
    worst = perf["worst_day"]
    print(
        f"        worst day {worst['date']} {worst['return_pct']:+.2f}% "
        f"(z {worst['z_local']}, jump {worst['is_jump']}) | "
        f"worst 5d {perf['worst_5day']['end_date']} {perf['worst_5day']['return_pct']:+.2f}% | "
        f"crash {crash['label']}"
    )
    jumps = crash["jumps"]
    print(
        f"        jumps {jumps['total']} total (vol rule) — {jumps['against_carry']} against carry, "
        f"{jumps['with_carry']} with carry | matches vol record: {jumps['matches_vol_record_count']}"
    )
    print(
        f"        cost {cost['round_trip_bps_median']} bps round trip | breakeven nights: "
        f"broker {cost['breakeven_nights_broker']} rate {cost['breakeven_nights_rate']}"
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Carry premium and crash risk")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = CarryPremiumSpec()
    for pair, fixture in PAIRS.items():
        bars = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])
        carry = latest_record(FORWARD, pair, args.date)
        vol = latest_record(VOL, pair, args.date)
        state = carry_premium_state(pair, bars, carry, vol, args.date, spec=spec)
        out = OUT / pair / f"{args.date}.json"
        publish_one(state, CARRY_PREMIUM_STATE, out)
        describe(state)
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
