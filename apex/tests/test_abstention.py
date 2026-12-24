"""Tests for 06_forecasting/10_abstention.

Sab se ahem baatein:

    * uncertainty chaar alag sources mein hai (data / model / disagreement / missing),
      koi merged confidence score nahi
    * policy deterministic hai: koi bhi threshold toota to no_trade
    * selective risk ka backtest point-in-time hai — model snapshot bar i par sirf
      un forecasts se banta hai jo bar i tak resolve ho chuke (j + h <= i)
    * evidence scan as_of ke baad ki records ko ignore karta hai
"""

import datetime
import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "06_forecasting" / "01_multi_timeframe"))
sys.path.insert(0, str(APEX / "06_forecasting" / "02_market_regime"))
sys.path.insert(0, str(APEX / "06_forecasting" / "04_trend_momentum"))
sys.path.insert(0, str(APEX / "06_forecasting" / "09_calibration"))
sys.path.insert(0, str(APEX / "06_forecasting" / "10_abstention"))

from abstention import (  # noqa: E402
    AbstentionSpec,
    _backtest_series,
    _data_breaches,
    _disagreement_breaches,
    _evidence_breaches,
    _model_breaches,
    _model_snapshots,
    abstention_state,
    build_evidence,
    data_uncertainty,
    disagreement_state,
    model_uncertainty,
    scan_evidence,
    selective_risk,
)
from calibration import (  # noqa: E402
    CalibrationSpec,
    daily_sigmas,
    momentum_directions,
    regime_by_index,
)
from market_regime import RegimeSpec  # noqa: E402
from records import ABSTENTION_STATE, validate  # noqa: E402
from trend_momentum import rows_from_bars  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"


def bars_from(prices, start=datetime.date(2024, 1, 1), spread=8):
    out = []
    for index, value in enumerate(prices):
        out.append(
            {
                "time": (start + datetime.timedelta(days=index)).isoformat() + "T00:00:00Z",
                "open": value,
                "high": value * 1.001,
                "low": value * 0.999,
                "close": value,
                "spread": spread,
            }
        )
    return out


def gaussian_walk(count=1000, sigma=0.005, seed=7, drift=0.0):
    rng = random.Random(seed)
    price = 100.0
    prices = [price]
    for _ in range(count - 1):
        price *= math.exp(drift + sigma * rng.gauss(0.0, 1.0))
        prices.append(price)
    return prices


def daily_dates(count, start=datetime.date(2024, 1, 1)):
    """Business-day dates (Mon-Fri) — realistic daily bars."""
    out = []
    cursor = start
    while len(out) < count:
        if cursor.weekday() < 5:
            out.append(cursor.isoformat())
        cursor += datetime.timedelta(days=1)
    return out


def business_bars(prices, start=datetime.date(2024, 1, 1)):
    dates = daily_dates(len(prices), start)
    return [
        {
            "time": day + "T00:00:00Z",
            "open": value,
            "high": value * 1.001,
            "low": value * 0.999,
            "close": value,
            "spread": 8,
        }
        for day, value in zip(dates, prices)
    ]


def calibration_block(
    available=True,
    n=500,
    effective_n=100.0,
    calibration_error=0.03,
    skill=-0.01,
    cells=None,
):
    if not available:
        return {"available": False, "n": 0, "reason": "walk-forward bohat chhota hai"}
    return {
        "available": True,
        "n": n,
        "effective_n": effective_n,
        "calibration_error": calibration_error,
        "brier": {
            "model": 0.25,
            "unconditional": 0.25,
            "random_walk": 0.25,
            "skill_vs_random_walk": skill,
            "skill_vs_unconditional": skill,
        },
        "by_regime": {
            "min_samples": 30,
            "cells": cells
            if cells is not None
            else {"range_normal": {"n": 120, "coverage_80": 0.80, "skill_vs_random_walk": 0.0}},
            "thin": {},
        },
    }


