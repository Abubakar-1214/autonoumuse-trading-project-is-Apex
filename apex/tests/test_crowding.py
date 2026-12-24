"""Tests for 05_positioning/10_crowding."""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "10_crowding"))
sys.path.insert(0, str(APEX / "05_positioning" / "01_public_positioning"))
sys.path.insert(0, str(APEX / "04_rates" / "06_volatility"))

from records import CROWDING_STATE, validate  # noqa: E402
from crowding import (  # noqa: E402
    BUILDING,
    CROWDED,
    LIGHT,
    CrowdingSpec,
    crowding_state,
    extremity,
    label_for,
    lead_driver,
    price_change_pct,
    trap_score,
    weekly_closes,
)
from public_positioning import PositioningSpec, positioning_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"


def load_records(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document["observations"] if isinstance(document, dict) else document


def bars(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["bars"]


def week_bars(closes):
    """Weekly bars: har close ek ISO hafte ka aakhri din."""
    from datetime import date, timedelta

    out = []
    day = date(2025, 1, 3)
    for close in closes:
        out.append({"time": day.isoformat() + "T00:00:00Z", "close": close})
        day += timedelta(days=7)
    return out


def fake_positioning(percentile, side, change=100, reliable=True):
    return {
        "contract": "TEST",
        "report_date": "2026-12-14",
        "lag_days": 5,
        "crowded_categories": ["test"],
        "categories": [
            {
                "category": "test",
                "percentile": percentile,
                "net": 1000 if side == "long" else -1000,
                "net_side": side,
                "change_weeks": change,
                "reliable": reliable,
            }
        ],
    }


class TestExtremity(unittest.TestCase):
    def test_the_middle_of_rank_is_zero(self):
        self.assertEqual(extremity(0.5), 0.0)

    def test_either_tail_is_one(self):
        self.assertEqual(extremity(0.0), 1.0)
        self.assertEqual(extremity(1.0), 1.0)

    def test_no_percentile_means_no_extremity(self):
        self.assertIsNone(extremity(None))


class TestDriver(unittest.TestCase):
    def test_the_most_extreme_reliable_category_leads(self):
        positioning = {
            "categories": [
                {"category": "a", "percentile": 0.6, "net_side": "long", "reliable": True},
                {"category": "b", "percentile": 0.02, "net_side": "short", "reliable": True},
            ]
        }
        self.assertEqual(lead_driver(positioning)["category"], "b")

    def test_an_unreliable_category_never_leads(self):
        positioning = {
            "categories": [
                {"category": "a", "percentile": 0.9, "net_side": "long", "reliable": False},
                {"category": "b", "percentile": 0.5, "net_side": "long", "reliable": True},
            ]
        }
        self.assertEqual(lead_driver(positioning)["category"], "b")

    def test_no_reliable_category_means_no_driver(self):
        self.assertIsNone(lead_driver({"categories": []}))


class TestTrap(unittest.TestCase):
    def test_a_long_position_in_a_falling_market_is_trapped(self):
        self.assertEqual(trap_score(fake_positioning(0.1, "long")["categories"][0], -3.0), 1.0)

    def test_a_short_position_in_a_falling_market_is_not_trapped(self):
        self.assertEqual(trap_score(fake_positioning(0.1, "short")["categories"][0], -3.0), 0.0)

    def test_a_flat_price_is_neither(self):
        self.assertEqual(trap_score(fake_positioning(0.1, "long")["categories"][0], 0.0), 0.5)

    def test_missing_price_means_no_trap_reading(self):
        self.assertIsNone(trap_score(fake_positioning(0.1, "long")["categories"][0], None))


class TestLabels(unittest.TestCase):
    def test_thresholds_map_to_labels(self):
        self.assertEqual(label_for(0.1), LIGHT)
        self.assertEqual(label_for(0.5), BUILDING)
        self.assertEqual(label_for(0.7), CROWDED)

    def test_a_missing_score_has_no_label(self):
        self.assertIsNone(label_for(None))


class TestPrice(unittest.TestCase):
    def test_weekly_closes_keep_one_close_per_week(self):
        bars_ = [
            {"time": "2025-01-01T00:00:00Z", "close": 10.0},
            {"time": "2025-01-03T00:00:00Z", "close": 11.0},
            {"time": "2025-01-08T00:00:00Z", "close": 12.0},
        ]
        self.assertEqual(weekly_closes(bars_), [11.0, 12.0])

    def test_change_is_over_the_requested_number_of_weeks(self):
        bars_ = week_bars([100.0, 101.0, 102.0, 110.0])
        self.assertAlmostEqual(price_change_pct(bars_, 1), 7.84, places=2)

    def test_short_history_gives_no_change(self):
        self.assertIsNone(price_change_pct(week_bars([100.0, 101.0]), 13))


class TestState(unittest.TestCase):
    def test_no_reliable_positioning_is_unavailable(self):
        state = crowding_state("EURUSD", {"categories": []}, week_bars([100.0] * 20), AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("reliable", state["reason"])

    def test_the_score_is_a_weighted_blend_with_missing_parts_renormalised(self):
        positioning = fake_positioning(0.02, "short")
        state = crowding_state("EURUSD", positioning, week_bars([100.0 + index for index in range(30)]), AS_OF)
        self.assertTrue(state["available"])
        self.assertGreater(state["score"], 0.4)
        self.assertLessEqual(state["score"], 1.0)

    def test_timing_is_always_withheld(self):
        positioning = fake_positioning(0.02, "short")
        state = crowding_state("EURUSD", positioning, week_bars([100.0 + index for index in range(30)]), AS_OF)
        self.assertIsNone(state["timing"]["value"])
        self.assertIn("trigger", state["timing"]["reason"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eurusd = crowding_state(
            "EURUSD",
            positioning_state("EUR_FX", load_records("cftc_cot_eurfx_history"), AS_OF, PositioningSpec()),
            bars("mt5_eurusd_d1_long"),
            AS_OF,
        )
        cls.gold = crowding_state(
            "XAUUSD",
            positioning_state("GOLD", load_records("cftc_cot_gold_history"), AS_OF, PositioningSpec()),
            bars("mt5_xauusd_d1"),
            AS_OF,
        )

    def test_both_pairs_get_a_crowding_reading(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertGreater(state["score"], 0.0)

    def test_the_driver_is_a_crowded_category_from_the_positioning_record(self):
        for state in (self.eurusd, self.gold):
            self.assertIn(state["positioning"]["driver_category"], ("leveraged_money", "commercial", "retail", "other_reportable", "asset_manager", "dealer", "non_commercial"))

    def test_the_volatility_part_comes_from_the_realized_capture(self):
        for state in (self.eurusd, self.gold):
            self.assertIsNotNone(state["volatility"]["history_percentile"])
            self.assertIn(state["volatility"]["regime"], ("calm", "normal", "elevated", "stressed"))

    def test_a_crowded_score_does_not_claim_a_reversal(self):
        self.assertIn("signal nahi", self.gold["vulnerability"]["detail"])
        self.assertIn("prediction nahi", self.gold["scenarios"]["note"])

    def test_the_report_date_and_lag_travel_with_the_score(self):
        for state in (self.eurusd, self.gold):
            self.assertGreaterEqual(state["positioning"]["lag_days"], 3)
            self.assertTrue(state["positioning"]["report_date"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.gold, schema=CROWDING_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
