"""Tests for 09_learning_eval/04_drift_detection.

Sab se ahem baatein:

    * 6 detectors: distribution_shift, calibration_drift, regime_shift,
      relationship_drift, execution_drift, error_drift
    * history kam -> insufficient_history, koi alert nahi, number invent nahi
    * escalation: 1 breach = watch; 2+ breaches ya value >= 2x threshold = drift (alert)
    * point-in-time: as_of ke baad ka bar / snapshot / grade / feed item ignore
    * advisory only: alert action notify / review_retraining, advisory True
    * deterministic + idempotent: same input -> same report_id / alert_id; duplicate write skipped
    * history append-only; same entry_id skip
    * real capture 2026-12-30: EURUSD distribution breach -> watch; XAUUSD -> drift/alert
"""

import json
import math
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "04_drift_detection"))

from records import (  # noqa: E402
    DRIFT_ALERT,
    DRIFT_HISTORY,
    DRIFT_REPORT,
    SCHEMAS,
    stamp,
    validate,
)
from drift_detection import (  # noqa: E402
    DriftError,
    DriftSpec,
    bar_features,
    bars_fixture,
    build_drift_report,
    count_decisions,
    default_as_of,
    detect_calibration_drift,
    detect_distribution_shift,
    detect_error_drift,
    detect_execution_drift,
    detect_regime_shift,
    detect_relationship_drift,
    discover_instruments,
    escalate,
    evaluate_instrument,
    ks_two_sample,
    load_bars,
    load_calibration_snapshots,
    load_execution_excess,
    load_history,
    load_regime_series,
    load_relationship_snapshots,
    psi_categorical,
    psi_continuous,
    quantile,
    validate_feed,
    write_drift,
)

AS_OF = "2026-12-30"
SMALL_SPEC = DriftSpec(
    recent_bars=100,
    baseline_bars=200,
    min_observations=30,
    regime_min_observations=12,
    regime_recent=4,
    error_min_observations=6,
)


# ------------------------------------------------------------------- fixtures


def write_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def make_bars(n=320, start="2024-01-01", base=1.10, drift=0.0, vol=0.004, seed=1, volume=1000.0, volume_slope=0.0):
    rng = random.Random(seed)
    day = date.fromisoformat(start)
    price = base
    bars = []
    for i in range(n):
        prev = price
        price = price * math.exp(drift + rng.gauss(0.0, vol))
        high = max(prev, price) * (1.0 + abs(rng.gauss(0.0, vol / 2.0)))
        low = min(prev, price) * (1.0 - abs(rng.gauss(0.0, vol / 2.0)))
        tick_volume = max(1.0, volume * (1.0 + volume_slope * i) + rng.gauss(0.0, volume * 0.05))
        bars.append(
            {
                "time": f"{day.isoformat()}T00:00:00Z",
                "open": prev,
                "high": high,
                "low": low,
                "close": price,
                "tick_volume": tick_volume,
                "spread": 8,
            }
        )
        day += timedelta(days=1)
    return bars


def shifted_bars(n_base=220, n_recent=110, start="2024-01-01"):
    base = make_bars(n=n_base, start=start, vol=0.002, seed=11, volume=800.0)
    recent = make_bars(
        n=n_recent,
        start=(date.fromisoformat(start) + timedelta(days=n_base)).isoformat(),
        base=base[-1]["close"],
        vol=0.03,
        seed=12,
        volume=4000.0,
    )
    return base + recent


def make_root(tmp, bars=None, instrument="EURUSD"):
    root = Path(tmp)
    if bars is not None:
        write_json(root / "tests" / "fixtures" / f"mt5_{instrument.lower()}_d1_long.json", {"bar_count": len(bars), "bars": bars})
    return root


def calibration_doc(day, err=0.03, cov=0.80, horizon="1w"):
    return {
        "pair": "EURUSD",
        "as_of": day,
        "available": True,
        "horizons": {
            horizon: {
                "calibration": {
                    "calibration_error": err,
                    "coverage": {"80": {"nominal": 0.8, "realized": cov}},
                }
            }
        },
    }


def write_calibration(root, day, err=0.03, cov=0.80, instrument="EURUSD", horizon="1w"):
    write_json(
        Path(root) / "06_forecasting" / "09_calibration" / "forecast" / instrument / f"{day}.json",
        calibration_doc(day, err=err, cov=cov, horizon=horizon),
    )


def regime_doc(labels, as_of, start_day="2026-11-01"):
    base = date.fromisoformat(start_day)
    history = [
        {"date": (base + timedelta(days=i)).isoformat(), "regime": label}
        for i, label in enumerate(labels)
    ]
    return {
        "pair": "EURUSD",
        "as_of": as_of,
        "available": True,
        "regime": labels[-1],
        "history": history,
    }


def write_regime(root, day, labels, instrument="EURUSD"):
    write_json(
        Path(root) / "06_forecasting" / "02_market_regime" / "regime" / instrument / f"{day}.json",
        regime_doc(labels, day),
    )


def write_relationship(root, day, corr=0.40, driver="equity", instrument="EURUSD"):
    write_json(
        Path(root) / "04_rates" / "07_cross_asset" / "dependency" / instrument / f"{day}.json",
        {
            "pair": instrument,
            "as_of": day,
            "available": True,
            "drivers": [{"driver": driver, "correlation": corr}],
        },
    )


