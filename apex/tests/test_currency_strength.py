"""Tests for 06_forecasting/06_currency_strength.

Ahem cheezein: pair ke dono sides alag measure hote hain, ek currency ka exposure weight
kabhi 1 se zyada nahi hota (double counting guard), aur jo pairs maujood nahi woh coverage
mein saaf likhe jate hain.
"""

import datetime
import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "06_forecasting" / "06_currency_strength"))

from currency_strength import (  # noqa: E402
    CURRENCIES,
    MARKET_ORDER,
    UNIVERSE_PAIRS,
    StrengthSpec,
    aligned_closes,
    canonical_pair,
    currency_strength_state,
    guard,
    pair_series,
    parse_pair,
    ranking_from,
    solve_strength,
)
from records import STRENGTH_STATE, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"


def bars_from(closes, start_day=datetime.date(2024, 1, 1)):
    return [
        {
            "time": (start_day + datetime.timedelta(days=index)).isoformat() + "T00:00:00Z",
            "close": value,
        }
        for index, value in enumerate(closes)
    ]


def path(count, daily_rate, start=100.0):
    return [start * (1.0 + daily_rate) ** index for index in range(count)]


class TestPairs(unittest.TestCase):
    def test_pair_is_split_into_base_and_quote(self):
        self.assertEqual(parse_pair("EURUSD"), ("EUR", "USD"))
        self.assertEqual(parse_pair("eurusd"), ("EUR", "USD"))

    def test_malformed_or_unknown_pairs_are_rejected(self):
        for bad in ("EUR", "EURUSDX", "XXXUSD", "EUROUS", "EURXXY"):
            with self.assertRaises(ValueError):
                parse_pair(bad)

    def test_same_currency_on_both_sides_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_pair("EUREUR")

    def test_universe_has_45_pairs_and_no_reversed_duplicates(self):
        self.assertEqual(len(UNIVERSE_PAIRS), 45)
        self.assertEqual(len(set(UNIVERSE_PAIRS)), 45)
        self.assertIn("EURUSD", UNIVERSE_PAIRS)
        self.assertNotIn("USDEUR", UNIVERSE_PAIRS)
        for name in UNIVERSE_PAIRS:
            self.assertEqual(name, canonical_pair(*parse_pair(name)))

    def test_canonical_pair_uses_market_order(self):
        self.assertEqual(canonical_pair("USD", "EUR"), "EURUSD")
        self.assertEqual(canonical_pair("JPY", "EUR"), "EURJPY")
        self.assertEqual(MARKET_ORDER[0], "EUR")
        self.assertEqual(len(CURRENCIES), 10)


class TestGuard(unittest.TestCase):
    def test_each_currency_carries_total_weight_one(self):
        info = guard(["EURUSD", "EURGBP", "GBPUSD"])
        for currency, row in info["exposure"].items():
            self.assertAlmostEqual(row["total_weight"], 1.0)
            self.assertAlmostEqual(row["share_per_pair"] * row["degree"], 1.0)
        self.assertEqual(info["exposure"]["EUR"]["degree"], 2)
        self.assertEqual(info["exposure"]["EUR"]["pairs"], ["EURGBP", "EURUSD"])

    def test_reversed_pairs_are_detected_and_dropped(self):
        info = guard(["EURUSD", "USDEUR"])
        self.assertEqual(info["pairs"], ["EURUSD"])
        self.assertEqual(len(info["duplicates"]), 1)
        self.assertEqual(info["duplicates"][0]["dropped"], "USDEUR")

    def test_a_triangle_has_one_redundant_pair_and_rank_two(self):
        info = guard(["EURUSD", "EURGBP", "GBPUSD"])
        self.assertEqual(info["independent_rank"], 2)
        self.assertEqual(info["redundant_pairs"], ["GBPUSD"])
        self.assertEqual(info["independent_pairs"], ["EURGBP", "EURUSD"])
        self.assertEqual(info["components"], [["EUR", "GBP", "USD"]])

    def test_disconnected_pairs_are_separate_components(self):
        info = guard(["EURUSD", "GBPJPY"])
        self.assertEqual(info["independent_rank"], 2)
        self.assertEqual(info["components"], [["EUR", "USD"], ["GBP", "JPY"]])


