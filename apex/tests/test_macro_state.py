"""Layer 03 — macro state tests: the staleness discipline.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The real capture here is lopsided on purpose by the data itself: euro-area
unemployment is current, inflation is a year old and GDP is three quarters old. The
tests assert that the stale dimensions report `stale` with no level, rather than
being averaged into a confident state built from three different eras.
"""

import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from macro_state import (  # noqa: E402
    parse_fred,
    year_over_year,
    ABOVE_BAND,
    BELOW_BAND,
    CONTRACTING,
    COOLING,
    EXPANDING,
    FLAT,
    HEATING,
    IN_BAND,
    LOOSE,
    LOOSENING,
    NORMAL,
    STALE,
    STALLING,
    StateSpec,
    TIGHT,
    TIGHTENING,
    parse_csv,
    period_end,
    relative,
    staleness_days,
    state,
)
from records import MACRO_STATE, validate  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
AS_OF = "2026-12-18"


def monthly(values, start_year=2025, start_month=1):
    rows = ["KEY,TIME_PERIOD,OBS_VALUE "]
    year, month = start_year, start_month
    for value in values:
        rows.append(f"X,{year}-{month:02d},{value} ")
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return "\n".join(rows)


class TestParsing(unittest.TestCase):
    def test_padded_header_and_values_are_stripped(self):
        rows = parse_csv(monthly([1.0, 1.1]))
        self.assertEqual(rows, [("2025-01", 1.0), ("2025-02", 1.1)])

    def test_rows_come_back_in_period_order(self):
        text = "KEY,TIME_PERIOD,OBS_VALUE \nX,2025-03,3 \nX,2025-01,1 \n"
        self.assertEqual(parse_csv(text), [("2025-01", 1.0), ("2025-03", 3.0)])

    def test_quarter_and_month_periods_both_parse(self):
        self.assertEqual(period_end("2026-Q1"), date(2026, 3, 31))
        self.assertEqual(period_end("2025-12"), date(2025, 12, 31))
        self.assertEqual(period_end("2026-Q4"), date(2026, 12, 31))

    def test_staleness_is_measured_from_the_end_of_the_period(self):
        self.assertEqual(staleness_days("2026-11", "2026-12-18"), 18)