class TestDataUncertainty(unittest.TestCase):
    def setUp(self):
        self.spec = AbstentionSpec()

    def test_stale_days_are_counted_from_last_bar_to_as_of(self):
        rows = rows_from_bars(bars_from(gaussian_walk(80)), "2024-12-31")
        data = data_uncertainty(rows, len(rows) - 1, "2024-03-25", self.spec)
        expected = (datetime.date(2024, 3, 25) - datetime.date(2024, 3, 20)).days
        self.assertEqual(data["stale_days"], expected)
        self.assertEqual(data["score"], round(expected / 5, 3))

    def test_fresh_bars_have_zero_stale_days(self):
        rows = rows_from_bars(bars_from(gaussian_walk(80)), "2024-12-31")
        data = data_uncertainty(rows, 70, rows[70]["date"], self.spec)
        self.assertEqual(data["stale_days"], 0)
        self.assertEqual(data["missing_sessions_last_60"], 0)
        self.assertEqual(data["invalid_bars_last_60"], 0)
        self.assertEqual(data["score"], 0.0)

    def test_missing_sessions_count_long_gaps_only(self):
        bars = business_bars([100.0 + index * 0.01 for index in range(70)])
        rows = rows_from_bars(bars, "2024-12-31")
        clean = data_uncertainty(rows, len(rows) - 1, rows[-1]["date"], self.spec)
        self.assertEqual(clean["missing_sessions_last_60"], 0)
        dropped = bars[:30] + bars[34:]
        rows_dropped = rows_from_bars(dropped, "2024-12-31")
        gapped = data_uncertainty(rows_dropped, len(rows_dropped) - 1, rows_dropped[-1]["date"], self.spec)
        self.assertGreaterEqual(gapped["missing_sessions_last_60"], 1)

    def test_invalid_and_duplicate_bars_are_counted(self):
        bars = business_bars([100.0 + index * 0.01 for index in range(40)])
        bars[20]["high"] = -1.0
        rows = rows_from_bars(bars, "2024-12-31")
        data = data_uncertainty(rows, len(rows) - 1, rows[-1]["date"], self.spec)
        self.assertEqual(data["invalid_bars_last_60"], 1)
        breaches = _data_breaches(data, self.spec)
        self.assertTrue(any(b["rule"] == "max_invalid_bars_60" for b in breaches))

    def test_data_breach_rules_fire_on_stale_and_gap(self):
        data = {
            "stale_days": 9,
            "missing_sessions_last_60": 4,
            "invalid_bars_last_60": 0,
            "score": 1.0,
        }
        rules = {b["rule"] for b in _data_breaches(data, self.spec)}
        self.assertEqual(rules, {"max_stale_days", "max_missing_sessions_60"})


class TestModelUncertainty(unittest.TestCase):
    def setUp(self):
        self.spec = AbstentionSpec()

    def test_calibrated_block_has_low_score_and_no_breaches(self):
        mu = model_uncertainty(calibration_block(), "range_normal", self.spec)
        self.assertTrue(mu["available"])
        self.assertLess(mu["score"], 0.5)
        self.assertEqual(_model_breaches(mu, True, self.spec), [])
        self.assertNotIn("score", {"components": mu["components"]})

    def test_broken_regime_coverage_raises_score_and_breaches(self):
        block = calibration_block(
            cells={"range_normal": {"n": 171, "coverage_80": 0.538, "skill_vs_random_walk": 0.02}}
        )
        mu = model_uncertainty(block, "range_normal", self.spec)
        self.assertEqual(mu["score"], 1.0)
        rules = {b["rule"] for b in _model_breaches(mu, True, self.spec)}
        self.assertIn("max_regime_coverage_error", rules)

    def test_thin_or_missing_regime_cell_is_still_abstained(self):
        block = calibration_block(cells={})
        mu = model_uncertainty(block, "trend_stressed", self.spec)
        self.assertEqual(mu["score"], 1.0)
        rules = {b["rule"] for b in _model_breaches(mu, True, self.spec)}
        self.assertIn("regime_cell_complete", rules)

    def test_unavailable_calibration_is_a_model_breach(self):
        mu = model_uncertainty(calibration_block(available=False), "range_normal", self.spec)
        self.assertFalse(mu["available"])
        rules = {b["rule"] for b in _model_breaches(mu, True, self.spec)}
        self.assertIn("calibration_available", rules)

    def test_negative_skill_and_small_effective_n_break_thresholds(self):
        block = calibration_block(effective_n=12.0, skill=-0.2, calibration_error=0.02)
        mu = model_uncertainty(block, "range_normal", self.spec)
        rules = {b["rule"] for b in _model_breaches(mu, True, self.spec)}
        self.assertIn("min_skill_vs_random_walk", rules)
        self.assertIn("min_effective_n", rules)
        self.assertNotIn("max_calibration_error", rules)

    def test_unavailable_forecast_is_a_model_breach(self):
        mu = model_uncertainty(calibration_block(), "range_normal", self.spec)
        rules = {b["rule"] for b in _model_breaches(mu, False, self.spec)}
        self.assertIn("forecast_available", rules)


