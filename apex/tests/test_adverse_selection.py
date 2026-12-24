"""Layer 02 — adverse selection tests, including the volatility trap.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The most important test here is `test_a_falling_market_is_not_toxicity`. Raw
markout is negative in both of these scenarios, and only one of them means the
maker was picked off. A module that cannot tell them apart would pause trading on
every trend day.
"""

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from adverse import (  # noqa: E402
    BENIGN,
    INCONCLUSIVE,
    NEUTRAL,
    TOXIC,
    MarkoutSpec,
    aggressor_side,
    fills_from_bars,
    horizon_returns,
    markouts,
    run,
    sample_bias,
    summarise,
)
from mt5_connector import Mt5Connector  # noqa: E402
from records import ADVERSE_SCORE, validate  # noqa: E402

UTC = timezone.utc
START = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
GOLD_FIXTURE = ROOT / "tests" / "fixtures" / "mt5_xauusd_m1.json"
SPREAD_POINTS = 20
POINT = 0.001


def bar(moment, open_, close, spread=SPREAD_POINTS):
    return {
        "time": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": open_,
        "high": max(open_, close),
        "low": min(open_, close),
        "close": close,
        "spread": spread,
        "tick_volume": 100,
        "real_volume": 0,
    }


def series_from_closes(closes):
    rows = []
    for index, close in enumerate(closes):
        # The first bar still needs a direction, or it produces no fill at all.
        previous = closes[index - 1] if index else round(close - 0.001, 3)
        rows.append(bar(START + timedelta(minutes=index), previous, close))
    return rows


def falling_market(count=40):
    """Bars that close on their high, in a market that keeps falling."""
    closes = []
    price = 2000.0
    for index in range(count):
        price -= 1.0 if index % 3 else 1.4
        closes.append(round(price, 3))
    return series_from_closes(closes)


def picked_off(count=40):
    """Buys at every top and sells at every bottom, in a market going nowhere."""
    closes = [1998.0]
    for index in range(1, count):
        closes.append(2002.0 if index % 2 else 2000.0)
    return series_from_closes(closes)


def grinding_up(count=40):
    """Every bar closes on its high in an uptrend: the aggressor is right and still pays."""
    return series_from_closes([2000.0 + index for index in range(count)])


class TestFills(unittest.TestCase):
    def test_aggressor_side_follows_the_close(self):
        self.assertEqual(aggressor_side(bar(START, 2000, 2002)), 1)
        self.assertEqual(aggressor_side(bar(START, 2002, 2000)), -1)

    def test_flat_bar_has_no_side(self):
        flat = bar(START, 2000, 2000)
        self.assertEqual(aggressor_side(flat), 0)
        self.assertEqual(fills_from_bars([flat], MarkoutSpec(point=POINT)), [])

    def test_buy_pays_the_ask_and_sell_hits_the_bid(self):
        spec = MarkoutSpec(point=POINT)
        fills = fills_from_bars([bar(START, 2000, 2002), bar(START, 2002, 2000)], spec)
        half = SPREAD_POINTS * POINT / 2
        self.assertAlmostEqual(fills[0]["fill"], 2002 + half, places=6)
        self.assertAlmostEqual(fills[1]["fill"], 2000 - half, places=6)


class TestMarkout(unittest.TestCase):
    def test_markout_is_measured_from_the_crossed_price(self):
        spec = MarkoutSpec(point=POINT)
        rows = markouts(series_from_closes([2000.0, 2002.0, 2004.0]), spec, 1)
        self.assertGreater(rows[0]["markout_bps"], 0)
        self.assertLess(rows[0]["markout_bps"], 2002.0 / 2000.0 * 100.0)

    def test_horizon_returns_are_unbiased_across_both_directions(self):
        bars = picked_off()
        benchmark = horizon_returns(bars, 1)
        self.assertGreater(benchmark["n"], 20)
        self.assertLess(abs(benchmark["mean_bps"]), 1.0)
        self.assertGreater(benchmark["sigma_bps"], 1.0)


