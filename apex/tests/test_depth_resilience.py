"""Layer 02 — depth resilience tests: real ticks, and a window without a stress.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The synthetic tests plant a widening and check that recovery is measured. The real
capture tests check the opposite discipline: this window had no widening at all, so
the component must say "untested" rather than "resilient". An untested market is
not a safe one.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from records import RESILIENCE_REPORT, validate  # noqa: E402
from resilience import (  # noqa: E402
    ResilienceSpec,
    quote_gaps,
    resilience,
    run,
    series,
    spread_points,
    widenings,
)

FIXTURE = ROOT / "tests" / "fixtures" / "mt5_ticks_live.json"
POINTS = {"XAUUSDm": 0.001, "EURUSDm": 0.00001}


def ticks_from_spreads(spreads, step_ms=100, price=2000.0):
    """Ticks at a fixed cadence, one per spread in the list."""
    rows = []
    for index, spread_points in enumerate(spreads):
        half = spread_points * 0.001 / 2
        rows.append(
            {
                "ms": 1_797_000_000_000 + index * step_ms,
                "bid": round(price - half, 5),
                "ask": round(price + half, 5),
            }
        )
    return rows


class TestSpread(unittest.TestCase):
    def test_spread_is_price_difference_in_points(self):
        tick = {"ms": 0, "bid": 1999.9, "ask": 2000.1}
        self.assertAlmostEqual(spread_points(tick, 0.001), 200.0, places=3)

    def test_series_is_time_ordered(self):
        # Built newest-first, then reversed: the 10-point tick is the later one.
        rows = series(ticks_from_spreads([20, 10])[::-1], 0.001)
        self.assertEqual([r["spread"] for r in rows], [20.0, 10.0])


class TestWidenings(unittest.TestCase):
    def test_a_widening_is_detected_with_its_recovery(self):
        spreads = [20] * 20 + [100] * 5 + [20] * 20
        result = widenings(series(ticks_from_spreads(spreads), 0.001), ResilienceSpec(widen_factor=3.0))
        self.assertEqual(result["median_spread"], 20.0)
        self.assertEqual(len(result["episodes"]), 1)
        episode = result["episodes"][0]
        self.assertTrue(episode["recovered"])
        self.assertEqual(episode["recovery_ms"], 500)

    def test_a_widening_that_never_recovers_is_flagged(self):
        spreads = [20] * 40 + [100] * 10
        result = widenings(series(ticks_from_spreads(spreads), 0.001), ResilienceSpec())
        self.assertEqual(len(result["episodes"]), 1)
        self.assertFalse(result["episodes"][0]["recovered"])
        self.assertIsNone(result["episodes"][0]["recovery_ms"])

    def test_a_calm_window_has_no_episodes(self):
        result = widenings(series(ticks_from_spreads([20] * 50), 0.001), ResilienceSpec())
        self.assertEqual(result["episodes"], [])


class TestGaps(unittest.TestCase):
    def test_long_silences_are_counted_as_stale(self):
        rows = series(ticks_from_spreads([20] * 5, step_ms=100), 0.001)
        rows.append(dict(rows[-1], ms=rows[-1]["ms"] + 30_000))
        gaps = quote_gaps(rows, ResilienceSpec(stale_seconds=5))
        self.assertEqual(gaps["stale_episodes"], 1)
        self.assertGreaterEqual(gaps["max_ms"], 30_000)


class TestVerdicts(unittest.TestCase):
    def test_untested_is_not_resilient(self):
        report = resilience(series(ticks_from_spreads([20] * 60), 0.001))
        self.assertEqual(report["verdict"], "untested")
        self.assertIn("unmeasured", report["caveat"])

    def test_fast_recovery_reads_as_resilient(self):
        spreads = [20] * 20 + [100] * 3 + [20] * 20
        report = resilience(series(ticks_from_spreads(spreads, step_ms=100), 0.001))
        self.assertEqual(report["verdict"], "resilient")
        self.assertEqual(report["recovered_share"], 1.0)

    def test_unrecovered_widening_reads_as_fragile(self):
        spreads = [20] * 40 + [100] * 10
        report = resilience(series(ticks_from_spreads(spreads, step_ms=10_000), 0.001))
        self.assertEqual(report["verdict"], "fragile")

    def test_the_score_is_built_from_reported_parts(self):
        report = resilience(series(ticks_from_spreads([20] * 30), 0.001))
        self.assertIn("score_basis", report)
        self.assertLessEqual(report["resilience_score"], 1.0)
        self.assertGreaterEqual(report["resilience_score"], 0.0)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.report = run(doc["ticks"], list(doc["ticks"]), POINTS)
        cls.rows = {row["symbol"]: row for row in cls.report["symbols"]}

    def test_depth_is_reported_missing_with_evidence(self):
        self.assertFalse(self.report["depth_available"])
        self.assertIn("market_book_add", self.report["depth_evidence"])

    def test_capture_size_is_real(self):
        self.assertEqual(self.rows["XAUUSDm"]["ticks"], 2514)
        self.assertEqual(self.rows["EURUSDm"]["ticks"], 857)

    def test_a_window_without_stress_is_called_untested(self):
        self.assertEqual(self.report["measured_symbols"], 0)
        self.assertEqual(self.report["untested_symbols"], 2)
        self.assertEqual(self.rows["XAUUSDm"]["verdict"], "untested")

    def test_gold_spread_matches_the_bar_capture(self):
        self.assertAlmostEqual(self.rows["XAUUSDm"]["median_spread_points"], 200.0, places=3)

    def test_euro_silences_are_longer_than_gold(self):
        self.assertGreater(
            self.rows["EURUSDm"]["gaps"]["max_ms"], self.rows["XAUUSDm"]["gaps"]["max_ms"]
        )

    def test_records_satisfy_the_schema(self):
        for row in self.report["symbols"]:
            if row["verdict"] == "no_tick_capture":
                continue
            validate(
                dict(row, depth_available=self.report["depth_available"], schema=RESILIENCE_REPORT, schema_version=1)
            )

    def test_limits_are_attached(self):
        self.assertIn("order_book", self.report["limits"])
        self.assertIn("tick_history", self.report["limits"])


if __name__ == "__main__":
    unittest.main()
