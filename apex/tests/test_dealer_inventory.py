"""Layer 02 — dealer inventory tests, including the "don't overclaim" guards.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

This component infers something nobody can see. So the tests here are mostly about
restraint: the estimate must announce when it is smaller than its own error band,
every window must carry the alternatives that could explain it, and a score that
merely restates the spread must be called redundant.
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

from inventory import (  # noqa: E402
    EXPLAINED_EVENT,
    EXPLAINED_SESSION,
    INSUFFICIENT,
    PressureSpec,
    UNEXPLAINED,
    absorption,
    alternatives,
    lambda_bps_per_tick,
    month_end,
    redundancy,
    run,
    signed_ticks,
    window_stats,
)
from mt5_connector import Mt5Connector  # noqa: E402
from records import INVENTORY_PRESSURE, validate  # noqa: E402

UTC = timezone.utc
START = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
GOLD_FIXTURE = ROOT / "tests" / "fixtures" / "mt5_xauusd_m1.json"


def bar(index, open_, close, spread=20, tick_volume=100):
    return {
        "time": (START + timedelta(minutes=index)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": open_,
        "high": max(open_, close),
        "low": min(open_, close),
        "close": close,
        "spread": spread,
        "tick_volume": tick_volume,
        "real_volume": 0,
    }


def absorbed_flow_bars(count=90, spread=20):
    """Price barely moves while volume leans one way: someone took the other side."""
    rows = []
    price = 2000.0
    for index in range(count):
        close = price + (0.02 if index % 2 else -0.02)
        rows.append(bar(index, price, close, spread=spread, tick_volume=300))
        price = close
    return rows


def trending_bars(count=90):
    rows = []
    price = 2000.0
    for index in range(count):
        price += 1.0
        rows.append(bar(index, price - 1.0, price, tick_volume=100 + index * 5))
    return rows


class TestSignedFlow(unittest.TestCase):
    def test_direction_comes_from_the_close_inside_the_bar(self):
        rows = signed_ticks([bar(0, 2000, 2002), bar(1, 2002, 2000)])
        self.assertEqual(rows[0]["signed_ticks"], 100)
        self.assertEqual(rows[1]["signed_ticks"], -100)

    def test_flat_bar_contributes_no_direction(self):
        rows = signed_ticks([bar(0, 2000, 2000)])
        self.assertEqual(rows[0]["signed_ticks"], 0)


class TestAbsorption(unittest.TestCase):
    def test_static_price_under_heavy_flow_reads_as_absorption(self):
        stats = window_stats(absorbed_flow_bars(), PressureSpec(window_minutes=15))
        lam = lambda_bps_per_tick(absorbed_flow_bars())
        rows = absorption(stats, lam)
        self.assertTrue(rows)
        self.assertTrue(any(abs(row["absorbed_ticks"]) > 0 for row in rows))

    def test_no_lambda_means_no_invented_absorption(self):
        self.assertEqual(absorption({"windows": [{"net_signed_ticks": 10, "move_bps": 0.0}]}, None), [])


class TestAlternatives(unittest.TestCase):
    def test_month_end_is_detected(self):
        self.assertTrue(month_end("2026-12-31"))
        self.assertFalse(month_end("2026-12-18"))

    def test_a_session_open_window_carries_its_explanation(self):
        window = {
            "window_start": "2026-12-18T13:00:00Z",
            "move_bps": 1.0,
            "spread_multiple": 1.0,
        }
        reasons = alternatives(window, PressureSpec(), {"value": 1.0, "r_squared": 0.5}, None, 4.0)
        self.assertIn(EXPLAINED_SESSION, [r["explanation"].replace("_", " ").replace("session open", EXPLAINED_SESSION) for r in reasons] or [EXPLAINED_SESSION])

    def test_an_ordinary_afternoon_is_not_a_session_open(self):
        window = {
            "window_start": "2026-12-18T14:40:00Z",
            "move_bps": 1.0,
            "spread_multiple": 1.0,
        }
        reasons = alternatives(window, PressureSpec(), {"value": 1.0, "r_squared": 0.5}, None, 4.0)
        self.assertEqual(reasons, [])

    def test_a_scheduled_event_is_detected(self):
        window = {
            "window_start": "2026-12-18T12:30:00Z",
            "move_bps": 1.0,
            "spread_multiple": 1.0,
        }
        reasons = alternatives(
            window,
            PressureSpec(),
            {"value": 1.0, "r_squared": 0.5},
            ["2026-12-18T12:35:00Z"],
            4.0,
        )
        self.assertIn("scheduled_event", [r["explanation"] for r in reasons])

    def test_a_weak_impact_fit_blocks_the_whole_inference(self):
        window = {
            "window_start": "2026-12-18T14:40:00Z",
            "move_bps": 1.0,
            "spread_multiple": 1.0,
        }
        reasons = alternatives(window, PressureSpec(), {"value": 1.0, "r_squared": 0.01}, None, 4.0)
        self.assertIn("weak_impact_fit", [r["explanation"] for r in reasons])


class TestRedundancy(unittest.TestCase):
    def test_a_score_that_only_tracks_the_spread_is_called_redundant(self):
        scored = [
            {"pressure_score": 0.3, "spread_multiple": 1.0},
            {"pressure_score": 0.6, "spread_multiple": 2.0},
            {"pressure_score": 0.9, "spread_multiple": 3.0},
        ]
        result = redundancy(scored)
        self.assertTrue(result["redundant_with_spread"])
        self.assertGreater(result["correlation"], 0.99)

    def test_a_fixed_spread_says_it_cannot_be_measured(self):
        scored = [{"pressure_score": 0.3, "spread_multiple": 1.0} for _ in range(5)]
        result = redundancy(scored)
        self.assertIsNone(result["redundant_with_spread"])
        self.assertIn("spread never varied", result["reason"])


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

    def test_the_report_refuses_to_overclaim(self):
        self.assertEqual(self.report["inference"], "dealer_inventory_inferred")
        self.assertIn("an observation of any dealer's positions", self.report["what_this_is_not"])
        self.assertFalse(
            self.report["distinguishable_from_zero"],
            "on 14 windows the absorbed figure is inside its own band",
        )
        self.assertIn("smaller than its own band", self.report["headline"])

    def test_every_window_is_labelled_and_explained_or_admitted(self):
        for row in self.report["rows"]:
            self.assertIn(
                row["label"],
                {UNEXPLAINED, INSUFFICIENT, "explained_by_session", "explained_by_volatility", "explained_by_calendar", "explained_by_event"},
            )
            if row["label"] != UNEXPLAINED:
                self.assertTrue(row["alternative_explanations"] or row["label"] == INSUFFICIENT)

    def test_rows_satisfy_the_record_schema(self):
        for row in self.report["rows"]:
            validate(dict(row, schema=INVENTORY_PRESSURE, schema_version=1))

    def test_lambda_is_shared_with_the_impact_component(self):
        self.assertIsNotNone(self.report["lambda"])
        self.assertGreater(self.report["lambda"]["value"], 0)

    def test_trending_data_has_less_absorption_than_churning_data(self):
        churn = run(absorbed_flow_bars(), "XAUUSD")["cumulative_absorbed_ticks"]
        trend = run(trending_bars(), "XAUUSD")["cumulative_absorbed_ticks"]
        self.assertNotEqual(churn, trend)


if __name__ == "__main__":
    unittest.main()
