"""Entry point: roll cost aur swap carry state.

Run from the apex/ workspace root:

    python _tools/run_carry.py --date 2026-12-19

Broker swap (MT5) + money-market rates (SOFR, €STR) se. Forward points nahi hain —
record wohi likhta hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import CARRY_STATE, publish_one  # noqa: E402
from risk_appetite import parse_fred  # noqa: E402
from forward_carry import (  # noqa: E402
    KIND_FX,
    KIND_METAL,
    CarrySpec,
    carry_state,
    parse_estr,
)

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {
    "EURUSD": ("EURUSDm", KIND_FX, "EUR", "USD"),
    "XAUUSD": ("XAUUSDm", KIND_METAL, None, "USD"),
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Swap carry / roll cost")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    swaps = json.loads((FIXTURES / "mt5_swaps.json").read_text(encoding="utf-8"))["symbols"]
    estr = parse_estr((FIXTURES / "ecb_estr_daily.csv").read_text(encoding="utf-8"))
    sofr = parse_fred(json.loads((FIXTURES / "fred_sofr.json").read_text(encoding="utf-8")))

    rates = {
        "EUR": (estr[-1][1] if estr else None, estr[-1][0] if estr else None, "€STR"),
        "USD": (sofr[-1][1] if sofr else None, sofr[-1][0] if sofr else None, "SOFR"),
    }

    spec = CarrySpec()
    for pair, (symbol, kind, base, quote) in PAIRS.items():
        if symbol not in swaps:
            print(f"  {pair}: swap capture missing")
            continue
        base_rate = rates[base][0] if base else None
        quote_rate = rates[quote][0]
        state = carry_state(pair, swaps[symbol], base_rate, quote_rate, args.date, kind=kind, spec=spec)
        state["rates"]["base_source"] = f"{rates[base][2]} @ {rates[base][1]}" if base else None
        state["rates"]["quote_source"] = f"{rates[quote][2]} @ {rates[quote][1]}"

        out = APEX / "04_rates" / "03_fx_forward" / "forward" / pair / f"{args.date}.json"
        publish_one(state, CARRY_STATE, out)

        swap = state["swap"]
        print(
            f"  {pair}: swap long {swap['long']['points']:+.1f}pt "
            f"({swap['long']['pct_per_year']:+.2f}%/yr) | short {swap['short']['points']:+.1f}pt "
            f"({swap['short']['pct_per_year']:+.2f}%/yr)"
        )
        if state["rates"]["expected_long_carry_pct"] is not None:
            print(
                f"        expected long {state['rates']['expected_long_carry_pct']:+.2f}%/yr "
                f"({state['rates']['base_source']} vs {state['rates']['quote_source']}) "
                f"-> deviation {state['deviation']['long_deviation_bp']:+.1f}bp"
            )
        print(f"        verdict {state['verdict']['label']}: {state['verdict'].get('why', state['verdict'].get('reason'))}")
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
