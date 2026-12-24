"""Tests for 05_positioning/01_public_positioning."""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "01_public_positioning"))

from records import POSITIONING_STATE, validate  # noqa: E402
from public_positioning import (  # noqa: E402
    BALANCED,
    CROWDED_LONG,
    CROWDED_SHORT,
    INSUFFICIENT,
    PositioningSpec,
    category_state,
    crowding_label,
    net_by_category,
    parse_reports,
    percentile,
    positioning_state,
    report_format,
)

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"

TFF_RECORD = {
    "report_date_as_yyyy_mm_dd": "2026-12-14T00:00:00.000",
    "open_interest_all": "1000",
    "dealer_positions_long_all": "100",
    "dealer_positions_short_all": "300",
    "asset_mgr_positions_long": "500",
    "asset_mgr_positions_short": "200",
    "lev_money_positions_long": "150",
    "lev_money_positions_short": "250",
    "other_rept_positions_long": "40",
    "other_rept_positions_short": "10",
    "nonrept_positions_long_all": "60",
    "nonrept_positions_short_all": "20",
}

LEGACY_RECORD = {
    "report_date_as_yyyy_mm_dd": "2026-12-14T00:00:00.000",
    "open_interest_all": "1000",
    "noncomm_positions_long_all": "400",
    "noncomm_positions_short_all": "100",
    "comm_positions_long_all": "200",
    "comm_positions_short_all": "450",
    "nonrept_positions_long_all": "90",
    "nonrept_positions_short_all": "60",
}


def load(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document["observations"] if isinstance(document, dict) else document


class TestNetting(unittest.TestCase):
    def test_tff_categories_are_netted_per_trader_type(self):
        nets = net_by_category(TFF_RECORD)
        self.assertEqual(nets["dealer"], -200)
        self.assertEqual(nets["asset_manager"], 300)
        self.assertEqual(nets["leveraged_money"], -100)
        self.assertEqual(nets["retail"], 40)

    def test_legacy_categories_are_netted_per_trader_type(self):
        nets = net_by_category(LEGACY_RECORD)
        self.assertEqual(nets["non_commercial"], 300)
        self.assertEqual(nets["commercial"], -250)

    def test_the_two_report_formats_are_named(self):
        self.assertEqual(report_format(TFF_RECORD), "tff")
        self.assertEqual(report_format(LEGACY_RECORD), "legacy")

    def test_a_record_without_known_fields_names_no_categories(self):
        self.assertEqual(net_by_category({"report_date_as_yyyy_mm_dd": "2026-12-14"}), {})


class TestParse(unittest.TestCase):
    def test_reports_come_out_oldest_first(self):
        rows = parse_reports(
            [
                dict(TFF_RECORD, report_date_as_yyyy_mm_dd="2026-12-14T00:00:00.000"),
                dict(TFF_RECORD, report_date_as_yyyy_mm_dd="2026-12-07T00:00:00.000"),
            ]
        )
        self.assertEqual([row[0] for row in rows], ["2026-12-07", "2026-12-14"])

    def test_one_week_is_one_row_even_if_two_dates_are_reported(self):
        rows = parse_reports(
            [
                dict(TFF_RECORD, report_date_as_yyyy_mm_dd="2026-12-14T00:00:00.000"),
                dict(TFF_RECORD, report_date_as_yyyy_mm_dd="2026-12-16T00:00:00.000"),
            ]
        )
        self.assertEqual(len(rows), 1)

    def test_records_without_categories_are_dropped(self):
        self.assertEqual(parse_reports([{"report_date_as_yyyy_mm_dd": "2026-12-14"}]), [])


class TestPercentile(unittest.TestCase):
    def test_the_highest_value_is_the_hundredth_percentile(self):
        self.assertEqual(percentile([1, 2, 3, 4], 4), 1.0)

    def test_a_middle_value_sits_in_the_middle(self):
        self.assertEqual(percentile([1, 2, 3, 4], 2), 0.5)

    def test_no_history_means_no_percentile(self):
        self.assertIsNone(percentile([], 5))


class TestCrowding(unittest.TestCase):
    def test_a_top_decile_position_is_crowded_long(self):
        self.assertEqual(crowding_label(0.95), CROWDED_LONG)

    def test_a_bottom_decile_position_is_crowded_short(self):
        self.assertEqual(crowding_label(0.05), CROWDED_SHORT)

    def test_the_middle_is_balanced(self):
        self.assertEqual(crowding_label(0.5), BALANCED)

    def test_short_history_withholds_the_label_but_keeps_the_number(self):
        series = [("2026-01-0%d" % day, day) for day in range(1, 6)]
        state = category_state("dealer", series, 1000, PositioningSpec())
        self.assertEqual(state["crowding"], INSUFFICIENT)
        self.assertIsNotNone(state["percentile"])
        self.assertFalse(state["reliable"])


class TestState(unittest.TestCase):
    def test_no_reports_is_unavailable_with_a_reason(self):
        state = positioning_state("GOLD", [], AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("COT", state["reason"])

    def test_the_lag_is_computed_from_the_report_date(self):
        state = positioning_state("EUR_FX", [TFF_RECORD], AS_OF)
        self.assertEqual(state["lag_days"], 5)

    def test_net_side_is_reported_next_to_the_percentile(self):
        state = positioning_state("EUR_FX", [TFF_RECORD], AS_OF)
        dealer = next(row for row in state["categories"] if row["category"] == "dealer")
        self.assertEqual(dealer["net_side"], "short")


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eur = positioning_state("EUR_FX", load("cftc_cot_eurfx_history"), AS_OF)
        cls.gold = positioning_state("GOLD", load("cftc_cot_gold_history"), AS_OF)

    def test_the_history_is_long_enough_for_percentiles(self):
        for state in (self.eur, self.gold):
            self.assertTrue(state["available"])
            self.assertGreater(state["history_weeks"], 90)

    def test_every_category_is_published_with_its_side(self):
        for state in (self.eur, self.gold):
            for row in state["categories"]:
                self.assertIn(row["net_side"], ("long", "short", "flat"))
                self.assertIn(row["crowding"], (CROWDED_LONG, CROWDED_SHORT, BALANCED, INSUFFICIENT))

    def test_leveraged_money_is_short_euro_at_a_low_percentile(self):
        leveraged = next(row for row in self.eur["categories"] if row["category"] == "leveraged_money")
        self.assertEqual(leveraged["net_side"], "short")
        self.assertEqual(leveraged["crowding"], CROWDED_SHORT)

    def test_the_lag_is_never_zero_because_the_report_is_old_by_construction(self):
        for state in (self.eur, self.gold):
            self.assertGreaterEqual(state["lag_days"], 3)

    def test_the_record_says_what_it_cannot_cover(self):
        limits = self.eur["limits"]
        self.assertIn("spot FX", limits["coverage"])
        self.assertIn("stock", limits["not_flow"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.eur, schema=POSITIONING_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