class TestDisagreement(unittest.TestCase):
    def setUp(self):
        self.spec = AbstentionSpec()

    def test_p_up_spread_is_normalised(self):
        state = disagreement_state({"1w": 0.45, "1m": 0.50, "3m": 0.60}, [], {}, self.spec)
        self.assertAlmostEqual(state["p_up_spread"], 0.15)
        self.assertEqual(state["score"], 1.0)
        self.assertEqual(_disagreement_breaches(state, self.spec), [])

    def test_small_spread_without_conflicts_is_zero(self):
        state = disagreement_state({"1w": 0.50, "1m": 0.51, "3m": 0.50}, [], {"x": "long"}, self.spec)
        self.assertAlmostEqual(state["score"], round(0.01 / self.spec.max_p_up_spread, 3))
        self.assertFalse(state["opposing_hypotheses"])
        self.assertEqual(_disagreement_breaches(state, self.spec), [])

    def test_horizon_conflict_and_opposing_hypotheses_break_gate(self):
        state = disagreement_state({"1w": 0.50, "1m": 0.50}, ["1w vs 3m"], {}, self.spec)
        self.assertEqual(state["score"], 1.0)
        rules = {b["rule"] for b in _disagreement_breaches(state, self.spec)}
        self.assertIn("max_horizon_conflicts", rules)
        state = disagreement_state(
            {"1w": 0.50, "1m": 0.50}, [], {"momentum_persistence": "long", "reversal": "short"}, self.spec
        )
        self.assertTrue(state["opposing_hypotheses"])
        rules = {b["rule"] for b in _disagreement_breaches(state, self.spec)}
        self.assertIn("no_opposing_hypotheses", rules)

    def test_single_horizon_has_no_spread(self):
        state = disagreement_state({"1w": 0.60}, [], {}, self.spec)
        self.assertIsNone(state["p_up_spread"])
        self.assertEqual(state["score"], 0.0)