def write_grade(root, day, excess=0.4, instrument="EURUSD"):
    write_json(
        Path(root) / "08_risk_execution" / "05_fill_tracking" / "grades" / f"{day}.json",
        {
            "as_of": day,
            "available": True,
            "status": "graded",
            "cost_vs_model": {"available": True, "excess_bps": {instrument: excess}},
        },
    )


def write_decision(root, day, instrument="EURUSD"):
    write_json(
        Path(root) / "07_strategy" / "10_decision_gate" / "decision" / instrument / f"{day}.json",
        {"instrument": instrument, "as_of": day, "decision": "no_trade", "intents": []},
    )


# -------------------------------------------------------------------- schemas


class DriftSchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        for schema in (DRIFT_REPORT, DRIFT_ALERT, DRIFT_HISTORY):
            self.assertIn(schema, SCHEMAS)

    def test_report_stamp_validate(self):
        payload = {
            "report_id": "drift-x",
            "as_of": AS_OF,
            "available": True,
            "status": "ok",
            "instruments": {},
            "detectors": [],
            "affected_components": [],
            "history_points": {},
            "reason": "ok",
            "spec": {},
            "limits": {},
        }
        record = validate(stamp(payload, DRIFT_REPORT))
        self.assertEqual(record["schema"], DRIFT_REPORT)
        self.assertEqual(record["schema_version"], 1)
        del payload["report_id"]
        with self.assertRaises(ValueError):
            validate(stamp(payload, DRIFT_REPORT))

    def test_alert_stamp_validate(self):
        payload = {
            "alert_id": "drift-alert-x",
            "as_of": AS_OF,
            "instrument": "EURUSD",
            "level": "watch",
            "detectors": ["distribution_shift"],
            "affected_components": ["06.09_calibration"],
            "action": "notify",
            "advisory": True,
            "basis": "drift-x",
            "spec": {},
            "limits": {},
        }
        record = validate(stamp(payload, DRIFT_ALERT))
        self.assertEqual(record["schema"], DRIFT_ALERT)
        del payload["advisory"]
        with self.assertRaises(ValueError):
            validate(stamp(payload, DRIFT_ALERT))

    def test_history_stamp_validate_allows_null_alert_level(self):
        payload = {
            "entry_id": "drift-h-x",
            "as_of": AS_OF,
            "instrument": "EURUSD",
            "status": "ok",
            "alert_level": None,
            "detectors": {},
            "report_id": "drift-x",
            "spec": {"version": "drift_v1"},
        }
        record = validate(stamp(payload, DRIFT_HISTORY))
        self.assertEqual(record["schema"], DRIFT_HISTORY)
        payload["alert_level"] = "alert"
        self.assertEqual(validate(stamp(payload, DRIFT_HISTORY))["alert_level"], "alert")


# ----------------------------------------------------------------- statistics


class StatisticsTests(unittest.TestCase):
    def test_quantile_interpolates(self):
        self.assertEqual(quantile([1.0, 2.0, 3.0, 4.0], 0.5), 2.5)
        self.assertEqual(quantile([5.0], 0.5), 5.0)
        self.assertIsNone(quantile([], 0.5))

    def test_psi_identical_is_zero(self):
        values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0] * 5
        self.assertEqual(psi_continuous(values, values), 0.0)

    def test_psi_shifted_is_large(self):
        base = [0.1 * i for i in range(1, 101)]
        recent = [0.1 * i + 10.0 for i in range(1, 101)]
        value = psi_continuous(base, recent)
        self.assertIsNotNone(value)
        self.assertGreater(value, 0.25)

    def test_psi_empty_is_none(self):
        self.assertIsNone(psi_continuous([], [1.0, 2.0]))
        self.assertIsNone(psi_continuous([1.0], [1.0]))

    def test_psi_constant_baseline(self):
        self.assertEqual(psi_continuous([1.0] * 20, [1.0] * 20), 0.0)
        self.assertGreater(psi_continuous([1.0] * 20, [2.0] * 20), 0.25)

    def test_psi_categorical(self):
        same = {"a": 10, "b": 10}
        self.assertEqual(psi_categorical(same, same), 0.0)
        shifted = {"a": 19, "b": 1}
        self.assertGreater(psi_categorical(same, shifted), 0.25)
        self.assertIsNone(psi_categorical({}, same))

    def test_ks_identical(self):
        stat, p = ks_two_sample([1.0, 2.0, 3.0], [1.0, 2.0, 3.0])
        self.assertEqual(stat, 0.0)
        self.assertAlmostEqual(p, 1.0, places=6)

    def test_ks_shifted_and_empty(self):
        base = [float(i) for i in range(60)]
        recent = [float(i) + 60.0 for i in range(60)]
        stat, p = ks_two_sample(base, recent)
        self.assertGreater(stat, 0.5)
        self.assertLess(p, 0.01)
        self.assertEqual(ks_two_sample([], [1.0]), (None, None))


# ------------------------------------------------------------ distribution det.