class TestSolve(unittest.TestCase):
    def test_one_pair_splits_its_return_between_both_sides(self):
        solved = solve_strength(["EURUSD"], {"EURUSD": 2.0})
        self.assertAlmostEqual(solved["strength"]["EUR"], 1.0)
        self.assertAlmostEqual(solved["strength"]["USD"], -1.0)
        self.assertAlmostEqual(solved["residual_pct"], 0.0, places=9)
        self.assertEqual(ranking_from(solved["strength"]), ["EUR", "USD"])

    def test_consistent_triangle_is_solved_exactly(self):
        returns = {"EURUSD": 1.0, "GBPUSD": -0.5, "EURGBP": 1.5}
        solved = solve_strength(["EURUSD", "EURGBP", "GBPUSD"], returns)
        self.assertAlmostEqual(solved["residual_pct"], 0.0, places=9)
        self.assertAlmostEqual(
            solved["strength"]["EUR"] - solved["strength"]["USD"], 1.0, places=6
        )
        self.assertAlmostEqual(
            solved["strength"]["GBP"] - solved["strength"]["USD"], -0.5, places=6
        )
        self.assertEqual(ranking_from(solved["strength"]), ["EUR", "USD", "GBP"])

    def test_inconsistent_triangle_shows_up_as_residual(self):
        returns = {"EURUSD": 1.0, "GBPUSD": -0.5, "EURGBP": 1.2}
        solved = solve_strength(["EURUSD", "EURGBP", "GBPUSD"], returns)
        self.assertGreater(solved["residual_pct"], 0.05)
        self.assertEqual(ranking_from(solved["strength"]), ["EUR", "USD", "GBP"])

    def test_three_pairs_on_four_currencies_recover_the_ordering(self):
        returns = {"EURUSD": 2.0, "GBPUSD": 1.0, "USDJPY": 0.5}
        solved = solve_strength(["EURUSD", "GBPUSD", "USDJPY"], returns)
        strength = solved["strength"]
        self.assertAlmostEqual(strength["EUR"], 1.375, places=6)
        self.assertAlmostEqual(strength["GBP"], 0.375, places=6)
        self.assertAlmostEqual(strength["USD"], -0.625, places=6)
        self.assertAlmostEqual(strength["JPY"], -1.125, places=6)
        self.assertAlmostEqual(solved["residual_pct"], 0.0, places=9)
        self.assertEqual(ranking_from(strength), ["EUR", "GBP", "USD", "JPY"])

    def test_disconnected_components_keep_their_own_gauge(self):
        solved = solve_strength(["EURUSD", "GBPJPY"], {"EURUSD": 1.0, "GBPJPY": 2.0})
        self.assertAlmostEqual(solved["strength"]["EUR"], 0.5)
        self.assertAlmostEqual(solved["strength"]["USD"], -0.5)
        self.assertAlmostEqual(solved["strength"]["GBP"], 1.0)
        self.assertAlmostEqual(solved["strength"]["JPY"], -1.0)

    def test_no_pair_means_no_strength(self):
        solved = solve_strength([], {})
        self.assertEqual(solved["strength"], {})
        self.assertEqual(solved["residual_pct"], 0.0)


