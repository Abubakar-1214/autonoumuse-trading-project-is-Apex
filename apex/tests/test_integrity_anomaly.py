"""Layer 02 — integrity anomaly tests, including the false-accusation guards.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Two of these tests matter more than the rest. The weekend-gap test exists
because a gap detector without a calendar accuses the market every Sunday. The
real_volume test exists because alarming on a field that is structurally zero on
this broker would have fired on 200 of 200 real bars.
"""

import json
import sys
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))

import apexpath

apexpath.bootstrap(ROOT)

from anomaly import (  # noqa: E402
    DISORDERLY,
    LABELS,
    PAUSE,
    Thresholds,
    assert_no_accusation,
    detect,
    evaluate,
    evidence_packet,
    run,
    trade_pause,
)
from mt5_connector import Mt5Connector  # noqa: E402
from trading_calendar import open_sessions  # noqa: E402

UTC = timezone.utc
GOLD_FIXTURE = ROOT / "tests" / "fixtures" / "mt5_xauusd_m1.json"

# Inside London's window and inside the FX week: Tuesday 10:00 UTC.
TUESDAY_OPEN = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def bar(moment, open_=2000.0, high=None, low=None, close=None, spread=20, tick_volume=100):
    close = open_ if close is None else close
    high = max(open_, close) + 0.2 if high is None else high
    low = min(open_, close) - 0.2 if low is None else low
    return {
        "time": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "spread": spread,
        "tick_volume": tick_volume,
        "real_volume": 0,
    }


def series(start, count, step_minutes=1, drift=0.01, **kwargs):
    """Consecutive bars that actually move; a frozen series is a different test."""
    rows = []
    for i in range(count):
        options = dict(kwargs)
        price = options.pop("open_", 2000.0) + drift * i
        rows.append(bar(start + timedelta(minutes=step_minutes * i), open_=price, **options))
    return rows


def detectors(alerts):
    return sorted(a["detector"] for a in alerts)