class DistributionTests(unittest.TestCase):
    def test_shifted_bars_breach(self):
        bars = shifted_bars()
        detector = detect_distribution_shift(bars, "fixture.json", SMALL_SPEC)
        self.assertEqual(detector["name"], "distribution_shift")
        self.assertEqual(detector["status"], "breach")
        self.assertTrue(detector["breached"])
        self.assertGreaterEqual(detector["value"], SMALL_SPEC.psi_threshold)
        self.assertEqual(detector["n_observations"], 300)
        self.assertEqual(detector["basis"], ["fixture.json"])
        self.assertEqual(detector["detail"]["metric"], "psi")
        self.assertEqual(detector["detail"]["baseline_n"], 200)
        self.assertEqual(detector["detail"]["recent_n"], 100)
        self.assertIn(detector["detail"]["worst_feature"], detector["detail"]["features"])

    def test_stable_bars_ok(self):
        bars = make_bars(n=320, vol=0.004, seed=7)
        detector = detect_distribution_shift(bars, "fixture.json", SMALL_SPEC)
        self.assertEqual(detector["status"], "ok")
        self.assertFalse(detector["breached"])
        self.assertLess(detector["value"], SMALL_SPEC.psi_threshold)

    def test_short_history_is_insufficient(self):
        bars = make_bars(n=40)
        detector = detect_distribution_shift(bars, "fixture.json", SMALL_SPEC)
        self.assertEqual(detector["status"], "insufficient_history")
        self.assertIsNone(detector["value"])
        self.assertFalse(detector["breached"])
        self.assertEqual(detector["n_observations"], 39)

    def test_missing_volume_feature_is_skipped_not_zeroed(self):
        bars = make_bars(n=320, vol=0.004, seed=3)
        for bar in bars:
            bar.pop("tick_volume", None)
        detector = detect_distribution_shift(bars, "fixture.json", SMALL_SPEC)
        self.assertEqual(detector["status"], "ok")
        self.assertEqual(detector["detail"]["features"]["log_tick_volume"]["evaluated"], False)

    def test_bar_features_shape(self):
        rows = bar_features(make_bars(n=5))
        self.assertEqual(len(rows), 4)
        self.assertIn("log_return", rows[0])
        self.assertIn("range_pct", rows[0])
        self.assertIn("log_tick_volume", rows[0])
        self.assertIn("date", rows[0])

    def test_load_bars_slices_at_as_of(self):
        bars = make_bars(n=10, start="2026-12-01")
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, bars)
            rows, rel = load_bars(root, "EURUSD", "2026-12-05")
            self.assertEqual(len(rows), 5)
            self.assertEqual(rel, "tests/fixtures/mt5_eurusd_d1_long.json")
            self.assertEqual(load_bars(root, "EURUSD", "2026-11-30")[0], [])

    def test_picks_longest_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture_dir = root / "tests" / "fixtures"
            write_json(fixture_dir / "mt5_eurusd_d1.json", {"bars": make_bars(n=30)})
            write_json(fixture_dir / "mt5_eurusd_d1_long.json", {"bars": make_bars(n=300)})
            path = bars_fixture(root, "EURUSD")
            self.assertEqual(path.name, "mt5_eurusd_d1_long.json")


# ---------------------------------------------------------------- calibration


class CalibrationTests(unittest.TestCase):
    def test_single_snapshot_is_insufficient(self):
        rows = [{"date": "2026-12-20", "values": {"1w": {"calibration_error": 0.037, "coverage80": 0.763}}, "basis": "x.json"}]
        detector = detect_calibration_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "insufficient_history")
        self.assertEqual(detector["n_observations"], 1)
        self.assertIsNone(detector["value"])

    def test_two_snapshots_error_shift_breach(self):
        rows = [
            {"date": "2026-11-20", "values": {"1w": {"calibration_error": 0.03, "coverage80": 0.80}}, "basis": "a.json"},
            {"date": "2026-12-20", "values": {"1w": {"calibration_error": 0.10, "coverage80": 0.78}}, "basis": "b.json"},
        ]
        detector = detect_calibration_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "breach")
        self.assertAlmostEqual(detector["value"], 0.07, places=6)
        self.assertEqual(detector["n_observations"], 2)
        self.assertEqual(detector["detail"]["baseline_date"], "2026-11-20")
        self.assertEqual(detector["detail"]["max_delta_coverage80"], 0.02)

    def test_coverage_shift_breach(self):
        rows = [
            {"date": "2026-11-20", "values": {"1m": {"calibration_error": 0.04, "coverage80": 0.80}}},
            {"date": "2026-12-20", "values": {"1m": {"calibration_error": 0.045, "coverage80": 0.62}}},
        ]
        detector = detect_calibration_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "breach")
        self.assertTrue(detector["detail"]["coverage_breached"])
        self.assertIn("coverage80", detector["reason"])

    def test_unchanged_snapshots_ok(self):
        rows = [
            {"date": "2026-11-20", "values": {"1w": {"calibration_error": 0.04, "coverage80": 0.79}}},
            {"date": "2026-12-20", "values": {"1w": {"calibration_error": 0.045, "coverage80": 0.78}}},
        ]
        detector = detect_calibration_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "ok")
        self.assertFalse(detector["breached"])

    def test_no_common_horizon_unavailable(self):
        rows = [
            {"date": "2026-11-20", "values": {"1w": {"calibration_error": 0.04, "coverage80": 0.79}}},
            {"date": "2026-12-20", "values": {"3m": {"calibration_error": 0.09, "coverage80": 0.70}}},
        ]
        detector = detect_calibration_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "unavailable")

    def test_loader_slices_future_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            write_calibration(root, "2026-11-20", err=0.03)
            write_calibration(root, "2026-12-20", err=0.12)
            self.assertEqual(len(load_calibration_snapshots(root, "EURUSD", "2026-12-01")), 1)
            self.assertEqual(len(load_calibration_snapshots(root, "EURUSD", "2026-12-30")), 2)


# ---------------------------------------------------------------------- regime


