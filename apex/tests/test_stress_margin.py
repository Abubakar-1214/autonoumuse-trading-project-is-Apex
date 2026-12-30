"""Tests for 08_risk_execution/02_stress_margin.

Ahem baatein:
  * margin rate leverage se 0.20% (1/500) — basis leverage_estimate, broker sheet nahi
  * account snapshot missing/stale/future -> available false, margin utilization /
    margin level / liquidation distance unavailable — 0 invent nahi hota
  * stop-out level config mein na ho -> liquidation distance unavailable
  * stress scenarios: VaR/CVaR (07.09), carry crash 5d (06.05 absolute worst),
    weekend gap + news jump (daily bars), correlated cluster tail
  * reverse stress: max notional pct equity = drawdown_limit_pct / loss_pct
  * bars as_of ke baad nahi parhe jate (no look-ahead)
  * record apex.risk.margin/v1 schema se validate hota hai
"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "02_stress_margin"))
sys.path.insert(0, str(APEX / "_tools"))

from records import MARGIN_RISK, SCHEMAS, publish_one, stamp, validate  # noqa: E402
from stress_margin import (  # noqa: E402
    INSTRUMENTS,
    SCENARIO_NAMES,
    StressMarginSpec,
    broker_validation,
    build_margin_schedule,
    correlated_tail,
    extract_carry,
    forecast_margin,
    gap_weekend_for,
    news_jump_for,
    normalize_account,
    stress_margin_record,
)

DAY = "2026-12-24"
NOW = "2026-12-24T23:59:59Z"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def latest_record(folder, day):
    folder = Path(folder)
    dated = []
    for path in sorted(folder.glob("*.json")):
        if path.stem <= day:
            dated.append((path.stem, path))
    if not dated:
        return None
    return read_json(dated[-1][1])


def one_bar(day, open_, close):
    return {"time": f"{day}T00:00:00Z", "open": open_, "close": close, "high": max(open_, close), "low": min(open_, close)}


class RealData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.broker = read_json(
            APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
        )
        cls.limits = latest_record(APEX / "07_strategy" / "09_risk_limits" / "limits", DAY)
        cls.carry = {
            inst: latest_record(APEX / "06_forecasting" / "05_carry_premium" / "carry" / inst, DAY)
            for inst in INSTRUMENTS
        }
        cls.vol = {
            inst: latest_record(APEX / "04_rates" / "06_volatility" / "vol" / inst, DAY)
            for inst in INSTRUMENTS
        }
        cls.cost = {
            inst: latest_record(APEX / "07_strategy" / "06_cost_model" / "cost" / inst, DAY)
            for inst in INSTRUMENTS
        }
        cls.bars = {
            "EURUSD": {
                "source": "tests/fixtures/mt5_eurusd_d1_long.json",
                "bars": read_json(APEX / "tests" / "fixtures" / "mt5_eurusd_d1_long.json")["bars"],
            },
            "XAUUSD": {
                "source": "tests/fixtures/mt5_xauusd_d1.json",
                "bars": read_json(APEX / "tests" / "fixtures" / "mt5_xauusd_d1.json")["bars"],
            },
        }
        cls.spec = StressMarginSpec()
        cls.record = cls._build()

    @classmethod
    def _build(cls, **overrides):
        kwargs = dict(
            as_of=DAY,
            broker_config=cls.broker,
            limits=cls.limits,
            carry_records=cls.carry,
            vol_records=cls.vol,
            cost_records=cls.cost,
            bars=cls.bars,
            account=None,
            positions=None,
            instruments=INSTRUMENTS,
            spec=cls.spec,
            now=NOW,
        )
        kwargs.update(overrides)
        return stress_margin_record(**kwargs)

    def build(self, **overrides):
        return self._build(**overrides)

    def test_schema_registered_and_validates(self):
        self.assertIn(MARGIN_RISK, SCHEMAS)
        self.assertEqual(MARGIN_RISK, "apex.risk.margin/v1")
        for key in (
            "as_of",
            "available",
            "status",
            "reason",
            "account",
            "broker_config",
            "margin_schedule",
            "instruments",
            "margin",
            "liquidation",
            "stress",
            "inputs",
            "spec",
            "limits",
        ):
            self.assertIn(key, SCHEMAS[MARGIN_RISK])
        validate(self.record) if "schema" in self.record else validate(stamp(self.record, MARGIN_RISK))

    def test_real_status_account_unavailable(self):
        self.assertEqual(self.record["as_of"], DAY)
        self.assertEqual(self.record["status"], "account_unavailable")
        self.assertFalse(self.record["available"])
        self.assertIn("account snapshot unavailable", self.record["reason"])
        account = self.record["account"]
        self.assertFalse(account["available"])
        self.assertIsNone(account["equity"])
        self.assertIsNone(account["balance"])
        self.assertIsNone(account["margin_used"])
        self.assertIsNone(account["free_margin"])
        self.assertIsNone(account["margin_level_pct"])
        self.assertIsNone(self.record["margin_level_pct"])
        self.assertIsNone(self.record["equity"])
        self.assertIsNone(self.record["margin_used"])

    def test_real_broker_config_schedule(self):
        cfg = self.record["broker_config"]
        self.assertTrue(cfg["available"])
        self.assertTrue(cfg["valid"])
        self.assertEqual(cfg["broker"], "exness")
        self.assertEqual(cfg["leverage"], 500.0)
        self.assertEqual(cfg["account_currency"], "USD")
        self.assertEqual(
            cfg["missing_fields"],
            ["margin_rate", "margin_call_level", "stop_out_level", "commission_schedule"],
        )
        schedule = self.record["margin_schedule"]
        self.assertEqual(schedule["EURUSD"]["contract_size"], 100000.0)
        self.assertEqual(schedule["EURUSD"]["broker_symbol"], "EURUSDm")
        self.assertEqual(schedule["XAUUSD"]["contract_size"], 100.0)
        for instrument in INSTRUMENTS:
            row = schedule[instrument]
            self.assertAlmostEqual(row["margin_rate"], 0.002, places=8)
            self.assertEqual(row["margin_rate_pct"], 0.2)
            self.assertEqual(row["margin_rate_basis"], "leverage_estimate")
            self.assertIsNone(row["stop_out_level_pct"])
            self.assertIsNone(row["margin_call_level_pct"])
            self.assertEqual(row["volume_min"], 0.01)
            self.assertEqual(row["volume_step"], 0.01)
            self.assertEqual(row["volume_max"], 200.0)
            self.assertFalse(row["conversion_required"])

    def test_real_margin_and_liquidation_unavailable(self):
        margin = self.record["margin"]
        self.assertFalse(margin["available"])
        self.assertEqual(margin["basis"], "account_unavailable")
        self.assertIsNone(margin["utilization_pct"])
        self.assertIsNone(margin["margin_level_pct"])
        liq = self.record["liquidation"]
        self.assertFalse(liq["available"])
        self.assertEqual(liq["basis"], "broker_stop_out_level_unavailable")
        self.assertIsNone(liq["stop_out_level_pct"])
        self.assertIsNone(liq["distance_pct"])
        self.assertIsNone(liq["distance_notional"])
        self.assertIsNone(liq["near_liquidation"])
        self.assertIn("stop-out", liq["reason"])

    def test_real_stress_scenarios(self):
        scenarios = {row["name"]: row for row in self.record["stress"]["scenarios"]}
        self.assertEqual(tuple(scenarios), SCENARIO_NAMES)
        self.assertEqual(scenarios["var_1d_95"]["horizon_days"], 1)
        self.assertEqual(scenarios["var_1d_95"]["per_instrument_pct"], {"EURUSD": 0.5911, "XAUUSD": 2.6648})
        self.assertEqual(scenarios["cvar_1d_95"]["per_instrument_pct"], {"EURUSD": 0.7773, "XAUUSD": 3.4223})
        self.assertEqual(scenarios["carry_crash_5d"]["horizon_days"], 5)
        self.assertEqual(scenarios["carry_crash_5d"]["per_instrument_pct"], {"EURUSD": 4.2, "XAUUSD": 10.51})
        self.assertAlmostEqual(scenarios["gap_weekend"]["per_instrument_pct"]["EURUSD"], 0.3814, places=4)
        self.assertAlmostEqual(scenarios["gap_weekend"]["per_instrument_pct"]["XAUUSD"], 0.5664, places=4)
        self.assertAlmostEqual(scenarios["news_jump"]["per_instrument_pct"]["EURUSD"], 2.8008, places=4)
        self.assertAlmostEqual(scenarios["news_jump"]["per_instrument_pct"]["XAUUSD"], 10.0595, places=4)
        corr = scenarios["correlated_tail"]
        self.assertEqual(corr["horizon_days"], 5)
        self.assertAlmostEqual(corr["per_instrument_pct"]["EURUSD"], 6.5474, places=4)
        self.assertAlmostEqual(corr["per_instrument_pct"]["XAUUSD"], 6.5474, places=4)
        self.assertEqual(self.record["stress"]["correlated_tail"]["pair"], ["EURUSD", "XAUUSD"])
        self.assertTrue(self.record["stress"]["correlated_tail"]["linked"])
        self.assertAlmostEqual(self.record["stress"]["correlated_tail"]["bar_correlation"], 0.4071, places=3)

    def test_real_reverse_stress(self):
        rev = self.record["stress"]["reverse_stress"]
        self.assertEqual(rev["drawdown_limit_pct"], 8.0)
        self.assertFalse(rev["equity_available"])
        eur = rev["by_instrument"]["EURUSD"]
        xau = rev["by_instrument"]["XAUUSD"]
        self.assertAlmostEqual(eur["carry_crash_5d"]["max_notional_pct_equity"], 190.4762, places=3)
        self.assertAlmostEqual(xau["carry_crash_5d"]["max_notional_pct_equity"], 76.118, places=3)
        self.assertAlmostEqual(xau["var_1d_95"]["max_notional_pct_equity"], 300.2101, places=3)
        self.assertIsNone(eur["carry_crash_5d"]["max_notional"])
        self.assertFalse(rev["stop_out"]["available"])
        self.assertIn("stop-out", rev["stop_out"]["reason"])

    def test_real_alerts(self):
        alerts = {row["name"]: row for row in self.record["stress"]["alerts"]}
        for name in ("margin_level", "margin_utilization", "liquidation_distance", "stop_out", "margin_call"):
            self.assertEqual(alerts[name]["status"], "unavailable", name)
            self.assertIsNone(alerts[name]["value"])
        stress_alert = alerts["stress_over_drawdown_at_equity_exposure"]
        self.assertEqual(stress_alert["status"], "alert")
        self.assertEqual(stress_alert["value"], 10.51)
        self.assertEqual(stress_alert["threshold"], 8.0)

    def test_real_context_inputs(self):
        inputs = self.record["inputs"]
        self.assertAlmostEqual(inputs["volatility"]["EURUSD"]["realized_short_pct"], 6.508, places=3)
        self.assertEqual(inputs["volatility"]["EURUSD"]["regime"], "normal")
        self.assertEqual(inputs["volatility"]["XAUUSD"]["regime"], "elevated")
        self.assertEqual(inputs["cost_model"]["EURUSD"]["round_trip_ex_carry_bps"], 2.0)
        self.assertTrue(inputs["bars"]["EURUSD"]["available"])
        self.assertEqual(inputs["bars"]["EURUSD"]["last"], "2026-12-18")
        self.assertEqual(inputs["risk_limits"]["as_of"], DAY)
        self.assertTrue(inputs["carry_crash"]["EURUSD"]["available"])
        self.assertEqual(inputs["carry_crash"]["EURUSD"]["source"], "06.05 carry_premium.performance.worst_5day")

    def test_real_worst_case(self):
        worst = self.record["stress"]["worst_case"]
        self.assertEqual(worst["instrument"], "XAUUSD")
        self.assertEqual(worst["scenario"], "carry_crash_5d")
        self.assertEqual(worst["loss_pct"], 10.51)
        per = self.record["stress"]["per_instrument"]
        self.assertEqual(per["EURUSD"]["worst_scenario"], "correlated_tail")
        self.assertAlmostEqual(per["EURUSD"]["worst_loss_pct"], 6.5474, places=4)
        self.assertEqual(per["XAUUSD"]["worst_scenario"], "carry_crash_5d")
        self.assertEqual(per["XAUUSD"]["worst_loss_pct"], 10.51)

    def test_deterministic(self):
        again = self.build()
        self.assertEqual(
            json.dumps(self.record, sort_keys=True),
            json.dumps(again, sort_keys=True),
        )


class BrokerAndAccount(unittest.TestCase):
    def minimal_broker(self, **overrides):
        cfg = {
            "broker": "test",
            "server": "Test-Server",
            "account_currency": "USD",
            "leverage": 100,
            "symbols": {
                "EURUSD": {
                    "broker_symbol": "EURUSDm",
                    "base": "EUR",
                    "quote": "USD",
                    "contract_size": "100000",
                    "volume_min": "0.01",
                    "volume_step": "0.01",
                    "volume_max": "200",
                }
            },
        }
        cfg.update(overrides)
        return cfg

    def test_missing_broker_config_config_invalid(self):
        record = stress_margin_record(as_of=DAY, broker_config=None, instruments=("EURUSD",), now=NOW)
        self.assertEqual(record["status"], "config_invalid")
        self.assertFalse(record["available"])
        self.assertIn("broker config", record["reason"])
        self.assertEqual(record["margin_schedule"]["EURUSD"]["margin_rate_basis"], "unavailable")
        self.assertFalse(record["broker_config"]["valid"])

    def test_invalid_leverage_and_contract_size(self):
        cfg = self.minimal_broker(leverage=0)
        cfg["symbols"]["EURUSD"]["contract_size"] = "0"
        issues = broker_validation(cfg, ("EURUSD",))["validation_issues"]
        self.assertTrue(any("leverage" in i for i in issues))
        self.assertTrue(any("contract_size" in i for i in issues))
        record = stress_margin_record(as_of=DAY, broker_config=cfg, instruments=("EURUSD",), now=NOW)
        self.assertEqual(record["status"], "config_invalid")
        self.assertFalse(record["available"])

    def test_broker_sheet_margin_rate_taken_when_present(self):
        cfg = self.minimal_broker()
        cfg["symbols"]["EURUSD"]["margin_rate_pct"] = 0.5
        cfg["stop_out_level_pct"] = 50
        cfg["margin_call_level_pct"] = 100
        schedule = build_margin_schedule(cfg, ("EURUSD",))
        row = schedule["EURUSD"]
        self.assertAlmostEqual(row["margin_rate"], 0.005, places=8)
        self.assertEqual(row["margin_rate_pct"], 0.5)
        self.assertEqual(row["margin_rate_basis"], "broker_sheet")
        self.assertEqual(row["stop_out_level_pct"], 50.0)
        self.assertEqual(row["margin_call_level_pct"], 100.0)
        valid = broker_validation(cfg, ("EURUSD",))
        self.assertNotIn("margin_rate", valid["missing_fields"])
        self.assertNotIn("stop_out_level", valid["missing_fields"])
        self.assertNotIn("margin_call_level", valid["missing_fields"])

    def test_fresh_account_evaluated(self):
        cfg = self.minimal_broker()
        account = {
            "available": True,
            "equity": 10000.0,
            "balance": 10000.0,
            "margin_used": 2000.0,
            "as_of": "2026-12-24T23:30:00Z",
        }
        record = stress_margin_record(
            as_of=DAY,
            broker_config=cfg,
            account=account,
            instruments=("EURUSD",),
            now=NOW,
        )
        self.assertEqual(record["status"], "evaluated")
        self.assertTrue(record["available"])
        self.assertTrue(record["account"]["available"])
        margin = record["margin"]
        self.assertEqual(margin["margin_level_pct"], 500.0)
        self.assertEqual(margin["utilization_pct"], 20.0)
        self.assertEqual(margin["free_margin"], 8000.0)
        self.assertEqual(record["margin_level_pct"], 500.0)
        self.assertEqual(record["equity"], 10000.0)
        self.assertEqual(record["margin_used"], 2000.0)

    def test_stale_account_unavailable(self):
        cfg = self.minimal_broker()
        account = {
            "available": True,
            "equity": 10000.0,
            "margin_used": 2000.0,
            "as_of": "2026-12-24T20:00:00Z",
        }
        record = stress_margin_record(
            as_of=DAY, broker_config=cfg, account=account, instruments=("EURUSD",), now=NOW
        )
        self.assertEqual(record["status"], "account_unavailable")
        self.assertFalse(record["account"]["available"])
        self.assertIn("min old", record["account"]["reason"])
        self.assertIsNone(record["margin"]["margin_level_pct"])

    def test_future_account_unavailable(self):
        cfg = self.minimal_broker()
        account = {
            "available": True,
            "equity": 10000.0,
            "margin_used": 2000.0,
            "as_of": "2026-12-25T00:00:00Z",
        }
        record = stress_margin_record(
            as_of=DAY, broker_config=cfg, account=account, instruments=("EURUSD",), now=NOW
        )
        self.assertEqual(record["status"], "account_unavailable")
        self.assertIn("future", record["account"]["reason"])

    def test_zero_equity_unavailable(self):
        cfg = self.minimal_broker()
        acct = normalize_account(
            {"available": True, "equity": 0.0, "as_of": "2026-12-24T23:30:00Z"},
            __import__("datetime").datetime.fromisoformat(NOW.replace("Z", "+00:00")),
            StressMarginSpec(),
        )
        self.assertFalse(acct["available"])
        self.assertIn("equity", acct["reason"])

    def test_account_fresh_limit_parameter(self):
        cfg = self.minimal_broker()
        account = {"available": True, "equity": 1000.0, "margin_used": 100.0, "as_of": "2026-12-24T23:45:00Z"}
        spec = StressMarginSpec(account_max_age_minutes=10)
        record = stress_margin_record(
            as_of=DAY, broker_config=cfg, account=account, instruments=("EURUSD",), spec=spec, now=NOW
        )
        self.assertFalse(record["account"]["available"])
        self.assertIn("min old > 10 min limit", record["account"]["reason"])

    def test_liquidation_computed_with_stop_out_schedule(self):
        cfg = self.minimal_broker(stop_out_level_pct=50, margin_call_level_pct=100)
        account = {
            "available": True,
            "equity": 10000.0,
            "margin_used": 2000.0,
            "as_of": "2026-12-24T23:30:00Z",
        }
        record = stress_margin_record(
            as_of=DAY, broker_config=cfg, account=account, instruments=("EURUSD",), now=NOW
        )
        self.assertEqual(record["status"], "evaluated")
        liq = record["liquidation"]
        self.assertTrue(liq["available"])
        self.assertEqual(liq["basis"], "broker_schedule")
        self.assertEqual(liq["stop_out_level_pct"], 50.0)
        self.assertEqual(liq["margin_call_level_pct"], 100.0)
        self.assertEqual(liq["margin_level_pct"], 500.0)
        # stop-out equity = 2000 * 50/100 = 1000; distance = 9000; pct = 90%
        self.assertEqual(liq["distance_notional"], 9000.0)
        self.assertEqual(liq["distance_pct"], 90.0)
        self.assertFalse(liq["stop_out_breached"])
        self.assertFalse(liq["near_liquidation"])
        self.assertEqual(liq["margin_call_distance_notional"], 8000.0)
        self.assertEqual(liq["margin_call_distance_pct"], 80.0)
        alerts = {row["name"]: row for row in record["stress"]["alerts"]}
        self.assertEqual(alerts["liquidation_distance"]["status"], "ok")
        self.assertEqual(alerts["stop_out"]["status"], "ok")
        self.assertEqual(alerts["margin_call"]["status"], "ok")

    def test_liquidation_near_and_breached(self):
        cfg = self.minimal_broker(stop_out_level_pct=100, margin_call_level_pct=120)
        account = {
            "available": True,
            "equity": 1100.0,
            "margin_used": 1000.0,
            "as_of": "2026-12-24T23:30:00Z",
        }
        record = stress_margin_record(
            as_of=DAY, broker_config=cfg, account=account, instruments=("EURUSD",), now=NOW
        )
        liq = record["liquidation"]
        self.assertTrue(liq["available"])
        self.assertEqual(liq["distance_notional"], 100.0)
        self.assertAlmostEqual(liq["distance_pct"], 9.0909, places=3)
        self.assertTrue(liq["near_liquidation"])
        self.assertTrue(liq["margin_call_breached"])
        self.assertFalse(liq["stop_out_breached"])
        alerts = {row["name"]: row for row in record["stress"]["alerts"]}
        self.assertEqual(alerts["liquidation_distance"]["status"], "alert")
        self.assertEqual(alerts["margin_call"]["status"], "alert")

    def test_stop_out_missing_stays_unavailable_with_account(self):
        cfg = self.minimal_broker()
        account = {
            "available": True,
            "equity": 10000.0,
            "margin_used": 2000.0,
            "as_of": "2026-12-24T23:30:00Z",
        }
        record = stress_margin_record(
            as_of=DAY, broker_config=cfg, account=account, instruments=("EURUSD",), now=NOW
        )
        self.assertEqual(record["status"], "evaluated")
        liq = record["liquidation"]
        self.assertFalse(liq["available"])
        self.assertEqual(liq["basis"], "broker_stop_out_level_unavailable")
        self.assertIsNone(liq["distance_pct"])

    def test_conversion_required_blocks_forecast(self):
        cfg = self.minimal_broker()
        cfg["symbols"]["EURUSD"]["quote"] = "JPY"
        record = stress_margin_record(
            as_of=DAY, broker_config=cfg, instruments=("EURUSD",), now=NOW
        )
        self.assertTrue(record["margin_schedule"]["EURUSD"]["conversion_required"])
        fc = forecast_margin(record, "EURUSD", 10000)
        self.assertFalse(fc["available"])
        self.assertIn("conversion", fc["reason"])


class ForecastAndStress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.broker = read_json(
            APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
        )

    def base_record(self, account=None):
        return stress_margin_record(
            as_of=DAY,
            broker_config=self.broker,
            instruments=INSTRUMENTS,
            account=account,
            now=NOW,
            bars={
                "EURUSD": {"bars": [one_bar("2026-12-01", 100, 100), one_bar("2026-12-02", 100, 110)]},
                "XAUUSD": {"bars": [one_bar("2026-12-01", 100, 100), one_bar("2026-12-02", 100, 90)]},
            },
        )

    def test_forecast_without_account(self):
        record = self.base_record()
        fc = forecast_margin(record, "EURUSD", 10000)
        self.assertTrue(fc["available"])
        self.assertEqual(fc["notional"], 10000.0)
        self.assertEqual(fc["required_margin"], 20.0)
        self.assertEqual(fc["margin_rate"], 0.002)
        self.assertEqual(fc["margin_rate_pct"], 0.2)
        self.assertEqual(fc["margin_rate_basis"], "leverage_estimate")
        self.assertIsNone(fc["utilization_pct_after"])
        self.assertIsNone(fc["free_margin_after"])
        self.assertIn("account", fc["reason"])

    def test_forecast_with_account(self):
        account = {
            "available": True,
            "equity": 10000.0,
            "margin_used": 1000.0,
            "as_of": "2026-12-24T23:30:00Z",
        }
        record = self.base_record(account=account)
        fc = forecast_margin(record, "EURUSD", 10000)
        self.assertTrue(fc["available"])
        self.assertEqual(fc["required_margin"], 20.0)
        self.assertEqual(fc["margin_used"], 1000.0)
        self.assertEqual(fc["margin_used_after"], 1020.0)
        self.assertEqual(fc["free_margin_after"], 8980.0)
        self.assertEqual(fc["utilization_pct_after"], 10.2)
        self.assertIsNone(fc["reason"])

    def test_forecast_lots_and_price(self):
        record = self.base_record()
        fc = forecast_margin(record, "XAUUSD", None, lots=1.0, price=2000.0)
        self.assertTrue(fc["available"])
        self.assertEqual(fc["notional"], 200000.0)
        self.assertEqual(fc["required_margin"], 400.0)

    def test_forecast_invalid_inputs(self):
        record = self.base_record()
        self.assertFalse(forecast_margin(record, "EURUSD", 0)["available"])
        self.assertFalse(forecast_margin(record, "NOPE", 1000)["available"])
        self.assertFalse(forecast_margin(record, "EURUSD", None)["available"])

    def test_forecast_via_record_argument(self):
        record = stress_margin_record(
            as_of=DAY,
            broker_config=self.broker,
            instruments=INSTRUMENTS,
            now=NOW,
            forecast={"instrument": "XAUUSD", "notional": 10000},
        )
        self.assertIn("forecast", record)
        self.assertTrue(record["forecast"]["available"])
        self.assertEqual(record["required_margin"], 20.0)
        self.assertEqual(record["margin_rate"], 0.002)

    def test_gap_weekend_formula(self):
        bars = [
            one_bar("2026-12-03", 100, 100),
            one_bar("2026-12-04", 100, 100),  # Friday
            {"time": "2026-12-07T00:00:00Z", "open": 90, "close": 92, "high": 93, "low": 89},  # Monday
        ]
        gap = gap_weekend_for(bars, DAY, StressMarginSpec())
        self.assertTrue(gap["available"])
        self.assertEqual(gap["loss_pct"], 10.0)
        self.assertEqual(gap["from_date"], "2026-12-04")
        self.assertEqual(gap["to_date"], "2026-12-07")
        self.assertEqual(gap["direction"], "gap_down")
        self.assertEqual(gap["calendar_days"], 3)
        self.assertEqual(gap["observations"], 1)

    def test_gap_weekend_missing_bars(self):
        gap = gap_weekend_for(None, DAY, StressMarginSpec())
        self.assertFalse(gap["available"])
        self.assertIsNone(gap["loss_pct"])
        self.assertIn("unavailable", gap["reason"])

    def test_news_jump_formula(self):
        bars = [
            one_bar("2026-12-01", 100, 100),
            one_bar("2026-12-02", 100, 110),
            one_bar("2026-12-03", 110, 98),
        ]
        news = news_jump_for(bars, DAY)
        self.assertTrue(news["available"])
        self.assertAlmostEqual(news["loss_pct"], 10.9091, places=4)
        self.assertEqual(news["date"], "2026-12-03")
        self.assertEqual(news["direction"], "down")
        self.assertEqual(news["observations"], 2)

    def test_news_jump_ignores_future_bars(self):
        bars = [
            one_bar("2026-12-01", 100, 100),
            one_bar("2026-12-02", 100, 110),
            one_bar("2026-12-26", 110, 500),
        ]
        news = news_jump_for(bars, DAY)
        self.assertEqual(news["loss_pct"], 10.0)
        self.assertEqual(news["date"], "2026-12-02")
        gap = gap_weekend_for(bars, DAY, StressMarginSpec())
        self.assertFalse(gap["available"])

    def test_correlated_tail_without_cluster(self):
        bars = {"EURUSD": {"bars": [one_bar("2026-12-01", 100, 100)]}, "XAUUSD": {"bars": []}}
        out = correlated_tail(bars, None, DAY, StressMarginSpec())
        self.assertFalse(out["available"])
        self.assertIsNone(out["loss_pct"])
        self.assertIn("cluster", out["reason"])

    def test_correlated_tail_equal_weight(self):
        # both instruments drop 5% and 15% over 5 bars -> joint 10%
        a = [one_bar("2026-12-01", 100, 100), one_bar("2026-12-02", 95, 95),
             one_bar("2026-12-03", 90, 90), one_bar("2026-12-04", 85, 85),
             one_bar("2026-12-07", 80, 80), one_bar("2026-12-08", 95, 95)]
        b = [one_bar("2026-12-01", 100, 100), one_bar("2026-12-02", 97, 97),
             one_bar("2026-12-03", 94, 94), one_bar("2026-12-04", 91, 91),
             one_bar("2026-12-07", 88, 88), one_bar("2026-12-08", 85, 85)]
        cluster = {"pair": ["EURUSD", "XAUUSD"], "linked": True, "bases": ["test"], "evidence": {}}
        out = correlated_tail({"EURUSD": {"bars": a}, "XAUUSD": {"bars": b}}, cluster, DAY, StressMarginSpec())
        self.assertTrue(out["available"])
        self.assertEqual(out["overlap_bars"], 6)
        self.assertAlmostEqual(out["loss_pct"], 10.0, places=2)

    def test_book_loss_positions_missing(self):
        record = self.base_record()
        for scenario in record["stress"]["scenarios"]:
            book = scenario["book"]
            self.assertFalse(book["available"])
            self.assertIsNone(book["loss_notional"])
            self.assertIn("positions", book["reason"])

    def test_book_loss_with_positions_and_unavailable_equity(self):
        record = stress_margin_record(
            as_of=DAY,
            broker_config=self.broker,
            instruments=INSTRUMENTS,
            positions=[{"instrument": "XAUUSD", "notional": 10000}],
            now=NOW,
            carry_records={
                "XAUUSD": {
                    "as_of": DAY,
                    "available": True,
                    "performance": {"worst_5day": {"return_pct": -10.51, "end_date": "2026-01-28"}},
                }
            },
        )
        scenarios = {row["name"]: row for row in record["stress"]["scenarios"]}
        carry = scenarios["carry_crash_5d"]
        self.assertTrue(carry["book"]["available"])
        self.assertEqual(carry["book"]["gross_notional"], 10000.0)
        self.assertEqual(carry["book"]["loss_notional"], 1051.0)
        self.assertIsNone(carry["book"]["loss_pct_equity"])
        self.assertIsNone(carry["book_loss_pct_equity"])

    def test_book_loss_with_positions_and_equity(self):
        account = {
            "available": True,
            "equity": 10000.0,
            "margin_used": 1000.0,
            "as_of": "2026-12-24T23:30:00Z",
        }
        record = stress_margin_record(
            as_of=DAY,
            broker_config=self.broker,
            instruments=INSTRUMENTS,
            account=account,
            positions=[{"instrument": "XAUUSD", "notional": 10000}],
            now=NOW,
            carry_records={
                "XAUUSD": {
                    "as_of": DAY,
                    "available": True,
                    "performance": {"worst_5day": {"return_pct": -10.51}},
                }
            },
        )
        scenarios = {row["name"]: row for row in record["stress"]["scenarios"]}
        carry = scenarios["carry_crash_5d"]
        self.assertEqual(carry["book"]["loss_notional"], 1051.0)
        self.assertEqual(carry["book"]["loss_pct_equity"], 10.51)

    def test_book_loss_empty_positions_zero(self):
        record = stress_margin_record(
            as_of=DAY,
            broker_config=self.broker,
            instruments=INSTRUMENTS,
            positions=[],
            now=NOW,
        )
        for scenario in record["stress"]["scenarios"]:
            if scenario["available"]:
                self.assertEqual(scenario["book_loss_notional"], 0.0)

    def test_carry_fallback_to_risk_limits(self):
        limits = {
            "as_of": DAY,
            "inputs": {
                "carry_crash_tail": {
                    "EURUSD": {
                        "available": True,
                        "as_of": "2026-12-20",
                        "worst_5day_abs_pct": 4.2,
                        "worst_5day_return_pct": -4.2,
                    }
                }
            },
        }
        carry = extract_carry({}, limits, ("EURUSD",), DAY, StressMarginSpec())
        self.assertTrue(carry["EURUSD"]["available"])
        self.assertEqual(carry["EURUSD"]["loss_pct"], 4.2)
        self.assertEqual(carry["EURUSD"]["source"], "07.09 risk_limits.inputs.carry_crash_tail")

    def test_carry_future_record_ignored(self):
        carry = extract_carry(
            {
                "EURUSD": {
                    "as_of": "2026-12-25",
                    "available": True,
                    "performance": {"worst_5day": {"return_pct": -4.2}},
                }
            },
            None,
            ("EURUSD",),
            DAY,
            StressMarginSpec(),
        )
        self.assertFalse(carry["EURUSD"]["available"])
        self.assertIsNone(carry["EURUSD"]["loss_pct"])

    def test_stale_limits_ignored_in_stress(self):
        limits = {
            "as_of": "2026-12-01",
            "policy": {"max_drawdown_pct": 8.0},
            "market_risk": {
                "EURUSD": {"standalone": {"available": True, "var_1d_pct": 0.5, "cvar_1d_pct": 0.7}}
            },
        }
        record = stress_margin_record(
            as_of=DAY, broker_config=self.broker, limits=limits, instruments=("EURUSD",), now=NOW
        )
        scenarios = {row["name"]: row for row in record["stress"]["scenarios"]}
        self.assertEqual(scenarios["var_1d_95"]["per_instrument_pct"], {})
        self.assertFalse(scenarios["var_1d_95"]["available"])

    def test_drawdown_limit_override_from_policy(self):
        limits = {"as_of": DAY, "policy": {"max_drawdown_pct": 5.0, "daily_loss_limit_pct": 1.5}}
        record = stress_margin_record(
            as_of=DAY,
            broker_config=self.broker,
            limits=limits,
            instruments=("EURUSD",),
            now=NOW,
            carry_records={
                "EURUSD": {
                    "as_of": DAY,
                    "available": True,
                    "performance": {"worst_5day": {"return_pct": -4.0}},
                }
            },
        )
        self.assertEqual(record["spec"]["drawdown_limit_pct"], 5.0)
        self.assertEqual(record["spec"]["daily_loss_limit_pct"], 1.5)
        rev = record["stress"]["reverse_stress"]["by_instrument"]["EURUSD"]["carry_crash_5d"]
        self.assertEqual(rev["loss_pct"], 4.0)
        self.assertEqual(rev["max_notional_pct_equity"], 125.0)

    def test_run_tool_writes_both_records(self):
        import run_stress_margin

        with tempfile.TemporaryDirectory() as tmp:
            code = run_stress_margin.main(["--date", DAY, "--out-dir", tmp])
            self.assertEqual(code, 0)
            margin_path = Path(tmp) / "margin" / f"{DAY}.json"
            stress_path = Path(tmp) / "stress" / f"{DAY}.json"
            self.assertTrue(margin_path.exists())
            self.assertTrue(stress_path.exists())
            margin = read_json(margin_path)
            stress = read_json(stress_path)
            self.assertEqual(margin["schema"], MARGIN_RISK)
            self.assertEqual(stress["schema"], MARGIN_RISK)
            validate(margin)
            validate(stress)
            self.assertEqual(margin["status"], "account_unavailable")
            self.assertEqual(margin["margin_schedule"]["XAUUSD"]["margin_rate_pct"], 0.2)

    def test_run_tool_forecast_cli(self):
        import run_stress_margin

        with tempfile.TemporaryDirectory() as tmp:
            code = run_stress_margin.main(
                ["--date", DAY, "--out-dir", tmp, "--instrument", "XAUUSD", "--notional", "10000"]
            )
            self.assertEqual(code, 0)
            record = read_json(Path(tmp) / "margin" / f"{DAY}.json")
            self.assertTrue(record["forecast"]["available"])
            self.assertEqual(record["forecast"]["required_margin"], 20.0)
            self.assertEqual(record["required_margin"], 20.0)

    def test_publish_roundtrip(self):
        record = self.base_record()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "margin.json"
            publish_one(record, MARGIN_RISK, path)
            loaded = read_json(path)
            validate(loaded)
            self.assertEqual(loaded["schema"], MARGIN_RISK)
            self.assertEqual(loaded["status"], "account_unavailable")


if __name__ == "__main__":
    unittest.main()
