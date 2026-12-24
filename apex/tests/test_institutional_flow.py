"""Tests for 05_positioning/02_institutional_flow."""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "02_institutional_flow"))

from institutional_flow import (  # noqa: E402
    ADDING,
    CONTRACT_SPECS,
    FLAT,
    REDUCING,
    FlowSpec,
    category_flow,
    flow_state,
    iso_week,
    net_by_category,
    notional_usd,
    weekly_positions,
    weekly_prices,
)
from records import FLOW_STATE, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-19"

TFF = {
    "report_date_as_yyyy_mm_dd": "2026-12-14T00:00:00.000",
    "dealer_positions_long_all": "100",
    "dealer_positions_short_all": "300",
    "asset_mgr_positions_long": "500",
    "asset_mgr_positions_short": "200",
    "lev_money_positions_long": "150",
    "lev_money_positions_short": "250",
    "other_rept_positions_long": "40",
    "other_rept_positions_short": "10",
    "nonrept_positions_long_all": "1",
    "nonrept_positions_short_all": "1",
}


def load(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document["observations"] if isinstance(document, dict) else document


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))["bars"]


def weekly_series(changes, start_net=1000):
    """[(week, {category: net})] — cumulative net se changes."""
    series = []
    net = start_net
    for index, change in enumerate(changes):
        net += change
        series.append((f"2026-W{index + 1:02d}", {"asset_manager": net}))
    return series


class TestNetting(unittest.TestCase):
    def test_tff_categories_are_netted(self):
        nets = net_by_category(TFF)
        self.assertEqual(nets["asset_manager"], 300)
        self.assertEqual(nets["dealer"], -200)

    def test_legacy_categories_are_netted(self):
        legacy = {
            "noncomm_positions_long_all": "400",
            "noncomm_positions_short_all": "100",
            "comm_positions_long_all": "200",
            "comm_positions_short_all": "450",
        }
        nets = net_by_category(legacy)
        self.assertEqual(nets["non_commercial"], 300)
        self.assertEqual(nets["commercial"], -250)

    def test_unknown_record_has_no_categories(self):
        self.assertEqual(net_by_category({"report_date_as_yyyy_mm_dd": "2026-12-14"}), {})


class TestWeeks(unittest.TestCase):
    def test_the_iso_week_label_is_stable_for_a_week(self):
        self.assertEqual(iso_week("2026-12-14"), iso_week("2026-12-16"))

    def test_a_bad_date_has_no_week(self):
        self.assertIsNone(iso_week("not-a-date"))

    def test_one_week_yields_one_row(self):
        series = weekly_positions(
            [
                dict(TFF, report_date_as_yyyy_mm_dd="2026-12-14T00:00:00.000"),
                dict(TFF, report_date_as_yyyy_mm_dd="2026-12-16T00:00:00.000"),
            ]
        )
        self.assertEqual(len(series), 1)

    def test_series_is_oldest_first(self):
        series = weekly_positions(
            [
                dict(TFF, report_date_as_yyyy_mm_dd="2026-12-14T00:00:00.000"),
                dict(TFF, report_date_as_yyyy_mm_dd="2026-12-07T00:00:00.000"),
            ]
        )
        self.assertLess(series[0][0], series[1][0])


class TestNotional(unittest.TestCase):
    def test_euro_contract_notional_uses_the_contract_size(self):
        self.assertEqual(notional_usd(1000, "EUR_FX", 1.10), 1000 * 125000 * 1.10)

    def test_gold_contract_notional_uses_ounces(self):
        self.assertEqual(notional_usd(10, "GOLD", 2000.0), 10 * 100 * 2000.0)

    def test_an_unknown_contract_has_no_notional(self):
        self.assertIsNone(notional_usd(10, "COPPER", 4.0))

    def test_the_specs_record_the_contract_sizes(self):
        self.assertEqual(CONTRACT_SPECS["EUR_FX"]["size"], 125000.0)
        self.assertEqual(CONTRACT_SPECS["GOLD"]["size"], 100.0)


class TestLabels(unittest.TestCase):
    def test_a_rising_position_is_adding(self):
        series = weekly_series([100, 200, 300, 400, 500])
        row = category_flow(series, "asset_manager", {}, "EUR_FX", FlowSpec())
        self.assertEqual(row["label"], ADDING)
        self.assertEqual(row["change_contracts"], 1400)

    def test_a_falling_position_is_reducing(self):
        series = weekly_series([-100, -200, -300, -400, -500])
        row = category_flow(series, "asset_manager", {}, "EUR_FX", FlowSpec())
        self.assertEqual(row["label"], REDUCING)

    def test_a_tiny_change_is_flat(self):
        series = weekly_series([10, 10, 10, 10, 10])
        row = category_flow(series, "asset_manager", {}, "EUR_FX", FlowSpec())
        self.assertEqual(row["label"], FLAT)


class TestState(unittest.TestCase):
    def test_a_short_history_is_unavailable(self):
        state = flow_state("EUR_FX", [dict(TFF)], [], AS_OF)
        self.assertFalse(state["available"])
        self.assertIn("weeks", state["reason"])

    def test_the_proxy_flag_is_always_true(self):
        records = [
            dict(TFF, report_date_as_yyyy_mm_dd=f"2026-{month:02d}-{day:02d}T00:00:00.000")
            for month, day in [(1, 5), (1, 12), (1, 19), (1, 26), (2, 2), (2, 9),
                               (2, 16), (2, 23), (3, 2), (3, 9), (3, 16), (3, 23),
                               (4, 6), (4, 13), (4, 20), (4, 27), (5, 4), (5, 11),
                               (5, 18), (5, 25), (6, 1), (6, 8), (6, 15), (6, 22),
                               (7, 6), (7, 13), (7, 20), (7, 27), (8, 3), (8, 10),
                               (8, 17), (8, 24), (9, 7)]
        ]
        state = flow_state("EUR_FX", records, [], AS_OF)
        self.assertTrue(state["available"])
        self.assertTrue(state["proxy"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eur = flow_state("EUR_FX", load("cftc_cot_eurfx_history"), bars("mt5_eurusd_d1_long"), AS_OF)
        cls.gold = flow_state("GOLD", load("cftc_cot_gold_history"), bars("mt5_xauusd_d1"), AS_OF)

    def test_both_contracts_produce_a_flow_reading(self):
        for state in (self.eur, self.gold):
            self.assertTrue(state["available"])
            self.assertGreater(state["weeks"], 90)

    def test_notional_is_positive_when_contracts_are_added(self):
        for state in (self.eur, self.gold):
            for row in state["categories"]:
                if row["label"] == ADDING and row["notional_usd"] is not None:
                    self.assertGreater(row["notional_usd"], 0)
                if row["label"] == REDUCING and row["notional_usd"] is not None:
                    self.assertLess(row["notional_usd"], 0)

    def test_the_price_used_is_recorded_with_the_notional(self):
        row = next(row for row in self.eur["categories"] if row["price_used"])
        self.assertGreater(row["price_used"], 0.5)
        self.assertLess(row["price_used"], 2.0)

    def test_alternative_explanations_are_published(self):
        self.assertEqual(len(self.eur["alternatives"]), 3)
        self.assertIn("proxy", self.eur["limits"]["proxy"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.eur, schema=FLOW_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
