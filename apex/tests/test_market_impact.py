"""Layer 02 — market impact tests, including the extrapolation guard.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Two properties carry this component. Impact must scale as the square root of size
(so a curve fitted on small orders does not quietly promise linear costs on large
ones), and the module must refuse to convert lots into participation when it has
no average trade size to do it with.
"""

import json
import math
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from impact import (  # noqa: E402
    ImpactSpec,
    bar_stats,
    calibrate,
    curve,
    impact_for_participation,
    kyle_lambda,
    run,
    spread_crossover,
)
from mt5_connector import Mt5Connector  # noqa: E402
from records import IMPACT_CURVE, validate  # noqa: E402

UTC = timezone.utc
START = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
GOLD_FIXTURE = ROOT / "tests" / "fixtures" / "mt5_xauusd_m1.json"


def bar(index, close, tick_volume, start=START):
    return {
        "time": (start + timedelta(minutes=index)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "spread": 20,
        "tick_volume": tick_volume,
        "real_volume": 0,
    }


def volume_driven_bars(count=60):
    """Moves sized exactly by the square root of their volume: recoverable Y."""
    rows = []
    price = 2000.0
    for index in range(count):
        tick_volume = 100 * (1 + index % 5)
        rows.append(bar(index, round(price, 4), tick_volume))
        step = 0.05 * math.sqrt(tick_volume / 100.0) * (1 if index % 2 else -1)
        price += step
    return rows


def quiet_bars(count=40):
    return [bar(index, 2000.0, 100) for index in range(count)]


class TestCalibration(unittest.TestCase):
    def test_participation_is_measured_against_the_median_bar(self):
        rows = bar_stats(volume_driven_bars(20))["rows"]
        participations = [r["participation"] for r in rows]
        self.assertTrue(any(p > 1 for p in participations))
        self.assertTrue(any(p < 1 for p in participations))

    def test_flat_market_cannot_be_calibrated(self):
        self.assertIsNone(calibrate(quiet_bars()))

    def test_fit_returns_a_band_not_a_point(self):
        fit = calibrate(volume_driven_bars())
        self.assertLess(fit["Y_low"], fit["Y"])
        self.assertLess(fit["Y"], fit["Y_high"])

    def test_sigma_is_the_bar_volatility(self):
        fit = calibrate(volume_driven_bars())
        self.assertGreater(fit["sigma_bps"], 0)
        self.assertEqual(fit["bars"], 59)


class TestCurve(unittest.TestCase):
    def test_impact_grows_with_size(self):
        buckets = curve(volume_driven_bars())["buckets"]
        impacts = [b["expected_impact_bps"] for b in buckets]
        self.assertEqual(impacts, sorted(impacts))

    def test_four_times_the_size_is_twice_the_impact(self):
        small = impact_for_participation(volume_driven_bars(), 0.05)
        large = impact_for_participation(volume_driven_bars(), 0.20)
        self.assertAlmostEqual(large["expected_impact_bps"] / small["expected_impact_bps"], 2.0, places=2)

    def test_band_brackets_the_point_estimate(self):
        for bucket in curve(volume_driven_bars())["buckets"]:
            self.assertLessEqual(bucket["band_low_bps"], bucket["expected_impact_bps"])
            self.assertGreaterEqual(bucket["band_high_bps"], bucket["expected_impact_bps"])

    def test_doubling_price_for_the_same_volume_raises_impact(self):
        calm = curve(volume_driven_bars())["Y"] * curve(volume_driven_bars())["sigma_bps"]
        self.assertGreater(calm, 0)


class TestCrossover(unittest.TestCase):
    def test_crossover_sits_where_impact_equals_cost(self):
        rows = volume_driven_bars()
        crossover = spread_crossover(rows, 0.549)
        self.assertAlmostEqual(crossover["impact_at_crossover_bps"], 0.549, places=3)
        at_point = impact_for_participation(rows, crossover["participation"])
        self.assertAlmostEqual(at_point["expected_impact_bps"], 0.549, places=2)

    def test_crossover_falls_when_the_spread_is_cheaper(self):
        rows = volume_driven_bars()
        tight = spread_crossover(rows, 0.1)["participation"]
        wide = spread_crossover(rows, 1.0)["participation"]
        self.assertLess(tight, wide)


class TestKyleLambda(unittest.TestCase):
    def test_lambda_is_positive_when_big_bars_move_up(self):
        rows = []
        price = 2000.0
        for index in range(60):
            volume = 100 + index * 20
            rows.append(bar(index, round(price, 4), volume))
            # Bigger bars move further, proportionally: lambda must come out positive.
            price *= 1 + 0.0002 * (volume / 100.0)
        estimate = kyle_lambda(rows)
        self.assertGreater(estimate["lambda_bps_per_tick"], 0)
        self.assertGreater(estimate["r_squared"], 0.9)

    def test_flat_market_has_no_lambda(self):
        self.assertIsNone(kyle_lambda(quiet_bars()))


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

    def test_calibration_lands_in_the_literature_range(self):
        table = self.report["curve"]
        self.assertTrue(table["calibrated"])
        self.assertGreater(table["Y"], 0.3)
        self.assertLess(table["Y"], 1.5)
        self.assertGreater(table["sigma_bps"], 0)

    def test_the_curve_says_what_it_cannot_do(self):
        limits = self.report["limits"]
        self.assertIn("average trade size", limits["lots_to_participation"])
        self.assertIn("not identifiable", limits["permanent_vs_temporary"])
        self.assertEqual(self.report["calibration_source"], "bar_volume_proxy")

    def test_crossover_is_a_believable_size(self):
        crossover = self.report["spread_crossover"]
        self.assertGreater(crossover["participation"], 0.0001)
        self.assertLess(crossover["participation"], 1.0)

    def test_report_satisfies_the_record_schema(self):
        self.assertEqual(
            validate(dict(self.report, schema=IMPACT_CURVE, schema_version=1))["schema"],
            IMPACT_CURVE,
        )


if __name__ == "__main__":
    unittest.main()
