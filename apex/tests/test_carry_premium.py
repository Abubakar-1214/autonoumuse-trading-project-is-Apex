"""Tests for 06_forecasting/05_carry_premium.

Sab se ahem: carry side ka net carry (broker swap) aur rate differential alag hain,
crash risk carry side ke loss tail par hai (raw return par nahi), aur as_of ke baad
ka data state nahi badal sakta.
"""

import datetime
import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "03_fx_forward"))
sys.path.insert(0, str(APEX / "04_rates" / "06_volatility"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))
sys.path.insert(0, str(APEX / "06_forecasting" / "05_carry_premium"))

from carry_premium import (  # noqa: E402
    LONG,
    NO_BENCHMARK,
    NO_POSITIVE,
    POSITIVE_BROKER,
    RATE_ONLY,
    SHORT,
    CarryPremiumSpec,
    _compound_pct,
    _max_drawdown_pct,
    _skew,
    carry_premium_state,
    carry_side,
    local_jump_map,
    round_trip_cost_pct,
    rows_from_bars,
)
from forward_carry import CarrySpec, carry_state, parse_estr  # noqa: E402
from records import CARRY_PREMIUM_STATE, validate  # noqa: E402
from risk_appetite import parse_fred  # noqa: E402
from volatility import vol_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"
CARRY_AS_OF = "2026-12-19"


def bars_from(prices, spread=8):
    start = datetime.date(2024, 1, 1)
    return [
        {
            "time": (start + datetime.timedelta(days=index)).isoformat() + "T00:00:00Z",
            "open": value,
            "high": value,
            "low": value,
            "close": value,
            "spread": spread,
        }
        for index, value in enumerate(prices)
    ]


def path_from_returns(returns, start=100.0):
    prices = [start]
    for value in returns:
        prices.append(prices[-1] * (1.0 + value))
    return prices


def churn_returns(count=160, drift=0.0002):
    out = []
    for index in range(count):
        out.append(drift + (0.0015 if index % 2 == 0 else -0.0015))
    return out


def jumpy_returns(count=200, up_index=60, down_index=130):
    out = churn_returns(count)
    out[up_index] = 0.04
    out[down_index] = -0.04
    return out


def carry_record(long_swap=0.0, short_swap=0.0, expected_long=None, as_of=CARRY_AS_OF, kind="fx_rate_carry"):
    return {
        "pair": "EURUSD",
        "as_of": as_of,
        "available": True,
        "kind": kind,
        "swap": {
            "available": True,
            "long": {"pct_per_year": long_swap, "pct_per_night": long_swap / 365.0},
            "short": {"pct_per_year": short_swap, "pct_per_night": short_swap / 365.0},
        },
        "rates": {"expected_long_carry_pct": expected_long},
        "deviation": {},
        "verdict": {"label": "test"},
        "uip": {"warning": "positive carry ka matlab appreciation nahi"},
        "limits": {"broker_not_interbank": "test broker swap, interbank nahi"},
    }


def vol_record(as_of=CARRY_AS_OF, jump_count=0, local_window=21, jump_z=4.0):
    return {
        "instrument": "EURUSD",
        "as_of": as_of,
        "available": True,
        "realized": {"short": 6.5, "long": 5.5},
        "regime": "normal",
        "expansion": {"label": "steady"},
        "jumps": {"count": jump_count, "share_of_variance": 0.08, "biggest": [], "recent": []},
        "implied": {"available": False},
        "spec": {"local_window": local_window, "jump_z": jump_z},
    }


def make_state(prices=None, carry=None, vol=None, as_of=AS_OF, spec=None, pair="EURUSD", point_size=0.001):
    prices = prices or path_from_returns(churn_returns())
    carry = carry if carry is not None else carry_record(-1.951, 0.0, -1.587)
    return carry_premium_state(
        pair, bars_from(prices), carry, vol, as_of, spec=spec or CarryPremiumSpec(), point_size=point_size
    )


