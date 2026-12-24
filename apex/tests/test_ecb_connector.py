"""ECB reference rate tests, against a real 30-observation capture.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The fixture is the actual SDMX-CSV the ECB returned on 2026-12-13, so these
assertions are about real data shape, not an invented one.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "00_acquisition" / "03_api_polling" / "connectors"))

import apexpath

apexpath.bootstrap(ROOT)

from ecb import EcbConnector
from envelope import build_event
from base import ConnectorError
from parsers import parse_raw

FIXTURE = (Path(__file__).parent / "fixtures" / "ecb_eurusd.csv").read_bytes()


class TestParse(unittest.TestCase):
    def setUp(self):
        self.connector = EcbConnector()
        self.doc = self.connector.parse(FIXTURE)

    def test_reads_every_observation(self):
        self.assertGreater(self.doc["count"], 30)
        self.assertEqual(self.doc["count"], len(self.doc["observations"]))

    def test_values_are_floats_not_strings(self):
        self.assertIsInstance(self.doc["observations"][0]["value"], float)

    def test_observations_are_sorted_by_date(self):
        dates = [o["date"] for o in self.doc["observations"]]
        self.assertEqual(dates, sorted(dates))

    def test_a_known_fixing_survives_a_refresh(self):
        """The capture grows with time; a specific historical value does not."""
        by_date = {o["date"]: o["value"] for o in self.doc["observations"]}
        self.assertAlmostEqual(by_date["2026-11-02"], 1.1216, places=4)

    def test_empty_response_is_refused(self):
        with self.assertRaises(ConnectorError):
            self.connector.parse(b"KEY,FREQ,TIME_PERIOD,OBS_VALUE\n")


class TestFetch(unittest.TestCase):
    def setUp(self):
        self.connector = EcbConnector(fixture=FIXTURE)
        self.result = self.connector.fetch()

    def test_provider_event_time_is_the_newest_fixing_date(self):
        doc = self.connector.parse(FIXTURE)
        self.assertEqual(
            self.result.provider_event_time, max(o["date"] for o in doc["observations"])
        )

    def test_precision_is_a_date_because_a_fixing_is_daily(self):
        self.assertEqual(self.result.extension["provider_time_precision"], "date")

    def test_fixing_time_and_zone_are_recorded(self):
        self.assertEqual(self.result.extension["fixing_time_local"], "14:15")
        self.assertEqual(self.result.extension["fixing_timezone"], "Europe/Berlin")

    def test_instrument_is_the_currency_pair_not_the_series_key(self):
        self.assertEqual(self.result.instrument_id, "EURUSD")

    def test_licence_class_is_cc_by(self):
        self.assertEqual(EcbConnector.licence_class, "cc_by")


class TestEnvelopeAndParsers(unittest.TestCase):
    def test_event_envelope_accepts_an_ecb_event(self):
        connector = EcbConnector(fixture=FIXTURE)
        result = connector.fetch()
        event = connector.wrap(result)
        self.assertEqual(event.source_id, "ecb")
        self.assertEqual(event.licence_class, "cc_by")
        self.assertEqual(event.instrument_id, "EURUSD")
        self.assertEqual(len(event.event_id), 32)
        self.assertEqual(len(event.payload_hash), 64)
        int(event.event_id, 16)
        int(event.payload_hash, 16)

    def test_parser_registry_decodes_an_ecb_raw_object(self):
        doc = parse_raw(FIXTURE, {"connector_id": "ecb.sdmx.v1", "instrument_id": "EURUSD"})
        self.assertGreater(doc["count"], 30)
        self.assertNotIn("_unparsed_connector", doc)

    def test_quality_ruleset_shape_matches(self):
        doc = parse_raw(FIXTURE, {"connector_id": "ecb.sdmx.v1", "instrument_id": "EURUSD"})
        self.assertIn("observations", doc)
        for obs in doc["observations"]:
            self.assertIn("date", obs)
            self.assertIn("value", obs)

    def test_two_identical_fetches_share_an_event_id(self):
        first = EcbConnector(fixture=FIXTURE).wrap(EcbConnector(fixture=FIXTURE).fetch())
        second = EcbConnector(fixture=FIXTURE).wrap(EcbConnector(fixture=FIXTURE).fetch())
        self.assertEqual(first.event_id, second.event_id)


if __name__ == "__main__":
    unittest.main()
