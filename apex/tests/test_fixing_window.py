"""Tests for 05_positioning/04_fixing_window."""

import json
import math
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "04_fixing_window"))

from fixing_window import (  # noqa: E402
    ELEVATED,
    NORMAL,
    THIN,
    FixSpec,
    day_of,
    fixing_state,
    hour_of,
    hour_profile,
    minute_returns,
    sum_squares,
    window_profile,
)
from records import FIXING_STATE, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"


def bars_for(days, spike_hour=13, spike=0.0005):
    """Har din 24 ghante ke bars; ek ghante mein bara move."""
    out = []
    close = 1.1000
    for day in range(1, days + 1):
        for hour in range(24):
            step = spike if hour == spike_hour else 0.00001 * (1 if (day + hour) % 2 == 0 else -1)
            close = round(close + step, 6)
            out.append(
                {
                    "time": f"2026-12-{day:02d}T{hour:02d}:00:00Z",
                    "close": close,
                    "spread": 6,
                }
            )
    return out


class TestParsing(unittest.TestCase):
    def test_hour_and_day_are_read_from_the_timestamp(self):
        self.assertEqual(hour_of("2026-12-14T16:05:00Z"), 16)
        self.assertEqual(day_of("2026-12-14T16:05:00Z"), "2026-12-14")

    def test_a_malformed_timestamp_yields_no_hour(self):
        self.assertIsNone(hour_of("nope"))

    def test_returns_start_from_the_second_bar(self):
        bars = [
            {"time": "2026-12-01T00:00:00Z", "close": 100.0},
            {"time": "2026-12-01T00:01:00Z", "close": 110.0},
        ]
        returns = minute_returns(bars)
        self.assertEqual(len(returns), 1)
        self.assertAlmostEqual(returns[0][3], math.log(1.1), places=9)

    def test_bars_without_close_are_skipped(self):
        bars = [
            {"time": "2026-12-01T00:00:00Z", "close": 100.0},
            {"time": "2026-12-01T00:01:00Z"},
            {"time": "2026-12-01T00:02:00Z", "close": 101.0},
        ]
        self.assertEqual(len(minute_returns(bars)), 1)


class TestProfile(unittest.TestCase):
    def test_a_concentrated_hour_has_a_high_variance_share(self):
        bars = bars_for(days=6, spike_hour=13)
        hours = {row["hour_utc"]: row for row in hour_profile(minute_returns(bars))}
        self.assertGreater(hours[13]["variance_share"], 0.5)

    def test_sum_squares_of_a_constant_series(self):
        self.assertAlmostEqual(sum_squares([1.0, 1.0, 1.0]), 3.0)


class TestWindows(unittest.TestCase):
    def test_a_concentrated_window_is_elevated(self):
        bars = bars_for(days=12, spike_hour=13)
        returns = minute_returns(bars)
        window = window_profile(bars, returns, (12, 13), FixSpec())
        self.assertEqual(window["label"], ELEVATED)
        self.assertGreater(window["concentration"], 1.5)

    def test_a_quiet_window_is_normal(self):
        bars = bars_for(days=12, spike_hour=13)
        returns = minute_returns(bars)
        window = window_profile(bars, returns, (2, 3), FixSpec())
        self.assertEqual(window["label"], NORMAL)

    def test_a_short_capture_is_thin_evidence(self):
        bars = bars_for(days=3, spike_hour=13)
        returns = minute_returns(bars)
        window = window_profile(bars, returns, (12, 13), FixSpec(min_days=10))
        self.assertEqual(window["label"], THIN)

    def test_spread_is_reported_in_points_and_basis_points(self):
        bars = bars_for(days=12, spike_hour=13)
        window = window_profile(bars, minute_returns(bars), (12, 13), FixSpec())
        self.assertEqual(window["mean_spread_points"], 6.0)
        self.assertGreater(window["mean_spread_bp"], 0)


class TestState(unittest.TestCase):
    def test_too_few_minutes_is_unavailable(self):
        state = fixing_state("EURUSD", bars_for(days=1), AS_OF, FixSpec(min_bars=100))
        self.assertFalse(state["available"])
        self.assertIn("minute returns", state["reason"])

    def test_direction_is_never_claimed(self):
        state = fixing_state("EURUSD", bars_for(days=12), AS_OF, FixSpec(min_bars=100))
        self.assertIsNone(state["direction"]["value"])
        self.assertIn("one-way", state["direction"]["reason"])

    def test_the_record_declares_dst_and_venue_limits(self):
        state = fixing_state("EURUSD", bars_for(days=12), AS_OF, FixSpec(min_bars=100))
        self.assertIn("DST", state["limits"]["dst"])
        self.assertIn("broker", state["limits"]["venue"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bars = json.loads((FIXTURES / "mt5_eurusd_m1_long.json").read_text(encoding="utf-8"))["bars"]
        cls.state = fixing_state("EURUSD", bars, AS_OF)

    def test_the_capture_is_parsed_into_windows(self):
        self.assertTrue(self.state["available"])
        self.assertGreaterEqual(self.state["days"], 10)
        self.assertEqual(set(self.state["windows"]), {"wm_london", "ecb"})

    def test_every_window_carries_a_label_and_its_numbers(self):
        for window in self.state["windows"].values():
            self.assertIn(window["label"], (ELEVATED, NORMAL, THIN))
            self.assertIsNotNone(window["variance_share"])
            self.assertIsNotNone(window["concentration"])

    def test_the_hourly_profile_covers_the_day(self):
        self.assertGreaterEqual(len(self.state["hourly"]), 20)
        shares = [row["variance_share"] for row in self.state["hourly"] if row["variance_share"]]
        self.assertAlmostEqual(sum(shares), 1.0, places=2)

    def test_the_record_refuses_direction(self):
        self.assertIn("signal nahi", self.state["limits"]["not_a_signal"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=FIXING_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