class RegimeTests(unittest.TestCase):
    def test_too_few_labels_insufficient(self):
        series = [{"date": f"2026-11-{i:02d}", "regime": "trend_calm"} for i in range(1, 10)]
        detector = detect_regime_shift(series, ["r.json"], SMALL_SPEC)
        self.assertEqual(detector["status"], "insufficient_history")
        self.assertEqual(detector["n_observations"], 9)

    def test_stable_regimes_ok(self):
        series = [{"date": f"d{i:02d}", "regime": "trend_calm"} for i in range(20)]
        detector = detect_regime_shift(series, ["r.json"], SMALL_SPEC)
        self.assertEqual(detector["status"], "ok")
        self.assertFalse(detector["breached"])

    def test_regime_shift_breach(self):
        labels = ["range_calm"] * 16 + ["trend_stressed"] * 4
        series = [{"date": f"d{i:02d}", "regime": label} for i, label in enumerate(labels)]
        detector = detect_regime_shift(series, ["r.json"], SMALL_SPEC)
        self.assertEqual(detector["status"], "breach")
        self.assertGreaterEqual(detector["value"], SMALL_SPEC.regime_threshold)
        self.assertEqual(detector["detail"]["current_regime"], "trend_stressed")
        self.assertIn("recent_change_frequency", detector["detail"])

    def test_real_regime_history_is_insufficient(self):
        rows, basis = load_regime_series(APEX, "EURUSD", AS_OF)
        self.assertEqual(len(rows), 21)
        detector = detect_regime_shift(rows, basis, DriftSpec())
        self.assertEqual(detector["status"], "insufficient_history")


# ---------------------------------------------------------------- relationship


