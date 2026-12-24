"""Tests for 06_forecasting/07_mechanism.

Sab se ahem: observational data se causality claim nahi hoti (`causal: false`), theory
evidence se alag rehti hai, aur is pair par jo channel applicable nahi woh `unavailable`
hai — guess nahi.
"""

import csv
import datetime
import json
import math
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))
sys.path.insert(0, str(APEX / "06_forecasting" / "07_mechanism"))

from mechanism import (  # noqa: E402
    ABSENT,
    CHANNELS,
    CONTRADICTED,
    CONTRADICTS,
    FALSIFIED,
    HOLDS,
    INCONCLUSIVE,
    LEVELS,
    MEASURED,
    PENDING,
    SUPPORTS,
    THEORETICAL,
    THIN,
    UNTESTED,
    MechanismSpec,
    changes,
    correlation_test,
    daily_closes,
    difference,
    mechanism_state,
    monthly_closes,
    monthly_returns,
    parse_cot,
    pearson,
    positioning_series,
    positioning_test,
)
from records import MECHANISM_STATE, validate  # noqa: E402
from risk_appetite import parse_fred  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
AS_OF = "2026-12-24"


def month_labels(count, year=2021, month=1):
    out = []
    for index in range(count):
        number = month - 1 + index
        out.append(f"{year + number // 12:04d}-{number % 12 + 1:02d}")
    return out


def bars_for_returns(months, returns):
    """Monthly closes from percent returns; ek mahine ka ek bar."""
    price = 100.0
    bars = []
    for month in months:
        ret = returns.get(month, 0.0)
        end = price * (1.0 + ret / 100.0)
        day = datetime.date(int(month[:4]), int(month[5:7]), 15)
        bars.append(
            {
                "time": day.isoformat() + "T00:00:00Z",
                "open": price,
                "high": max(price, end),
                "low": min(price, end),
                "close": end,
                "spread": 5,
            }
        )
        price = end
    return bars


def series_from_changes(months, change_map, start=50.0):
    out = []
    level = start
    for month in months:
        level += change_map.get(month, 0.0)
        out.append((month, level))
    return out


def series_from_returns(months, return_map, start=100.0):
    out = []
    level = start
    for index, month in enumerate(months):
        if index > 0:
            level *= 1.0 + return_map.get(month, 0.0) / 100.0
        out.append((month, level))
    return out


def wave(count, amplitude=1.0):
    """Sign-alternating deterministic returns so correlation tests have both signs."""
    return [amplitude * (1.0 + 0.05 * index) * (1.0 if index % 2 == 0 else -1.0) for index in range(count)]


def synthetic_scenario(reverse_real_yield=False):
    months = month_labels(42)
    rets = wave(len(months) - 1, 1.5)
    returns = {month: rets[index] for index, month in enumerate(months[1:])}
    bars = bars_for_returns(months, returns)
    negative = {month: -value for month, value in returns.items()}

    real_change = {month: value * 5.0 for month, value in negative.items()}
    if reverse_real_yield:
        real_change = {month: -value for month, value in real_change.items()}
    dxy_returns = {month: value for month, value in negative.items()}
    vix_change = {month: value for month, value in negative.items()}
    spx_returns = {month: value for month, value in returns.items()}
    us_change = {month: value * 3.0 for month, value in negative.items()}
    series = {
        "real_yield": series_from_changes(months, real_change, 2.0),
        "us_10y": series_from_changes(months, us_change, 3.0),
        "eur_10y": series_from_changes(months, {}, 1.0),
        "vix": series_from_changes(months, vix_change, 20.0),
        "sp500": series_from_returns(months, spx_returns, 4000.0),
        "dxy": series_from_returns(months, dxy_returns, 100.0),
        "sofr": [(month, 4.0) for month in months],
        "policy_rate": [(month, 4.0) for month in months],
    }
    return months, bars, series