class TestFeatures(unittest.TestCase):
    def test_rows_from_bars_drops_future_bars(self):
        bars = bars_from(path_from_returns([0.001] * 10))
        rows = rows_from_bars(bars, bars[5]["time"][:10])
        self.assertEqual(len(rows), 6)

    def test_round_trip_cost_comes_from_the_bar_spread(self):
        row = {"close": 1.11119, "spread_points": 8}
        self.assertAlmostEqual(round_trip_cost_pct(row, 0.00001), 2 * 8 * 0.00001 / 1.11119 * 100)
        self.assertIsNone(round_trip_cost_pct({"close": 100.0, "spread_points": None}, 0.001))

    def test_carry_side_follows_the_rate_differential(self):
        info = carry_side(carry_record(-1.951, 0.0, -1.587))
        self.assertEqual(info["side"], SHORT)
        self.assertEqual(info["basis"], "rate_differential")
        self.assertTrue(info["positive_rate"])
        self.assertFalse(info["positive_broker"])
        self.assertEqual(info["broker_pct_per_year"], 0.0)
        self.assertEqual(info["rate_pct_per_year"], 1.587)

    def test_carry_side_falls_back_to_broker_when_no_benchmark(self):
        info = carry_side(carry_record(-4.674, 0.0, None, kind="metal_storage_carry"))
        self.assertEqual(info["side"], SHORT)
        self.assertEqual(info["basis"], "broker_swap")
        self.assertFalse(info["rate_available"])
        self.assertIsNone(info["rate_pct_per_year"])

    def test_zero_differential_uses_the_broker_side(self):
        info = carry_side(carry_record(-0.5, -1.0, 0.0))
        self.assertEqual(info["side"], LONG)
        self.assertEqual(info["basis"], "broker_swap")

    def test_local_jump_map_flags_both_outliers_with_local_sigma(self):
        small = [0.0005 + (0.0002 if index % 2 else -0.0002) for index in range(40)]
        returns = small + [0.03] + small + [-0.03] + small[:10]
        rows = rows_from_bars(bars_from(path_from_returns(returns)))
        jumps = local_jump_map(rows, 21, 4.0)
        flagged = [date for date, info in jumps.items() if info["jump"]]
        self.assertEqual(flagged, [rows[41]["date"], rows[82]["date"]])

    def test_compound_drawdown_and_skew(self):
        self.assertAlmostEqual(_compound_pct([10.0, -10.0]), -1.0)
        self.assertAlmostEqual(_max_drawdown_pct([-10.0, 5.0]), -10.0)
        self.assertLess(_skew([0.01] * 30 + [-5.0]), 0.0)