class RelationshipTests(unittest.TestCase):
    def test_single_snapshot_insufficient(self):
        rows = [{"date": "2026-12-19", "drivers": {"equity": 0.376}, "basis": "x.json"}]
        detector = detect_relationship_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "insufficient_history")
        self.assertEqual(detector["n_observations"], 1)

    def test_correlation_shift_breach(self):
        rows = [
            {"date": "2026-11-19", "drivers": {"equity": 0.38, "dollar": -0.2}, "basis": "a.json"},
            {"date": "2026-12-19", "drivers": {"equity": 0.85, "dollar": -0.25}, "basis": "b.json"},
        ]
        detector = detect_relationship_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "breach")
        self.assertAlmostEqual(detector["value"], 0.47, places=6)
        self.assertEqual(detector["detail"]["worst_driver"], "equity")
        self.assertEqual(detector["detail"]["drivers"]["dollar"]["delta"], 0.05)

    def test_small_change_ok(self):
        rows = [
            {"date": "2026-11-19", "drivers": {"equity": 0.38}},
            {"date": "2026-12-19", "drivers": {"equity": 0.48}},
        ]
        detector = detect_relationship_drift(rows, DriftSpec())
        self.assertEqual(detector["status"], "ok")

    def test_no_common_driver_unavailable(self):
        rows = [
            {"date": "2026-11-19", "drivers": {"equity": 0.38}},
            {"date": "2026-12-19", "drivers": {"dollar": -0.25}},
        ]
        self.assertEqual(detect_relationship_drift(rows, DriftSpec())["status"], "unavailable")

    def test_loader_slices_at_as_of(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            write_relationship(root, "2026-11-19", corr=0.3)
            write_relationship(root, "2026-12-19", corr=0.8)
            self.assertEqual(len(load_relationship_snapshots(root, "EURUSD", "2026-12-01")), 1)
            self.assertEqual(len(load_relationship_snapshots(root, "EURUSD", "2026-12-30")), 2)


# ------------------------------------------------------------------- execution


class ExecutionTests(unittest.TestCase):
    def test_no_fills_unavailable(self):
        detector = detect_execution_drift([], 0, DriftSpec())
        self.assertEqual(detector["status"], "unavailable")
        self.assertIsNone(detector["value"])

    def test_fills_without_grades_insufficient(self):
        detector = detect_execution_drift([], 3, DriftSpec())
        self.assertEqual(detector["status"], "insufficient_history")
        self.assertEqual(detector["n_observations"], 3)

    def test_excess_breach_and_ok(self):
        rows = [{"date": "2026-12-20", "excess_bps": -3.5, "basis": "g.json"}]
        detector = detect_execution_drift(rows, 1, DriftSpec())
        self.assertEqual(detector["status"], "breach")
        self.assertAlmostEqual(detector["value"], 3.5, places=6)
        self.assertEqual(detector["detail"]["excess_bps"], -3.5)
        ok = detect_execution_drift([{"date": "2026-12-20", "excess_bps": 0.4, "basis": "g.json"}], 1, DriftSpec())
        self.assertEqual(ok["status"], "ok")

    def test_loader_reads_grades_and_fills(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            write_grade(root, "2026-12-20", excess=1.25)
            row_path = root / "08_risk_execution" / "05_fill_tracking" / "fills" / "2026-12-21.jsonl"
            write_jsonl(
                row_path,
                [
                    {"fill_id": "f1", "instrument": "EURUSD", "deal_time": "2026-12-21T10:00:00Z"},
                    {"fill_id": "f2", "instrument": "XAUUSD", "deal_time": "2026-12-21T11:00:00Z"},
                ],
            )
            rows, fills = load_execution_excess(root, "EURUSD", AS_OF)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["excess_bps"], 1.25)
            self.assertEqual(fills, 1)
            rows, fills = load_execution_excess(root, "EURUSD", "2026-12-20")
            self.assertEqual(len(rows), 1)
            self.assertEqual(fills, 0)


# ----------------------------------------------------------------------- error


class ErrorTests(unittest.TestCase):
    def test_no_residual_with_decisions_insufficient(self):
        detector = detect_error_drift([], 2, ["d.json"], SMALL_SPEC)
        self.assertEqual(detector["status"], "insufficient_history")
        self.assertEqual(detector["n_observations"], 0)
        self.assertIn("2 decision", detector["reason"])

    def test_no_residual_no_decisions_unavailable(self):
        detector = detect_error_drift([], 0, [], SMALL_SPEC)
        self.assertEqual(detector["status"], "unavailable")

    def test_residual_shift_breach(self):
        rows = [{"date": f"d{i:02d}", "residual": 0.1, "source": "feed"} for i in range(5)]
        rows += [{"date": f"d{i:02d}", "residual": 0.4, "source": "feed"} for i in range(5, 10)]
        detector = detect_error_drift(rows, 10, ["series_feed"], SMALL_SPEC)
        self.assertEqual(detector["status"], "breach")
        self.assertGreaterEqual(detector["value"], SMALL_SPEC.error_relative_threshold)
        self.assertEqual(detector["detail"]["baseline_mean_abs_residual"], 0.1)
        self.assertEqual(detector["detail"]["recent_mean_abs_residual"], 0.4)

    def test_residual_stable_ok(self):
        rows = [{"date": f"d{i:02d}", "residual": 0.1, "source": "feed"} for i in range(10)]
        detector = detect_error_drift(rows, 10, ["series_feed"], SMALL_SPEC)
        self.assertEqual(detector["status"], "ok")

    def test_count_decisions_slices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            write_decision(root, "2026-12-24")
            write_decision(root, "2027-01-05")
            self.assertEqual(count_decisions(root, "EURUSD", AS_OF)[0], 1)
            self.assertEqual(count_decisions(root, "XAUUSD", AS_OF)[0], 0)


# ------------------------------------------------------------------ escalation


def ok_det(name="distribution_shift"):
    return {"name": name, "status": "ok", "value": 0.05, "threshold": 0.25, "breached": False, "n_observations": 100}


def breach_det(name="distribution_shift", value=0.30, threshold=0.25):
    return {"name": name, "status": "breach", "value": value, "threshold": threshold, "breached": True, "n_observations": 100}


def insuff_det(name="calibration_drift"):
    return {"name": name, "status": "insufficient_history", "value": None, "threshold": 0.05, "breached": False, "n_observations": 1}


def unavail_det(name="execution_drift"):
    return {"name": name, "status": "unavailable", "value": None, "threshold": 2.0, "breached": False, "n_observations": 0}


class EscalationTests(unittest.TestCase):
    def test_single_breach_is_watch(self):
        status, level, affected, reason, summary = escalate([breach_det(), insuff_det()], DriftSpec())
        self.assertEqual(status, "watch")
        self.assertEqual(level, "watch")
        self.assertIn("06.09_calibration", affected)
        self.assertIn("06.02_market_regime", affected)
        self.assertEqual(summary["breached"], ["distribution_shift"])

    def test_two_breaches_is_drift(self):
        detectors = [breach_det("distribution_shift"), breach_det("calibration_drift", 0.08, 0.05)]
        status, level, affected, reason, summary = escalate(detectors, DriftSpec())
        self.assertEqual(status, "drift")
        self.assertEqual(level, "alert")
        self.assertEqual(len(summary["breached"]), 2)
        self.assertIn("07.02_validation", affected)

    def test_double_threshold_escalates(self):
        status, level, affected, reason, summary = escalate([breach_det(value=0.76, threshold=0.25)], DriftSpec())
        self.assertEqual(status, "drift")
        self.assertEqual(level, "alert")
        self.assertEqual(summary["doubled"], ["distribution_shift"])

    def test_all_ok(self):
        status, level, affected, reason, summary = escalate([ok_det(), ok_det("error_drift")], DriftSpec())
        self.assertEqual(status, "ok")
        self.assertIsNone(level)
        self.assertEqual(affected, [])

    def test_no_evaluated_insufficient(self):
        status, level, affected, reason, summary = escalate([insuff_det(), unavail_det()], DriftSpec())
        self.assertEqual(status, "insufficient_history")
        self.assertIsNone(level)

    def test_no_evaluated_unavailable(self):
        status, level, affected, reason, summary = escalate([unavail_det()], DriftSpec())
        self.assertEqual(status, "unavailable")
        self.assertIsNone(level)


# ------------------------------------------------------------- report + writing


class ReportTests(unittest.TestCase):
    def test_malformed_feed(self):
        self.assertIsNone(validate_feed(None))
        self.assertIsNotNone(validate_feed([]))
        self.assertIn("instrument", validate_feed({"series": {}}))
        self.assertIn("series", validate_feed({"instrument": "EURUSD", "series": []}))
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, make_bars(n=320))
            with self.assertRaises(DriftError):
                build_drift_report(root, AS_OF, feed={"series": {}})

    def test_build_report_from_synthetic_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, shifted_bars())
            write_calibration(root, "2026-11-20", err=0.03)
            write_calibration(root, "2026-12-20", err=0.10)
            write_relationship(root, "2026-11-19", corr=0.38)
            write_relationship(root, "2026-12-19", corr=0.85)
            write_grade(root, "2026-12-20", excess=0.4)
            write_decision(root, "2026-12-24")
            outcome = build_drift_report(root, AS_OF, spec=SMALL_SPEC)
            report = outcome["report"]
            self.assertEqual(report["status"], "drift")
            self.assertTrue(report["available"])
            rec = report["instruments"]["EURUSD"]
            by_name = {d["name"]: d for d in rec["detectors"]}
            self.assertEqual(by_name["distribution_shift"]["status"], "breach")
            self.assertEqual(by_name["calibration_drift"]["status"], "breach")
            self.assertEqual(by_name["relationship_drift"]["status"], "breach")
            self.assertEqual(by_name["execution_drift"]["status"], "ok")
            self.assertEqual(by_name["error_drift"]["status"], "insufficient_history")
            self.assertIn("06.09_calibration", rec["affected_components"])
            self.assertEqual(report["history_points"], {"EURUSD": 0})
            validated = validate(stamp({k: v for k, v in report.items()}, DRIFT_REPORT))
            self.assertEqual(validated["report_id"], report["report_id"])
            self.assertEqual(len(outcome["alerts"]), 1)
            alert = validate(stamp(outcome["alerts"][0], DRIFT_ALERT))
            self.assertEqual(alert["level"], "alert")
            self.assertEqual(alert["action"], "review_retraining")
            self.assertTrue(alert["advisory"])
            self.assertEqual(alert["detector"], "distribution_shift")
            self.assertEqual(alert["severity"], "high")
            self.assertEqual(alert["as_of"], AS_OF)
            history = validate(stamp(outcome["history"][0], DRIFT_HISTORY))
            self.assertEqual(history["status"], "drift")
            self.assertEqual(history["alert_level"], "alert")

    def test_feed_drives_calibration_and_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, make_bars(n=320, vol=0.004, seed=5))
            feed = {
                "instrument": "EURUSD",
                "series": {
                    "calibration_drift": [
                        {"date": "2026-11-01", "horizon": "1w", "calibration_error": 0.03, "coverage80": 0.80},
                        {"date": "2026-12-01", "horizon": "1w", "calibration_error": 0.12, "coverage80": 0.78},
                    ],
                    "execution_drift": [{"date": "2026-12-01", "excess_bps": 3.5}],
                    "error_drift": [
                        {"date": f"2026-11-{i:02d}", "residual": 0.1 if i < 10 else 0.5}
                        for i in range(1, 11)
                    ],
                },
            }
            outcome = build_drift_report(root, AS_OF, spec=SMALL_SPEC, feed=feed)
            rec = outcome["report"]["instruments"]["EURUSD"]
            by_name = {d["name"]: d for d in rec["detectors"]}
            self.assertEqual(by_name["calibration_drift"]["status"], "breach")
            self.assertEqual(by_name["execution_drift"]["status"], "breach")
            self.assertEqual(by_name["error_drift"]["status"], "breach")
            self.assertEqual(by_name["distribution_shift"]["status"], "ok")
            self.assertEqual(rec["status"], "drift")
            self.assertEqual(len(outcome["alerts"]), 1)

    def test_feed_item_after_as_of_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, make_bars(n=320))
            feed = {
                "instrument": "EURUSD",
                "series": {
                    "execution_drift": [
                        {"date": "2026-12-01", "excess_bps": 0.2},
                        {"date": "2027-01-02", "excess_bps": 9.0},
                    ]
                },
            }
            outcome = build_drift_report(root, AS_OF, spec=SMALL_SPEC, feed=feed)
            det = next(
                d for d in outcome["report"]["instruments"]["EURUSD"]["detectors"] if d["name"] == "execution_drift"
            )
            self.assertEqual(det["status"], "ok")
            self.assertAlmostEqual(det["value"], 0.2, places=6)

    def test_no_inputs_is_insufficient_history_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, make_bars(n=40))
            outcome = build_drift_report(root, AS_OF, spec=DriftSpec())
            report = outcome["report"]
            self.assertEqual(report["status"], "insufficient_history")
            self.assertFalse(report["available"])
            self.assertEqual(outcome["alerts"], [])
            self.assertIn("insufficient_history", report["reason"])

    def test_deterministic_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, shifted_bars())
            first = build_drift_report(root, AS_OF, spec=SMALL_SPEC)
            second = build_drift_report(root, AS_OF, spec=SMALL_SPEC)
            self.assertEqual(first["report_id"], second["report_id"])
            self.assertEqual(first["alerts"][0]["alert_id"], second["alerts"][0]["alert_id"])
            self.assertEqual(first["history"][0]["entry_id"], second["history"][0]["entry_id"])


