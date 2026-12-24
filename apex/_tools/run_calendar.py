"""Entry point: calendar facts for a day, a year, and a currency.

Run from the apex/ workspace root:

    python _tools/run_calendar.py --date 2026-12-13
    python _tools/run_calendar.py --year 2026 --settle USD --trade-date 2026-12-10
"""

import argparse
import json
import sys
from datetime import date, datetime, time, timezone

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "08_trading_calendar"))

from trading_calendar import (
    SESSIONS,
    dst_gap_days,
    fx_market_open,
    open_sessions,
    session_overlap_hours,
    settlement_date,
)

UTC = timezone.utc


def day_report(day):
    rows = []
    for session in SESSIONS:
        start, end = session.window(day)
        rows.append(
            {
                "session": session.name,
                "local": f"{session.open_local:%H:%M}-{session.close_local:%H:%M}",
                "timezone": session.timezone,
                "open_utc": start.isoformat(timespec="minutes"),
                "close_utc": end.isoformat(timespec="minutes"),
            }
        )

    return {
        "date": day.isoformat(),
        "sessions": rows,
        "london_newyork_overlap_hours": session_overlap_hours("London", "NewYork", day),
        "tokyo_london_overlap_hours": session_overlap_hours("Tokyo", "London", day),
        "market_open_at_midnight_utc": fx_market_open(
            datetime.combine(day, time(0, 0), tzinfo=UTC)
        ),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trading calendar facts")
    ap.add_argument("--date", default=None, help="yyyy-mm-dd, defaults to today UTC")
    ap.add_argument("--year", type=int, default=None)
    ap.add_argument("--settle", default=None, help="currency, e.g. USD")
    ap.add_argument("--trade-date", default=None)
    args = ap.parse_args(argv)

    day = date.fromisoformat(args.date) if args.date else datetime.now(UTC).date()
    year = args.year or day.year

    report = {
        "day": day_report(day),
        "dst_gaps": dst_gap_days(year),
        "open_sessions_now": open_sessions(datetime.now(UTC)),
    }
    if args.settle:
        report["settlement"] = settlement_date(
            args.trade_date or day.isoformat(), args.settle
        )

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