class TestEvidence(unittest.TestCase):
    def setUp(self):
        self.spec = AbstentionSpec()

    def _all_context_available(self):
        names = [
            "volatility", "change_point", "carry_premium", "currency_strength", "mechanism",
            "macro_state", "positioning_crowding", "narrative_topics", "risk_appetite",
            "dollar_funding", "intraday", "options_surface", "implied_distribution",
            "cross_currency_basis", "geopolitical_risk",
        ]
        return {name: {"status": "available", "age_days": 1, "detail": "test"} for name in names}

    def test_complete_core_and_context_gives_zero_missing_score(self):
        derived = {name: "available" for name in (
            "daily_bars", "forecast_calibration", "regime", "trend_momentum", "multi_timeframe"
        )}
        evidence = build_evidence("EURUSD", AS_OF, self.spec, derived, self._all_context_available())
        self.assertEqual(evidence["score"], 0.0)
        self.assertEqual(evidence["missing_core"], [])
        self.assertEqual(evidence["total_weight"], 5.0 + 15 * 0.5)
        self.assertEqual(_evidence_breaches(evidence, self.spec), [])

    def test_missing_core_item_is_a_hard_breach(self):
        derived = {
            name: ("available" if name != "regime" else "unavailable")
            for name in ("daily_bars", "forecast_calibration", "regime", "trend_momentum", "multi_timeframe")
        }
        evidence = build_evidence("EURUSD", AS_OF, self.spec, derived, self._all_context_available())
        self.assertEqual(evidence["missing_core"], ["regime"])
        rule_names = {b["rule"] for b in _evidence_breaches(evidence, self.spec)}
        self.assertIn("core_evidence_complete", rule_names)

    def test_thin_counts_half_and_unavailable_counts_full_weight(self):
        derived = {name: "available" for name in (
            "daily_bars", "forecast_calibration", "regime", "trend_momentum", "multi_timeframe"
        )}
        context = self._all_context_available()
        context["intraday"] = {"status": "thin", "age_days": None, "detail": "thin"}
        context["options_surface"] = {"status": "unavailable", "age_days": None, "detail": "no source"}
        evidence = build_evidence("EURUSD", AS_OF, self.spec, derived, context)
        expected = (0.5 * 0.5 + 1.0 * 0.5) / evidence["total_weight"]
        self.assertAlmostEqual(evidence["score"], round(expected, 3), places=3)

    def test_missing_score_threshold_breach(self):
        strict = AbstentionSpec(max_missing_score=0.03)
        derived = {name: "available" for name in (
            "daily_bars", "forecast_calibration", "regime", "trend_momentum", "multi_timeframe"
        )}
        context = self._all_context_available()
        context["options_surface"] = {"status": "unavailable", "age_days": None, "detail": "no source"}
        evidence = build_evidence("EURUSD", AS_OF, strict, derived, context)
        rules = {b["rule"] for b in _evidence_breaches(evidence, strict)}
        self.assertIn("max_missing_score", rules)

    def test_scan_evidence_is_point_in_time_and_flags_thin_strength(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vol = root / "04_rates" / "06_volatility" / "vol" / "EURUSD"
            vol.mkdir(parents=True)
            (vol / "2026-12-18.json").write_text("{}", encoding="utf-8")
            (vol / "2026-12-24.json").write_text("{}", encoding="utf-8")
            narrative = root / "05_positioning" / "07_narrative_topics" / "narrative"
            narrative.mkdir(parents=True)
            (narrative / "2026-12-19.json").write_text("{}", encoding="utf-8")
            (narrative / "2026-12-21.json").write_text("{}", encoding="utf-8")
            strength = root / "06_forecasting" / "06_currency_strength" / "strength"
            strength.mkdir(parents=True)
            (strength / "2026-12-18.json").write_text(
                json.dumps({"cross_section": False, "coverage": {"pairs_available": 1, "pairs_universe": 45}}),
                encoding="utf-8",
            )
            for currency in ("EUR", "USD"):
                macro = root / "03_macro" / "01_macro_state" / "state" / currency
                macro.mkdir(parents=True)
                (macro / "2026-12-18.json").write_text("{}", encoding="utf-8")
            scanned = scan_evidence("EURUSD", AS_OF, root, self.spec)
            self.assertEqual(scanned["volatility"]["status"], "available")
            self.assertEqual(scanned["volatility"]["age_days"], 2)
            self.assertEqual(scanned["narrative_topics"]["age_days"], 1)
            self.assertEqual(scanned["currency_strength"]["status"], "thin")
            self.assertEqual(scanned["macro_state"]["status"], "available")
            self.assertEqual(scanned["mechanism"]["status"], "unavailable")
            self.assertEqual(scanned["options_surface"]["status"], "unavailable")

    def test_stale_record_is_not_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vol = root / "04_rates" / "06_volatility" / "vol" / "XAUUSD"
            vol.mkdir(parents=True)
            (vol / "2026-12-01.json").write_text("{}", encoding="utf-8")
            scanned = scan_evidence("XAUUSD", AS_OF, root, self.spec)
            self.assertEqual(scanned["volatility"]["status"], "stale")


class TestSelectiveRisk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = rows_from_bars(business_bars(gaussian_walk(1100, seed=9)), AS_OF)
        cls.cal = CalibrationSpec(min_bars=100)

    def test_impossible_policy_abstains_on_everything(self):
        tight = AbstentionSpec(min_bars=100, min_effective_n=10 ** 6)
        result = selective_risk("EURUSD", self.rows, tight, self.cal)
        self.assertTrue(result["available"])
        for item in result["horizons"].values():
            self.assertEqual(item["coverage"], 0.0)
            self.assertEqual(item["allowed_n"], 0)
            self.assertIsNone(item["error_rate_when_allowed"])
            self.assertIsNone(item["risk_gain"])

    def test_permissive_policy_metrics_hold_together(self):
        perm = AbstentionSpec(
            min_bars=100,
            max_calibration_error=10.0,
            min_skill_vs_random_walk=-10.0,
            min_effective_n=0.0,
            min_calibration_n=1,
            min_regime_cell_n=1,
            max_regime_coverage_error=10.0,
            max_p_up_spread=10.0,
        )
        result = selective_risk("EURUSD", self.rows, perm, self.cal)
        for name, days in perm.horizons.items():
            item = result["horizons"][name]
            self.assertEqual(item["allowed_n"] + item["abstained_n"], item["n_evaluated"])
            self.assertAlmostEqual(item["coverage"], item["allowed_n"] / item["n_evaluated"], places=3)
            self.assertAlmostEqual(item["effective_n"], round(item["n_evaluated"] / days, 1))
            if item["error_rate_when_allowed"] is not None:
                self.assertAlmostEqual(
                    item["risk_gain"],
                    round(item["base_error_rate"] - item["error_rate_when_allowed"], 3),
                    places=3,
                )
        self.assertGreater(result["horizons"]["1w"]["coverage"], 0.5)
        self.assertEqual(result["evaluated_gates"], ["data", "model", "disagreement"])
        self.assertTrue(any("missing" in gate for gate in result["excluded_gates"]))

    def test_model_snapshot_is_point_in_time(self):
        horizon = 5
        spec = AbstentionSpec(min_bars=100)
        sigmas = daily_sigmas(self.rows, max(21, horizon))
        directions = momentum_directions(self.rows, self.cal)
        regimes = regime_by_index(self.rows, RegimeSpec())
        full_forecasts = _backtest_series(self.rows, horizon, sigmas, directions, self.cal)
        full_snapshots = _model_snapshots(self.rows, horizon, full_forecasts, regimes, spec)
        cut = 700
        cut_rows = self.rows[: cut + 1]
        cut_forecasts = _backtest_series(
            cut_rows,
            horizon,
            daily_sigmas(cut_rows, max(21, horizon)),
            momentum_directions(cut_rows, self.cal),
            self.cal,
        )
        cut_snapshots = _model_snapshots(
            cut_rows, horizon, cut_forecasts, regime_by_index(cut_rows, RegimeSpec()), spec
        )
        self.assertEqual(full_snapshots[cut], cut_snapshots[cut])

    def test_short_history_leaves_selective_risk_unavailable(self):
        rows = rows_from_bars(business_bars(gaussian_walk(250, seed=4)), AS_OF)
        result = selective_risk("EURUSD", rows, AbstentionSpec(), self.cal)
        self.assertFalse(result["available"])


class TestState(unittest.TestCase):
    def setUp(self):
        self.bars = business_bars(gaussian_walk(900, seed=11))
        self.cal = CalibrationSpec(min_bars=100)
        self.perm = AbstentionSpec(
            min_bars=100,
            max_calibration_error=10.0,
            min_skill_vs_random_walk=-10.0,
            min_effective_n=0.0,
            min_calibration_n=1,
            min_regime_cell_n=1,
            max_regime_coverage_error=10.0,
            max_p_up_spread=10.0,
            max_horizon_conflicts=99,
            max_missing_score=1.0,
        )

    def _state(self, bars=None, as_of=AS_OF, spec=None, with_selective_risk=False, **kwargs):
        return abstention_state(
            "EURUSD",
            bars or self.bars,
            as_of,
            spec or self.perm,
            cal_spec=self.cal,
            with_selective_risk=with_selective_risk,
            **kwargs,
        )

    def test_short_history_is_unavailable_and_no_trade(self):
        state = self._state(bars=business_bars(gaussian_walk(80, seed=1)))
        self.assertFalse(state["available"])
        self.assertEqual(state["decision"], "no_trade")
        self.assertEqual(
            set(state["uncertainty"]), {"data", "model", "disagreement", "missing"}
        )
        validate(dict(state, schema=ABSTENTION_STATE, schema_version=1))

    def test_four_sources_present_and_no_merged_uncertainty_score(self):
        state = self._state(
            evidence_overrides={
                name: {"status": "available", "age_days": 1, "detail": "test"}
                for name in (
                    "volatility", "change_point", "carry_premium", "currency_strength",
                    "mechanism", "macro_state", "positioning_crowding", "narrative_topics",
                    "risk_appetite", "dollar_funding", "intraday", "options_surface",
                    "implied_distribution", "cross_currency_basis", "geopolitical_risk",
                )
            }
        )
        self.assertEqual(set(state["uncertainty"]), {"data", "model", "disagreement", "missing"})
        self.assertNotIn("score", state["uncertainty"])
        self.assertNotIn("confidence", state)
        self.assertNotIn("uncertainty_score", state)
        for source in state["uncertainty"].values():
            self.assertIn("score", source)
        self.assertEqual(set(state["horizons"]), {"1w", "1m", "3m"})

    def test_decision_is_no_trade_iff_any_breach(self):
        state = self._state(with_selective_risk=True)
        breaches = state["policy"]["breaches"]
        self.assertEqual(state["decision"], "no_trade" if breaches else "trade_allowed")
        self.assertEqual(state["policy"]["semantics"], "any_breach_implies_no_trade")
        self.assertEqual(state["policy"]["decision"], state["decision"])
        for item in state["horizons"].values():
            expected = "no_trade" if item["reasons"] else "trade_allowed"
            self.assertEqual(item["decision"], expected)

    def test_any_threshold_breach_forces_no_trade(self):
        strict = AbstentionSpec(min_bars=100, max_stale_days=0, min_skill_vs_random_walk=0.9)
        last_day = datetime.date.fromisoformat(self.bars[-1]["time"][:10])
        state = abstention_state(
            "EURUSD",
            self.bars,
            (last_day + datetime.timedelta(days=10)).isoformat(),
            strict,
            cal_spec=self.cal,
            with_selective_risk=False,
        )
        self.assertEqual(state["decision"], "no_trade")
        rules = {item["rule"] for item in state["decision_reasons"]}
        self.assertIn("max_stale_days", rules)
        self.assertTrue(state["decision_reasons"])

    def test_state_ignores_bars_after_as_of(self):
        as_of = self.bars[799]["time"][:10]
        base = self._state(as_of=as_of)
        altered = [dict(bar) for bar in self.bars]
        for spot in range(800, len(altered)):
            altered[spot] = dict(altered[spot], close=altered[spot]["close"] * 1.6)
        other = self._state(bars=altered, as_of=as_of)
        for key in ("decision", "decision_reasons", "uncertainty", "horizons", "policy", "evidence"):
            self.assertEqual(base[key], other[key], key)

    def test_state_record_satisfies_the_schema(self):
        state = self._state()
        validate(dict(state, schema=ABSTENTION_STATE, schema_version=1))

    def test_evidence_is_point_in_time_through_apex_root(self):
        state = self._state(apex_root=APEX, as_of=AS_OF)
        statuses = {item["name"]: item["status"] for item in state["evidence"]["items"]}
        self.assertEqual(statuses["options_surface"], "unavailable")
        self.assertEqual(statuses["daily_bars"], "available")


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.eurusd = abstention_state(
            "EURUSD", bars("mt5_eurusd_d1_long"), AS_OF, AbstentionSpec(), apex_root=APEX
        )
        cls.gold = abstention_state(
            "XAUUSD", bars("mt5_xauusd_d1"), AS_OF, AbstentionSpec(), apex_root=APEX
        )

    def test_decisions_and_breaches_on_real_captures(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertEqual(state["decision"], "no_trade")
            for name in ("1w", "1m"):
                self.assertEqual(state["horizons"][name]["decision"], "trade_allowed", name)
            self.assertEqual(state["horizons"]["3m"]["decision"], "no_trade")
            self.assertEqual(state["data_through"], "2026-12-18")
            self.assertEqual(state["uncertainty"]["data"]["stale_days"], 2)
            self.assertEqual(state["uncertainty"]["missing"]["missing_core"], [])
            validate(dict(state, schema=ABSTENTION_STATE, schema_version=1))

    def test_model_uncertainty_numbers_match_calibration(self):
        eurusd_1w = self.eurusd["horizons"]["1w"]["model_uncertainty"]["components"]
        eurusd_3m = self.eurusd["horizons"]["3m"]["model_uncertainty"]["components"]
        self.assertAlmostEqual(eurusd_1w["calibration_error"]["value"], 0.037, places=3)
        self.assertAlmostEqual(eurusd_1w["skill_vs_random_walk"]["value"], -0.0144, places=3)
        self.assertAlmostEqual(eurusd_1w["effective_n"]["value"], 244.0, places=1)
        self.assertAlmostEqual(eurusd_3m["skill_vs_random_walk"]["value"], -0.1527, places=3)
        self.assertLess(eurusd_3m["effective_n"]["value"], 30.0)
        gold_3m = self.gold["horizons"]["3m"]["model_uncertainty"]["components"]
        self.assertAlmostEqual(gold_3m["calibration_error"]["value"], 0.159, places=3)
        self.assertAlmostEqual(gold_3m["regime_cell"]["coverage_80"], 0.538, places=3)

    def test_selective_risk_walk_forward_on_real_captures(self):
        for state in (self.eurusd, self.gold):
            risk = state["selective_risk"]
            self.assertTrue(risk["available"])
            self.assertEqual(risk["horizons"]["1w"]["n_evaluated"], 1220)
            self.assertEqual(risk["horizons"]["1m"]["n_evaluated"], 1188)
            self.assertEqual(risk["horizons"]["3m"]["n_evaluated"], 1062)
            self.assertEqual(risk["horizons"]["3m"]["coverage"], 0.0)
            self.assertIsNotNone(risk["horizons"]["1w"]["error_rate_when_allowed"])
        eurusd_1w = self.eurusd["selective_risk"]["horizons"]["1w"]
        gold_1w = self.gold["selective_risk"]["horizons"]["1w"]
        self.assertAlmostEqual(eurusd_1w["coverage"], 0.714, places=3)
        self.assertAlmostEqual(gold_1w["coverage"], 0.266, places=3)

    def test_uncertainty_sources_reflect_real_captures(self):
        self.assertAlmostEqual(self.eurusd["uncertainty"]["disagreement"]["p_up_spread"], 0.079, places=3)
        self.assertAlmostEqual(self.gold["uncertainty"]["disagreement"]["p_up_spread"], 0.075, places=3)
        self.assertAlmostEqual(self.eurusd["uncertainty"]["missing"]["score"], 0.240, places=3)
        self.assertEqual(self.eurusd["uncertainty"]["model"]["score"], 1.0)
        statuses = {item["name"]: item["status"] for item in self.eurusd["evidence"]["items"]}
        self.assertEqual(statuses["mechanism"], "unavailable")
        self.assertEqual(statuses["currency_strength"], "thin")


if __name__ == "__main__":
    unittest.main()