class TestVerdicts(unittest.TestCase):
    def test_buys_at_the_tops_are_toxic(self):
        scores = summarise(picked_off(), MarkoutSpec(point=POINT))
        short = next(s for s in scores if s["horizon_bars"] == 1)
        self.assertEqual(short["verdict"], TOXIC)
        self.assertLess(short["excess_in_sigma"], 0)
        self.assertGreaterEqual(short["adverse_share"], 0.55)

    def test_an_uptrend_is_not_toxicity(self):
        # Buys into a rising market: the taker earns the move, the maker pays the
        # half spread and no more. That is not being picked off.
        scores = summarise(grinding_up(), MarkoutSpec(point=POINT))
        short = next(s for s in scores if s["horizon_bars"] == 1)
        self.assertGreater(short["mean_markout_bps"], 0)
        self.assertEqual(short["verdict"], NEUTRAL)

    def test_excess_is_the_markout_minus_the_matched_benchmark(self):
        for score in summarise(falling_market(), MarkoutSpec(point=POINT)):
            self.assertAlmostEqual(
                score["excess_bps"],
                score["mean_markout_bps"] - score["benchmark_mean_bps"],
                places=2,
            )

    def test_the_proxy_is_structurally_pessimistic(self):
        # The aggressor is read off the close's position in the bar, so in a
        # symmetric market it is always assumed to have crossed at the worse end.
        # Raw markout is therefore negative by construction, which is exactly why
        # the verdict runs on excess, not on the raw number.
        scores = summarise(picked_off(), MarkoutSpec(point=POINT))
        self.assertLess(scores[0]["mean_markout_bps"], 0)
        self.assertLess(abs(scores[0]["benchmark_mean_bps"]), 1.0)

    def test_too_few_fills_is_inconclusive_not_a_verdict(self):
        scores = summarise(picked_off(count=6), MarkoutSpec(point=POINT, min_samples=20))
        short = next(s for s in scores if s["horizon_bars"] == 1)
        self.assertEqual(short["verdict"], INCONCLUSIVE)

    def test_overall_never_upgrades_a_single_horizon(self):
        report = run(falling_market(), "XAUUSD", MarkoutSpec(point=POINT))
        verdicts = {s["verdict"] for s in report["scores"]}
        if TOXIC not in verdicts:
            self.assertNotEqual(report["overall"], TOXIC)

    def test_benign_when_the_fill_side_beats_the_benchmark(self):
        # Sells into a falling market: the maker's side is right and the benchmark
        # is working against everyone else, so excess comes out positive.
        scores = summarise(falling_market(), MarkoutSpec(point=POINT))
        short = next(s for s in scores if s["horizon_bars"] == 1)
        self.assertGreater(short["excess_bps"], 0)
        self.assertEqual(short["verdict"], BENIGN)


class TestSampleBias(unittest.TestCase):
    def test_every_bar_with_a_side_is_used(self):
        bias = sample_bias(picked_off(), MarkoutSpec(point=POINT))
        self.assertEqual(bias["coverage"], 1.0)
        self.assertIn("unconditioned on outcome", bias["selection"])
        self.assertEqual(bias["buys"] + bias["sells"], bias["fills"])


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
        gold = broker["symbols"]["XAUUSD"]
        raw = GOLD_FIXTURE.read_bytes()
        cls.bars = Mt5Connector(
            "XAUUSD", broker_symbol=gold["broker_symbol"], fixture=raw
        ).parse(raw)["bars"]
        cls.report = run(cls.bars, "XAUUSD", MarkoutSpec(point=float(gold["point"])))

    def test_every_report_declares_its_proxy_and_resolution(self):
        self.assertEqual(self.report["resolution"], "M1")
        self.assertEqual(self.report["fill_source"], "quote_cross_proxy")
        self.assertIn("tick path", self.report["sub_minute_horizons"])

    def test_three_horizons_scored(self):
        self.assertEqual([s["horizon_bars"] for s in self.report["scores"]], [1, 5, 15])
        self.assertTrue(all(s["n"] > 150 for s in self.report["scores"]))

    def test_real_market_was_not_toxic(self):
        self.assertEqual(self.report["overall"], NEUTRAL)
        long_horizon = next(s for s in self.report["scores"] if s["horizon_bars"] == 15)
        self.assertEqual(long_horizon["verdict"], BENIGN)
        self.assertGreater(long_horizon["excess_bps"], 0)

    def test_scores_satisfy_the_record_schema(self):
        for score in self.report["scores"]:
            record = dict(
                score,
                instrument="XAUUSD",
                resolution=self.report["resolution"],
                fill_source=self.report["fill_source"],
                schema=ADVERSE_SCORE,
                schema_version=1,
            )
            self.assertEqual(validate(record)["schema"], ADVERSE_SCORE)


if __name__ == "__main__":
    unittest.main()
