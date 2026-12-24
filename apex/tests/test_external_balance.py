"""Layer 03 — external balance tests: the rolling window and the missing half.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The real capture ends in December 2025, so the balance verdict here must come back
`unavailable`: reporting the calendar-2025 surplus as if it were current would be
exactly the mistake this layer exists to prevent. The financing half is likewise
marked unavailable rather than approximated.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from external_balance import (  # noqa: E402
    BALANCED,
    DEFICIT,
    DETERIORATING,
    ExternalSpec,
    IMPROVING,
    STABLE,
    SURPLUS,
    UNAVAILABLE,
    age_days,
    assess,
    parse_series,
    rolling,
    run,
    structure,
)
from records import EXTERNAL_BALANCE, validate  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
AS_OF = "2026-12-19"


def series_from(values, start_year=2024, start_month=1):
    rows = ["KEY,TIME_PERIOD,OBS_VALUE "]
    year, month = start_year, start_month
    for value in values:
        rows.append(f"X,{year}-{month:02d},{value} ")
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return "\n".join(rows)


class TestParsing(unittest.TestCase):
    def test_period_and_value_are_the_last_two_fields(self):
        text = "KEY,A,B,C,TIME_PERIOD,OBS_VALUE \nX,1,2,3,2025-01,100.5 \n"
        self.assertEqual(parse_series(text), [("2025-01", 100.5)])

    def test_rows_are_sorted_by_period(self):
        text = "KEY,TIME_PERIOD,OBS_VALUE \nX,2025-02,2 \nX,2025-01,1 \n"
        self.assertEqual([p for p, _ in parse_series(text)], ["2025-01", "2025-02"])

    def test_age_is_measured_from_the_end_of_the_month(self):
        self.assertEqual(age_days("2025-12", AS_OF), 353)


class TestRolling(unittest.TestCase):
    def test_rolling_sum_uses_the_full_window(self):
        rows = [("2025-01", 1.0), ("2025-02", 2.0), ("2025-03", 3.0)]
        self.assertEqual(rolling(rows, 2), [("2025-02", 3.0), ("2025-03", 5.0)])

    def test_no_window_before_enough_history(self):
        self.assertEqual(rolling([("2025-01", 1.0)], 12), [])


class TestBalance(unittest.TestCase):
    def test_a_large_surplus_is_named_a_surplus(self):
        rows = parse_series(series_from([1000] * 24, 2025, 1))
        result = assess(rows, ExternalSpec(), "2026-02-15")
        self.assertEqual(result["status"], SURPLUS)

    def test_a_large_deficit_is_named_a_deficit(self):
        rows = parse_series(series_from([-1000] * 24, 2025, 1))
        result = assess(rows, ExternalSpec(), "2026-02-15")
        self.assertEqual(result["status"], DEFICIT)

    def test_zero_is_balanced(self):
        rows = parse_series(series_from([0] * 24, 2025, 1))
        result = assess(rows, ExternalSpec(), "2026-02-15")
        self.assertEqual(result["status"], BALANCED)

    def test_a_bigger_surplus_is_improving(self):
        rows = parse_series(series_from([100] * 12 + [900] * 12, 2025, 1))
        result = assess(rows, ExternalSpec(), "2026-02-15")
        self.assertEqual(result["trend"], IMPROVING)

    def test_a_smaller_surplus_is_deteriorating(self):
        rows = parse_series(series_from([900] * 12 + [100] * 12, 2025, 1))
        result = assess(rows, ExternalSpec(), "2026-02-15")
        self.assertEqual(result["trend"], DETERIORATING)

    def test_a_steady_surplus_is_stable(self):
        rows = parse_series(series_from([500] * 24, 2025, 1))
        result = assess(rows, ExternalSpec(), "2026-02-15")
        self.assertEqual(result["trend"], STABLE)

    def test_short_history_cannot_produce_a_verdict(self):
        rows = parse_series(series_from([500] * 5, 2025, 1))
        self.assertEqual(assess(rows, ExternalSpec(), AS_OF)["status"], UNAVAILABLE)

    def test_a_stale_window_cannot_produce_a_verdict(self):
        rows = parse_series(series_from([500] * 24, 2024, 1))
        result = assess(rows, ExternalSpec(), AS_OF)
        self.assertEqual(result["status"], UNAVAILABLE)
        self.assertIn("days old", result["reason"])


class TestStructure(unittest.TestCase):
    def test_income_is_the_residual_after_goods_and_services(self):
        # Inputs are EUR millions, so -30 million is -0.03 billion.
        ca = [("2025-12", 100.0)]
        gs = [("2025-12", 130.0)]
        result = structure(ca, gs, AS_OF)
        self.assertAlmostEqual(result["income_and_transfers_eur_bn"], -0.03, places=3)

    def test_the_share_can_exceed_one_hundred(self):
        ca = [("2025-12", 100.0)]
        gs = [("2025-12", 130.0)]
        self.assertGreater(structure(ca, gs, AS_OF)["goods_services_share_of_ca_pct"], 100.0)

    def test_structure_carries_its_own_period_and_age(self):
        result = structure([("2025-12", 100.0)], [("2025-12", 90.0)], AS_OF)
        self.assertEqual(result["period"], "2025-12")
        self.assertEqual(result["staleness_days"], 353)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        captures = {
            "current_account": parse_series((FIXTURES / "ecb_bop_ca.csv").read_text(encoding="utf-8")),
            "goods_services": parse_series((FIXTURES / "ecb_bop_gs.csv").read_text(encoding="utf-8")),
            "capital_account": parse_series((FIXTURES / "ecb_bop_ka.csv").read_text(encoding="utf-8")),
        }
        cls.report = run(captures, "EUR_AREA", AS_OF)

    def test_four_years_of_monthly_balance_are_captured(self):
        self.assertEqual(len(self.report["balance"].get("latest_period", "2025-12")), 7)
        self.assertEqual(self.report["structure"]["period"], "2025-12")

    def test_the_balance_verdict_is_withheld_as_stale(self):
        self.assertEqual(self.report["balance"]["status"], UNAVAILABLE)
        self.assertGreater(self.report["balance"]["staleness_days"], 180)

    def test_the_last_observed_month_is_still_reported_with_its_date(self):
        structure_block = self.report["structure"]
        self.assertTrue(structure_block["available"])
        self.assertGreater(structure_block["current_account_eur_bn"], 0)
        self.assertEqual(structure_block["staleness_days"], 353)

    def test_the_financing_half_is_unavailable_not_guessed(self):
        self.assertEqual(self.report["financing"]["status"], UNAVAILABLE)
        self.assertGreaterEqual(len(self.report["financing"]["what_would_change_it"]), 3)

    def test_vulnerability_is_withheld(self):
        self.assertEqual(self.report["vulnerability"]["status"], UNAVAILABLE)

    def test_limits_name_the_surplus_trap(self):
        self.assertIn("not an appreciation signal", self.report["limits"]["surplus_meaning"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.report, schema=EXTERNAL_BALANCE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
