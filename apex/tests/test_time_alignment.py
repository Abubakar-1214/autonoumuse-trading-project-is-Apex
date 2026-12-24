"""Layer 01 — time alignment tests. Stdlib unittest, no network.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

These need IANA tz data. On Windows that means the `tzdata` package inside the
venv; without it ZoneInfo('America/Chicago') raises and the tests fail loudly
rather than silently using a fixed offset.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "03_time_alignment"))

import apexpath

apexpath.bootstrap(ROOT)

from alignment import (
    FLAG_DATE_PRECISION,
    FLAG_KNOWN_AFTER_RECEIVED,
    FLAG_NEGATIVE_LATENCY,
    FLAG_OUT_OF_ORDER,
    FLAG_TZ_MISSING,
    FLAG_TZ_UNKNOWN,
    TimeAligner,
    clock_summary,
    parse_lag,
    parse_time,
    resolve_tz,
    uncertainty_seconds,
)
from sources import load_all, load_source, parse_front_matter

FRED = load_source("fred")


class TestParseLag(unittest.TestCase):
    def test_simple_units(self):
        self.assertEqual(parse_lag("3d"), 3 * 86400)
        self.assertEqual(parse_lag("4h"), 4 * 3600)
        self.assertEqual(parse_lag("90m"), 90 * 60)
        self.assertEqual(parse_lag("2w"), 2 * 604800)

    def test_iso8601_style(self):
        self.assertEqual(parse_lag("PT4H"), 4 * 3600)
        self.assertEqual(parse_lag("P1D"), 86400)

    def test_unknown_is_none_not_zero(self):
        self.assertIsNone(parse_lag("soon"))
        self.assertIsNone(parse_lag(""))
        self.assertIsNone(parse_lag(None))


class TestResolveTz(unittest.TestCase):
    def test_valid_zone(self):
        tz, flag = resolve_tz("America/Chicago")
        self.assertIsNotNone(tz)
        self.assertIsNone(flag)

    def test_missing_zone_is_flagged(self):
        tz, flag = resolve_tz(None)
        self.assertIsNone(tz)
        self.assertEqual(flag, FLAG_TZ_MISSING)

    def test_unknown_zone_is_flagged_not_guessed(self):
        tz, flag = resolve_tz("Europe/Frankfurt")
        self.assertIsNone(tz)
        self.assertEqual(flag, FLAG_TZ_UNKNOWN)


class TestParseTime(unittest.TestCase):
    def test_date_only_becomes_local_midnight_in_utc(self):
        tz, _ = resolve_tz("America/Chicago")
        dt, precision = parse_time("2026-12-11", tz)
        self.assertEqual(precision, "date")
        self.assertEqual(dt.isoformat(), "2026-12-11T06:00:00+00:00")

    def test_dst_is_respected_in_summer(self):
        tz, _ = resolve_tz("America/Chicago")
        winter, _ = parse_time("2026-01-15", tz)
        summer, _ = parse_time("2026-07-15", tz)
        self.assertEqual(winter.hour, 6)
        self.assertEqual(summer.hour, 5)

    def test_utc_timestamp_parses(self):
        dt, precision = parse_time("2026-12-12T18:14:39Z", None)
        self.assertEqual(precision, "second")
        self.assertEqual(dt.hour, 18)

    def test_garbage_returns_none(self):
        self.assertEqual(parse_time("not a time", None), (None, None))

    def test_date_precision_carries_one_day_of_uncertainty(self):
        self.assertEqual(uncertainty_seconds("date"), 86400.0)
        self.assertEqual(uncertainty_seconds("second"), 0.0)


def meta(**overrides):
    base = {
        "event_id": "e1",
        "source_id": "fred",
        "instrument_id": "DGS10",
        "provider_event_time": "2026-12-11",
        "received_at": "2026-12-12T18:00:00Z",
        "extension": {"provider_time_precision": "date"},
    }
    base.update(overrides)
    return base


class TestAlign(unittest.TestCase):
    def setUp(self):
        self.aligner = TimeAligner(FRED)

    def test_known_at_is_provider_time_plus_lag(self):
        entry = self.aligner.align(meta())
        self.assertEqual(entry["provider_event_time_utc"], "2026-12-11T06:00:00Z")
        self.assertEqual(entry["known_at_utc"], "2026-12-12T06:00:00Z")
        self.assertEqual(entry["publication_lag"], "1d")

    def test_the_three_times_stay_three_times(self):
        entry = self.aligner.align(meta())
        self.assertNotEqual(
            entry["provider_event_time_utc"], entry["received_at_utc"]
        )
        self.assertNotEqual(entry["known_at_utc"], entry["received_at_utc"])

    def test_latency_is_received_minus_provider(self):
        entry = self.aligner.align(meta())
        self.assertEqual(entry["latency_seconds"], 129600.0)

    def test_negative_latency_is_flagged(self):
        entry = self.aligner.align(meta(received_at="2026-12-10T00:00:00Z"))
        self.assertIn(FLAG_NEGATIVE_LATENCY, entry["flags"])
        self.assertLess(entry["latency_seconds"], 0)

    def test_record_known_after_it_arrived_is_flagged(self):
        entry = self.aligner.align(meta(received_at="2026-12-11T12:00:00Z"))
        self.assertIn(FLAG_KNOWN_AFTER_RECEIVED, entry["flags"])

    def test_date_precision_flagged(self):
        entry = self.aligner.align(meta())
        self.assertIn(FLAG_DATE_PRECISION, entry["flags"])
        self.assertEqual(entry["timestamp_uncertainty_seconds"], 86400.0)

    def test_unknown_timezone_flags_but_still_aligns_in_utc(self):
        aligner = TimeAligner({"timezone": "Europe/Frankfurt", "publication_lag": "1d"})
        entry = aligner.align(meta())
        self.assertIn(FLAG_TZ_UNKNOWN, entry["flags"])
        self.assertEqual(entry["provider_event_time_utc"], "2026-12-11T00:00:00Z")

    def test_missing_lag_falls_back_to_zero_and_says_so(self):
        aligner = TimeAligner({"timezone": "America/Chicago"})
        entry = aligner.align(meta())
        self.assertIn("publication_lag_assumed", entry["flags"])
        self.assertEqual(entry["known_at_utc"], entry["provider_event_time_utc"])


class TestOrdering(unittest.TestCase):
    def setUp(self):
        self.aligner = TimeAligner(FRED)

    def test_swapped_arrival_flags_both_records(self):
        a = meta(event_id="a", provider_event_time="2026-12-10", received_at="2026-12-12T18:00:00Z")
        b = meta(event_id="b", provider_event_time="2026-12-11", received_at="2026-12-12T09:00:00Z")
        entries = {e["event_id"]: e for e in self.aligner.align_batch([a, b])}
        self.assertIn(FLAG_OUT_OF_ORDER, entries["a"]["flags"])
        self.assertIn(FLAG_OUT_OF_ORDER, entries["b"]["flags"])

    def test_only_the_displaced_record_is_flagged(self):
        a = meta(event_id="a", provider_event_time="2026-12-09", received_at="2026-12-12T08:00:00Z")
        b = meta(event_id="b", provider_event_time="2026-12-11", received_at="2026-12-12T09:00:00Z")
        c = meta(event_id="c", provider_event_time="2026-12-10", received_at="2026-12-12T18:00:00Z")
        entries = {e["event_id"]: e for e in self.aligner.align_batch([a, b, c])}
        self.assertNotIn(FLAG_OUT_OF_ORDER, entries["a"]["flags"])
        self.assertIn(FLAG_OUT_OF_ORDER, entries["c"]["flags"])

    def test_in_order_arrival_is_not_flagged(self):
        a = meta(event_id="a", provider_event_time="2026-12-10", received_at="2026-12-12T09:00:00Z")
        b = meta(event_id="b", provider_event_time="2026-12-11", received_at="2026-12-12T18:00:00Z")
        entries = self.aligner.align_batch([a, b])
        self.assertFalse(any(FLAG_OUT_OF_ORDER in e["flags"] for e in entries))


class TestClockSummary(unittest.TestCase):
    def test_counts_what_the_research_asks_to_measure(self):
        aligner = TimeAligner(FRED)
        entries = aligner.align_batch(
            [
                meta(event_id="a"),
                meta(event_id="b", received_at="2026-12-10T00:00:00Z"),
            ]
        )
        summary = clock_summary(entries)
        self.assertEqual(summary["records"], 2)
        self.assertEqual(summary["negative_latency_count"], 1)
        self.assertEqual(summary["date_precision_count"], 2)
        self.assertEqual(summary["max_timestamp_uncertainty_seconds"], 86400.0)
        self.assertEqual(summary["flags"][FLAG_DATE_PRECISION], 2)

    def test_empty_batch_does_not_divide_by_zero(self):
        summary = clock_summary([])
        self.assertEqual(summary["records"], 0)
        self.assertIsNone(summary["latency_median_seconds"])


class TestSourceRecords(unittest.TestCase):
    def test_front_matter_parses_scalars(self):
        fields = parse_front_matter(
            "---\nsource_id: x\ntimezone: Europe/Berlin\npublication_lag: \"1d\"\n---\nbody"
        )
        self.assertEqual(fields["source_id"], "x")
        self.assertEqual(fields["publication_lag"], "1d")

    def test_every_source_has_a_timezone_and_a_lag(self):
        for source_id, fields in load_all().items():
            self.assertIn("timezone", fields, source_id)
            self.assertIsNotNone(parse_lag(fields.get("publication_lag")), source_id)
            self.assertIn(
                fields.get("publication_lag_basis"),
                ("documented", "assumed_unverified"),
                source_id,
            )

    def test_timezones_are_valid_iana_names(self):
        for source_id, fields in load_all().items():
            tz, flag = resolve_tz(fields["timezone"])
            self.assertIsNotNone(tz, f"{source_id}: {fields['timezone']} -> {flag}")


if __name__ == "__main__":
    unittest.main()
