"""Layer 02 — order-flow tests, including the after-cost verdict.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The point of these tests is not that the estimate is accurate. It is that the
estimate always arrives with its proxy names, its uncertainty range and its
broker-only scope, and that nobody can read a single number out of it and mistake
it for market volume.
"""

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))

import apexpath

apexpath.bootstrap(ROOT)

from mt5_connector import Mt5Connector  # noqa: E402
from order_flow import (  # noqa: E402
    BROKER_ONLY,
    PROXIES,
    FlowSpec,
    after_costs,
    bvc,
    clv,
    estimate,
    run,
    signed_series,
    stability,
    tick_rule_signs,
)

UTC = timezone.utc
START = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
GOLD_FIXTURE = ROOT / "tests" / "fixtures" / "mt5_xauusd_m1.json"


def bar(moment, open_, high, low, close, tick_volume=100):
    return {
        "time": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "spread": 20,
        "tick_volume": tick_volume,
        "real_volume": 0,
    }


def rising(count, step_minutes=1):
    """Bars that open at the low and close at the high: every proxy says buy."""
    return [
        bar(START + timedelta(minutes=step_minutes * i), 2000 + i, 2001 + i, 2000 + i, 2001 + i)
        for i in range(count)
    ]


def falling(count, step_minutes=1):
    return [
        bar(START + timedelta(minutes=step_minutes * i), 2001 - i, 2001 - i, 2000 - i, 2000 - i)
        for i in range(count)
    ]


class TestProxies(unittest.TestCase):
    def test_clv_is_extreme_at_range_edges(self):
        self.assertAlmostEqual(clv(bar(START, 2000, 2001, 2000, 2001)), 1.0)
        self.assertAlmostEqual(clv(bar(START, 2001, 2001, 2000, 2000)), -1.0)
        self.assertAlmostEqual(clv(bar(START, 2000.5, 2001, 2000, 2000.5)), 0.0)

    def test_flat_bar_is_zero_not_undefined(self):
        flat = bar(START, 2000, 2000, 2000, 2000)
        self.assertEqual(clv(flat), 0.0)
        self.assertEqual(bvc(flat), 0.0)

    def test_tick_rule_carries_the_last_sign_through_a_tie(self):
        bars = [
            bar(START, 2000, 2001, 1999, 2000),
            bar(START + timedelta(minutes=1), 2000, 2001, 1999, 2001),
            bar(START + timedelta(minutes=2), 2001, 2002, 2000, 2001),
        ]
        self.assertEqual(tick_rule_signs(bars), [0, 1, 1])

    def test_signed_series_scales_by_tick_volume(self):
        rows = signed_series(rising(2))
        self.assertEqual(rows[0]["tick_volume"], 100)
        self.assertEqual(rows[0]["clv"], 100.0)


class TestEstimate(unittest.TestCase):
    def test_rising_bars_read_as_buying(self):
        record = estimate(rising(30), "XAUUSD")[0]
        for proxy in PROXIES:
            self.assertGreater(record["proxies"][proxy], 0.0)
        self.assertGreater(record["imbalance"], 0.9)
        self.assertFalse(record["disagreement"])

    def test_falling_bars_read_as_selling(self):
        record = estimate(falling(30), "XAUUSD")[0]
        self.assertLess(record["imbalance"], -0.9)

    def test_every_record_names_its_proxy_and_scope(self):
        record = estimate(rising(30), "XAUUSD")[0]
        self.assertEqual(record["proxies_used"], list(PROXIES))
        self.assertEqual(record["scope"], BROKER_ONLY)
        self.assertEqual(record["volume_basis"], "broker tick count, not market volume")
        self.assertIn("basis", record["uncertainty"])

    def test_proxies_disagreeing_is_flagged(self):
        # Body up, close near the low: tick_rule says buy, clv says sell.
        conflict = bar(START, 2000.0, 2005.0, 1999.0, 2000.2)
        record = estimate([conflict], "XAUUSD")[0]
        self.assertGreater(record["proxies"]["tick_rule"] + record["proxies"]["clv"], -2.0)
        self.assertTrue(record["disagreement"] or record["uncertainty"]["spread"] > 0.5)

    def test_uncertainty_brackets_the_consensus(self):
        record = estimate(rising(30), "XAUUSD")[0]
        low = record["uncertainty"]["low"]
        high = record["uncertainty"]["high"]
        self.assertLessEqual(low, record["imbalance"])
        self.assertGreaterEqual(high, record["imbalance"])

    def test_windows_split_on_the_clock(self):
        records = estimate(rising(30), "XAUUSD", FlowSpec(window_minutes=15))
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["window_start"], "2026-12-15T10:00:00Z")
        self.assertEqual(records[1]["window_start"], "2026-12-15T10:15:00Z")


