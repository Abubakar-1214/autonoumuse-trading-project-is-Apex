"""Layer 03 — terms-of-trade tests: the assumption the data refuses to support.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The synthetic tests prove the regression recovers a planted relationship and that a
sign-flipping relationship is reported as mixed. The real-data tests record what
the euro's oil beta actually looks like: essentially zero on the full sample, weak
on the latest window, and unstable across regimes — which is the whole reason the
research says not to assume it.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

import json  # noqa: E402

from records import TOT_EXPOSURE, validate  # noqa: E402
from tot import (  # noqa: E402
    MIXED,
    NEGATIVE,
    POSITIVE,
    STRONG,
    TotSpec,
    WEAK,
    align,
    monthly_returns,
    ols,
    parse_levels,
    rolling_beta,
    run,
    stability,
    strength,
)

FIXTURES = ROOT / "tests" / "fixtures"
AS_OF = "2026-12-19"


def levels(values, start_year=2015):
    rows = []
    year, month = start_year, 1
    for value in values:
        rows.append((f"{year}-{month:02d}", value))
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return rows


class TestReturns(unittest.TestCase):
    def test_monthly_returns_are_percent_changes(self):
        returns = monthly_returns(levels([100.0, 110.0]))
        self.assertAlmostEqual(returns["2015-02"], 10.0, places=6)

    def test_alignment_keeps_common_months_only(self):
        aligned = align({"2025-01": 1.0, "2025-02": 2.0}, {"2025-02": 3.0})
        self.assertEqual([row[0] for row in aligned], ["2025-02"])


class TestRegression(unittest.TestCase):
    def test_a_planted_relationship_is_recovered(self):
        xs = [1.0, 2.0, 3.0, 4.0, 5.0]
        ys = [2.0 * x + 1.0 for x in xs]
        fit = ols(xs, ys)
        self.assertAlmostEqual(fit["beta"], 2.0, places=6)
        self.assertAlmostEqual(fit["r_squared"], 1.0, places=6)

    def test_no_variation_returns_nothing(self):
        self.assertIsNone(ols([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]))


class TestRollingBeta(unittest.TestCase):
    def test_a_stable_negative_relationship_is_negative_everywhere(self):
        aligned = [(f"m{i}", -2.0 * i, float(i)) for i in range(1, 40)]
        regime = stability(rolling_beta(aligned, TotSpec(window_months=12)))
        self.assertEqual(regime["regime_label"], NEGATIVE)
        self.assertEqual(regime["sign_flips"], 0)

    def test_a_relationship_that_flips_is_called_mixed(self):
        aligned = []
        for i in range(1, 61):
            sign = 1 if i < 30 else -1
            aligned.append((f"m{i}", sign * float(i), float(i)))
        regime = stability(rolling_beta(aligned, TotSpec(window_months=10)))
        self.assertEqual(regime["regime_label"], MIXED)
        self.assertGreater(regime["sign_flips"], 0)

    def test_a_steady_positive_relationship_is_positive(self):
        aligned = [(f"m{i}", 3.0 * i, float(i)) for i in range(1, 30)]
        self.assertEqual(stability(rolling_beta(aligned, TotSpec(window_months=8)))["regime_label"], POSITIVE)


class TestStrength(unittest.TestCase):
    def test_small_betas_are_weak(self):
        self.assertEqual(strength(0.05, TotSpec()), WEAK)

    def test_large_betas_are_strong(self):
        self.assertEqual(strength(-0.9, TotSpec()), STRONG)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        brent = json.loads((FIXTURES / "fred_brent.json").read_text(encoding="utf-8"))
        cls.report = run(
            "EURUSD",
            parse_levels((FIXTURES / "ecb_eurusd_monthly.csv").read_text(encoding="utf-8")),
            parse_levels(brent),
            AS_OF,
            "brent",
        )

    def test_a_decade_of_overlapping_months(self):
        self.assertTrue(self.report["available"])
        self.assertGreaterEqual(self.report["months"], 100)

    def test_the_popular_story_is_not_supported_by_the_full_sample(self):
        fit = self.report["full_sample_beta"]
        self.assertLess(abs(fit["beta"]), 0.05)
        self.assertLess(fit["r_squared"], 0.05)

    def test_the_latest_window_beta_is_named_weak(self):
        self.assertEqual(self.report["strength"], WEAK)

    def test_the_relationship_is_reported_as_unstable(self):
        regime = self.report["regime"]
        self.assertEqual(regime["regime_label"], MIXED)
        self.assertGreater(regime["max_beta"] - regime["min_beta"], 0.05)

    def test_exposure_is_an_association_only(self):
        self.assertEqual(self.report["exposure"]["status"], "association_only")
        self.assertGreaterEqual(len(self.report["exposure"]["what_would_change_it"]), 3)

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.report, schema=TOT_EXPOSURE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
