"""Layer 03 — fiscal tests: mechanisms named, a currency call refused.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The point of these tests is the boundary: the module may say "the debt stock is
above 90% and the deficit is above 3% of GDP, so this profile is pressured". It may
not say what that means for the currency, and `not_a_currency_forecast` is asserted
on every real profile.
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

from fiscal import (  # noqa: E402
    DEBT_RISING,
    FiscalSpec,
    HIGH_DEBT,
    LARGE_DEFICIT,
    NARROWING,
    PRESSURE,
    RISING_INTEREST,
    STABLE,
    UNAVAILABLE,
    WATCH,
    WIDENING,
    parse_fred,
    profile,
    quarter_label,
    trend,
    trend_of_magnitude,
)
from records import SOVEREIGN_PROFILE, validate  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
AS_OF = "2026-12-19"


def quarters(values, start_year=2020, start_quarter=1):
    rows = []
    year, quarter = start_year, start_quarter
    for value in values:
        rows.append((f"{year}-Q{quarter}", value))
        quarter += 1
        if quarter == 5:
            quarter, year = 1, year + 1
    return rows


def capture(name, frequency):
    document = json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8"))
    return parse_fred(document, frequency)


def clean(spec=None):
    """A profile with nothing to report, used as the base for one-flag tests."""
    spec = spec or FiscalSpec()
    return profile(
        quarters([50.0] * 8, 2025),
        quarters([-1.0] * 8, 2025),
        quarters([100.0] * 8, 2025),
        "TEST",
        AS_OF,
        spec,
    )


class TestParsing(unittest.TestCase):
    def test_quarter_labels(self):
        self.assertEqual(quarter_label("2026-07-01"), "2026-Q3")
        self.assertEqual(quarter_label("2026-01-01"), "2026-Q1")

    def test_annual_series_key_by_year(self):
        rows = parse_fred({"observations": [{"date": "2025-01-01", "value": 1.5}]}, "annual")
        self.assertEqual(rows, [("2025", 1.5)])


class TestTrends(unittest.TestCase):
    def test_a_rising_series_is_rising(self):
        self.assertEqual(trend(quarters([10, 11, 12, 13, 14]), 4)["direction"], "rising")

    def test_a_falling_series_is_falling(self):
        self.assertEqual(trend(quarters([14, 13, 12, 11, 10]), 4)["direction"], "falling")

    def test_a_flat_series_is_flat(self):
        self.assertEqual(trend(quarters([10, 10, 10, 10, 10]), 4)["direction"], "flat")

    def test_a_bigger_deficit_widens(self):
        self.assertEqual(trend_of_magnitude(quarters([-2, -3, -4, -5, -6]), 4)["direction"], WIDENING)

    def test_a_smaller_deficit_narrows(self):
        self.assertEqual(trend_of_magnitude(quarters([-6, -5, -4, -3, -2]), 4)["direction"], NARROWING)


class TestFlags(unittest.TestCase):
    def test_a_clean_profile_is_stable(self):
        report = clean()
        self.assertEqual(report["pressure_flags"], [])
        self.assertEqual(report["verdict"], STABLE)

    def test_high_debt_alone_is_a_watch(self):
        report = profile(quarters([120.0] * 8, 2025), quarters([-1.0] * 8, 2025),
                         quarters([100.0] * 8, 2025), "TEST", AS_OF)
        self.assertIn(HIGH_DEBT, report["pressure_flags"])
        self.assertEqual(report["verdict"], WATCH)

    def test_two_flags_make_it_pressured(self):
        report = profile(quarters([120.0] * 8, 2025), quarters([-6.0] * 8, 2025),
                         quarters([100.0] * 8, 2025), "TEST", AS_OF)
        self.assertIn(HIGH_DEBT, report["pressure_flags"])
        self.assertIn(LARGE_DEFICIT, report["pressure_flags"])
        self.assertEqual(report["verdict"], PRESSURE)

    def test_rising_debt_is_flagged(self):
        report = profile(quarters([80.0, 84.0, 88.0, 92.0, 96.0], 2025), quarters([-1.0] * 5, 2025),
                         quarters([100.0] * 5, 2025), "TEST", AS_OF)
        self.assertIn(DEBT_RISING, report["pressure_flags"])

    def test_interest_growing_faster_than_the_threshold_is_flagged(self):
        report = profile(quarters([80.0] * 8, 2025), quarters([-1.0] * 8, 2025),
                         quarters([100.0, 100.0, 100.0, 100.0, 150.0, 150.0, 150.0, 150.0], 2025),
                         "TEST", AS_OF)
        self.assertIn(RISING_INTEREST, report["pressure_flags"])

    def test_a_stale_debt_series_withholds_the_verdict(self):
        report = profile(quarters([120.0] * 40, 2005), quarters([-6.0] * 40, 2005),
                         quarters([100.0] * 40, 2005), "TEST", AS_OF)
        self.assertEqual(report["debt"]["status"], UNAVAILABLE)
        self.assertEqual(report["verdict"], UNAVAILABLE)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = profile(
            capture("debt_gdp", "quarterly"),
            capture("deficit_gdp", "annual"),
            capture("interest", "quarterly"),
            "US",
            AS_OF,
        )

    def test_us_debt_is_above_the_pressure_line(self):
        self.assertGreater(self.report["debt"]["value"], 90.0)
        self.assertIn(HIGH_DEBT, self.report["pressure_flags"])

    def test_us_deficit_is_flagged(self):
        self.assertLess(self.report["deficit"]["value"], 0)
        self.assertIn(LARGE_DEFICIT, self.report["pressure_flags"])

    def test_the_deficit_trend_uses_deficit_language(self):
        # Against 2021 the US deficit has narrowed; what matters is that the label is
        # one of widening/narrowing and never the ambiguous "rising".
        direction = self.report["deficit"]["trend"]["direction"]
        self.assertIn(direction, (WIDENING, NARROWING))

    def test_the_interest_bill_and_its_growth_are_reported(self):
        self.assertGreater(self.report["interest"]["value"], 1000.0)
        self.assertIn("yoy_pct", self.report["interest"])

    def test_the_us_profile_is_pressured_but_not_a_forecast(self):
        self.assertEqual(self.report["verdict"], PRESSURE)
        self.assertTrue(self.report["not_a_currency_forecast"])

    def test_the_missing_euro_side_is_admitted(self):
        self.assertIn("euro-area side is absent", self.report["limits"]["currency_denomination"])

    def test_profile_satisfies_the_record_schema(self):
        validate(dict(self.report, schema=SOVEREIGN_PROFILE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
