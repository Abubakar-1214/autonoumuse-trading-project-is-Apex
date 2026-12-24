"""Layer 02 — spread state tests, plus one run over real broker bars.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The numbers asserted here are the ones a backtest lives or dies by: one lot of
gold at a 200-point spread costs 20 USD a round trip, and a strategy measured at
the mid never sees it.
"""

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "02_microstructure" / "05_spread_state"))

import apexpath

apexpath.bootstrap(ROOT)

from spread import (
    SESSION_UNKNOWN,
    SpreadSpec,
    analyse,
    cost_table,
    label_session,
    round_trip_cost,
    spread_bps,
    spread_price,
)

BROKER = json.loads(
    (
        ROOT
        / "01_integrity"
        / "07_instrument_intel"
        / "instruments"
        / "brokers"
        / "exness.json"
    ).read_text(encoding="utf-8")
)

GOLD = SpreadSpec(
    symbol="XAUUSDm", point=Decimal("0.001"), contract_size=Decimal("100"), digits=3
)
EURUSD = SpreadSpec(
    symbol="EURUSDm", point=Decimal("0.00001"), contract_size=Decimal("100000"), digits=5
)

GOLD_FIXTURE = ROOT / "tests" / "fixtures" / "mt5_xauusd_m1.json"


def bar(time, spread, close=3730.0):
    return {
        "time": time,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "tick_volume": 10,
        "spread": spread,
        "real_volume": 0,
    }


class TestConversions(unittest.TestCase):
    def test_points_become_price(self):
        self.assertEqual(spread_price(200, GOLD), Decimal("0.200"))

    def test_a_pip_is_ten_points_on_five_digits(self):
        self.assertEqual(spread_price(6, EURUSD), Decimal("0.000060"))
        self.assertEqual(spread_price(10, EURUSD), Decimal("0.000100"))

    def test_basis_points(self):
        self.assertAlmostEqual(spread_bps(Decimal("0.200"), 3730.0), 0.5362, places=4)

    def test_zero_mid_does_not_divide_by_zero(self):
        self.assertEqual(spread_bps(Decimal("0.2"), 0), 0.0)


class TestCost(unittest.TestCase):
    def test_one_gold_lot_costs_twenty_dollars_round_trip(self):
        self.assertEqual(round_trip_cost(Decimal("0.200"), GOLD, 1), Decimal("20.00"))

    def test_a_micro_lot_costs_twenty_cents(self):
        self.assertEqual(round_trip_cost(Decimal("0.200"), GOLD, "0.01"), Decimal("0.20"))

    def test_eurusd_lot_costs_six_dollars(self):
        cost = round_trip_cost(spread_price(6, EURUSD), EURUSD, 1)
        self.assertEqual(cost, Decimal("6.000000"))

    def test_cost_scales_linearly_with_size(self):
        one = round_trip_cost(Decimal("0.200"), GOLD, 1)
        ten = round_trip_cost(Decimal("0.200"), GOLD, 10)
        self.assertEqual(ten, one * 10)


class TestSessions(unittest.TestCase):
    def test_afternoon_utc_is_london(self):
        self.assertEqual(label_session("2026-12-18T13:00:00Z"), "London")

    def test_midnight_utc_is_tokyo(self):
        self.assertEqual(label_session("2026-12-18T01:00:00Z"), "Tokyo")

    def test_saturday_is_off_session(self):
        self.assertEqual(label_session("2026-12-19T13:00:00Z"), SESSION_UNKNOWN)


class TestAnalyse(unittest.TestCase):
    def test_spread_never_left_in_points(self):
        report = analyse([bar("2026-12-18T13:00:00Z", 200)], GOLD)
        self.assertEqual(report["rows"][0]["spread_price"], 0.2)
        self.assertIn("spread_bps", report["rows"][0])

    def test_baseline_is_per_session_not_global(self):
        bars = [
            bar("2026-12-18T01:00:00Z", 150),  # Tokyo, tight
            bar("2026-12-18T02:00:00Z", 150),
            bar("2026-12-18T13:00:00Z", 300),  # London, wider
            bar("2026-12-18T14:00:00Z", 300),
        ]
        report = analyse(bars, GOLD)
        self.assertEqual(report["baselines"]["Tokyo"]["median_points"], 150)
        self.assertEqual(report["baselines"]["London"]["median_points"], 300)

    def test_widening_against_the_session_baseline(self):
        bars = [bar("2026-12-18T13:00:00Z", 200) for _ in range(9)]
        bars.append(bar("2026-12-18T14:00:00Z", 500))
        report = analyse(bars, GOLD, widen_factor=2.0)
        self.assertEqual(len(report["widenings"]), 1)
        self.assertEqual(report["widenings"][0]["spread_points"], 500)

    def test_a_tight_market_produces_no_alerts(self):
        bars = [bar("2026-12-18T13:00:00Z", 200) for _ in range(10)]
        self.assertEqual(analyse(bars, GOLD)["widenings"], [])

    def test_empty_input_is_handled(self):
        report = analyse([], GOLD)
        self.assertEqual(report["bars"], 0)
        self.assertIsNone(report["spread_points_median"])


class TestCostTable(unittest.TestCase):
    def test_table_covers_micro_to_full_lot(self):
        report = analyse([bar("2026-12-18T13:00:00Z", 200)], GOLD)
        table = cost_table(report)
        self.assertEqual([row["lots"] for row in table], ["0.01", "0.1", "1"])
        self.assertEqual(table[-1]["cost_quote"], 20.0)


class TestRealBrokerData(unittest.TestCase):
    """A real 200-bar capture from the local terminal on 2026-12-18."""

    def setUp(self):
        from mt5_connector import Mt5Connector

        raw = GOLD_FIXTURE.read_bytes()
        connector = Mt5Connector("XAUUSD", broker_symbol="XAUUSDm", fixture=raw)
        self.bars = connector.parse(raw)["bars"]
        self.report = analyse(self.bars, GOLD)

    def test_capture_is_two_hundred_bars(self):
        self.assertEqual(self.report["bars"], 200)

    def test_broker_quoted_the_same_spread_throughout(self):
        self.assertEqual(self.report["spread_points_median"], 200)
        self.assertEqual(self.report["widenings"], [])

    def test_cost_per_lot_matches_the_broker_spec(self):
        self.assertEqual(self.report["cost_per_lot_round_trip"], 20.0)

    def test_spec_matches_the_broker_file(self):
        entry = BROKER["symbols"]["XAUUSD"]
        self.assertEqual(GOLD.point, Decimal(entry["point"]))
        self.assertEqual(GOLD.contract_size, Decimal(entry["contract_size"]))
        self.assertEqual(GOLD.digits, entry["digits"])


if __name__ == "__main__":
    unittest.main()
