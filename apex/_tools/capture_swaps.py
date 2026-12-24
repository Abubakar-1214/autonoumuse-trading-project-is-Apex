"""Capture the broker's swap (rollover) terms into a fixture.

Run from the apex/ workspace root:

    python _tools/_capture_swaps.py

Yeh woh cheez hai jo account har raat pay karta hai. Interbank forward points nahi hain
— is liye 03_fx_forward inhein `carry` ke tor par use karta hai, forward curve ke tor par
nahi, aur record yeh farq likhta hai.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()
SYMBOLS = ("EURUSDm", "XAUUSDm")


def main():
    import MetaTrader5 as mt5

    if not mt5.initialize():
        raise SystemExit(f"initialize failed: {mt5.last_error()}")

    out = {}
    try:
        for symbol in SYMBOLS:
            if not mt5.symbol_select(symbol, True):
                out[symbol] = {"error": "not selectable"}
                continue
            info = mt5.symbol_info(symbol)
            tick = mt5.symbol_info_tick(symbol)
            out[symbol] = {
                "digits": info.digits,
                "point": info.point,
                "contract_size": info.trade_contract_size,
                "swap_mode": info.swap_mode,
                "swap_long": info.swap_long,
                "swap_short": info.swap_short,
                "swap_rollover3days": info.swap_rollover3days,
                "bid": info.bid,
                "ask": info.ask,
                "last": tick.last if tick else None,
            }
    finally:
        mt5.shutdown()

    document = {
        "source": "mt5.symbol_info (live terminal)",
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "swap_mode_note": "mode 1 = points",
        "symbols": out,
    }
    target = APEX / "tests" / "fixtures" / "mt5_swaps.json"
    target.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    for symbol, info in out.items():
        print(f"{symbol}: swap long {info.get('swap_long')} short {info.get('swap_short')} "
              f"mode {info.get('swap_mode')} point {info.get('point')} bid {info.get('bid')}")
    print(f"written {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
