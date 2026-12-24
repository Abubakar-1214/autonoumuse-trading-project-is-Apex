"""Layer 01 — trading calendar tests.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The DST tests are the ones that matter. Europe and the US shift clocks on
different Sundays, so for 28 days a year the London/New York overlap is an hour
longer or shorter than usual — and a session boundary computed from a fixed
UTC offset is wrong for exactly those days.
"""

import sys
import unittest
from datetime import date, datetime, time, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "08_trading_calendar"))

import apexpath

apexpath.bootstrap(ROOT)

from trading_calendar import (
    SESSIONS,
    add_business_days,
    dst_gap_days,
    fx_market_open,
    is_currency_holiday,
    open_sessions,
    session_overlap_hours,
    settlement_date,
)

UTC = timezone.utc


def utc(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=UTC)


def session(name):
    return next(s for s in SESSIONS if s.name == name)


class TestSessionWindows(unittest.TestCase):
    def test_london_opens_at_0800_utc_in_winter(self):
        start, _ = session("London").window(date(2026, 1, 15))
        self.assertEqual(start, utc(2026, 1, 15, 8, 0))

    def test_london_opens_at_0700_utc_in_summer(self):
        start, _ = session("London").window(date(2026, 7, 15))
        self.assertEqual(start, utc(2026, 7, 15, 7, 0))

    def test_tokyo_never_shifts(self):
        winter, _ = session("Tokyo").window(date(2026, 1, 15))
        summer, _ = session("Tokyo").window(date(2026, 7, 15))
        self.assertEqual(winter.hour, 0)
        self.assertEqual(summer.hour, 0)

    def test_newyork_opens_at_1300_utc_in_winter(self):
        start, _ = session("NewYork").window(date(2026, 1, 15))
        self.assertEqual(start, utc(2026, 1, 15, 13, 0))


class TestDstGap(unittest.TestCase):
    def test_overlap_is_longer_in_the_us_only_week(self):
        normal = session_overlap_hours("London", "NewYork", date(2026, 1, 15))
        gap = session_overlap_hours("London", "NewYork", date(2026, 3, 10))
        self.assertEqual(normal, 3.5)
        self.assertEqual(gap, 4.5)

    def test_overlap_returns_to_normal_once_europe_shifts(self):
        self.assertEqual(
            session_overlap_hours("London", "NewYork", date(2026, 4, 1)), 3.5
        )

    def test_gap_days_are_enumerated_for_the_year(self):
        report = dst_gap_days(2026)
        self.assertEqual(report["count"], 28)
        self.assertIn("2026-03-08", report["gap_days"])
        self.assertIn("2026-10-31", report["gap_days"])
        self.assertNotIn("2026-04-01", report["gap_days"])

    def test_no_gap_in_deep_winter(self):
        self.assertNotIn("2026-01-15", dst_gap_days(2026)["gap_days"])


class TestMarketOpen(unittest.TestCase):
    def test_friday_afternoon_before_close_is_open(self):
        self.assertTrue(fx_market_open(utc(2026, 12, 11, 21, 0)))

    def test_friday_at_newyork_close_is_shut(self):
        self.assertFalse(fx_market_open(utc(2026, 12, 11, 22, 0)))

    def test_saturday_is_shut(self):
        self.assertFalse(fx_market_open(utc(2026, 12, 12, 15, 0)))

    def test_sunday_before_newyork_open_is_shut(self):
        self.assertFalse(fx_market_open(utc(2026, 12, 13, 12, 0)))

    def test_sunday_after_newyork_open_is_open(self):
        self.assertTrue(fx_market_open(utc(2026, 12, 13, 23, 0)))

    def test_midweek_is_open(self):
        self.assertTrue(fx_market_open(utc(2026, 12, 9, 3, 0)))


class TestOpenSessions(unittest.TestCase):
    def test_london_and_newyork_overlap_afternoon(self):
        names = open_sessions(utc(2026, 3, 10, 13, 0))
        self.assertIn("London", names)
        self.assertIn("NewYork", names)

    def test_tokyo_alone_at_midnight_utc(self):
        names = open_sessions(utc(2026, 3, 10, 1, 0))
        self.assertIn("Tokyo", names)
        self.assertNotIn("London", names)

    def test_session_is_not_open_before_its_start(self):
        self.assertNotIn("London", open_sessions(utc(2026, 3, 10, 7, 30)))


class TestValueDates(unittest.TestCase):
    def test_eur_is_t_plus_two_and_skips_the_weekend(self):
        result = settlement_date("2026-12-10", "EUR")
        self.assertEqual(result["lag"], 2)
        self.assertEqual(result["value_date"], "2026-12-14")

    def test_usd_is_t_plus_one(self):
        result = settlement_date("2026-12-10", "USD")
        self.assertEqual(result["lag"], 1)
        self.assertEqual(result["value_date"], "2026-12-11")

    def test_friday_trade_settles_ahead_of_the_weekend(self):
        self.assertEqual(add_business_days(date(2026, 12, 11), 1), date(2026, 12, 14))

    def test_a_holiday_pushes_the_value_date(self):
        holidays = {"EUR": {date(2026, 12, 14)}}
        result = settlement_date("2026-12-10", "EUR", holidays=holidays)
        self.assertEqual(result["value_date"], "2026-12-15")

    def test_report_says_whether_holidays_were_loaded(self):
        self.assertFalse(settlement_date("2026-12-10", "EUR")["holidays_loaded"])
        self.assertTrue(
            settlement_date("2026-12-10", "EUR", holidays={"EUR": set()})[
                "holidays_loaded"
            ]
        )

    def test_explicit_lag_overrides_the_currency_default(self):
        result = settlement_date("2026-12-10", "EUR", spot_lag_days=1)
        self.assertEqual(result["value_date"], "2026-12-11")

    def test_holiday_lookup_without_a_calendar_is_false_not_guessed(self):
        self.assertFalse(is_currency_holiday(date(2026, 12, 25), "USD"))

    def test_settlement_accepts_a_date_object(self):
        self.assertEqual(
            settlement_date(date(2026, 12, 10), "USD")["value_date"], "2026-12-11"
        )


if __name__ == "__main__":
    unittest.main()