class TestCarryState(unittest.TestCase):
    def test_rate_only_carry_is_labelled(self):
        state = make_state()
        self.assertTrue(state["available"])
        self.assertEqual(state["verdict"]["label"], RATE_ONLY)
        self.assertEqual(state["carry"]["side"], SHORT)
        self.assertEqual(state["net_carry"]["broker_minus_rate_bp"], -158.7)

    def test_positive_broker_carry_is_labelled(self):
        state = make_state(carry=carry_record(2.0, -1.0, 1.5))
        self.assertEqual(state["verdict"]["label"], POSITIVE_BROKER)
        self.assertEqual(state["carry"]["side"], LONG)
        self.assertTrue(state["net_carry"]["positive_broker"])

    def test_no_positive_carry_is_labelled(self):
        state = make_state(carry=carry_record(-0.5, -1.0, 0.0))
        self.assertEqual(state["verdict"]["label"], NO_POSITIVE)

    def test_no_benchmark_is_labelled_for_metal(self):
        state = make_state(carry=carry_record(-4.674, 0.0, None, kind="metal_storage_carry"))
        self.assertEqual(state["verdict"]["label"], NO_BENCHMARK)
        self.assertFalse(state["carry"]["rate_available"])
        self.assertIsNone(state["net_carry"]["rate_differential_pct_per_year"])

    def test_direction_mismatch_is_flagged(self):
        state = make_state(carry=carry_record(0.5, -0.5, -1.0))
        self.assertEqual(state["carry"]["side"], SHORT)
        self.assertFalse(state["carry"]["direction_agrees"])
        self.assertEqual(state["verdict"]["label"], RATE_ONLY)

    def test_short_carry_loses_on_up_days(self):
        returns = churn_returns()
        returns[80] = 0.04
        state = make_state(path_from_returns(returns))
        worst = state["performance"]["worst_day"]
        self.assertLess(worst["return_pct"], -3.5)
        self.assertEqual(worst["date"], rows_from_bars(bars_from(path_from_returns(returns)))[81]["date"])
        long_state = make_state(path_from_returns(returns), carry=carry_record(2.0, -1.0, 1.5))
        self.assertNotEqual(long_state["performance"]["worst_day"]["date"], worst["date"])

    def test_episodes_are_sorted_worst_first(self):
        state = make_state()
        episodes = state["crash_risk"]["episodes"]
        returns = [episode["return_pct"] for episode in episodes]
        self.assertEqual(returns, sorted(returns))
        self.assertEqual(episodes[0]["date"], state["performance"]["worst_day"]["date"])

    def test_adverse_jump_is_signed_against_carry(self):
        state = make_state(path_from_returns(jumpy_returns()))
        jumps = state["crash_risk"]["jumps"]
        self.assertEqual(jumps["total"], 2)
        self.assertEqual(jumps["against_carry"], 1)
        self.assertEqual(jumps["with_carry"], 1)
        adverse = jumps["adverse"][0]
        self.assertGreater(adverse["price_return_pct"], 0)
        self.assertLess(adverse["side_return_pct"], 0)

    def test_breakeven_nights_from_cost_and_daily_carry(self):
        state = make_state()
        cost = state["cost"]
        self.assertAlmostEqual(cost["round_trip_bps_median"], 1.6, places=1)
        expected = cost["round_trip_bps_median"] / 100.0 / (1.587 / 365.0)
        self.assertAlmostEqual(cost["breakeven_nights_rate"], round(expected, 1), places=1)
        self.assertIsNone(cost["breakeven_nights_broker"])

    def test_worst_day_in_years_of_rate_carry(self):
        returns = churn_returns()
        returns[80] = 0.04
        state = make_state(path_from_returns(returns))
        years = state["crash_risk"]["worst_day_as_years_of_carry"]
        self.assertIsNone(years["broker"])
        self.assertGreater(years["rate"], 2.0)

    def test_performance_totals_are_compounded(self):
        prices = path_from_returns([0.001] * 150)
        state = make_state(prices, carry=carry_record(2.0, -1.0, 1.5))
        price_total = (1.001 ** 150 - 1.0) * 100.0
        broker_total = ((1.001 + 2.0 / 365.0 / 100.0) ** 150 - 1.0) * 100.0
        self.assertAlmostEqual(state["performance"]["price_total_pct"], price_total, places=1)
        self.assertAlmostEqual(state["performance"]["broker_total_pct"], broker_total, places=1)

    def test_record_has_no_merged_carry_score(self):
        state = make_state()
        self.assertNotIn("score", state)
        self.assertNotIn("carry_score", state)
        self.assertIn("broker_pct_per_year", state["net_carry"])
        self.assertIn("rate_differential_pct_per_year", state["net_carry"])

    def test_missing_carry_record_is_unavailable(self):
        state = carry_premium_state(
            "EURUSD", bars_from(path_from_returns(churn_returns())), None, vol_record(),
            AS_OF, CarryPremiumSpec(), 0.001,
        )
        self.assertFalse(state["available"])
        self.assertIn("carry record", state["reason"])
        validate(dict(state, schema=CARRY_PREMIUM_STATE, schema_version=1))

    def test_carry_record_after_as_of_is_unavailable(self):
        state = make_state(carry=carry_record(-1.951, 0.0, -1.587, as_of="2026-12-21"))
        self.assertFalse(state["available"])
        self.assertIn("as_of", state["reason"])

    def test_short_history_is_unavailable(self):
        state = make_state(path_from_returns([0.001] * 40))
        self.assertFalse(state["available"])
        self.assertIn("bars", state["reason"])
        validate(dict(state, schema=CARRY_PREMIUM_STATE, schema_version=1))

    def test_stale_vol_record_only_marks_vol_context_unavailable(self):
        state = make_state(vol=vol_record(as_of="2026-12-21"))
        self.assertTrue(state["available"])
        self.assertFalse(state["vol_context"]["available"])
        self.assertIsNotNone(state["performance"]["worst_day"])

    def test_as_of_truncates_future_bars(self):
        prices = path_from_returns(churn_returns())
        cut_bars = bars_from(prices)
        as_of = cut_bars[120]["time"][:10]
        future = prices + [prices[-1] * 1.5, prices[-1] * 1.5, prices[-1] * 1.5]
        carry = carry_record(-1.951, 0.0, -1.587, as_of=as_of)
        vol = vol_record(as_of=as_of)
        state_cut = carry_premium_state(
            "EURUSD", cut_bars, carry, vol, as_of, CarryPremiumSpec(), 0.001
        )
        state_future = carry_premium_state(
            "EURUSD", bars_from(future), carry, vol, as_of, CarryPremiumSpec(), 0.001
        )
        self.assertEqual(state_cut["data_through"], as_of)
        self.assertEqual(state_cut["performance"], state_future["performance"])
        self.assertEqual(state_cut["crash_risk"], state_future["crash_risk"])

    def test_vol_record_jump_count_cross_check(self):
        state = make_state(path_from_returns(jumpy_returns()), vol=vol_record(jump_count=2))
        self.assertTrue(state["vol_context"]["matches_recomputed_jump_count"])
        mismatch = make_state(path_from_returns(jumpy_returns()), vol=vol_record(jump_count=5))
        self.assertFalse(mismatch["vol_context"]["matches_recomputed_jump_count"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.eurusd_bars = bars("mt5_eurusd_d1_long")
        cls.gold_bars = bars("mt5_xauusd_d1")

        swaps = json.loads((FIXTURES / "mt5_swaps.json").read_text(encoding="utf-8"))["symbols"]
        estr = parse_estr((FIXTURES / "ecb_estr_daily.csv").read_text(encoding="utf-8"))
        sofr = parse_fred(json.loads((FIXTURES / "fred_sofr.json").read_text(encoding="utf-8")))

        eurusd_carry = carry_state(
            "EURUSD", swaps["EURUSDm"], estr[-1][1], sofr[-1][1], CARRY_AS_OF,
            kind="fx_rate_carry", spec=CarrySpec(),
        )
        gold_carry = carry_state(
            "XAUUSD", swaps["XAUUSDm"], None, sofr[-1][1], CARRY_AS_OF,
            kind="metal_storage_carry", spec=CarrySpec(),
        )
        eurusd_vol = vol_state("EURUSD", cls.eurusd_bars, CARRY_AS_OF)
        gold_vol = vol_state("XAUUSD", cls.gold_bars, CARRY_AS_OF)

        cls.eurusd = carry_premium_state("EURUSD", cls.eurusd_bars, eurusd_carry, eurusd_vol, AS_OF)
        cls.gold = carry_premium_state("XAUUSD", cls.gold_bars, gold_carry, gold_vol, AS_OF)
        cls.eurusd_vol = eurusd_vol
        cls.gold_vol = gold_vol
        cls.eurusd_carry = eurusd_carry
        cls.gold_carry = gold_carry

    def test_both_pairs_are_available(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertEqual(state["period"], [state["period"][0], "2026-12-18"])

    def test_eurusd_carry_side_is_short_and_only_rates_pay(self):
        net = self.eurusd["net_carry"]
        self.assertEqual(self.eurusd["carry"]["side"], SHORT)
        self.assertEqual(self.eurusd["carry"]["basis"], "rate_differential")
        self.assertEqual(net["broker_pct_per_year"], 0.0)
        self.assertGreater(net["rate_differential_pct_per_year"], 1.0)
        self.assertFalse(net["positive_broker"])
        self.assertTrue(net["positive_rate"])
        self.assertEqual(self.eurusd["verdict"]["label"], RATE_ONLY)

    def test_gold_has_no_rate_benchmark(self):
        self.assertEqual(self.gold["verdict"]["label"], NO_BENCHMARK)
        self.assertFalse(self.gold["carry"]["rate_available"])
        self.assertIsNone(self.gold["net_carry"]["rate_differential_pct_per_year"])
        self.assertEqual(self.gold["carry"]["basis"], "broker_swap")

    def test_costs_and_breakeven(self):
        for state in (self.eurusd, self.gold):
            self.assertGreater(state["cost"]["round_trip_bps_median"], 0)
            self.assertLess(state["cost"]["round_trip_bps_median"], 10)
            self.assertIsNone(state["cost"]["breakeven_nights_broker"])
        self.assertGreater(self.eurusd["cost"]["breakeven_nights_rate"], 2.0)
        self.assertLess(self.eurusd["cost"]["breakeven_nights_rate"], 5.0)
        self.assertIsNone(self.gold["cost"]["breakeven_nights_rate"])

    def test_eurusd_crash_tail_and_jump_record(self):
        crash = self.eurusd["crash_risk"]
        self.assertEqual(crash["label"], "crash_tail_present")
        self.assertEqual(crash["jumps"]["total"], self.eurusd_vol["jumps"]["count"])
        self.assertTrue(crash["jumps"]["matches_vol_record_count"])
        self.assertGreater(crash["jumps"]["against_carry"], 0)
        worst = self.eurusd["performance"]["worst_day"]
        self.assertEqual(worst["date"], "2025-04-10")
        self.assertTrue(worst["is_jump"])
        self.assertGreater(crash["worst_day_as_years_of_carry"]["rate"], 1.0)

    def test_gold_crash_tail_is_on_the_short_side(self):
        crash = self.gold["crash_risk"]
        self.assertEqual(crash["label"], "crash_tail_present")
        self.assertEqual(crash["jumps"]["total"], self.gold_vol["jumps"]["count"])
        adverse = crash["jumps"]["adverse"]
        self.assertGreater(len(adverse), 0)
        for jump in adverse:
            self.assertLess(jump["side_return_pct"], 0)
            self.assertGreater(jump["price_return_pct"], 0)
        self.assertLess(self.gold["performance"]["worst_day"]["return_pct"], -5.0)

    def test_vol_context_matches_layer_04(self):
        self.assertTrue(self.eurusd["vol_context"]["available"])
        self.assertEqual(self.eurusd["vol_context"]["regime"], self.eurusd_vol["regime"])
        self.assertEqual(
            self.gold["vol_context"]["jump_count"], self.gold_vol["jumps"]["count"]
        )
        self.assertFalse(self.eurusd["vol_context"]["implied_available"])

    def test_report_satisfies_the_record_schema(self):
        for state in (self.eurusd, self.gold):
            validate(dict(state, schema=CARRY_PREMIUM_STATE, schema_version=1))

    def test_as_of_on_real_bars_cuts_history(self):
        carry = dict(self.eurusd_carry, as_of="2025-06-30")
        vol = dict(self.eurusd_vol, as_of="2025-06-30")
        state = carry_premium_state("EURUSD", self.eurusd_bars, carry, vol, "2025-06-30")
        self.assertTrue(state["available"])
        self.assertEqual(state["data_through"], "2025-06-30")
        self.assertLess(state["observations"], self.eurusd["observations"])

        early = dict(self.eurusd_carry, as_of="2025-06-30")
        stale = carry_premium_state("EURUSD", self.eurusd_bars, early, vol, "2025-06-29")
        self.assertFalse(stale["available"])
        self.assertIn("as_of", stale["reason"])


if __name__ == "__main__":
    unittest.main()
