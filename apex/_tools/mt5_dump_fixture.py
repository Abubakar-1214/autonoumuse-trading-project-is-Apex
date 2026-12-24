"""Write a deterministic fixture from the local MT5 terminal.

Run from the apex/ workspace root:

    python _tools/mt5_dump_fixture.py --symbol XAUUSDm --bars 120

Why this exists: the tests must not need a running terminal or an open market.
Historical bars are available whenever the terminal has them, so we capture a
slice once and test against real broker data rather than invented numbers.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "01_market_ingest"))

from mt5_connector import bars_to_bytes

UTC = timezone.utc


def main(argv=None):
    ap = argparse.ArgumentParser(description="Dump MT5 bars to a fixture file")
    ap.add_argument("--symbol", default="XAUUSDm")
    ap.add_argument("--bars", type=int, default=120)
    ap.add_argument("--timeframe", default="M1")
    ap.add_argument("--days", type=int, default=7, help="window to request before slicing")
    ap.add_argument(
        "--out",
        default="tests/fixtures/mt5_bars.json",
        help="path relative to the apex/ root",
    )
    args = ap.parse_args(argv)

    import MetaTrader5 as mt5

    if not mt5.initialize():
        print(json.dumps({"error": "initialize failed", "detail": mt5.last_error()}))
        return 1

    try:
        if not mt5.symbol_select(args.symbol, True):
            print(json.dumps({"error": f"symbol {args.symbol} not selectable"}))
            return 1

        frame = getattr(mt5, f"TIMEFRAME_{args.timeframe.upper()}")
        now = datetime.now(UTC)
        bars = mt5.copy_rates_range(
            args.symbol, frame, now - timedelta(days=args.days), now
        )
        if bars is None or len(bars) == 0:
            print(json.dumps({"error": "no bars returned; is the market closed?"}))
            return 1
        bars = bars[-args.bars:]

        raw = bars_to_bytes(bars)
        out = APEX / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(raw)

        doc = json.loads(raw.decode("utf-8"))
        print(
            json.dumps(
                {
                    "written": str(out),
                    "symbol": args.symbol,
                    "timeframe": args.timeframe,
                    "bar_count": doc["bar_count"],
                    "first": doc["bars"][0]["time"],
                    "last": doc["bars"][-1]["time"],
                    "dumped_at": datetime.now(UTC).isoformat(timespec="seconds"),
                },
                indent=2,
            )
        )
        return 0
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    sys.exit(main())
