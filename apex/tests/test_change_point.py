"""Tests for 06_forecasting/03_change_point.

Teen cheezein pin hoti hain: (1) mean aur variance dono CUSUM sahi jagah flag karte hain,
(2) temporary spike persistence test mein transient nikalta hai, (3) detector online hai —
index i sirf us tak ka data dekhta hai.
"""

import json
import math
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "06_forecasting" / "03_change_point"))

from change_point import (  # noqa: E402
    HISTORICAL_BREAK,
    MEAN,
    NO_BREAK,
    PERSISTENT,
    PERSISTENT_BREAK,
    TRANSIENT,
    TRANSIENT_SPIKE,
    VARIANCE,
    ChangePointSpec,
    affected_models,
    calibrate,
    change_point_state,
    detect_series,
    effect_at,
    load_context,
    mean_cusum,
    persistence_test,
    returns_from_bars,
    variance_cusum,
)
from records import CHANGEPOINT_REPORT, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"


def alternating(count, amplitude):
    return [amplitude if index % 2 == 0 else -amplitude for index in range(count)]


def bars_from_returns(returns, start=date(2024, 1, 1)):
    price = 100.0
    rows = [{"time": start.isoformat() + "T00:00:00Z", "close": price}]
    for index, value in enumerate(returns):
        price = price * math.exp(value)
        day = start + timedelta(days=index + 1)
        rows.append({"time": day.isoformat() + "T00:00:00Z", "close": round(price, 8)})
    return rows


def counted_returns(length=400):
    return [(f"d{index:04d}", value) for index, value in enumerate(alternating(length, 0.002))]


class TestCusum(unittest.TestCase):
    def test_mean_cusum_flags_a_clear_mean_shift_and_locates_it(self):
        values = alternating(60, 0.001) + [0.004 + value for value in alternating(60, 0.001)]
        result = mean_cusum(values, 21)
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result["statistic"], 1.358)
        self.assertTrue(55 <= result["split"] <= 65, result["split"])

    def test_mean_cusum_ignores_zero_mean_alternation(self):
        result = mean_cusum(alternating(120, 0.001), 21)
        self.assertLess(result["statistic"], 1.358)

    def test_variance_cusum_flags_vol_expansion(self):
        values = alternating(60, 0.001) + alternating(60, 0.004)
        result = variance_cusum(values, 21)
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result["statistic"], 1.358)
        self.assertTrue(55 <= result["split"] <= 65, result["split"])

    def test_variance_cusum_ignores_constant_volatility(self):
        result = variance_cusum(alternating(120, 0.002), 21)
        self.assertLess(result["statistic"], 1.358)

    def test_a_flat_series_has_no_dispersion_to_test(self):
        self.assertIsNone(mean_cusum([0.0] * 80, 21))
        self.assertIsNone(variance_cusum([0.0] * 80, 21))

    def test_a_window_shorter_than_two_segments_is_not_tested(self):
        self.assertIsNone(mean_cusum(alternating(30, 0.001), 21))
        self.assertIsNone(variance_cusum(alternating(30, 0.001), 21))


class TestEffectAndPersistence(unittest.TestCase):
    def setUp(self):
        self.spec = ChangePointSpec()

    def test_a_persistent_mean_shift_passes_blocks_and_drop_one(self):
        values = alternating(42, 0.001) + [0.004 + value for value in alternating(63, 0.001)]
        result = persistence_test(values, 42, MEAN, self.spec)
        self.assertEqual(result["verdict"], PERSISTENT)
        self.assertTrue(result["all_blocks_same_side"])
        self.assertTrue(result["robust_ok"])

    def test_a_single_mean_spike_is_transient(self):
        post = alternating(63, 0.001)
        post[10] = 0.5
        values = alternating(42, 0.001) + post
        result = persistence_test(values, 42, MEAN, self.spec)
        self.assertEqual(result["verdict"], TRANSIENT)
        self.assertFalse(result["robust_ok"])

    def test_a_persistent_variance_expansion_passes(self):
        values = alternating(42, 0.001) + alternating(63, 0.004)
        result = persistence_test(values, 42, VARIANCE, self.spec)
        self.assertEqual(result["verdict"], PERSISTENT)
        self.assertTrue(result["all_blocks_same_side"])

    def test_one_huge_return_is_a_variance_spike_not_a_break(self):
        post = alternating(63, 0.001)
        post[10] = 0.3
        values = alternating(42, 0.001) + post
        result = persistence_test(values, 42, VARIANCE, self.spec)
        self.assertEqual(result["verdict"], TRANSIENT)
        self.assertFalse(result["robust_ok"])

    def test_too_few_post_break_bars_is_insufficient(self):
        values = alternating(60, 0.001) + [0.004 + value for value in alternating(10, 0.001)]
        result = persistence_test(values, 60, MEAN, self.spec)
        self.assertEqual(result["verdict"], "insufficient")

    def test_effect_reports_annualized_drift_and_vol(self):
        drift = alternating(42, 0.001) + [0.004 + value for value in alternating(42, 0.001)]
        mean_effect = effect_at(drift, 42, MEAN)
        self.assertEqual(mean_effect["direction"], "up")
        self.assertGreater(mean_effect["post_drift_ann_pct"], mean_effect["pre_drift_ann_pct"])
        volatile = alternating(42, 0.001) + alternating(42, 0.004)
        vol_effect = effect_at(volatile, 42, VARIANCE)
        self.assertGreater(vol_effect["ratio"], 1)
        self.assertEqual(vol_effect["direction"], "expansion")