class TestSeriesMath(unittest.TestCase):
    def test_monthly_closes_drop_bars_past_as_of(self):
        months = month_labels(6)
        bars = bars_for_returns(months, {months[1]: 1.0, months[2]: 2.0})
        closes = monthly_closes(bars, months[3] + "-20")
        self.assertEqual([month for month, _ in closes], months[:4])
        self.assertAlmostEqual(closes[0][1], 100.0)

    def test_monthly_returns_are_percent_changes(self):
        rows = [("2024-01", 100.0), ("2024-02", 110.0), ("2024-03", 99.0)]
        returns = monthly_returns(rows)
        self.assertAlmostEqual(returns["2024-02"], 10.0)
        self.assertAlmostEqual(returns["2024-03"], -10.0)

    def test_changes_scale_to_basis_points(self):
        rows = [("2024-01", 4.0), ("2024-02", 4.25), ("2024-03", 4.10)]
        out = changes(rows, scale=100.0)
        self.assertAlmostEqual(out["2024-02"], 25.0)
        self.assertAlmostEqual(out["2024-03"], -15.0)

    def test_difference_needs_both_series(self):
        left = [("2024-01", 4.0), ("2024-02", 4.5), ("2024-03", 5.0)]
        right = [("2024-02", 3.0), ("2024-03", 3.25)]
        diff = difference(left, right)
        self.assertEqual(len(diff), 2)
        self.assertAlmostEqual(diff[0][1], 1.5)
        self.assertAlmostEqual(diff[1][1], 1.75)

    def test_pearson(self):
        self.assertAlmostEqual(pearson([1, 2, 3], [2, 4, 6]), 1.0)
        self.assertAlmostEqual(pearson([1, 2, 3], [6, 4, 2]), -1.0)
        self.assertIsNone(pearson([1, 2, 3], [1, 1, 1]))

    def test_daily_closes_sorted_and_cut_at_as_of(self):
        bars = [
            {"time": "2024-01-03T00:00:00Z", "close": 3},
            {"time": "2024-01-01T00:00:00Z", "close": 1},
            {"time": "2024-01-02T00:00:00Z", "close": 2},
            {"time": "2024-01-04T00:00:00Z", "close": None},
        ]
        days = daily_closes(bars, "2024-01-02")
        self.assertEqual(days, [("2024-01-01", 1.0), ("2024-01-02", 2.0)])


class TestCorrelationVerdicts(unittest.TestCase):
    spec = MechanismSpec(min_obs=24, strength_floor=0.2)

    def _series(self, sign=1.0, count=30):
        xs = [1.0 if index % 2 == 0 else -1.0 for index in range(count)]
        ys = [sign * value * (1.0 + 0.01 * index) for index, value in enumerate(xs)]
        proxy = {f"2021-{index:02d}": value for index, value in enumerate(xs)}
        ret = {f"2021-{index:02d}": value for index, value in enumerate(ys)}
        return proxy, ret

    def test_supports_when_sign_matches_and_floor_is_met(self):
        proxy, ret = self._series(sign=-1.0)
        test = correlation_test("t", proxy, ret, -1, self.spec)
        self.assertEqual(test["verdict"], SUPPORTS)
        self.assertLess(test["correlation"], -0.95)
        self.assertEqual(test["n"], 30)

    def test_contradicts_when_sign_is_opposite(self):
        proxy, ret = self._series(sign=1.0)
        test = correlation_test("t", proxy, ret, -1, self.spec)
        self.assertEqual(test["verdict"], CONTRADICTS)

    def test_inconclusive_when_relationship_is_weak(self):
        monkey = [1.0 if index % 2 == 0 else -1.0 for index in range(30)]
        noisy = [1.0 if (index * 7) % 11 < 5 else -1.0 for index in range(30)]
        proxy = {f"m{index}": value for index, value in enumerate(monkey)}
        ret = {f"m{index}": value for index, value in enumerate(noisy)}
        test = correlation_test("t", proxy, ret, -1, self.spec)
        self.assertEqual(test["verdict"], INCONCLUSIVE)
        self.assertLess(abs(test["correlation"]), self.spec.strength_floor)

    def test_thin_when_below_min_obs(self):
        proxy, ret = self._series(sign=1.0, count=10)
        test = correlation_test("t", proxy, ret, -1, self.spec)
        self.assertEqual(test["verdict"], THIN)
        self.assertEqual(test["n"], 10)

    def test_absent_when_no_overlap(self):
        proxy = {f"2021-{index:02d}": 1.0 for index in range(30)}
        ret = {f"2022-{index:02d}": 1.0 for index in range(30)}
        test = correlation_test("t", proxy, ret, -1, self.spec)
        self.assertEqual(test["verdict"], ABSENT)
        self.assertEqual(test["n"], 0)

    def test_halves_are_reported_only_with_enough_sample(self):
        proxy, ret = self._series(sign=1.0, count=30)
        test = correlation_test("t", proxy, ret, -1, self.spec)
        self.assertIsNone(test["halves"])
        proxy, ret = self._series(sign=1.0, count=60)
        test = correlation_test("t", proxy, ret, -1, self.spec)
        self.assertEqual(test["halves"]["first"]["n"], 30)
        self.assertTrue(test["halves"]["same_sign"])


