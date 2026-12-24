"""Tests for 05_positioning/05_month_end_rebalance."""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "05_month_end_rebalance"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import REBALANCE_STATE, validate  # noqa: E402
from rebalance import (  # noqa: E402
    EQUITIES_UP_BUY_USD,
    EQUITIES_UP_SELL_USD,
    NO_EVIDENCE,
    RebalanceSpec,
    beta,
    grouped_by_month,
    month_of,
    month_returns,
    pair_up,
    rebalance_state,
    tail_return,
)
from risk_appetite import parse_fred  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def month_label(index):
    return f"{2022 + index // 12:04d}-{index % 12 + 1:02d}"


def synthetic(effect, months=30, flip=False):
    """Bars jahan month ka aakhri din equity ke month return ke mutabiq chalta hai."""
    equity_returns = [1.0 if index % 2 == 0 else 0.4 for index in range(months)]
    bars = []
    for index, equity in enumerate(equity_returns):
        label = month_label(index)
        direction = -1.0 if flip and index >= months // 2 else 1.0
        tail = 100.0 * (1 + direction * effect * equity / 100.0)
        closes = [100.0] * 9 + [tail]
        for day, close in enumerate(closes, start=1):
            bars.append({"time": f"{label}-{day:02d}T00:00:00Z", "close": close})
    level = 100.0
    equity_rows = []
    for index, value in enumerate(equity_returns):
        level *= 1 + value / 100.0
        equity_rows.append((month_label(index), level))
    return bars, equity_rows


class TestCalendar(unittest.TestCase):
    def test_month_label_is_the_first_seven_characters(self):
        self.assertEqual(month_of("2026-12-19"), "2026-12")

    def test_bars_are_grouped_in_order(self):
        bars = [
            {"time": "2026-11-28T00:00:00Z", "close": 1.0},
            {"time": "2026-12-01T00:00:00Z", "close": 2.0},
            {"time": "2026-12-02T00:00:00Z", "close": 3.0},
        ]
        groups = grouped_by_month(bars)
        self.assertEqual(list(groups), ["2026-11", "2026-12"])
        self.assertEqual(len(groups["2026-12"]), 2)

    def test_tail_return_uses_the_last_days_of_the_month(self):
        bars = [(f"2026-12-{day:02d}", 100.0 + day) for day in range(20, 31)]
        self.assertAlmostEqual(tail_return(bars, 3), (130.0 / 127.0 - 1) * 100, places=4)

    def test_a_single_bar_month_has_no_tail_return(self):
        self.assertIsNone(tail_return([("2026-12-10", 100.0)], 3))


class TestReturns(unittest.TestCase):
    def test_month_returns_are_percent_changes(self):
        result = month_returns([("2026-01", 100.0), ("2026-02", 105.0)])
        self.assertAlmostEqual(result["2026-02"], 5.0, places=6)

    def test_only_months_with_both_series_are_paired(self):
        bars = [
            {"time": "2026-01-15T00:00:00Z", "close": 100.0},
            {"time": "2026-01-30T00:00:00Z", "close": 100.0},
            {"time": "2026-02-15T00:00:00Z", "close": 101.0},
            {"time": "2026-02-27T00:00:00Z", "close": 102.0},
        ]
        equity = {"2026-02": 1.0}
        pairs = pair_up(bars, equity, RebalanceSpec())
        self.assertEqual([pair[0] for pair in pairs], ["2026-02"])


class TestBeta(unittest.TestCase):
    def test_beta_recovers_a_known_slope(self):
        self.assertAlmostEqual(beta([2, 4, 6], [1, 2, 3]), 2.0, places=6)

    def test_a_flat_source_has_no_beta(self):
        self.assertIsNone(beta([1, 2, 3], [1, 1, 1]))


class TestVerdicts(unittest.TestCase):
    def test_a_stable_positive_link_names_the_usd_selling_story(self):
        bars, equity = synthetic(effect=0.5)
        state = rebalance_state("EURUSD", bars, equity, AS_OF)
        self.assertEqual(state["label"], EQUITIES_UP_SELL_USD)
        self.assertGreater(state["beta"], 0)

    def test_a_stable_negative_link_names_the_usd_buying_story(self):
        bars, equity = synthetic(effect=-0.5)
        state = rebalance_state("EURUSD", bars, equity, AS_OF)
        self.assertEqual(state["label"], EQUITIES_UP_BUY_USD)
        self.assertLess(state["beta"], 0)

    def test_a_sign_flip_between_halves_is_no_evidence(self):
        bars, equity = synthetic(effect=0.5, flip=True)
        state = rebalance_state("EURUSD", bars, equity, AS_OF)
        self.assertEqual(state["label"], NO_EVIDENCE)
        first, second = state["halves_beta"]
        self.assertNotEqual(first > 0, second > 0)

    def test_too_few_months_is_unavailable(self):
        bars, equity = synthetic(effect=0.5, months=10)
        state = rebalance_state("EURUSD", bars, equity, AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("months", state["reason"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        equity = parse_fred(
            json.loads((FIXTURES / "fred_sp500.json").read_text(encoding="utf-8"))
        )
        bars = json.loads((FIXTURES / "mt5_eurusd_d1_long.json").read_text(encoding="utf-8"))["bars"]
        cls.state = rebalance_state("EURUSD", bars, equity, AS_OF)

    def test_the_capture_covers_enough_month_ends(self):
        self.assertTrue(self.state["available"])
        self.assertGreater(self.state["months"], 36)

    def test_the_rebalancing_story_does_not_survive_its_own_split(self):
        self.assertEqual(self.state["label"], NO_EVIDENCE)
        first, second = self.state["halves_beta"]
        self.assertNotEqual(first > 0, second > 0)

    def test_the_record_says_the_flow_is_unobservable(self):
        self.assertIn("nazar nahi", self.state["limits"]["unobservable_flow"])
        self.assertIn("guaranteed", self.state["limits"]["hedge_ratio"])

    def test_recent_months_are_reported_for_inspection(self):
        self.assertEqual(len(self.state["recent"]), 4)
        for row in self.state["recent"]:
            self.assertIn("equity", row)
            self.assertIn("fx_tail", row)

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=REBALANCE_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