class TestAfterCosts(unittest.TestCase):
    def test_a_signal_that_cannot_pay_the_spread_is_reported_as_such(self):
        records = [
            {"window_start": "2026-12-15T10:00:00Z", "window_end": "2026-12-15T10:14:00Z",
             "imbalance": 0.5, "close": 2000.0, "bars": 15},
            {"window_start": "2026-12-15T10:15:00Z", "window_end": "2026-12-15T10:29:00Z",
             "imbalance": 0.5, "close": 2000.01, "bars": 15},
        ]
        verdict = after_costs(records, cost_bps=0.549)
        self.assertEqual(verdict["windows"], 1)
        self.assertAlmostEqual(verdict["mean_gross_bps"], 0.05, places=2)
        self.assertFalse(verdict["worth_trading"])

    def test_a_large_move_can_clear_the_spread(self):
        records = [
            {"window_start": "2026-12-15T10:00:00Z", "window_end": "2026-12-15T10:14:00Z",
             "imbalance": 0.5, "close": 2000.0, "bars": 15},
            {"window_start": "2026-12-15T10:15:00Z", "window_end": "2026-12-15T10:29:00Z",
             "imbalance": -0.5, "close": 2002.0, "bars": 15},
        ]
        verdict = after_costs(records, cost_bps=0.549)
        self.assertAlmostEqual(verdict["mean_gross_bps"], 10.0, places=1)
        self.assertTrue(verdict["worth_trading"])

    def test_crossing_a_day_boundary_is_not_scored(self):
        records = [
            {"window_start": "2026-12-15T23:45:00Z", "window_end": "2026-12-15T23:59:00Z",
             "imbalance": 0.5, "close": 2000.0, "bars": 15},
            {"window_start": "2026-12-16T00:00:00Z", "window_end": "2026-12-16T00:14:00Z",
             "imbalance": 0.5, "close": 2010.0, "bars": 15},
        ]
        self.assertEqual(after_costs(records, cost_bps=0.549)["windows"], 0)

    def test_stability_counts_sign_flips(self):
        records = [{"imbalance": v} for v in (0.4, -0.4, 0.4, 0.2)]
        result = stability(records)
        self.assertEqual(result["sign_flips"], 2)
        self.assertAlmostEqual(result["flip_rate"], 0.667, places=3)


class TestRealBars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        broker = json.loads(
            (
                ROOT
                / "01_integrity"
                / "07_instrument_intel"
                / "instruments"
                / "brokers"
                / "exness.json"
            ).read_text(encoding="utf-8")
        )
        symbol = broker["symbols"]["XAUUSD"]["broker_symbol"]
        raw = GOLD_FIXTURE.read_bytes()
        cls.bars = Mt5Connector("XAUUSD", broker_symbol=symbol, fixture=raw).parse(raw)["bars"]
        cls.report = run(cls.bars, "XAUUSD")

    def test_shape(self):
        self.assertEqual(self.report["bars"], 200)
        self.assertEqual(self.report["windows"], 14)
        self.assertEqual(self.report["scope"], BROKER_ONLY)

    def test_real_result_has_no_edge_after_costs(self):
        verdict = self.report["after_costs"]
        self.assertFalse(verdict["worth_trading"])
        self.assertLess(verdict["mean_net_bps"], 0)

    def test_every_real_record_is_attributable(self):
        for record in self.report["records"]:
            self.assertEqual(record["proxies_used"], list(PROXIES))
            self.assertEqual(record["scope"], BROKER_ONLY)
            self.assertLessEqual(record["uncertainty"]["low"], record["uncertainty"]["high"])


if __name__ == "__main__":
    unittest.main()