class TestCot(unittest.TestCase):
    def _weekly(self, count=60, start=datetime.date(2024, 1, 2)):
        records = []
        for index in range(count):
            day = start + datetime.timedelta(days=7 * index)
            records.append(
                {
                    "report_date_as_yyyy_mm_dd": day.isoformat() + "T00:00:00.000",
                    "noncomm_positions_long_all": str(1000 + index * 10),
                    "noncomm_positions_short_all": str(400),
                }
            )
        return records

    def test_parse_cot_computes_speculative_net_and_dedupes_weeks(self):
        records = self._weekly(5)
        duplicate = dict(records[2], report_date_as_yyyy_mm_dd="2024-01-17T00:00:00.000", noncomm_positions_long_all="9999")
        rows = parse_cot(records + [duplicate])
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[2], ("2024-01-17", 9999 - 400))
        self.assertEqual(rows[0][1], 600)

    def test_parse_cot_sums_tff_speculative_categories(self):
        record = {
            "report_date_as_yyyy_mm_dd": "2024-01-02T00:00:00.000",
            "asset_mgr_positions_long": "100",
            "asset_mgr_positions_short": "40",
            "lev_money_positions_long": "50",
            "lev_money_positions_short": "20",
            "other_rept_positions_long": "10",
            "other_rept_positions_short": "5",
            "dealer_positions_long_all": "999",
            "dealer_positions_short_all": "1",
        }
        rows = parse_cot([record])
        self.assertEqual(rows, [("2024-01-02", 95)])

    def test_positioning_series_respects_release_lag_and_is_online(self):
        records = self._weekly(40)
        cot_rows = parse_cot(records)
        daily = []
        price = 100.0
        start = datetime.date(2024, 1, 1)
        for index in range(400):
            price *= 1.0005
            daily.append(((start + datetime.timedelta(days=index)).isoformat(), price))
        spec = MechanismSpec(min_cot_history=10, cot_lag_days=3, positioning_horizon_days=20)
        rows = positioning_series(daily, cot_rows, spec)
        self.assertTrue(rows)
        report_day = rows[0][0]
        release = (datetime.date.fromisoformat(report_day) + datetime.timedelta(days=3)).isoformat()
        day_list = [day for day, _ in daily]
        start_index = day_list.index(release)
        expected = (daily[start_index + 20][1] / daily[start_index][1] - 1.0) * 100.0
        self.assertAlmostEqual(rows[0][2], expected)
        prefix = positioning_series(daily, cot_rows[:20], spec)
        self.assertEqual(prefix[:5], rows[:5])

    def test_positioning_test_detects_contradiction(self):
        cot_rows = []
        start = datetime.date(2024, 1, 2)
        for index in range(150):
            phase = (index % 50) / 50.0
            net = int(1000 * math.cos(2 * math.pi * phase))
            day = start + datetime.timedelta(days=7 * index)
            cot_rows.append((day.isoformat(), net))
        daily = []
        price = 100.0
        day = datetime.date(2024, 1, 1)
        end = start + datetime.timedelta(days=7 * 150)
        while day <= end:
            week_index = (day - start).days // 7
            phase = (week_index % 50) / 50.0
            drift = 0.0015 if math.cos(2 * math.pi * phase) > 0 else -0.0005
            price *= 1.0 + drift
            daily.append((day.isoformat(), price))
            day += datetime.timedelta(days=1)
        spec = MechanismSpec(min_cot_history=30, cot_lag_days=3, positioning_horizon_days=20)
        test = positioning_test(daily, cot_rows, -1, spec)
        self.assertGreater(test["n"], 50)
        self.assertGreater(test["correlation"], 0.2)
        self.assertEqual(test["verdict"], CONTRADICTS)
        self.assertIn("extremes", test)