class WriteTests(unittest.TestCase):
    def test_write_and_duplicate_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, shifted_bars())
            out = Path(tmp) / "out"
            outcome = build_drift_report(root, AS_OF, spec=SMALL_SPEC, out_dir=out)
            first = write_drift(root, outcome, out_dir=out)
            self.assertTrue(first["report"]["written"])
            self.assertTrue(first["alerts"]["written"])
            self.assertEqual(first["history"]["appended"], 1)
            report_path = out / "drift" / f"{AS_OF}.json"
            alerts_path = out / "alerts" / f"{AS_OF}.jsonl"
            self.assertTrue(report_path.exists())
            self.assertTrue(alerts_path.exists())
            stored = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(stored["schema"], DRIFT_REPORT)
            alert_line = json.loads(alerts_path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(alert_line["schema"], DRIFT_ALERT)
            history_lines = (out / "drift" / "history.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(history_lines), 1)
            self.assertEqual(json.loads(history_lines[0])["schema"], DRIFT_HISTORY)

            second = write_drift(root, outcome, out_dir=out)
            self.assertFalse(second["report"]["written"])
            self.assertTrue(second["report"]["duplicate"])
            self.assertTrue(second["alerts"]["duplicate"])
            self.assertEqual(second["history"]["appended"], 0)
            self.assertEqual(second["history"]["skipped"], 1)
            self.assertFalse(second["written"])
            history_lines = (out / "drift" / "history.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(history_lines), 1)

    def test_no_alerts_writes_no_alerts_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, make_bars(n=320, vol=0.004, seed=5))
            out = Path(tmp) / "out"
            outcome = build_drift_report(root, AS_OF, spec=SMALL_SPEC, out_dir=out)
            result = write_drift(root, outcome, out_dir=out)
            self.assertEqual(result["alerts"]["count"], 0)
            self.assertIsNone(result["alerts"]["path"])
            self.assertFalse((out / "alerts" / f"{AS_OF}.jsonl").exists())
            self.assertTrue((out / "drift" / f"{AS_OF}.json").exists())

    def test_history_points_count_prior_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, make_bars(n=320, vol=0.004, seed=5))
            out = Path(tmp) / "out"
            first = build_drift_report(root, "2026-12-29", spec=SMALL_SPEC, out_dir=out)
            self.assertEqual(first["report"]["history_points"], {"EURUSD": 0})
            write_drift(root, first, out_dir=out)
            second = build_drift_report(root, "2026-12-30", spec=SMALL_SPEC, out_dir=out)
            self.assertEqual(second["report"]["history_points"], {"EURUSD": 1})
            self.assertEqual(len(load_history(out)), 1)

    def test_past_history_does_not_count_future_point(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, make_bars(n=320, vol=0.004, seed=5))
            out = Path(tmp) / "out"
            write_drift(root, build_drift_report(root, "2026-12-29", spec=SMALL_SPEC, out_dir=out), out_dir=out)
            write_drift(root, build_drift_report(root, "2026-12-30", spec=SMALL_SPEC, out_dir=out), out_dir=out)
            earlier = build_drift_report(root, "2026-12-29", spec=SMALL_SPEC, out_dir=out)
            self.assertEqual(earlier["report"]["history_points"], {"EURUSD": 0})


# ------------------------------------------------------------------- run tool


RUN_TOOL = APEX / "_tools" / "run_drift_detection.py"


def run_cli(args, cwd=None):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL), *args],
        cwd=str(cwd or APEX),
        capture_output=True,
        text=True,
        timeout=120,
    )


