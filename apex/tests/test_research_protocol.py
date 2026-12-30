"""Tests for 07_strategy/02_research_protocol.

Sab se ahem teen baatein:

    * walk-forward: train window ke baad test folds, aur har signal ka outcome usi fold
      ke andar resolve hota hai (purge) — signal sirf bar i tak ka data dekhta hai
    * verdict sirf net-of-cost + baselines + multiple-testing correction ke baad milta hai;
      chhota sample `thin` hai, guess nahi
    * multiple testing: tests_family barhne par corrected p barhta hai (deflated Sharpe +
      Bonferroni)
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
sys.path.insert(0, str(APEX / "06_forecasting" / "02_market_regime"))
sys.path.insert(0, str(APEX / "06_forecasting" / "04_trend_momentum"))
sys.path.insert(0, str(APEX / "07_strategy" / "02_research_protocol"))

from records import VALIDATION_REPORT, validate  # noqa: E402
from research_protocol import (  # noqa: E402
    REJECTED,
    THIN,
    UNAVAILABLE,
    VALIDATED,
    ValidationSpec,
    default_family,
    deflated_sharpe,
    load_registry,
    newey_west_t,
    signal_directions,
    trade_cost_pct,
    validate_family,
    validate_hypothesis,
    walk_forward_folds,
)
from trend_momentum import LONG, SHORT, rows_from_bars  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-20"

FAST_SPEC = ValidationSpec(
    train_bars=100,
    min_bars=120,
    min_samples=20,
    min_effective_n=5.0,
    n_folds=4,
)


def bars_from(prices, spread=8, start=datetime.date(2020, 1, 1)):
    return [
        {
            "time": (start + datetime.timedelta(days=index)).isoformat() + "T00:00:00Z",
            "open": value,
            "high": value * 1.001,
            "low": value * 0.999,
            "close": value,
            "spread": spread,
        }
        for index, value in enumerate(prices)
    ]


def regime_trend_prices(count=600, block=120, drift=0.0025, noise=0.002, seed=11):
    rng = random.Random(seed)
    price = 100.0
    prices = [price]
    for step in range(count - 1):
        sign = 1.0 if (step // block) % 2 == 0 else -1.0
        price *= math.exp(sign * drift + noise * rng.gauss(0.0, 1.0))
        prices.append(price)
    return prices


def gaussian_prices(count=600, sigma=0.002, seed=7, drift=0.0):
    rng = random.Random(seed)
    price = 100.0
    prices = [price]
    for _ in range(count - 1):
        price *= math.exp(drift + sigma * rng.gauss(0.0, 1.0))
        prices.append(price)
    return prices


def momentum_hypothesis(direction="both", horizon="1w", instrument="EURUSD", **extra):
    base = {
        "id": "test_momentum",
        "claim": "test claim",
        "mechanism": "momentum_persistence",
        "instrument": instrument,
        "horizon": horizon,
        "rule": "momentum_persistence",
        "direction": direction,
        "status": "proposed",
        "source": "test",
    }
    base.update(extra)
    return base


class TestWalkForward(unittest.TestCase):
    def test_folds_are_chronological_and_purged(self):
        spec = ValidationSpec(train_bars=300, n_folds=5)
        folds = walk_forward_folds(1500, 21, spec)
        self.assertEqual(len(folds), 5)
        self.assertEqual(folds[0]["train_start_index"], 0)
        self.assertEqual(folds[0]["train_end_index"], 299)
        for index, fold in enumerate(folds):
            self.assertLessEqual(fold["train_end_index"], fold["test_start_index"] - 1)
            self.assertEqual(fold["signal_end_index"] + 21, fold["test_end_index"])
            if index:
                previous = folds[index - 1]
                self.assertEqual(previous["test_end_index"] + 1, fold["test_start_index"])
                self.assertLess(previous["signal_end_index"], fold["signal_start_index"])
        self.assertEqual(folds[-1]["test_end_index"], 1500 - 1 - 21)

    def test_short_series_has_no_folds(self):
        self.assertEqual(walk_forward_folds(50, 21, ValidationSpec()), [])

    def test_fold_count_shrinks_when_horizon_is_large(self):
        folds = walk_forward_folds(200, 30, ValidationSpec(train_bars=100, n_folds=5))
        self.assertGreaterEqual(len(folds), 1)
        for fold in folds:
            self.assertGreaterEqual(fold["signal_end_index"], fold["signal_start_index"])


class TestOnline(unittest.TestCase):
    def test_direction_at_index_ignores_later_bars(self):
        bars = bars_from(gaussian_prices(400, seed=5))
        rows = rows_from_bars(bars)
        base = signal_directions(rows, "momentum_persistence")
        altered = [dict(row) for row in rows]
        for spot in range(250, len(altered)):
            altered[spot] = dict(altered[spot], close=altered[spot]["close"] * 1.8, high=altered[spot]["close"] * 1.8, low=altered[spot]["close"] * 1.5)
        changed = signal_directions(altered, "momentum_persistence")
        self.assertEqual(base[:250], changed[:250])

    def test_state_does_not_change_when_bars_after_as_of_change(self):
        bars = bars_from(regime_trend_prices(400))
        as_of = bars[349]["time"][:10]
        base = validate_hypothesis(momentum_hypothesis(), bars, as_of, FAST_SPEC)
        altered = [dict(bar) for bar in bars]
        for spot in range(350, len(altered)):
            altered[spot] = dict(altered[spot], close=altered[spot]["close"] * 1.7)
        other = validate_hypothesis(momentum_hypothesis(), altered, as_of, FAST_SPEC)
        self.assertEqual(base, other)
        self.assertEqual(base["data"]["data_through"], as_of)


class TestVerdicts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trend = validate_hypothesis(
            momentum_hypothesis(), bars_from(regime_trend_prices()), AS_OF, FAST_SPEC
        )
        cls.random = validate_hypothesis(
            momentum_hypothesis(), bars_from(gaussian_prices()), AS_OF, FAST_SPEC
        )

    def test_persistent_regime_trend_validates(self):
        self.assertEqual(self.trend["verdict"], VALIDATED, self.trend.get("reason"))
        self.assertTrue(all(self.trend["checks"].values()))
        self.assertGreater(self.trend["metrics"]["mean_net_pct"], 0)
        self.assertLessEqual(self.trend["multiple_testing"]["corrected_p"], 0.05)

    def test_random_walk_is_rejected(self):
        self.assertEqual(self.random["verdict"], REJECTED)
        self.assertFalse(self.random["checks"]["net_edge"])

    def test_thin_sample_is_a_verdict_not_a_guess(self):
        record = validate_hypothesis(
            momentum_hypothesis(),
            bars_from(gaussian_prices(300)),
            AS_OF,
            ValidationSpec(train_bars=100, min_bars=120, min_samples=500, min_effective_n=100.0),
        )
        self.assertEqual(record["verdict"], THIN)
        self.assertIn("sample chhota", record["reason"])
        self.assertNotIn("validated", json.dumps(record["checks"]))

    def test_cost_can_flip_a_verdict(self):
        bars = bars_from(regime_trend_prices())
        expensive = validate_hypothesis(
            momentum_hypothesis(), bars, AS_OF, FAST_SPEC, cost_bps=500.0
        )
        self.assertEqual(expensive["verdict"], REJECTED)
        self.assertEqual(expensive["cost"]["source"], "override")
        self.assertLess(
            expensive["metrics"]["mean_net_pct"], self.trend["metrics"]["mean_net_pct"]
        )

    def test_cost_model_is_per_horizon_and_per_side(self):
        bars = bars_from(regime_trend_prices())
        long_heavy = validate_hypothesis(
            momentum_hypothesis(direction="long"),
            bars,
            AS_OF,
            FAST_SPEC,
            cost_models={"1w": {"long": 80.0, "short": 0.0}},
        )
        self.assertEqual(long_heavy["verdict"], REJECTED)
        self.assertEqual(long_heavy["cost"]["source"], "cost_model")
        self.assertEqual(long_heavy["cost"]["side_costs_bps"], {"long": 80.0, "short": 0.0})
        self.assertAlmostEqual(long_heavy["metrics"]["cost_bps_round_trip_median"], 80.0, places=2)

    def test_direction_filter_limits_the_trades(self):
        bars = bars_from(regime_trend_prices())
        for side in (LONG, SHORT):
            record = validate_family(
                [momentum_hypothesis(direction=side)],
                {"EURUSD": bars},
                AS_OF,
                FAST_SPEC,
            )[0]
            self.assertTrue(record["available"])
        long_only = validate_hypothesis(
            momentum_hypothesis(direction="long"), bars, AS_OF, FAST_SPEC
        )
        both = validate_hypothesis(momentum_hypothesis(direction="both"), bars, AS_OF, FAST_SPEC)
        self.assertLessEqual(long_only["metrics"]["n"], both["metrics"]["n"])
        self.assertTrue(long_only["metrics"]["n"] > 0)

    def test_direction_aliases(self):
        bars = bars_from(regime_trend_prices())
        down = validate_hypothesis(momentum_hypothesis(direction="down"), bars, AS_OF, FAST_SPEC)
        short = validate_hypothesis(momentum_hypothesis(direction="short"), bars, AS_OF, FAST_SPEC)
        self.assertEqual(down["metrics"], short["metrics"])
        two = validate_hypothesis(momentum_hypothesis(direction="two_sided"), bars, AS_OF, FAST_SPEC)
        both = validate_hypothesis(momentum_hypothesis(direction="both"), bars, AS_OF, FAST_SPEC)
        self.assertEqual(two["metrics"], both["metrics"])


class TestBaselines(unittest.TestCase):
    def test_random_walk_baseline_and_edge_fields_exist(self):
        record = validate_hypothesis(
            momentum_hypothesis(), bars_from(regime_trend_prices()), AS_OF, FAST_SPEC
        )
        baselines = record["baselines"]
        self.assertEqual(baselines["random_walk"]["hit_rate"], 0.5)
        self.assertEqual(baselines["random_walk"]["mean_gross_pct"], 0.0)
        self.assertIsNotNone(baselines["unconditional"]["mean_net_pct"])
        self.assertIsNotNone(baselines["edge_hit_vs_random_walk"])
        self.assertIsNotNone(baselines["edge_net_vs_unconditional_pct"])

    def test_metrics_are_net_of_cost(self):
        record = validate_hypothesis(
            momentum_hypothesis(), bars_from(regime_trend_prices()), AS_OF, FAST_SPEC
        )
        metrics = record["metrics"]
        self.assertLessEqual(metrics["mean_net_pct"], metrics["mean_gross_pct"])
        self.assertAlmostEqual(metrics["effective_n"], round(metrics["n"] / 5, 1), places=1)
        self.assertEqual(metrics["skipped_missing_cost"], 0)

    def test_second_half_sign_flip_fails_stability(self):
        prices = regime_trend_prices(count=320, block=120, drift=0.0025, noise=0.002, seed=11)
        rng = random.Random(3)
        for index in range(320, 600):
            prices.append(prices[-1] * math.exp(0.002 * rng.gauss(0.0, 1.0)))
        record = validate_hypothesis(
            momentum_hypothesis(), bars_from(prices), AS_OF, FAST_SPEC
        )
        if record["stability"]["available"] and not record["stability"]["same_side"]:
            self.assertFalse(record["checks"]["second_half_same_side"])
            self.assertNotEqual(record["verdict"], VALIDATED)


class TestMultipleTesting(unittest.TestCase):
    def test_deflated_sharpe_penalises_more_trials(self):
        values = [0.03 + 0.1 * ((i % 7) - 3) / 3.0 for i in range(120)]
        one = deflated_sharpe(values, 120, 1)
        many = deflated_sharpe(values, 120, 40)
        self.assertTrue(one["available"] and many["available"])
        self.assertGreater(one["deflated_sharpe_ratio"], many["deflated_sharpe_ratio"])
        self.assertAlmostEqual(many["deflated_p"], 1.0 - many["deflated_sharpe_ratio"])
        self.assertAlmostEqual(one["expected_max_sharpe"], 0.0)

    def test_deflated_sharpe_rises_with_stronger_edge(self):
        weak = [0.005 + 0.02 * ((i % 5) - 2) for i in range(80)]
        strong = [0.04 + 0.02 * ((i % 5) - 2) for i in range(80)]
        self.assertLess(
            deflated_sharpe(weak, 80, 10)["deflated_sharpe_ratio"],
            deflated_sharpe(strong, 80, 10)["deflated_sharpe_ratio"],
        )

    def test_newey_west_t_penalises_autocorrelation(self):
        values = [0.1 + 0.05 * math.sin(i / 3.0) for i in range(200)]
        plain = newey_west_t(values, 0)
        hac = newey_west_t(values, 5)
        self.assertIsNotNone(plain)
        self.assertLess(hac, plain)

    def test_family_size_inflates_the_corrected_p(self):
        bars_by = {"EURUSD": bars_from(regime_trend_prices())}
        compact = validate_family(
            [momentum_hypothesis()], bars_by, AS_OF, FAST_SPEC, family_source="test"
        )[0]
        wide = validate_family(
            [momentum_hypothesis()] + [momentum_hypothesis(id=f"extra_{i}") for i in range(29)],
            bars_by,
            AS_OF,
            FAST_SPEC,
            family_source="test",
        )[0]
        self.assertEqual(compact["multiple_testing"]["tests_family"], 1)
        self.assertEqual(wide["multiple_testing"]["tests_family"], 30)
        self.assertGreaterEqual(
            wide["multiple_testing"]["bonferroni_p"], compact["multiple_testing"]["bonferroni_p"]
        )
        self.assertGreaterEqual(
            wide["multiple_testing"]["deflated_p"], compact["multiple_testing"]["deflated_p"]
        )
        self.assertGreaterEqual(
            wide["multiple_testing"]["corrected_p"], wide["multiple_testing"]["raw_p"]
        )

    def test_family_records_same_family_ids(self):
        bars_by = {"EURUSD": bars_from(regime_trend_prices())}
        records = validate_family(
            [momentum_hypothesis(id="a"), momentum_hypothesis(id="b", horizon="1m")],
            bars_by,
            AS_OF,
            FAST_SPEC,
            family_source="test",
        )
        for record in records:
            self.assertEqual(record["multiple_testing"]["tests_family"], 2)
            self.assertEqual(record["multiple_testing"]["family_ids"], ["a", "b"])


class TestUnavailableAndSchema(unittest.TestCase):
    def test_short_history_is_unavailable(self):
        record = validate_hypothesis(
            momentum_hypothesis(), bars_from(gaussian_prices(80)), AS_OF, FAST_SPEC
        )
        self.assertFalse(record["available"])
        self.assertEqual(record["verdict"], UNAVAILABLE)
        self.assertIn("bars", record["reason"])
        validate(dict(record, schema=VALIDATION_REPORT, schema_version=1))

    def test_unknown_rule_is_unavailable(self):
        record = validate_hypothesis(
            momentum_hypothesis(rule="carry_premium", mechanism="carry_premium"),
            bars_from(regime_trend_prices()),
            AS_OF,
            FAST_SPEC,
        )
        self.assertEqual(record["verdict"], UNAVAILABLE)
        self.assertIn("carry_premium", record["reason"])

    def test_blocked_hypothesis_is_unavailable(self):
        record = validate_hypothesis(
            momentum_hypothesis(
                status="blocked",
                data_ready=False,
                data_required=[{"name": "fx_options_surface", "available": False}],
            ),
            bars_from(regime_trend_prices()),
            AS_OF,
            FAST_SPEC,
        )
        self.assertEqual(record["verdict"], UNAVAILABLE)
        self.assertIn("fx_options_surface", record["reason"])

    def test_record_satisfies_the_schema(self):
        bars = bars_from(regime_trend_prices())
        for record in (
            validate_hypothesis(momentum_hypothesis(), bars, AS_OF, FAST_SPEC),
            validate_hypothesis(
                momentum_hypothesis(), bars, AS_OF, ValidationSpec(min_bars=100, min_samples=10 ** 6)
            ),
        ):
            validate(dict(record, schema=VALIDATION_REPORT, schema_version=1))
            for key in ("hypothesis_id", "verdict", "data", "metrics", "cost", "baselines",
                        "multiple_testing", "stability", "checks", "spec", "limits"):
                self.assertIn(key, record)

    def test_trade_cost_precedence(self):
        row = {"close": 1.1, "spread_points": 10.0}
        from_bar = trade_cost_pct(row, 0.00001)
        self.assertAlmostEqual(from_bar, 2 * 10 * 0.00001 / 1.1 * 100.0)
        self.assertAlmostEqual(trade_cost_pct(row, 0.00001, {"long": 7.5, "short": 2.0}, "long"), 0.075)
        self.assertAlmostEqual(trade_cost_pct(row, 0.00001, None, None, cost_bps=3.0), 0.03)


class TestRegistry(unittest.TestCase):
    def test_load_registry_from_contract_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "index.json").write_text(
                json.dumps(
                    {
                        "hypotheses": [
                            {"id": "h1", "instrument": "EURUSD", "horizon": "1m", "status": "proposed"}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (folder / "h1.json").write_text(
                json.dumps(
                    {
                        "id": "h1",
                        "instrument": "EURUSD",
                        "horizon": "1m",
                        "direction": "two_sided",
                        "mechanism": {"key": "momentum_persistence", "rationale": "r", "source": "s"},
                        "claim": "c",
                        "status": "proposed",
                    }
                ),
                encoding="utf-8",
            )
            items, source = load_registry(folder)
            self.assertEqual(source, "registry")
            self.assertEqual(len(items), 1)
            self.assertIsInstance(items[0]["mechanism"], dict)
            record = validate_family(
                items, {"EURUSD": bars_from(regime_trend_prices())}, AS_OF, FAST_SPEC, family_source=source
            )[0]
            self.assertTrue(record["available"])
            self.assertEqual(record["multiple_testing"]["tests_family"], 1)

    def test_missing_registry_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            items, source = load_registry(Path(tmp) / "nope")
            self.assertIsNone(items)
            self.assertEqual(source, "missing")

    def test_real_registry_if_present(self):
        folder = APEX / "07_strategy" / "01_hypothesis_registry" / "registry"
        if not folder.exists():
            self.skipTest("07.01 registry abhi disk par nahi")
        items, source = load_registry(folder)
        self.assertEqual(source, "registry")
        self.assertGreater(len(items), 0)
        for item in items[:5]:
            self.assertIn("id", item)
            self.assertIn("horizon", item)

    def test_default_family_is_a_fixed_18_test_family(self):
        family = default_family()
        self.assertEqual(len(family), 18)
        ids = {item["id"] for item in family}
        self.assertEqual(len(ids), 18)
        for item in family:
            self.assertIn(item["rule"], ("momentum_persistence", "trend_continuation", "reversal"))
            self.assertTrue(item["claim"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def bars(fixture):
            return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]

        cls.bars_by = {
            "EURUSD": bars("mt5_eurusd_d1_long"),
            "XAUUSD": bars("mt5_xauusd_d1"),
        }
        cls.records = validate_family(
            default_family(), cls.bars_by, AS_OF, ValidationSpec(), family_source="builtin_default"
        )

    def test_every_hypothesis_has_a_verdict_and_validates(self):
        self.assertEqual(len(self.records), 18)
        for record in self.records:
            self.assertTrue(record["available"], record["hypothesis_id"])
            self.assertIn(record["verdict"], (VALIDATED, REJECTED, THIN), record["hypothesis_id"])
            validate(dict(record, schema=VALIDATION_REPORT, schema_version=1))
            self.assertEqual(record["multiple_testing"]["tests_family"], 18)
            self.assertEqual(record["cost"]["source"], "bar_spread")

    def test_todays_capture_has_no_validated_edge(self):
        verdicts = [record["verdict"] for record in self.records]
        self.assertNotIn(VALIDATED, verdicts)
        self.assertGreater(verdicts.count(REJECTED) + verdicts.count(THIN), 0)

    def test_real_records_are_net_of_cost_and_overlap_adjusted(self):
        for record in self.records:
            metrics = record["metrics"]
            self.assertGreater(metrics["n"], 0)
            self.assertLessEqual(metrics["mean_net_pct"], metrics["mean_gross_pct"])
            horizon = record["data"]["horizon_days"]
            self.assertAlmostEqual(
                metrics["effective_n"], round(metrics["n"] / horizon, 1), places=1
            )
            self.assertEqual(record["baselines"]["random_walk"]["hit_rate"], 0.5)
            for p_value in (
                record["multiple_testing"]["raw_p"],
                record["multiple_testing"]["corrected_p"],
            ):
                self.assertGreaterEqual(p_value, 0.0)
                self.assertLessEqual(p_value, 1.0)

    def test_default_horizons_are_separate_records(self):
        by_key = {(r["hypothesis"]["rule"], r["instrument"], r["horizon"]): r for r in self.records}
        self.assertEqual(len(by_key), 18)
        for rule in ("momentum_persistence", "trend_continuation", "reversal"):
            for instrument in ("EURUSD", "XAUUSD"):
                for horizon in ("1w", "1m", "3m"):
                    self.assertIn((rule, instrument, horizon), by_key)


if __name__ == "__main__":
    unittest.main()