class TestState(unittest.TestCase):
    def test_short_history_is_unavailable_and_still_validates(self):
        state = currency_strength_state({"EURUSD": bars_from(path(30, 0.001))}, AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("bars", state["reason"])
        validate(dict(state, schema=STRENGTH_STATE, schema_version=1))

    def test_future_bars_do_not_change_the_record(self):
        closes = path(300, 0.0005)
        short = currency_strength_state({"EURUSD": bars_from(closes[:200])}, "2024-07-18")
        long = currency_strength_state({"EURUSD": bars_from(closes)}, "2024-07-18")
        self.assertEqual(json.dumps(short, sort_keys=True), json.dumps(long, sort_keys=True))

    def test_two_currencies_are_not_called_cross_section(self):
        state = currency_strength_state({"EURUSD": bars_from(path(300, 0.001))}, AS_OF)
        self.assertTrue(state["available"])
        self.assertEqual(state["currencies"], ["EUR", "USD"])
        coverage = state["coverage"]
        self.assertFalse(coverage["cross_section"])
        self.assertFalse(coverage["ranking_informative"])
        self.assertIn("cross-section nahi", coverage["note"])
        one_week = state["horizons"]["1w"]
        self.assertAlmostEqual(
            one_week["vector"]["EUR"]["strength_pct"] + one_week["vector"]["USD"]["strength_pct"],
            0.0,
            places=3,
        )
        self.assertEqual(state["limits"]["portfolio_usefulness"]["available"], False)

    def test_missing_pairs_are_listed_honestly(self):
        state = currency_strength_state({"EURUSD": bars_from(path(300, 0.001))}, AS_OF)
        coverage = state["coverage"]
        self.assertEqual(coverage["pairs_missing_count"], 44)
        self.assertIn("GBPUSD", coverage["pairs_missing"])
        self.assertNotIn("EURUSD", coverage["pairs_missing"])
        self.assertEqual(len(coverage["currencies_missing"]), 8)
        self.assertIn("GBP", coverage["currencies_missing"])

    def test_three_pairs_give_an_informative_ranking(self):
        pair_bars = {
            "EURUSD": bars_from(path(300, 0.0008)),
            "GBPUSD": bars_from(path(300, 0.0004)),
            "USDJPY": bars_from(path(300, 0.0002)),
        }
        state = currency_strength_state(pair_bars, AS_OF)
        self.assertTrue(state["available"])
        self.assertEqual(state["currencies"], ["EUR", "GBP", "JPY", "USD"])
        self.assertTrue(state["coverage"]["cross_section"])
        self.assertTrue(state["coverage"]["ranking_informative"])
        self.assertEqual(state["guard"]["redundant_pairs"], [])
        self.assertEqual(state["guard"]["independent_rank"], 3)
        for horizon in state["horizons"].values():
            self.assertEqual(horizon["ranking"], ["EUR", "GBP", "USD", "JPY"])
            ranks = [horizon["vector"][currency]["rank"] for currency in ("EUR", "GBP", "USD", "JPY")]
            self.assertEqual(ranks, [1, 2, 3, 4])

    def test_reversed_duplicate_pair_is_dropped_from_the_vector(self):
        closes = path(300, 0.001)
        reversed_closes = [1.0 / value for value in closes]
        state = currency_strength_state(
            {"EURUSD": bars_from(closes), "USDEUR": bars_from(reversed_closes)}, AS_OF
        )
        self.assertTrue(state["available"])
        self.assertEqual(len(state["guard"]["duplicates"]), 1)
        self.assertEqual(state["coverage"]["pairs_available"], ["EURUSD"])
        self.assertEqual(state["currencies"], ["EUR", "USD"])

    def test_no_single_merged_score_field_is_published(self):
        state = currency_strength_state({"EURUSD": bars_from(path(300, 0.001))}, AS_OF)
        self.assertNotIn("score", state)
        self.assertNotIn("strength", state)
        self.assertNotIn("overall", state)

    def test_record_satisfies_the_schema(self):
        state = currency_strength_state({"EURUSD": bars_from(path(300, 0.001))}, AS_OF)
        validate(dict(state, schema=STRENGTH_STATE, schema_version=1))


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daily = json.loads(
            (FIXTURES / "mt5_eurusd_d1_long.json").read_text(encoding="utf-8")
        )["bars"]
        cls.state = currency_strength_state({"EURUSD": cls.daily}, AS_OF, StrengthSpec())

    def test_every_horizon_is_published(self):
        self.assertTrue(self.state["available"])
        self.assertEqual(set(self.state["horizons"]), {"1w", "1m", "3m"})
        self.assertEqual(self.state["observations"], 1500)

    def test_both_sides_are_measured_separately_and_symmetrically(self):
        for horizon in self.state["horizons"].values():
            vector = horizon["vector"]
            self.assertEqual(vector["EUR"]["rank"] + vector["USD"]["rank"], 3)
            self.assertAlmostEqual(
                vector["EUR"]["strength_pct"] + vector["USD"]["strength_pct"], 0.0, places=2
            )
            self.assertAlmostEqual(
                horizon["dispersion_pct"], abs(vector["EUR"]["strength_pct"]) * 2, places=2
            )
            pair = horizon["pairs"]["EURUSD"]
            self.assertAlmostEqual(
                pair["return_pct"], vector["EUR"]["strength_pct"] - vector["USD"]["strength_pct"], places=2
            )

    def test_guard_and_coverage_on_real_capture(self):
        guard_info = self.state["guard"]
        self.assertEqual(guard_info["independent_rank"], 1)
        self.assertEqual(guard_info["redundant_pairs"], [])
        for row in guard_info["exposure"].values():
            self.assertAlmostEqual(row["total_weight"], 1.0)
        coverage = self.state["coverage"]
        self.assertEqual(coverage["pairs_available"], ["EURUSD"])
        self.assertEqual(coverage["pairs_missing_count"], 44)
        self.assertFalse(coverage["cross_section"])

    def test_stability_is_a_share_between_zero_and_one(self):
        for horizon in self.state["horizons"].values():
            stability = horizon["stability"]
            self.assertTrue(stability["available"])
            self.assertGreaterEqual(stability["same_order_share"], 0.0)
            self.assertLessEqual(stability["same_order_share"], 1.0)
            self.assertGreaterEqual(stability["flips"], 0)
            self.assertLessEqual(stability["window"], 252)

    def test_past_state_does_not_change_when_later_bars_arrive(self):
        earlier = "2026-06-30"
        from_full = currency_strength_state({"EURUSD": self.daily}, earlier, StrengthSpec())
        truncated = [bar for bar in self.daily if bar["time"][:10] <= earlier]
        from_truncated = currency_strength_state({"EURUSD": truncated}, earlier, StrengthSpec())
        self.assertTrue(from_full["available"])
        self.assertEqual(
            json.dumps(from_full, sort_keys=True), json.dumps(from_truncated, sort_keys=True)
        )

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=STRENGTH_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
