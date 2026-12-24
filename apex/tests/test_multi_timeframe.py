"""Tests for 06_forecasting/01_multi_timeframe."""

import json
import math
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "06_forecasting" / "01_multi_timeframe"))

from multi_timeframe import (  # noqa: E402
    DOWN,
    FLAT,
    UP,
    MTFSpec,
    closes,
    conflicts,
    intraday_state,
    log_returns,
    multi_timeframe_state,
    window_state,
)
from records import TIMEFRAME_STATE, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"


def series(closes_, start_day=1):
    return [
        {"time": f"2026-01-{start_day + index:02d}T00:00:00Z", "close": value}
        for index, value in enumerate(closes_)
    ]


def trending(count=300, step=0.001):
    price = 100.0
    out = [price]
    for _ in range(count):
        price *= 1 + step
        out.append(round(price, 6))
    return out


class TestParsing(unittest.TestCase):
    def test_closes_are_sorted_by_day(self):
        bars = [
            {"time": "2026-01-02T00:00:00Z", "close": 2.0},
            {"time": "2026-01-01T00:00:00Z", "close": 1.0},
        ]
        self.assertEqual([row[1] for row in closes(bars)], [1.0, 2.0])

    def test_log_return_of_a_doubling_is_log_two(self):
        rows = [("2026-01-01", 100.0), ("2026-01-02", 200.0)]
        self.assertAlmostEqual(log_returns(rows)[0], math.log(2.0), places=9)


class TestWindowState(unittest.TestCase):
    def test_a_steadily_rising_series_is_up(self):
        rows = [("2026-01-01", value) for value in trending(60)]
        rows = [(f"2026-01-{(index % 28) + 1:02d}", value) for index, (_, value) in enumerate(rows)]
        state = window_state(rows, 21, MTFSpec())
        self.assertEqual(state["label"], UP)
        self.assertGreater(state["z"], 1.0)

    def test_a_steadily_falling_series_is_down(self):
        prices = list(reversed(trending(60)))
        rows = [(f"2026-01-{(index % 28) + 1:02d}", value) for index, value in enumerate(prices)]
        self.assertEqual(window_state(rows, 21, MTFSpec())["label"], DOWN)

    def test_a_short_history_is_unavailable(self):
        rows = [("2026-01-01", 100.0), ("2026-01-02", 101.0)]
        self.assertFalse(window_state(rows, 21, MTFSpec())["available"])

    def test_noise_without_direction_is_flat(self):
        prices = [100.0 + (0.05 if index % 2 == 0 else -0.05) for index in range(40)]
        rows = [(f"2026-01-{(index % 28) + 1:02d}", value) for index, value in enumerate(prices)]
        self.assertEqual(window_state(rows, 21, MTFSpec())["label"], FLAT)


class TestConflicts(unittest.TestCase):
    def test_opposite_horizons_are_reported_as_conflict(self):
        states = {
            "1m": {"available": True, "label": UP},
            "12m": {"available": True, "label": DOWN},
        }
        result = conflicts(states)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["between"], ["1m", "12m"])

    def test_agreeing_horizons_are_not_a_conflict(self):
        states = {
            "1m": {"available": True, "label": UP},
            "12m": {"available": True, "label": UP},
            "1w": {"available": True, "label": FLAT},
        }
        self.assertEqual(conflicts(states), [])


class TestIntraday(unittest.TestCase):
    def test_a_thin_capture_is_flagged(self):
        bars = [{"time": f"2026-12-01T{index // 60:02d}:{index % 60:02d}:00Z", "close": 1.1 + index * 1e-5}
                for index in range(150)]
        state = intraday_state(bars, MTFSpec(intraday_min_bars=120))
        self.assertTrue(state["available"])
        self.assertTrue(state["thin_evidence"])

    def test_too_few_bars_is_unavailable(self):
        state = intraday_state([{"time": "2026-12-01T00:00:00Z", "close": 1.1}], MTFSpec())
        self.assertFalse(state["available"])


class TestState(unittest.TestCase):
    def test_short_daily_history_is_unavailable(self):
        state = multi_timeframe_state("EURUSD", series(trending(50)), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("daily bars", state["reason"])

    def test_no_overall_trend_field_is_ever_published(self):
        state = multi_timeframe_state("EURUSD", series(trending(300)), AS_OF)
        self.assertNotIn("trend", state)
        self.assertIn("merge nahi", state["limits"]["no_merge"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        daily = json.loads((FIXTURES / "mt5_eurusd_d1_long.json").read_text(encoding="utf-8"))["bars"]
        intraday = json.loads((FIXTURES / "mt5_eurusd_m1_long.json").read_text(encoding="utf-8"))["bars"]
        cls.state = multi_timeframe_state("EURUSD", daily, AS_OF, MT5Spec := MTFSpec(), intraday)

    def test_every_horizon_is_published(self):
        self.assertTrue(self.state["available"])
        self.assertEqual(set(self.state["horizons"]), {"1w", "1m", "3m", "12m"})

    def test_each_horizon_carries_its_own_period_and_numbers(self):
        for horizon in self.state["horizons"].values():
            self.assertTrue(horizon["available"])
            self.assertEqual(len(horizon["period"]), 2)
            self.assertIn(horizon["label"], (UP, DOWN, FLAT))
            self.assertIsNotNone(horizon["z"])

    def test_the_intraday_capture_is_reported_with_its_own_period(self):
        session = self.state["intraday"]
        self.assertTrue(session["available"])
        self.assertGreater(session["bars"], 10000)
        self.assertIn("period", session)

    def test_conflicts_are_a_list_not_a_verdict(self):
        self.assertIsInstance(self.state["conflicts"], list)

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=TIMEFRAME_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