class TestOnline(unittest.TestCase):
    def test_detection_series_never_looks_ahead(self):
        values = alternating(160, 0.001) + [0.004 + value for value in alternating(120, 0.001)]
        returns = [(f"d{index:04d}", value) for index, value in enumerate(values)]
        spec = ChangePointSpec()
        short_rows, short_events = detect_series(returns[:220], spec)
        long_rows, long_events = detect_series(returns, spec)
        self.assertEqual(short_rows, long_rows[: len(short_rows)])
        cutoff = returns[219][0]
        self.assertEqual(short_events, [event for event in long_events if event["detected_at"] <= cutoff])
        self.assertTrue(any(event["kind"] == MEAN for event in long_events))

    def test_an_event_measures_delay_from_the_break_date(self):
        values = alternating(240, 0.001) + [0.004 + value for value in alternating(80, 0.001)]
        returns = [(f"d{index:04d}", value) for index, value in enumerate(values)]
        _, events = detect_series(returns, ChangePointSpec())
        mean_events = [event for event in events if event["kind"] == MEAN]
        self.assertTrue(mean_events)
        for event in mean_events:
            self.assertGreaterEqual(event["delay_bars"], 0)
            self.assertLessEqual(event["break_date"], event["detected_at"])


class TestState(unittest.TestCase):
    def test_short_history_is_unavailable_with_the_full_envelope(self):
        bars = bars_from_returns(alternating(60, 0.001))
        state = change_point_state("EURUSD", bars, "2030-01-01")
        self.assertFalse(state["available"])
        self.assertEqual(state["break_state"], "unavailable")
        self.assertEqual(state["affected_models"], [])
        validate(dict(state, schema=CHANGEPOINT_REPORT, schema_version=1))

    def test_an_active_mean_break_lists_the_models_it_invalidates(self):
        returns = alternating(379, 0.001) + [0.004 + value for value in alternating(21, 0.001)]
        state = change_point_state("EURUSD", bars_from_returns(returns), "2030-01-01")
        self.assertTrue(state["available"])
        self.assertEqual(state["break_state"], PERSISTENT_BREAK)
        self.assertIn(MEAN, state["active_breaks"])
        self.assertIn("trend_momentum", [row["model"] for row in state["affected_models"]])
        self.assertIn("calibration", [row["model"] for row in state["affected_models"]])

    def test_an_active_variance_break_lists_volatility_and_calibration(self):
        returns = alternating(379, 0.001) + alternating(21, 0.004)
        state = change_point_state("XAUUSD", bars_from_returns(returns), "2030-01-01")
        self.assertEqual(state["break_state"], PERSISTENT_BREAK)
        self.assertIn(VARIANCE, state["active_breaks"])
        models = [row["model"] for row in state["affected_models"]]
        self.assertIn("volatility", models)
        self.assertIn("calibration", models)

    def test_clean_noise_has_no_break_and_no_affected_models(self):
        returns = alternating(399, 0.002)
        state = change_point_state("EURUSD", bars_from_returns(returns), "2030-01-01")
        self.assertEqual(state["break_state"], NO_BREAK)
        self.assertEqual(state["affected_models"], [])
        self.assertEqual(state["breaks"], [])

    def test_affected_models_only_come_from_active_breaks(self):
        breaks = [
            {"kind": MEAN, "break_date": "2026-01-01", "active": False},
            {"kind": VARIANCE, "break_date": "2026-02-01", "active": True},
        ]
        models = [row["model"] for row in affected_models(breaks)]
        self.assertEqual(sorted(models), ["calibration", "market_regime", "trend_momentum", "volatility"])
        self.assertEqual(affected_models([]), [])

    def test_both_breaks_merge_into_one_entry_per_model(self):
        breaks = [
            {"kind": MEAN, "break_date": "2026-01-01", "active": True},
            {"kind": VARIANCE, "break_date": "2026-01-01", "active": True},
        ]
        entries = affected_models(breaks)
        self.assertEqual(len(entries), len({row["model"] for row in entries}))
        calibration = next(row for row in entries if row["model"] == "calibration")
        self.assertEqual(calibration["triggers"], [VARIANCE, MEAN])

    def test_a_transient_variance_spike_does_not_populate_affected_models(self):
        post = alternating(10, 0.004) + alternating(11, 0.0004)
        returns = alternating(378, 0.001) + post
        state = change_point_state("EURUSD", bars_from_returns(returns), "2030-01-01")
        self.assertEqual(state["break_state"], TRANSIENT_SPIKE)
        self.assertEqual(state["affected_models"], [])
        self.assertEqual(state["persistence"][VARIANCE]["verdict"], TRANSIENT)


