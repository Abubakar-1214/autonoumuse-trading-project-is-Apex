"""Layer 00 tests. Stdlib unittest, no network, no API key.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))

import apexpath

apexpath.bootstrap(ROOT)

from base import Connector, ConnectorError, FileStateStore
from envelope import build_event, make_event_id
from fred import FredConnector
from landing import LandingConflict, RawLanding
from poller import run_poll, summarise
from rate_limit import TokenBucket, from_source_record

FIXTURE = (Path(__file__).parent / "fixtures" / "fred_dgs10.json").read_bytes()


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class TestEnvelope(unittest.TestCase):
    def test_event_id_is_deterministic_and_ignores_received_at(self):
        raw = b'{"a":1}'
        a = build_event(
            source_id="fred", connector_id="fred.rest.v1",
            connector_version="0.1.0", data_domain="macro",
            event_type="macro.series_observations", received_at="2026-12-12T10:00:00Z",
            payload_format="json", licence_class="public_domain", raw=raw,
            payload={"a": 1}, provider_event_time="2026-12-11",
        )
        b = build_event(
            source_id="fred", connector_id="fred.rest.v1",
            connector_version="0.1.0", data_domain="macro",
            event_type="macro.series_observations", received_at="2026-12-12T23:59:59Z",
            payload_format="json", licence_class="public_domain", raw=raw,
            payload={"a": 1}, provider_event_time="2026-12-11",
        )
        self.assertEqual(a.event_id, b.event_id)
        self.assertNotEqual(a.received_at, b.received_at)

        c = build_event(
            source_id="fred", connector_id="fred.rest.v1",
            connector_version="0.1.0", data_domain="macro",
            event_type="macro.series_observations", received_at="2026-12-12T10:00:00Z",
            payload_format="json", licence_class="public_domain", raw=b'{"a":2}',
            payload={"a": 2}, provider_event_time="2026-12-11",
        )
        self.assertNotEqual(a.event_id, c.event_id)

    def test_hash_is_over_raw_bytes_not_reencoded_json(self):
        raw = b'{"b": 2, "a": 1}'
        ev = build_event(
            source_id="fred", connector_id="fred.rest.v1",
            connector_version="0.1.0", data_domain="macro", event_type="x",
            received_at="2026-12-12T10:00:00Z", payload_format="json",
            licence_class="public_domain", raw=raw, payload={"a": 1, "b": 2},
            provider_event_time="2026-12-11",
        )
        import hashlib

        self.assertEqual(ev.payload_hash, hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(
            ev.payload_hash,
            hashlib.sha256(json.dumps({"a": 1, "b": 2}).encode()).hexdigest(),
        )


class TestRateLimit(unittest.TestCase):
    def test_acquire_waits_exactly_what_it_owes(self):
        clock = FakeClock()
        bucket = TokenBucket(rate_per_min=60, burst=1, clock=clock.now,
                             sleeper=clock.sleep)
        self.assertEqual(bucket.acquire(), 0.0)
        self.assertAlmostEqual(bucket.acquire(), 1.0, places=6)
        self.assertAlmostEqual(clock.t, 1.0, places=6)

    def test_parses_source_record_rate_limit(self):
        self.assertAlmostEqual(from_source_record("120/min").rate_per_min, 120.0)
        self.assertAlmostEqual(from_source_record("60/hour").rate_per_min, 1.0)

    def test_try_acquire_does_not_block(self):
        clock = FakeClock()
        bucket = TokenBucket(rate_per_min=60, burst=1, clock=clock.now,
                             sleeper=clock.sleep)
        self.assertTrue(bucket.try_acquire())
        self.assertFalse(bucket.try_acquire())
        self.assertEqual(clock.t, 0.0)


class TestRawLanding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.landing = RawLanding(self.tmp.name)

    def _event(self, raw=b'{"x":1}', pet="2026-12-11"):
        return build_event(
            source_id="fred", connector_id="fred.rest.v1",
            connector_version="0.1.0", data_domain="macro",
            event_type="macro.series_observations",
            received_at="2026-12-12T10:00:00Z", payload_format="json",
            licence_class="public_domain", raw=raw, payload={"x": 1},
            provider_event_time=pet,
        )

    def test_second_identical_write_is_a_noop_not_a_duplicate(self):
        ev = self._event()
        first = self.landing.write(ev, b'{"x":1}')
        second = self.landing.write(ev, b'{"x":1}')

        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.path, second.path)
        self.assertEqual(len(self.landing.read_index("2026-12-12")), 1)

    def test_torn_object_is_refused(self):
        ev = self._event()
        with self.assertRaises(ValueError):
            self.landing.write(ev, b'{"x":2}')

    def test_conflicting_bytes_at_same_path_raise(self):
        ev = self._event()
        rec = self.landing.write(ev, b'{"x":1}')
        Path(rec.path).write_bytes(b'{"x":999}')
        with self.assertRaises(LandingConflict):
            self.landing.write(ev, b'{"x":1}')

    def test_object_path_uses_provider_date(self):
        ev = self._event(pet="2026-12-11")
        rec = self.landing.write(ev, b'{"x":1}')
        self.assertIn("2026/12/11", rec.path.replace("\\", "/"))


class TestFredConnector(unittest.TestCase):
    def test_parses_observations_and_drops_missing_values(self):
        c = FredConnector("DGS10", fixture=FIXTURE)
        doc = c.parse(FIXTURE)
        self.assertEqual(doc["count"], 5)
        self.assertEqual(doc["observations"][0]["value"], 4.12)
        self.assertIsNone(doc["observations"][2]["value"])

    def test_provider_event_time_is_newest_observation_not_now(self):
        c = FredConnector("DGS10", fixture=FIXTURE)
        result = c.fetch()
        self.assertEqual(result.provider_event_time, "2026-12-11")
        self.assertEqual(result.extension["provider_time_precision"], "date")
        self.assertEqual(result.cursor, "2026-12-11")

    def test_refuses_to_call_provider_without_key(self):
        c = FredConnector("DGS10", api_key=None, fixture=None)
        c.api_key = None
        with self.assertRaises(ConnectorError) as ctx:
            c.fetch()
        self.assertEqual(ctx.exception.kind, "missing_credentials")
        self.assertFalse(ctx.exception.retryable)


class BrokenConnector(Connector):
    source_id = "broken"
    connector_id = "broken.v1"
    licence_class = "public_domain"

    def fetch(self):
        raise ConnectorError("network", "boom", retryable=True)

    def parse(self, raw):
        return {}


class FatalConnector(Connector):
    source_id = "fatal"
    connector_id = "fatal.v1"
    licence_class = "public_domain"

    def fetch(self):
        raise ConnectorError("auth_failed", "bad key", retryable=False)

    def parse(self, raw):
        return {}


class TestRunOnce(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.landing = RawLanding(self.tmp.name)
        self.state = FileStateStore(Path(self.tmp.name) / "state" / "fred.json")

    def _index_lines(self):
        """Index day is the receipt day, which is today whenever the test runs."""
        from datetime import datetime, timezone

        return len(
            self.landing.read_index(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        )

    def test_full_run_lands_one_object_and_checkpoints(self):
        connector = FredConnector("DGS10", fixture=FIXTURE)
        reports = run_poll(connector, self.landing, self.state, cycles=1)

        self.assertTrue(reports[0]["ok"])
        self.assertTrue(reports[0]["landed_new"])
        self.assertTrue(Path(reports[0]["landed_path"]).exists())
        self.assertEqual(self.state.get("last_cursor"), "2026-12-11")
        self.assertEqual(self._index_lines(), 1)

    def test_repolling_same_fixture_does_not_duplicate(self):
        connector = FredConnector("DGS10", fixture=FIXTURE)
        reports = run_poll(connector, self.landing, self.state, cycles=3)
        self.assertEqual(summarise(reports)["new_objects"], 1)
        self.assertEqual(self._index_lines(), 1)
        self.assertEqual(connector.health.events_total, 3)

    def test_failure_does_not_advance_checkpoint(self):
        self.state.set({"last_cursor": "keep-me"})
        self.state.save()

        reports = run_poll(
            BrokenConnector(), self.landing, self.state, cycles=1,
            sleeper=lambda _s: None,
        )
        self.assertFalse(reports[0]["ok"])
        self.assertTrue(reports[0]["retryable"])

        reloaded = FileStateStore(Path(self.tmp.name) / "state" / "fred.json")
        self.assertEqual(reloaded.get("last_cursor"), "keep-me")

    def test_non_retryable_error_stops_the_loop_without_backoff(self):
        slept = []
        reports = run_poll(
            FatalConnector(), self.landing, None, cycles=5, sleeper=slept.append
        )
        self.assertEqual(len(reports), 1)
        self.assertFalse(reports[0]["ok"])
        self.assertFalse(reports[0]["retryable"])
        self.assertEqual(slept, [])

    def test_retryable_error_backs_off_then_stops_after_cycles(self):
        slept = []
        reports = run_poll(
            BrokenConnector(), self.landing, None, cycles=3, sleeper=slept.append
        )
        self.assertEqual(len(reports), 3)
        self.assertEqual(slept, [1.0, 2.0])


if __name__ == "__main__":
    unittest.main()
