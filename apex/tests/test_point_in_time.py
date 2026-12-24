"""Layer 01 — point-in-time reconstruction tests.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The revision test is the important one: a value revised later must not be
visible at an earlier as-of instant. That failure mode is invisible in most
pipelines and ruins a backtest while making it look excellent.
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "05_point_in_time"))

import apexpath

apexpath.bootstrap(ROOT)

from asof import (
    AsOfBook,
    Point,
    VintageWriter,
    expand_entry,
    leakage_test,
    leakage_violations,
    revision_test,
)

UTC = timezone.utc
DAY = 86400.0


def dt(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def point(date, value, vintage, known_day, dataset="fred.DGS10"):
    return Point(
        dataset=dataset,
        series="DGS10",
        provider_event_time=date,
        known_at=dt(known_day),
        vintage=vintage,
        value=value,
        event_id=f"ev-{date}-{vintage}",
    )


ENTRY = {
    "event_id": "e1",
    "source_id": "fred",
    "instrument_id": "DGS10",
    "received_at_utc": "2026-12-12T18:00:00Z",
    "quality_verdict": "warn",
}

PAYLOAD = {
    "series_id": "DGS10",
    "observations": [
        {"date": "2026-12-10", "value": 4.09, "realtime_start": "2026-12-12"},
        {"date": "2026-12-11", "value": 4.07, "realtime_start": "2026-12-12"},
    ],
}


class TestExpand(unittest.TestCase):
    def test_one_entry_becomes_one_point_per_observation(self):
        points = expand_entry(ENTRY, PAYLOAD, DAY)
        self.assertEqual(len(points), 2)
        self.assertEqual(points[0].dataset, "fred.DGS10")
        self.assertEqual(points[1].value, 4.07)

    def test_known_at_uses_each_observation_date_not_the_fetch_date(self):
        points = expand_entry(ENTRY, PAYLOAD, DAY)
        self.assertEqual(points[0].known_at, dt("2026-12-11T00:00:00Z"))
        self.assertEqual(points[1].known_at, dt("2026-12-12T00:00:00Z"))

    def test_quality_verdict_travels_with_the_point(self):
        points = expand_entry(ENTRY, PAYLOAD, DAY)
        self.assertEqual(points[0].quality_verdict, "warn")

    def test_row_without_a_date_is_skipped_not_guessed(self):
        payload = {"observations": [{"value": 1.0}, {"date": "2026-12-11", "value": 2.0}]}
        self.assertEqual(len(expand_entry(ENTRY, payload, DAY)), 1)


class TestAsOfVisibility(unittest.TestCase):
    def setUp(self):
        self.book = AsOfBook(
            [
                point("2026-12-01", 1.0, "2026-12-02", "2026-12-02T00:00:00Z"),
                point("2026-12-02", 2.0, "2026-12-03", "2026-12-03T00:00:00Z"),
            ]
        )

    def test_nothing_is_visible_before_the_first_known_at(self):
        self.assertEqual(self.book.snapshot("2026-12-01T12:00:00Z"), {})

    def test_only_records_at_or_before_the_instant_are_visible(self):
        snap = self.book.snapshot("2026-12-02T12:00:00Z")
        self.assertEqual(snap["fred.DGS10"]["value"], 1.0)

    def test_later_instant_sees_later_records(self):
        snap = self.book.snapshot("2026-12-04T00:00:00Z")
        self.assertEqual(snap["fred.DGS10"]["value"], 2.0)

    def test_series_is_ordered_oldest_first(self):
        rows = self.book.series_at("fred.DGS10", "2026-12-04T00:00:00Z")
        self.assertEqual([r["provider_event_time"] for r in rows], ["2026-12-01", "2026-12-02"])

    def test_limit_returns_the_most_recent_rows(self):
        rows = self.book.series_at("fred.DGS10", "2026-12-04T00:00:00Z", limit=1)
        self.assertEqual(rows[0]["provider_event_time"], "2026-12-02")


class TestRevisions(unittest.TestCase):
    def setUp(self):
        self.book = AsOfBook(
            [
                point("2026-12-01", 1.0, "2026-12-02", "2026-12-02T00:00:00Z"),
                point("2026-12-01", 1.5, "2026-12-05", "2026-12-05T00:00:00Z"),
            ]
        )

    def test_revised_value_is_invisible_before_the_revision(self):
        snap = self.book.snapshot("2026-12-03T00:00:00Z")
        self.assertEqual(snap["fred.DGS10"]["value"], 1.0)
        self.assertEqual(snap["fred.DGS10"]["vintage"], "2026-12-02")

    def test_revised_value_is_visible_after_the_revision(self):
        snap = self.book.snapshot("2026-12-06T00:00:00Z")
        self.assertEqual(snap["fred.DGS10"]["value"], 1.5)
        self.assertEqual(snap["fred.DGS10"]["vintage"], "2026-12-05")

    def test_revision_test_detects_the_change(self):
        result = revision_test(
            self.book, "fred.DGS10", "2026-12-03T00:00:00Z", "2026-12-06T00:00:00Z"
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["revised_observations"], ["2026-12-01"])

    def test_revision_test_reports_when_nothing_was_visible(self):
        result = revision_test(
            self.book, "fred.DGS10", "2026-11-01T00:00:00Z", "2026-12-06T00:00:00Z"
        )
        self.assertFalse(result["ok"])


class TestLeakage(unittest.TestCase):
    def test_clean_book_has_no_violations(self):
        book = AsOfBook([point("2026-12-01", 1.0, "v1", "2026-12-02T00:00:00Z")])
        self.assertEqual(leakage_violations(book, "2026-12-03T00:00:00Z"), [])

    def test_future_point_is_invisible_at_an_earlier_instant(self):
        poison = point("2026-12-20", 9.0, "v9", "2026-12-20T00:00:00Z")
        book = AsOfBook([point("2026-12-01", 1.0, "v1", "2026-12-02T00:00:00Z")])
        book.points.append(poison)

        snap = book.snapshot("2026-12-03T00:00:00Z")
        self.assertEqual(snap["fred.DGS10"]["value"], 1.0)

        report = leakage_test(book, ["2026-12-03T00:00:00Z", "2026-12-25T00:00:00Z"])
        self.assertTrue(report["passed"])
        self.assertEqual(report["checkpoints_checked"], 2)

    def test_report_shape_is_useful(self):
        book = AsOfBook([])
        report = leakage_test(book, ["2026-12-03T00:00:00Z"])
        self.assertEqual(
            set(report), {"checkpoints_checked", "violations", "passed", "detail"}
        )


class TestVintageWriter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.writer = VintageWriter(self.tmp.name)

    def test_round_trip_preserves_known_at_and_value(self):
        original = [point("2026-12-01", 1.0, "2026-12-02", "2026-12-02T00:00:00Z")]
        self.writer.write(original)

        restored = self.writer.read("fred.DGS10")
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0].value, 1.0)
        self.assertEqual(restored[0].known_at, original[0].known_at)

    def test_missing_dataset_reads_empty(self):
        self.assertEqual(self.writer.read("nope.NONE"), [])

    def test_file_is_valid_json_with_points(self):
        self.writer.write([point("2026-12-01", 1.0, "v1", "2026-12-02T00:00:00Z")])
        path = Path(self.tmp.name) / "vintages" / "fred.DGS10.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["dataset"], "fred.DGS10")
        self.assertEqual(len(doc["points"]), 1)


if __name__ == "__main__":
    unittest.main()