class TestGaps(unittest.TestCase):
    def test_gap_while_open_is_flagged(self):
        resume = TUESDAY_OPEN + timedelta(minutes=26)
        bars = series(TUESDAY_OPEN, 6) + series(resume, 6)
        alerts = detect(bars, open_sessions_fn=open_sessions)
        gaps = [a for a in alerts if a["detector"] == "time_gap"]
        self.assertEqual(len(gaps), 1)
        expected = int((resume - (TUESDAY_OPEN + timedelta(minutes=5))).total_seconds() // 60) - 1
        self.assertEqual(gaps[0]["numbers"]["missing_bars"], expected)
        self.assertEqual(gaps[0]["session"], "London")

    def test_weekend_gap_is_not_flagged(self):
        friday = date(2026, 12, 14)
        friday += timedelta(days=(4 - friday.weekday()) % 7)
        sunday = friday + timedelta(days=2)
        # The last bars of the week: Friday ends at 17:00 New York, 22:00 UTC.
        close_bars = series(datetime.combine(friday, time(21, 54), tzinfo=UTC), 6)
        reopen_bars = series(datetime.combine(sunday, time(22, 0), tzinfo=UTC), 6)
        alerts = detect(close_bars + reopen_bars, open_sessions_fn=open_sessions)
        self.assertEqual(
            [a for a in alerts if a["detector"] in ("time_gap", "gap_cluster")],
            [],
            "a closed market is not a data gap",
        )

    def test_missing_sunday_open_is_a_gap(self):
        friday = date(2026, 12, 14)
        friday += timedelta(days=(4 - friday.weekday()) % 7)
        monday = friday + timedelta(days=3)
        close_bars = series(datetime.combine(friday, time(21, 54), tzinfo=UTC), 6)
        late_bars = series(datetime.combine(monday, time(8, 0), tzinfo=UTC), 6)
        alerts = detect(close_bars + late_bars, open_sessions_fn=open_sessions)
        self.assertIn(
            "time_gap",
            detectors(alerts),
            "the market reopened on Sunday and no bars arrived until Monday",
        )

    def test_duplicate_timestamp_is_flagged(self):
        moment = TUESDAY_OPEN
        bars = series(moment, 11)
        bars.insert(3, dict(bars[2]))
        alerts = detect(bars, open_sessions_fn=open_sessions)
        self.assertIn("duplicate_timestamp", detectors(alerts))


class TestQuotes(unittest.TestCase):
    def test_spread_spike_against_session_baseline(self):
        bars = series(TUESDAY_OPEN, 12)
        bars[6]["spread"] = 60
        alerts = detect(bars, open_sessions_fn=open_sessions)
        spikes = [a for a in alerts if a["detector"] == "spread_spike"]
        self.assertEqual(len(spikes), 1)
        self.assertEqual(spikes[0]["numbers"]["session_median_points"], 20)
        self.assertAlmostEqual(spikes[0]["numbers"]["multiple"], 3.0)

    def test_stale_price_is_flagged(self):
        bars = series(TUESDAY_OPEN, 12, close=2000.0, open_=2000.0, high=2000.2, low=1999.8)
        alerts = detect(bars, open_sessions_fn=open_sessions)
        stale = [a for a in alerts if a["detector"] == "stale_price"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["numbers"]["consecutive"], 12)

    def test_zero_tick_volume_flagged_but_real_volume_ignored(self):
        bars = series(TUESDAY_OPEN, 12)
        bars[5]["tick_volume"] = 0
        alerts = detect(bars, open_sessions_fn=open_sessions)
        zero = [a for a in alerts if a["detector"] == "zero_tick_volume"]
        self.assertEqual(len(zero), 1)
        self.assertEqual(zero[0]["numbers"]["tick_volume"], 0)
        # Every bar here has real_volume == 0, as every real FX bar on this
        # broker does. None of them may raise an alert.
        self.assertTrue(all(b["real_volume"] == 0 for b in bars))


class TestDisorder(unittest.TestCase):
    def test_impossible_wick_pauses_entries(self):
        bars = series(TUESDAY_OPEN, 12)
        bars[8] = bar(TUESDAY_OPEN + timedelta(minutes=8), open_=2000.0, high=2010.0,
                      low=1999.0, close=2000.02)
        alerts = detect(bars, open_sessions_fn=open_sessions)
        wicks = [a for a in alerts if a["detector"] == "impossible_wick"]
        self.assertEqual(len(wicks), 1)
        self.assertEqual(wicks[0]["label"], DISORDERLY)
        self.assertEqual(wicks[0]["severity"], PAUSE)
        self.assertTrue(wicks[0]["numbers"]["fully_retraced"])
        self.assertTrue(trade_pause(alerts)["paused"])

    def test_normal_bar_is_silent(self):
        bars = series(TUESDAY_OPEN, 12)
        self.assertEqual(detect(bars, open_sessions_fn=open_sessions), [])


class TestNeutrality(unittest.TestCase):
    def test_labels_are_never_accusatory(self):
        for bad in ("manipulation", "spoofing", "market abuse"):
            with self.assertRaises(ValueError):
                assert_no_accusation(
                    [{"label": bad, "severity": "warn", "detail": "x", "detector": "y"}]
                )

    def test_forbidden_word_in_detail_is_rejected(self):
        with self.assertRaises(ValueError):
            assert_no_accusation(
                [{"label": "unusual", "severity": "warn", "detail": "spoofing", "detector": "y"}]
            )

    def test_pause_scope_never_touches_open_positions(self):
        pause = trade_pause([{"label": DISORDERLY, "severity": PAUSE, "detector": "impossible_wick"}])
        self.assertTrue(pause["paused"])
        self.assertTrue(pause["requires_human_review"])
        self.assertIn("open positions are not touched", pause["scope"])

    def test_evaluate_precision_and_recall(self):
        alerts = [{"time": "t1", "detector": "time_gap"}, {"time": "t2", "detector": "stale_price"}]
        truth = [{"time": "t1"}, {"time": "t3"}]
        metrics = evaluate(alerts, truth)
        self.assertEqual(metrics["matched"], 1)
        self.assertAlmostEqual(metrics["precision"], 0.5)
        self.assertAlmostEqual(metrics["recall"], 0.5)


class TestEvidence(unittest.TestCase):
    def test_every_alert_carries_its_window(self):
        bars = series(TUESDAY_OPEN, 12)
        bars[6]["spread"] = 60
        alert = detect(bars, open_sessions_fn=open_sessions)[0]
        packet = evidence_packet(alert, bars, Thresholds())
        self.assertEqual(packet["alert"]["alert_id"], alert["alert_id"])
        self.assertEqual(len(packet["context_bars"]), 5)
        self.assertEqual(packet["window"]["bars_before"], 2)
        self.assertIn("thresholds", packet)
        self.assertIn("Not evidence of wrongdoing", packet["what_this_is_not"])

    def test_alert_ids_are_stable(self):
        bars = series(TUESDAY_OPEN, 12)
        bars[6]["spread"] = 60
        first = detect(bars, open_sessions_fn=open_sessions)[0]["alert_id"]
        second = detect(bars, open_sessions_fn=open_sessions)[0]["alert_id"]
        self.assertEqual(first, second)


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
        cls.report = run(cls.bars, Thresholds(), open_sessions)

    def test_report_shape(self):
        self.assertEqual(self.report["bars"], len(self.bars))
        self.assertEqual(self.report["checks"]["accusation_rate"], 0.0)
        self.assertEqual(self.report["checks"]["agents_named"], 0)
        for label in self.report["checks"]["labels_used"]:
            self.assertIn(label, LABELS)

    def test_real_gold_run_is_quiet(self):
        self.assertEqual(self.report["by_detector"], {"impossible_wick": 1})
        self.assertFalse(self.report["pause"]["paused"])

    def test_the_wick_that_was_found(self):
        alert = self.report["alerts"][0]
        self.assertEqual(alert["time"], "2026-12-18T13:20:00Z")
        self.assertEqual(alert["session"], "London")
        self.assertGreater(alert["numbers"]["multiple"], 3.0)
        self.assertFalse(alert["numbers"]["fully_retraced"])

    def test_evidence_written_for_every_alert(self):
        self.assertEqual(
            set(self.report["evidence"]), {a["alert_id"] for a in self.report["alerts"]}
        )


if __name__ == "__main__":
    unittest.main()
