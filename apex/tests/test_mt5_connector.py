"""MT5 bridge tests. No terminal, no market, no network.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The live path (`mt5.initialize()` + `copy_rates_range`) cannot be tested here
because it needs the Windows terminal running and a logged-in account. What is
tested is everything the live path feeds into: serialisation determinism, parse
validation, the envelope's provider time, and a full write-once landing.
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "01_market_ingest"))

import apexpath

apexpath.bootstrap(ROOT)

from base import ConnectorError, FileStateStore
from landing import RawLanding
from mt5_connector import Mt5Connector, bars_to_bytes, iso_utc
from poller import run_poll

UTC = timezone.utc

# 2026-12-11 21:50:00Z onwards, one bar per minute.
BASE_EPOCH = 1797025800

BARS = [
    {
        "time": BASE_EPOCH + i * 60,
        "open": 3730.0 + i,
        "high": 3731.0 + i,
        "low": 3729.0 + i,
        "close": 3730.5 + i,
        "tick_volume": 100 + i,
        "spread": 200,
        "real_volume": 0,
    }
    for i in range(5)
]


class TestSerialisation(unittest.TestCase):
    def test_iso_conversion_treats_epoch_as_utc(self):
        self.assertEqual(iso_utc(BASE_EPOCH), "2026-12-11T21:50:00Z")

    def test_output_is_sorted_by_time_whatever_the_input_order(self):
        forwards = bars_to_bytes(BARS)
        backwards = bars_to_bytes(list(reversed(BARS)))
        self.assertEqual(forwards, backwards)

    def test_same_bars_hash_the_same_twice(self):
        self.assertEqual(bars_to_bytes(BARS), bars_to_bytes(BARS))

    def test_output_carries_the_bar_count(self):
        doc = json.loads(bars_to_bytes(BARS).decode("utf-8"))
        self.assertEqual(doc["bar_count"], 5)
        self.assertEqual(doc["bars"][0]["time"], "2026-12-11T21:50:00Z")


class TestParse(unittest.TestCase):
    def setUp(self):
        self.connector = Mt5Connector("XAUUSD", broker_symbol="XAUUSDm")
        self.raw = bars_to_bytes(BARS)

    def test_parse_reports_first_and_last_bar(self):
        doc = self.connector.parse(self.raw)
        self.assertEqual(doc["count"], 5)
        self.assertEqual(doc["first"], "2026-12-11T21:50:00Z")
        self.assertEqual(doc["last"], "2026-12-11T21:54:00Z")

    def test_empty_payload_is_refused(self):
        with self.assertRaises(ConnectorError):
            self.connector.parse(bars_to_bytes([]))

    def test_broken_json_is_refused(self):
        with self.assertRaises(ConnectorError):
            self.connector.parse(b"not json")

    def test_impossible_ohlc_is_refused(self):
        bad = [dict(BARS[0], open=9999.0, high=3731.5)]
        with self.assertRaises(ConnectorError) as ctx:
            self.connector.parse(bars_to_bytes(bad))
        self.assertEqual(ctx.exception.kind, "parse_error")


class TestFetchFromFixture(unittest.TestCase):
    def test_provider_event_time_is_the_newest_bar(self):
        connector = Mt5Connector("XAUUSD", broker_symbol="XAUUSDm", fixture=bars_to_bytes(BARS))
        result = connector.fetch()
        self.assertEqual(result.provider_event_time, "2026-12-11T21:54:00Z")

    def test_time_precision_is_seconds_not_dates(self):
        connector = Mt5Connector("XAUUSD", broker_symbol="XAUUSDm", fixture=bars_to_bytes(BARS))
        result = connector.fetch()
        self.assertEqual(result.extension["provider_time_precision"], "second")
        self.assertEqual(result.extension["provider_timezone"], "UTC")

    def test_canonical_symbol_and_broker_symbol_are_both_kept(self):
        connector = Mt5Connector("XAUUSD", broker_symbol="XAUUSDm", fixture=bars_to_bytes(BARS))
        result = connector.fetch()
        self.assertEqual(result.instrument_id, "XAUUSD")
        self.assertEqual(result.extension["broker_symbol"], "XAUUSDm")

    def test_licence_class_is_the_broker_one_not_public_domain(self):
        self.assertEqual(Mt5Connector.licence_class, "broker_agreement")
        self.assertEqual(Mt5Connector.data_domain, "market")


class TestEndToEndOnFixture(unittest.TestCase):
    def test_run_lands_one_object_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            landing = RawLanding(tmp)
            state = FileStateStore(Path(tmp) / "state.json")
            connector = Mt5Connector(
                "XAUUSD", broker_symbol="XAUUSDm", fixture=bars_to_bytes(BARS)
            )

            first = run_poll(connector, landing, state, cycles=1)[0]
            self.assertTrue(first["ok"], first)
            self.assertTrue(first["landed_new"])
            self.assertEqual(state.get("last_cursor"), "2026-12-11T21:54:00Z")

            second = run_poll(connector, landing, state, cycles=1)[0]
            self.assertTrue(second["ok"])
            self.assertFalse(second["landed_new"])

            objects = list((Path(tmp) / "objects").rglob("*.json"))
            self.assertEqual(len(objects), 1)

    def test_object_path_groups_by_provider_bar_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            landing = RawLanding(tmp)
            connector = Mt5Connector(
                "XAUUSD", broker_symbol="XAUUSDm", fixture=bars_to_bytes(BARS)
            )
            report = run_poll(connector, landing, None, cycles=1)[0]
            self.assertIn("2026/12/11", report["landed_path"].replace("\\", "/"))


if __name__ == "__main__":
    unittest.main()