class TestState(unittest.TestCase):
    def test_unavailable_without_enough_months(self):
        months = month_labels(12)
        bars = bars_for_returns(months, {})
        state = mechanism_state("EURUSD", bars, months[-1] + "-20")
        self.assertFalse(state["available"])
        self.assertIn("monthly closes", state["reason"])
        validate(dict(state, schema=MECHANISM_STATE, schema_version=1))

    def test_all_five_channels_are_always_listed(self):
        months, bars, series = synthetic_scenario()
        state = mechanism_state("EURUSD", bars, months[-1] + "-20", series=series)
        self.assertTrue(state["available"])
        self.assertEqual(list(state["channels"]), list(CHANNELS))
        for channel in state["channels"].values():
            self.assertIn(channel["evidence_level"], LEVELS)
            self.assertTrue(channel["theory"])
            self.assertIn("claim", channel["falsification"])
            self.assertIn("falsified_if", channel["falsification"])
            self.assertIn(channel["falsification"]["status"], (HOLDS, FALSIFIED, PENDING))

    def test_causal_is_always_false(self):
        months, bars, series = synthetic_scenario()
        state = mechanism_state("EURUSD", bars, months[-1] + "-20", series=series)
        self.assertFalse(state["causal"])
        months, bars, series = synthetic_scenario()
        state = mechanism_state("XAUUSD", bars, months[-1] + "-20", series=series)
        self.assertFalse(state["causal"])

    def test_designed_relationships_are_measured(self):
        months, bars, series = synthetic_scenario()
        state = mechanism_state("EURUSD", bars, months[-1] + "-20", series=series)
        channels = state["channels"]
        self.assertEqual(channels["rate_differential"]["evidence_level"], MEASURED)
        self.assertEqual(channels["real_yield"]["evidence_level"], MEASURED)
        self.assertEqual(channels["risk_appetite"]["evidence_level"], MEASURED)
        self.assertEqual(channels["dollar_funding"]["evidence_level"], MEASURED)
        self.assertEqual(channels["positioning"]["evidence_level"], THEORETICAL)
        self.assertEqual(state["summary"]["levels"][MEASURED], 4)
        self.assertEqual(state["summary"]["falsification"]["rate"], 0.0)
        self.assertEqual(channels["real_yield"]["falsification"]["status"], HOLDS)

    def test_opposite_relationship_is_contradicted_not_hidden(self):
        months, bars, series = synthetic_scenario(reverse_real_yield=True)
        state = mechanism_state("EURUSD", bars, months[-1] + "-20", series=series)
        channel = state["channels"]["real_yield"]
        self.assertEqual(channel["evidence_level"], CONTRADICTED)
        self.assertEqual(channel["falsification"]["status"], FALSIFIED)
        self.assertIn("real_yield", state["summary"]["falsified"])
        self.assertGreater(state["summary"]["falsification"]["rate"], 0.0)

    def test_missing_proxies_give_theoretical_not_measured(self):
        months, bars, _ = synthetic_scenario()
        state = mechanism_state("EURUSD", bars, months[-1] + "-20", series={})
        channels = state["channels"]
        for name in ("rate_differential", "real_yield", "risk_appetite", "dollar_funding", "positioning"):
            self.assertEqual(channels[name]["evidence_level"], THEORETICAL, name)
            self.assertIn(channels[name]["current"]["direction"], ("unavailable", "down", "up", "neutral"))
        self.assertEqual(state["summary"]["falsification"]["tested"], 0)

    def test_gold_rate_differential_is_not_applicable(self):
        months, bars, series = synthetic_scenario()
        state = mechanism_state("XAUUSD", bars, months[-1] + "-20", series=series)
        channel = state["channels"]["rate_differential"]
        self.assertFalse(channel["applicable"])
        self.assertEqual(channel["current"]["direction"], "unavailable")
        self.assertEqual(channel["tests"], [])

    def test_current_direction_usable_only_when_measured(self):
        months, bars, series = synthetic_scenario()
        state = mechanism_state("EURUSD", bars, months[-1] + "-20", series=series)
        usable = []
        for name, channel in state["channels"].items():
            expected_usable = channel["evidence_level"] == MEASURED and channel["current"]["available"]
            self.assertEqual(channel["current"]["usable"], expected_usable, name)
            if channel["current"]["usable"]:
                usable.append(name)
                direction = channel["current"]["direction"]
                self.assertIn(name, state["summary"]["directional_measured"][direction])
        self.assertIn("real_yield", usable)
        self.assertNotIn("positioning", usable)

    def test_as_of_drops_future_bars_and_series(self):
        months, bars, series = synthetic_scenario()
        cut_month = months[28]
        as_of = cut_month + "-20"
        full = mechanism_state("EURUSD", bars, as_of, series=series)
        truncated_bars = [bar for bar in bars if bar["time"][:10] <= as_of]
        truncated_series = {
            key: [(period, value) for period, value in rows if period <= cut_month]
            for key, rows in series.items()
        }
        short = mechanism_state("EURUSD", truncated_bars, as_of, series=truncated_series)
        self.assertEqual(full["channels"], short["channels"])
        self.assertEqual(full["data_through"], cut_month)
        for channel in full["channels"].values():
            for test in channel["tests"]:
                if test["period"]:
                    self.assertLessEqual(test["period"][1], cut_month)

    def test_upstream_record_after_as_of_is_ignored(self):
        months, bars, series = synthetic_scenario()
        as_of = months[-1] + "-20"
        curve_usd = {
            "as_of": "2029-01-01",
            "available": True,
            "period": "2028-12",
            "long_change_bps": 999.0,
            "relative": {"available": True, "long_differential": 99.0},
        }
        state = mechanism_state("EURUSD", bars, as_of, series=series, context={"curve_usd": curve_usd})
        self.assertFalse(state["upstream"]["curve_usd"]["available"])
        self.assertNotEqual(state["channels"]["rate_differential"]["current"]["value"], 99.0)

    def test_curve_record_supplies_the_current_differential(self):
        months, bars, series = synthetic_scenario()
        as_of = months[-1] + "-20"
        curve_usd = {
            "as_of": as_of,
            "available": True,
            "period": months[-1],
            "long_change_bps": 18.0,
            "relative": {"available": True, "long_differential": 1.716},
        }
        curve_eur = {"as_of": as_of, "available": True, "period": months[-1], "long_change_bps": 5.8}
        state = mechanism_state(
            "EURUSD", bars, as_of, series=series, context={"curve_usd": curve_usd, "curve_eur": curve_eur}
        )
        current = state["channels"]["rate_differential"]["current"]
        self.assertEqual(current["value"], 1.716)
        self.assertAlmostEqual(current["change"], 12.2)
        self.assertEqual(current["direction"], "down")
        self.assertTrue(state["upstream"]["curve_usd"]["available"])

    def test_state_satisfies_the_record_schema(self):
        months, bars, series = synthetic_scenario()
        state = mechanism_state("EURUSD", bars, months[-1] + "-20", series=series)
        validate(dict(state, schema=MECHANISM_STATE, schema_version=1))


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def fred(name):
            return parse_fred(json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8")))

        def ecb_monthly(name):
            lines = (FIXTURES / f"{name}.csv").read_text(encoding="utf-8").splitlines()
            reader = csv.reader(lines)
            header = [cell.strip() for cell in next(reader)]
            period_idx = header.index("TIME_PERIOD")
            value_idx = header.index("OBS_VALUE")
            by_day = {}
            for row in reader:
                try:
                    by_day[row[period_idx].strip()] = float(row[value_idx].strip())
                except (ValueError, IndexError):
                    continue
            closes = {}
            for day in sorted(by_day):
                closes[day[:7]] = by_day[day]
            return sorted(closes.items())

        def bars(name):
            return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")).get("bars", [])

        def cot(name):
            return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")).get("observations", [])

        cls.series = {
            "real_yield": fred("dfii10_monthly"),
            "us_10y": fred("dgs10_monthly"),
            "eur_10y": ecb_monthly("ecb_10y"),
            "vix": fred("vix"),
            "sp500": fred("sp500"),
            "dxy": fred("dxy"),
            "sofr": fred("sofr"),
            "policy_rate": fred("fedfunds"),
        }
        cls.eurusd_bars = bars("mt5_eurusd_d1_long")
        cls.gold_bars = bars("mt5_xauusd_d1")
        cls.eurusd_cot = cot("cftc_cot_eurfx_history")
        cls.gold_cot = cot("cftc_cot_gold_history")
        cls.eurusd = mechanism_state(
            "EURUSD", cls.eurusd_bars, AS_OF, series=cls.series, cot=cls.eurusd_cot
        )
        cls.gold = mechanism_state("XAUUSD", cls.gold_bars, AS_OF, series=cls.series, cot=cls.gold_cot)

    def test_both_pairs_carry_all_five_channels(self):
        for state in (self.eurusd, self.gold):
            self.assertTrue(state["available"])
            self.assertEqual(list(state["channels"]), list(CHANNELS))
            self.assertFalse(state["causal"])
            self.assertEqual(sum(state["summary"]["levels"].values()), 5)

    def test_eurusd_levels_and_measured_correlations(self):
        channels = self.eurusd["channels"]
        self.assertEqual(channels["rate_differential"]["evidence_level"], UNTESTED)
        self.assertEqual(channels["real_yield"]["evidence_level"], MEASURED)
        self.assertEqual(channels["risk_appetite"]["evidence_level"], MEASURED)
        self.assertEqual(channels["dollar_funding"]["evidence_level"], MEASURED)
        self.assertEqual(channels["positioning"]["evidence_level"], UNTESTED)
        self.assertAlmostEqual(channels["real_yield"]["tests"][0]["correlation"], -0.462, places=3)
        self.assertAlmostEqual(channels["risk_appetite"]["tests"][1]["correlation"], 0.376, places=3)
        self.assertAlmostEqual(channels["dollar_funding"]["tests"][0]["correlation"], -0.919, places=3)

    def test_gold_risk_appetite_and_positioning_are_contradicted(self):
        channels = self.gold["channels"]
        self.assertEqual(channels["real_yield"]["evidence_level"], MEASURED)
        self.assertEqual(channels["dollar_funding"]["evidence_level"], MEASURED)
        self.assertEqual(channels["risk_appetite"]["evidence_level"], CONTRADICTED)
        self.assertEqual(channels["positioning"]["evidence_level"], CONTRADICTED)
        self.assertGreater(channels["risk_appetite"]["tests"][1]["correlation"], 0.2)
        self.assertGreater(channels["positioning"]["tests"][0]["correlation"], 0.2)
        self.assertEqual(self.gold["summary"]["falsification"]["falsified"], 2)

    def test_funding_spread_leg_is_inconclusive(self):
        for state in (self.eurusd, self.gold):
            test = state["channels"]["dollar_funding"]["tests"][1]
            self.assertEqual(test["name"], "funding_spread_level")
            self.assertEqual(test["verdict"], INCONCLUSIVE)
            self.assertIsNone(test["hit_rate"])

    def test_eur_differential_test_is_thin_on_real_capture(self):
        test = self.eurusd["channels"]["rate_differential"]["tests"][0]
        self.assertEqual(test["verdict"], THIN)
        self.assertLess(test["n"], 24)
        partial = self.eurusd["channels"]["rate_differential"]["tests"][1]
        self.assertEqual(partial["scope"], "partial")
        self.assertEqual(partial["verdict"], SUPPORTS)

    def test_every_channel_has_a_falsification_test_with_matching_status(self):
        for state in (self.eurusd, self.gold):
            for name, channel in state["channels"].items():
                falsification = channel["falsification"]
                self.assertTrue(falsification["claim"])
                self.assertTrue(falsification["falsified_if"])
                expected = {
                    MEASURED: HOLDS,
                    CONTRADICTED: FALSIFIED,
                }.get(channel["evidence_level"], PENDING)
                self.assertEqual(falsification["status"], expected, name)

    def test_gold_has_no_rate_differential_channel(self):
        channel = self.gold["channels"]["rate_differential"]
        self.assertFalse(channel["applicable"])
        self.assertEqual(channel["current"]["direction"], "unavailable")
        self.assertEqual(self.eurusd["channels"]["rate_differential"]["current"]["direction"], "down")

    def test_positioning_uses_released_reports_only(self):
        cutoff = (datetime.date.fromisoformat(AS_OF) - datetime.timedelta(days=3)).isoformat()
        for state in (self.eurusd, self.gold):
            current = state["channels"]["positioning"]["current"]
            self.assertTrue(current["available"])
            self.assertLessEqual(current["period"], cutoff)
            self.assertGreaterEqual(current["history_weeks"], 30)

    def test_earlier_as_of_does_not_see_later_data(self):
        as_of = "2025-06-30"
        state = mechanism_state("EURUSD", self.eurusd_bars, as_of, series=self.series)
        self.assertTrue(state["available"])
        self.assertEqual(state["data_through"], "2025-06")
        for channel in state["channels"].values():
            for test in channel["tests"]:
                if test["period"]:
                    self.assertLessEqual(test["period"][1], "2025-06")
        current = state["channels"]["real_yield"]["current"]
        self.assertLessEqual(current["period"], "2025-06")

    def test_real_records_satisfy_the_schema(self):
        for state in (self.eurusd, self.gold):
            validate(dict(state, schema=MECHANISM_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
