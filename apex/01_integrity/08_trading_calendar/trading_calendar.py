"""Trading calendar: sessions, closures, and value dates.

Contract: apex/01_integrity/08_trading_calendar/CONTEXT.md

Session times are stored as local wall-clock on purpose. A session that "opens
at 08:00" opens at 08:00 local all year; what changes is the UTC instant. Storing
UTC would silently shift a session by an hour twice a year.

Europe and the United States change clocks on different Sundays, so there are
weeks every spring and autumn when the London/New York overlap is an hour longer
or shorter than usual. That window is not an edge case; it is a third of the
year if you count both transitions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc


@dataclass(frozen=True)
class Session:
    name: str
    timezone: str
    open_local: time
    close_local: time

    def window(self, day: date):
        """UTC open/close instants for this session on `day` in its local tz."""
        tz = ZoneInfo(self.timezone)
        start = datetime.combine(day, self.open_local, tzinfo=tz).astimezone(UTC)
        end = datetime.combine(day, self.close_local, tzinfo=tz).astimezone(UTC)
        return start, end

    def is_open(self, at_utc: datetime) -> bool:
        local_day = at_utc.astimezone(ZoneInfo(self.timezone)).date()
        start, end = self.window(local_day)
        return start <= at_utc.astimezone(UTC) < end


SESSIONS = (
    Session("Sydney", "Australia/Sydney", time(7, 0), time(16, 0)),
    Session("Tokyo", "Asia/Tokyo", time(9, 0), time(18, 0)),
    Session("London", "Europe/London", time(8, 0), time(16, 30)),
    Session("NewYork", "America/New_York", time(8, 0), time(17, 0)),
)

FX_CLOSE = Session("FXWeek", "America/New_York", time(17, 0), time(17, 0))

# Currencies settling one business day after the trade instead of two.
T_PLUS_ONE = frozenset({"USD", "CAD"})
DEFAULT_SETTLEMENT = 2

# Currencies whose weekends are not Saturday/Sunday.
NON_WEEKEND_CLOSURES = {
    # name: (weekday numbers that are closed, where Monday == 0)
    "AED": (4, 5),
    "SAR": (4, 5),
}


def to_utc(value):
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.combine(value, time(0, 0))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def open_sessions(at):
    """Sessions open at an instant. A closed market has none, whatever the clock says.

    Saturday 13:00 UTC sits inside London's wall-clock window, but FX is shut, so
    the day is checked first. Skipping this is how a weekend bar gets attributed
    to a session and silently pollutes a spread baseline.
    """
    moment = to_utc(at)
    if not fx_market_open(moment):
        return []
    return [s.name for s in SESSIONS if s.is_open(moment)]


def session_overlap_hours(name_a, name_b, day):
    """Hours two sessions share on a given local day. Negative means none."""
    a = next(s for s in SESSIONS if s.name == name_a)
    b = next(s for s in SESSIONS if s.name == name_b)
    a_open, a_close = a.window(day)
    b_open, b_close = b.window(day)
    start = max(a_open, b_open)
    end = min(a_close, b_close)
    return round((end - start).total_seconds() / 3600.0, 2)


def fx_market_open(at):
    """FX trades from Sunday 17:00 New York to Friday 17:00 New York."""
    moment = to_utc(at)
    local = moment.astimezone(ZoneInfo("America/New_York"))
    weekday = local.weekday()

    if weekday == 5:  # Saturday
        return False
    if weekday == 6:  # Sunday
        return local.hour >= 17
    if weekday == 4:  # Friday
        return local.time() < time(17, 0)
    return True


def is_currency_holiday(day, currency, holidays=None):
    """Without a holiday file we say so instead of pretending the calendar is clear."""
    if not holidays:
        return False
    return day in holidays.get(currency, set())


def add_business_days(day, count, currency=None, holidays=None):
    """Add business days, skipping weekends for that currency and its holidays."""
    closed_weekdays = NON_WEEKEND_CLOSURES.get(
        (currency or "").upper(), (5, 6)
    )
    current = day
    added = 0
    step = 1 if count >= 0 else -1
    while added != count:
        current = current + timedelta(days=step)
        if current.weekday() in closed_weekdays:
            continue
        if is_currency_holiday(current, (currency or "").upper(), holidays):
            continue
        added += step
    return current


def settlement_date(trade_date, currency, holidays=None, spot_lag_days=None):
    """Value date for a spot trade in `currency`.

    Returns a dict rather than a bare date, because "T+2, no holiday calendar
    loaded" is a materially different answer from "T+2, verified".
    """
    if isinstance(trade_date, str):
        trade_date = date.fromisoformat(trade_date)
    lag = spot_lag_days if spot_lag_days is not None else (
        1 if currency.upper() in T_PLUS_ONE else DEFAULT_SETTLEMENT
    )
    value = add_business_days(trade_date, lag, currency, holidays)
    return {
        "trade_date": trade_date.isoformat(),
        "currency": currency.upper(),
        "lag": lag,
        "value_date": value.isoformat(),
        "holidays_loaded": bool(holidays),
    }


def _is_dst(tz_name, day):
    tz = ZoneInfo(tz_name)
    winter = datetime(day.year, 1, 15, tzinfo=tz).utcoffset()
    summer = datetime(day.year, 7, 15, tzinfo=tz).utcoffset()
    if winter == summer:
        return False
    daylight = max(winter, summer)
    return datetime(day.year, day.month, day.day, 12, tzinfo=tz).utcoffset() == daylight


def dst_gap_days(year):
    """Days when London and New York are not on the same side of DST.

    In those windows the London/New York session overlap is an hour longer or
    shorter than the rest of the year, which is where session-boundary bugs and
    wrongly-timed fixing windows come from.
    """
    days = []
    day = date(year, 1, 1)
    while day.year == year:
        if _is_dst("Europe/London", day) != _is_dst("America/New_York", day):
            days.append(day.isoformat())
        day += timedelta(days=1)
    return {"year": year, "gap_days": days, "count": len(days)}