class TestInflationLevels(unittest.TestCase):
    def test_above_the_band(self):
        st = state({"inflation": parse_csv(monthly([4.0] * 12, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["inflation"]["level"], ABOVE_BAND)

    def test_inside_the_band(self):
        st = state({"inflation": parse_csv(monthly([2.1] * 12, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["inflation"]["level"], IN_BAND)

    def test_below_the_band(self):
        st = state({"inflation": parse_csv(monthly([0.4] * 12, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["inflation"]["level"], BELOW_BAND)

    def test_rising_inflation_is_heating(self):
        values = [1.5] * 9 + [1.8, 2.0, 2.3]
        st = state({"inflation": parse_csv(monthly(values, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["inflation"]["momentum"], HEATING)

    def test_falling_inflation_is_cooling(self):
        values = [3.0] * 9 + [2.4, 2.1, 1.9]
        st = state({"inflation": parse_csv(monthly(values, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["inflation"]["momentum"], COOLING)


class TestLabourLevels(unittest.TestCase):
    def test_unemployment_below_its_own_mean_is_tight(self):
        values = [7.0] * 11 + [6.0]
        st = state({"labour": parse_csv(monthly(values, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["labour"]["level"], TIGHT)

    def test_unemployment_above_its_own_mean_is_loose(self):
        values = [6.0] * 11 + [7.5]
        st = state({"labour": parse_csv(monthly(values, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["labour"]["level"], LOOSE)

    def test_rising_unemployment_is_loosening_not_heating(self):
        values = [6.2] * 9 + [6.4, 6.6, 6.8]
        st = state({"labour": parse_csv(monthly(values, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["labour"]["momentum"], LOOSENING)

    def test_falling_unemployment_is_tightening(self):
        values = [7.0] * 9 + [6.8, 6.6, 6.4]
        st = state({"labour": parse_csv(monthly(values, 2026, 1))}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["labour"]["momentum"], TIGHTENING)


class TestGrowthLevels(unittest.TestCase):
    def test_positive_growth_above_the_floor_is_expanding(self):
        text = "KEY,TIME_PERIOD,OBS_VALUE \nX,2026-Q4,2.0 \n"
        st = state({"growth": parse_csv(text)}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["growth"]["level"], EXPANDING)

    def test_zero_to_one_percent_is_stalling(self):
        text = "KEY,TIME_PERIOD,OBS_VALUE \nX,2026-Q4,0.5 \n"
        st = state({"growth": parse_csv(text)}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["growth"]["level"], STALLING)

    def test_negative_growth_is_contracting(self):
        text = "KEY,TIME_PERIOD,OBS_VALUE \nX,2026-Q4,-0.7 \n"
        st = state({"growth": parse_csv(text)}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["growth"]["level"], CONTRACTING)


class TestStaleness(unittest.TestCase):
    def test_an_old_dimension_has_no_level(self):
        st = state({"inflation": parse_csv(monthly([4.0] * 6, 2024, 1))}, "EUR", AS_OF)
        dimension = st["dimensions"]["inflation"]
        self.assertEqual(dimension["status"], STALE)
        self.assertIsNone(dimension["level"])
        self.assertIn("days old", dimension["reason"])

    def test_a_missing_dimension_is_thin_not_zero(self):
        st = state({}, "EUR", AS_OF)
        self.assertEqual(st["dimensions"]["growth"]["status"], "thin_evidence")
        self.assertEqual(st["usable_dimensions"], 0)
        self.assertEqual(st["confidence"], 0.0)

    def test_the_limit_is_configurable_and_reported(self):
        st = state({"inflation": parse_csv(monthly([2.0] * 36, 2023, 1))}, "EUR", AS_OF, StateSpec(max_stale_days=1000))
        self.assertEqual(st["dimensions"]["inflation"]["status"], "available")
        self.assertEqual(st["spec"]["max_stale_days"], 1000)


class TestRelative(unittest.TestCase):
    def test_a_lone_currency_gets_no_verdict(self):
        result = relative(state({}, "EUR", AS_OF), None)
        self.assertFalse(result["available"])
        self.assertIn("against another", result["reason"])

    def test_two_states_compare_dimension_by_dimension(self):
        left = state({"labour": parse_csv(monthly([6.0] * 12, 2026, 1))}, "EUR", AS_OF)
        right = state({"labour": parse_csv(monthly([4.1] * 12, 2026, 1))}, "USD", AS_OF)
        result = relative(left, right)
        self.assertTrue(result["available"])
        self.assertAlmostEqual(result["dimensions"]["labour"]["difference"], 1.9, places=3)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.series = {
            name: parse_csv((FIXTURES / file).read_text(encoding="utf-8"))
            for name, file in (
                ("inflation", "ecb_hicp_ea.csv"),
                ("labour", "ecb_unemp_ea.csv"),
                ("growth", "ecb_gdp_ea.csv"),
            )
        }
        cls.state = state(cls.series, "EUR", AS_OF)

    def test_captures_hold_three_years_of_monthly_data(self):
        self.assertEqual(len(self.series["inflation"]), 36)
        self.assertEqual(len(self.series["labour"]), 36)

    def test_unemployment_is_current_and_usable(self):
        labour = self.state["dimensions"]["labour"]
        self.assertEqual(labour["status"], "available")
        self.assertEqual(labour["latest_value"], 6.6)
        self.assertEqual(labour["latest_period"], "2026-10")
        self.assertEqual(labour["level"], NORMAL)

    def test_inflation_and_growth_are_too_old_to_use(self):
        self.assertEqual(self.state["stale_dimensions"], ["inflation", "growth"])
        self.assertEqual(self.state["usable_dimensions"], 1)

    def test_no_averaged_verdict_is_issued_from_mixed_vintages(self):
        self.assertLess(self.state["confidence"], 1.0)
        self.assertEqual(self.state["confidence"], self.state["dimensions"]["labour"]["confidence"])

    def test_state_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=MACRO_STATE, schema_version=1, relative_view={"available": False}))


def fred_doc(observations, frequency="monthly"):
    return {"frequency": frequency, "observations": [{"date": d, "value": v} for d, v in observations]}


class TestFredSeries(unittest.TestCase):
    def test_monthly_dates_become_year_month(self):
        rows = parse_fred(fred_doc([("2026-03-01", 100.0)]))
        self.assertEqual(rows, [("2026-03", 100.0)])

    def test_quarterly_dates_become_quarters(self):
        rows = parse_fred(fred_doc([("2026-07-01", 5.0)], "quarterly"))
        self.assertEqual(rows, [("2026-Q3", 5.0)])

    def test_year_over_year_drops_the_base_period(self):
        rows = [("2025-01", 100.0), ("2025-02", 100.0), ("2026-01", 103.0)]
        self.assertEqual(year_over_year(rows, 1), [("2025-02", 0.0), ("2026-01", 3.0)])

    def test_year_over_year_needs_a_full_year_of_history(self):
        rows = [("2026-01", 100.0), ("2026-02", 101.0)]
        self.assertEqual(year_over_year(rows, 12), [])


class TestUsState(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def load(name, frequency, periods):
            document = json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8"))
            document["frequency"] = frequency
            rows = parse_fred(document)
            return year_over_year(rows, periods) if periods else rows

        cls.series = {
            "inflation": load("cpi", "monthly", 12),
            "labour": load("unrate", "monthly", None),
            "growth": load("gdp", "quarterly", 4),
        }
        cls.state = state(cls.series, "USD", AS_OF)

    def test_live_fred_capture_is_complete(self):
        self.assertEqual(self.state["usable_dimensions"], 3)
        self.assertEqual(self.state["stale_dimensions"], [])

    def test_us_inflation_is_above_the_band(self):
        inflation = self.state["dimensions"]["inflation"]
        self.assertGreater(inflation["latest_value"], 2.0)
        self.assertEqual(inflation["level"], ABOVE_BAND)

    def test_us_unemployment_is_tight_and_tightening(self):
        labour = self.state["dimensions"]["labour"]
        self.assertEqual(labour["level"], TIGHT)
        self.assertEqual(labour["momentum"], TIGHTENING)

    def test_us_growth_is_expanding(self):
        self.assertEqual(self.state["dimensions"]["growth"]["level"], EXPANDING)

    def test_index_levels_are_never_reported_as_inflation(self):
        latest = self.state["dimensions"]["inflation"]["latest_value"]
        self.assertLess(latest, 20.0, "an index level leaked through instead of a percent change")


class TestCurrencyComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from run_macro import load_ecb, load_fred

        cls.eur = state(load_ecb(), "EUR", AS_OF)
        cls.usd = state(load_fred(), "USD", AS_OF)
        cls.view = relative(cls.usd, cls.eur)

    def test_the_relative_view_is_available_once_two_currencies_exist(self):
        self.assertTrue(self.view["available"])
        self.assertEqual(self.view["left"], "USD")
        self.assertEqual(self.view["right"], "EUR")

    def test_labour_is_the_only_comparable_dimension(self):
        dimensions = self.view["dimensions"]
        self.assertTrue(dimensions["labour"]["comparable"])
        self.assertFalse(dimensions["inflation"]["comparable"])
        self.assertFalse(dimensions["growth"]["comparable"])

    def test_only_comparable_dimensions_produce_a_difference(self):
        self.assertAlmostEqual(self.view["dimensions"]["labour"]["difference"], -2.6, places=2)
        self.assertIsNone(self.view["dimensions"]["inflation"]["difference"])

    def test_the_comparison_carries_its_calendar_caveat(self):
        self.assertIn("reporting calendars", self.view["caveat"])


if __name__ == "__main__":
    unittest.main()