class RunToolTests(unittest.TestCase):
    def test_bad_date_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_cli(["--date", "not-a-date", "--out", tmp])
            self.assertEqual(result.returncode, 2)
            self.assertIn("unusable input", result.stdout)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_bad_series_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "feed.json"
            bad.write_text("{not json", encoding="utf-8")
            result = run_cli(["--date", AS_OF, "--series", str(bad), "--out", str(Path(tmp) / "out")])
            self.assertEqual(result.returncode, 2)
            malformed = Path(tmp) / "malformed.json"
            malformed.write_text(json.dumps({"series": {}}), encoding="utf-8")
            result = run_cli(["--date", AS_OF, "--series", str(malformed), "--out", str(Path(tmp) / "out")])
            self.assertEqual(result.returncode, 2)
            self.assertIn("unusable input", result.stdout)

    def test_dry_run_real_tree(self):
        result = run_cli(["--date", AS_OF, "--dry-run"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"drift detection | as_of {AS_OF} | status drift", result.stdout)
        self.assertIn("EURUSD: status watch", result.stdout)
        self.assertIn("XAUUSD: status drift", result.stdout)
        self.assertIn("distribution_shift: breach", result.stdout)
        self.assertIn("calibration_drift: insufficient_history", result.stdout)
        self.assertIn("execution_drift: unavailable", result.stdout)
        self.assertIn("alerts: 2", result.stdout)
        self.assertIn("dry-run: nothing written", result.stdout)

    def test_write_to_out_dir_and_second_run_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            result = run_cli(["--date", AS_OF, "--out", str(out)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("status drift", result.stdout)
            self.assertIn("(written)", result.stdout)
            self.assertTrue((out / "drift" / f"{AS_OF}.json").exists())
            self.assertTrue((out / "alerts" / f"{AS_OF}.jsonl").exists())
            self.assertEqual(len((out / "drift" / "history.jsonl").read_text(encoding="utf-8").splitlines()), 2)
            again = run_cli(["--date", AS_OF, "--out", str(out)])
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn("duplicate skipped", again.stdout)
            self.assertIn("history +0 (skipped 2)", again.stdout)

    def test_series_feed_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = {
                "instrument": "EURUSD",
                "series": {
                    "calibration_drift": [
                        {"date": "2026-11-01", "horizon": "1w", "calibration_error": 0.03, "coverage80": 0.80},
                        {"date": "2026-12-01", "horizon": "1w", "calibration_error": 0.13, "coverage80": 0.79},
                    ],
                    "relationship_drift": [
                        {"date": "2026-11-01", "driver": "equity", "correlation": 0.30},
                        {"date": "2026-12-01", "driver": "equity", "correlation": 0.75},
                    ],
                },
            }
            feed_path = Path(tmp) / "feed.json"
            feed_path.write_text(json.dumps(feed), encoding="utf-8")
            result = run_cli(["--date", AS_OF, "--series", str(feed_path), "--out", str(out)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("calibration_drift: breach", result.stdout)
            self.assertIn("relationship_drift: breach", result.stdout)
            self.assertIn("EURUSD: status drift", result.stdout)


# --------------------------------------------------------------- real capture


class RealCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outcome = build_drift_report(APEX, AS_OF, spec=DriftSpec(), out_dir=Path(tempfile.mkdtemp()))

    def test_real_report_status_and_instruments(self):
        report = self.outcome["report"]
        self.assertEqual(report["as_of"], AS_OF)
        self.assertTrue(report["available"])
        self.assertEqual(report["status"], "drift")
        self.assertEqual(sorted(report["instruments"]), ["EURUSD", "XAUUSD"])
        self.assertEqual(report["history_points"], {"EURUSD": 0, "XAUUSD": 0})

    def test_real_distribution_shift_values(self):
        eur = self.outcome["report"]["instruments"]["EURUSD"]
        xau = self.outcome["report"]["instruments"]["XAUUSD"]
        eur_det = next(d for d in eur["detectors"] if d["name"] == "distribution_shift")
        xau_det = next(d for d in xau["detectors"] if d["name"] == "distribution_shift")
        self.assertEqual(eur_det["status"], "breach")
        self.assertEqual(xau_det["status"], "breach")
        self.assertAlmostEqual(eur_det["value"], 0.283636, places=4)
        self.assertAlmostEqual(xau_det["value"], 0.976631, places=4)
        self.assertEqual(eur_det["basis"], ["tests/fixtures/mt5_eurusd_d1_long.json"])
        self.assertEqual(xau_det["basis"], ["tests/fixtures/mt5_xauusd_d1.json"])
        self.assertEqual(eur_det["detail"]["baseline_n"], 500)
        self.assertEqual(eur_det["detail"]["recent_n"], 250)

    def test_real_other_detectors_are_honest(self):
        eur = self.outcome["report"]["instruments"]["EURUSD"]
        xau = self.outcome["report"]["instruments"]["XAUUSD"]
        by_eur = {d["name"]: d for d in eur["detectors"]}
        by_xau = {d["name"]: d for d in xau["detectors"]}
        self.assertEqual(by_eur["calibration_drift"]["status"], "insufficient_history")
        self.assertEqual(by_eur["calibration_drift"]["n_observations"], 1)
        self.assertEqual(by_eur["regime_shift"]["status"], "insufficient_history")
        self.assertEqual(by_eur["relationship_drift"]["status"], "insufficient_history")
        self.assertEqual(by_eur["execution_drift"]["status"], "unavailable")
        self.assertEqual(by_eur["error_drift"]["status"], "insufficient_history")
        self.assertEqual(by_xau["relationship_drift"]["status"], "insufficient_history")
        for det in by_eur.values():
            if det["status"] != "breach":
                self.assertIsNone(det["value"])

    def test_real_escalation_and_alerts(self):
        eur = self.outcome["report"]["instruments"]["EURUSD"]
        xau = self.outcome["report"]["instruments"]["XAUUSD"]
        self.assertEqual(eur["status"], "watch")
        self.assertEqual(eur["alert_level"], "watch")
        self.assertEqual(xau["status"], "drift")
        self.assertEqual(xau["alert_level"], "alert")
        alerts = {a["instrument"]: a for a in self.outcome["alerts"]}
        self.assertEqual(sorted(alerts), ["EURUSD", "XAUUSD"])
        self.assertEqual(alerts["EURUSD"]["level"], "watch")
        self.assertEqual(alerts["EURUSD"]["action"], "notify")
        self.assertEqual(alerts["EURUSD"]["severity"], "medium")
        self.assertEqual(alerts["XAUUSD"]["level"], "alert")
        self.assertEqual(alerts["XAUUSD"]["action"], "review_retraining")
        self.assertEqual(alerts["XAUUSD"]["severity"], "high")
        for alert in alerts.values():
            self.assertTrue(alert["advisory"])
            self.assertEqual(alert["detectors"], ["distribution_shift"])
            self.assertEqual(alert["affected_components"], ["06.02_market_regime", "06.09_calibration"])

    def test_real_report_and_alerts_validate(self):
        validate(stamp(self.outcome["report"], DRIFT_REPORT))
        for alert in self.outcome["alerts"]:
            validate(stamp(alert, DRIFT_ALERT))
        for entry in self.outcome["history"]:
            validate(stamp(entry, DRIFT_HISTORY))

    def test_real_default_as_of(self):
        self.assertEqual(default_as_of(APEX, today="2026-12-30"), "2026-12-24")

    def test_real_capture_before_latest_data_ignores_future(self):
        outcome = build_drift_report(APEX, "2026-12-18", spec=DriftSpec(), out_dir=Path(tempfile.mkdtemp()))
        report = outcome["report"]
        self.assertEqual(report["status"], "drift")
        eur = report["instruments"]["EURUSD"]
        xau = report["instruments"]["XAUUSD"]
        by_name = {d["name"]: d for d in eur["detectors"]}
        # 2026-12-20 calibration snapshot, 2026-12-19 dependency snapshot and
        # 2026-12-24 decisions are all future-dated for as_of 2026-12-18
        self.assertEqual(by_name["calibration_drift"]["status"], "insufficient_history")
        self.assertEqual(by_name["calibration_drift"]["n_observations"], 0)
        self.assertEqual(by_name["relationship_drift"]["status"], "insufficient_history")
        self.assertEqual(by_name["relationship_drift"]["n_observations"], 0)
        self.assertEqual(by_name["error_drift"]["n_observations"], 0)
        # EURUSD bars through 2026-12-18 → still enough for distribution_shift
        self.assertEqual(by_name["distribution_shift"]["status"], "breach")
        self.assertEqual(eur["status"], "watch")
        self.assertEqual(xau["status"], "drift")


if __name__ == "__main__":
    unittest.main()
