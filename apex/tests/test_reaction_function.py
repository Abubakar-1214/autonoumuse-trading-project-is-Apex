"""Layer 03 — reaction-function tests: three variants, and a refusal to average.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

A wide band from an unknown r* is not a reason to refuse a stance; two variants
pointing opposite ways is. These tests pin that distinction, and pin the real
result: on this data the rule sits well above the Fed's actual rate and straddles
the ECB's, so only one of the two currencies gets a stance.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from records import REACTION_ESTIMATE, validate  # noqa: E402
from reaction import (  # noqa: E402
    ACCOMMODATIVE,
    CORE,
    NEUTRAL,
    PATIENT,
    RESTRICTIVE,
    RuleSpec,
    UNDETERMINED,
    VARIANTS,
    evaluate,
    relative,
    rule,
    run,
)

AS_OF = "2026-12-19"


class TestRule(unittest.TestCase):
    def test_the_core_variant_matches_the_formula(self):
        # r* 1 + pi 3 + 1.0*(3-2) - 1.0*(4-4.5) = 5.5
        result = rule(3.0, 4.0, 3.0, RuleSpec(), VARIANTS[CORE])
        self.assertAlmostEqual(result["implied_rate"], 5.5, places=3)
        self.assertAlmostEqual(result["gap"], 2.5, places=3)

    def test_higher_unemployment_lowers_the_implied_rate(self):
        low = rule(2.0, 3.0, 2.0, RuleSpec(), VARIANTS[CORE])["implied_rate"]
        high = rule(2.0, 7.0, 2.0, RuleSpec(), VARIANTS[CORE])["implied_rate"]
        self.assertLess(high, low)

    def test_higher_inflation_raises_it(self):
        low = rule(1.0, 4.5, 2.0, RuleSpec(), VARIANTS[CORE])["implied_rate"]
        high = rule(4.0, 4.5, 2.0, RuleSpec(), VARIANTS[CORE])["implied_rate"]
        self.assertGreater(high, low)

    def test_the_patient_variant_implies_a_higher_rate(self):
        lean = rule(3.0, 4.0, 3.0, RuleSpec(), VARIANTS[CORE])["implied_rate"]
        patient = rule(3.0, 4.0, 3.0, RuleSpec(), VARIANTS[PATIENT])["implied_rate"]
        self.assertGreater(patient, lean)


class TestVerdicts(unittest.TestCase):
    def test_every_variant_above_means_accommodative(self):
        stance = evaluate(4.0, 4.0, 2.0)
        self.assertEqual(stance["verdict"], ACCOMMODATIVE)

    def test_every_variant_below_means_restrictive(self):
        stance = evaluate(0.0, 8.0, 5.0)
        self.assertEqual(stance["verdict"], RESTRICTIVE)

    def test_a_central_variant_at_the_actual_rate_is_neutral(self):
        # Core implies 3.0 against an actual 3.0; the outer variants straddle.
        stance = evaluate(2.0, 4.5, 3.0)
        self.assertEqual(stance["verdict"], NEUTRAL)
        self.assertGreater(stance["disagreement"], 0.5)

    def test_a_straddle_is_undetermined_not_averaged(self):
        # Chosen so the lean and patient variants fall on opposite sides.
        stance = evaluate(1.9, 6.6, 2.5)
        self.assertEqual(stance["verdict"], UNDETERMINED)
        self.assertIn("disagree about direction", stance["reason"])

    def test_a_wide_band_alone_does_not_block_a_stance(self):
        stance = evaluate(4.0, 4.0, 2.0)
        self.assertGreater(stance["disagreement"], 0.5)
        self.assertEqual(stance["verdict"], ACCOMMODATIVE)

    def test_stale_inputs_make_it_provisional(self):
        stance = evaluate(1.9, 6.6, 2.5, stale_inputs=["inflation"])
        self.assertTrue(stance["provisional"])
        self.assertEqual(stance["stale_inputs"], ["inflation"])


class TestRelative(unittest.TestCase):
    def test_one_currency_cannot_be_compared(self):
        self.assertFalse(relative(run("EUR", 2.0, 6.0, 2.0, AS_OF), None)["available"])

    def test_two_stances_produce_a_differential(self):
        left = run("USD", 3.7, 4.0, 3.88, AS_OF)
        right = run("EUR", 1.9, 6.6, 2.5, AS_OF)
        view = relative(left, right)
        self.assertTrue(view["available"])
        self.assertAlmostEqual(view["actual_differential"], 1.38, places=2)
        self.assertGreater(view["implied_differential"], 0)


class TestRealInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.usd = run("USD", 3.7325, 4.0, 3.88, AS_OF)
        cls.eur = run("EUR", 1.9, 6.6, 2.5, AS_OF, stale_inputs=["inflation (2025-12 capture)"])

    def test_the_us_rule_sits_above_the_fed_rate(self):
        self.assertGreater(self.usd["stance"]["implied_band"][0], 3.88)
        self.assertEqual(self.usd["stance"]["verdict"], ACCOMMODATIVE)

    def test_the_euro_stance_is_not_claimed(self):
        self.assertEqual(self.eur["stance"]["verdict"], UNDETERMINED)
        self.assertTrue(self.eur["stance"]["provisional"])

    def test_the_rule_never_claims_to_be_the_formula(self):
        self.assertIn("no central bank publishes a Taylor rule", self.usd["limits"]["not_the_formula"])
        self.assertIn("dual mandate", self.usd["limits"]["mandates_differ"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.usd, schema=REACTION_ESTIMATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
