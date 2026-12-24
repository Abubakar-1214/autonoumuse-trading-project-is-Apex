"""Read-only probe of the local MetaTrader 5 terminal.

Answers, with evidence rather than belief:
  * does the terminal connect at all
  * which gold symbols this broker actually exposes
  * is the tick timestamp UTC as the docs claim, or offset
  * how many bars/ticks this terminal will actually hand out

Run from the apex/ workspace root:

    python _tools/mt5_probe.py
"""

import json
import sys
import time
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5

UTC = timezone.utc


def main():
    out = {"steps": []}

    ok = mt5.initialize()
    out["initialize"] = {"ok": bool(ok), "error": None if ok else mt5.last_error()}
    out["steps"].append(f"initialize -> {ok}")
    if not ok:
        print(json.dumps(out, indent=2, default=str))
        return 1
    out["mt5_version"] = mt5.version()

    try:
        term = mt5.terminal_info()
        acc = mt5.account_info()
        out["terminal"] = {
            "company": getattr(term, "company", None),
            "name": getattr(term, "name", None),
            "path": getattr(term, "path", None),
            "connected": getattr(term, "connected", None),
            "trade_allowed": getattr(term, "trade_allowed", None),
            "build": getattr(term, "build", None),
        }
        out["account"] = {
            "server": getattr(acc, "server", None),
            "currency": getattr(acc, "currency", None),
            "company": getattr(acc, "company", None),
            "leverage": getattr(acc, "leverage", None),
            "login_masked": str(getattr(acc, "login", ""))[:2] + "***",
        }

        gold = []
        for pattern in ("XAU*", "*GOLD*", "*XAU*"):
            for symbol in mt5.symbols_get(pattern) or []:
                if symbol.name not in [g["name"] for g in gold]:
                    gold.append(
                        {
                            "name": symbol.name,
                            "description": symbol.description,
                            "path": symbol.path,
                            "digits": symbol.digits,
                            "point": symbol.point,
                            "spread": symbol.spread,
                            "trade_mode": symbol.trade_mode,
                            "visible": symbol.visible,
                        }
                    )
        out["gold_symbols"] = gold

        preferred = next(
            (g for g in gold if g["name"].startswith("XAUUSD") and "247" not in g["name"]),
            gold[0] if gold else None,
        )
        out["preferred_symbol"] = preferred["name"] if preferred else None

        if preferred:
            name = preferred["name"]
            mt5.symbol_select(name, True)
            time.sleep(0.5)
            tick = mt5.symbol_info_tick(name)
            now = datetime.now(UTC)
            if tick:
                tick_utc = datetime.fromtimestamp(tick.time, UTC)
                out["tick_probe"] = {
                    "symbol": name,
                    "tick_time_as_utc": tick_utc.isoformat(),
                    "now_utc": now.isoformat(),
                    "age_seconds": round((now - tick_utc).total_seconds(), 1),
                    "age_hours": round((now - tick_utc).total_seconds() / 3600.0, 2),
                    "bid": tick.bid,
                    "ask": tick.ask,
                    "comment": "age is staleness, not a timezone offset",
                }

            for label, tf, span in (
                ("M1_7d", mt5.TIMEFRAME_M1, timedelta(days=7)),
                ("M1_90d", mt5.TIMEFRAME_M1, timedelta(days=90)),
                ("M1_2y", mt5.TIMEFRAME_M1, timedelta(days=730)),
                ("H1_2y", mt5.TIMEFRAME_H1, timedelta(days=730)),
            ):
                try:
                    bars = mt5.copy_rates_range(name, tf, now - span, now)
                    out.setdefault("bars", {})[label] = 0 if bars is None else len(bars)
                    if bars is not None and len(bars):
                        out["bars"][label + "_first"] = datetime.fromtimestamp(
                            int(bars[0]["time"]), UTC
                        ).isoformat()
                        out["bars"][label + "_last"] = datetime.fromtimestamp(
                            int(bars[-1]["time"]), UTC
                        ).isoformat()
                except Exception as exc:  # noqa: BLE001
                    out.setdefault("bars", {})[label] = f"error: {exc}"

            try:
                ticks = mt5.copy_ticks_range(
                    name, now - timedelta(hours=2), now, mt5.COPY_TICKS_ALL
                )
                out["ticks_2h"] = 0 if ticks is None else len(ticks)
            except Exception as exc:  # noqa: BLE001
                out["ticks_2h"] = f"error: {exc}"

        out["mt5_version"] = mt5.version()
    finally:
        mt5.shutdown()

    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