class TestCalibration(unittest.TestCase):
    def test_false_alarm_rate_and_delay_are_measured_and_deterministic(self):
        spec = ChangePointSpec(calibration_trials=40)
        first = calibrate(spec)
        second = calibrate(spec)
        self.assertEqual(first, second)
        rates = first["null_false_alarm_rate"]
        for key in (MEAN, VARIANCE, "any"):
            self.assertGreaterEqual(rates[key], 0.0)
            self.assertLessEqual(rates[key], 0.35)
        for key in (MEAN, VARIANCE):
            delay = first["detection_delay"][key]
            self.assertIn("median_bars", delay)
            self.assertIn("detected_share", delay)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.eurusd_bars = bars("mt5_eurusd_d1_long")
        cls.gold_bars = bars("mt5_xauusd_d1")
        spec = ChangePointSpec(calibration_trials=20)
        cls.calibration = calibrate(spec)
        cls.eurusd = change_point_state(
            "EURUSD", cls.eurusd_bars, AS_OF, spec,
            context=load_context(APEX, "EURUSD", AS_OF), calibration=cls.calibration,
        )
        cls.gold = change_point_state(
            "XAUUSD", cls.gold_bars, AS_OF, spec,
            context=load_context(APEX, "XAUUSD", AS_OF), calibration=cls.calibration,
        )

    def test_both_pairs_have_mean_and_variance_tests(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertEqual(state["observations"], 1499)
            self.assertEqual(state["period"], ["2022-03-03", "2026-12-18"] if state is self.eurusd else ["2022-02-23", "2026-12-18"])
            for kind in (MEAN, VARIANCE):
                self.assertIn(kind, state["tests"])
                self.assertIn("statistic", state["tests"][kind])
                self.assertIn("effect", state["tests"][kind])

    def test_eurusd_shows_a_persistent_but_historical_vol_contraction(self):
        state = self.eurusd
        self.assertEqual(state["break_state"], HISTORICAL_BREAK)
        variance_breaks = [row for row in state["breaks"] if row["kind"] == VARIANCE]
        self.assertTrue(variance_breaks)
        self.assertEqual(variance_breaks[0]["persistence"], PERSISTENT)
        self.assertFalse(variance_breaks[0]["recent"])
        self.assertLess(variance_breaks[0]["effect"]["ratio"], 1)
        self.assertEqual(state["affected_models"], [])

    def test_active_breaks_and_affected_models_are_consistent(self):
        for state in (self.eurusd, self.gold):
            active = [row["kind"] for row in state["breaks"] if row["active"]]
            self.assertEqual(state["active_breaks"], active)
            if active:
                self.assertEqual(state["break_state"], PERSISTENT_BREAK)
                self.assertTrue(state["affected_models"])
            else:
                self.assertFalse(state["affected_models"])

    def test_both_records_satisfy_the_schema(self):
        for state in (self.eurusd, self.gold):
            validate(dict(state, schema=CHANGEPOINT_REPORT, schema_version=1))

    def test_context_marks_available_and_unavailable_upstreams(self):
        self.assertTrue(self.eurusd["context"]["volatility"]["available"])
        self.assertTrue(self.gold["context"]["volatility"]["available"])
        self.assertTrue(self.eurusd["context"]["relationship"]["available"])
        for state in (self.eurusd, self.gold):
            for key in ("volatility", "relationship"):
                self.assertIn("available", state["context"][key])

    def test_detection_history_has_events_with_honest_delays(self):
        for state in (self.eurusd, self.gold):
            self.assertGreater(state["detections"]["count"], 0)
            for kind in (MEAN, VARIANCE):
                by_kind = state["detections"]["by_kind"][kind]
                if by_kind["count"]:
                    self.assertGreaterEqual(by_kind["median_delay_bars"], 0)
                for event in by_kind["recent"]:
                    self.assertGreaterEqual(event["delay_bars"], 0)
                    self.assertLessEqual(event["break_date"], event["detected_at"])

    def test_as_of_drops_future_bars(self):
        cutoff = "2025-06-30"
        truncated = [bar for bar in self.eurusd_bars if bar["time"][:10] <= cutoff]
        by_as_of = change_point_state("EURUSD", self.eurusd_bars, cutoff)
        by_filter = change_point_state("EURUSD", truncated, cutoff)
        self.assertEqual(by_as_of["period"], by_filter["period"])
        self.assertEqual(by_as_of["tests"], by_filter["tests"])
        self.assertLessEqual(by_as_of["period"][1], cutoff)

    def test_returns_skip_the_as_of_day_future(self):
        returns = returns_from_bars(self.eurusd_bars, as_of="2024-06-28")
        self.assertEqual(returns[-1][0], "2024-06-28")
        self.assertTrue(all(day <= "2024-06-28" for day, _ in returns))


if __name__ == "__main__":
    unittest.main()
