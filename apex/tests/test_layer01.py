"""Layer 01 tests — quality validation. Stdlib unittest, no network.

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
sys.path.insert(0, str(ROOT / "01_integrity" / "02_quality_validation"))

import apexpath

apexpath.bootstrap(ROOT)

from parsers import parse_raw
from quality import QualityValidator, VerdictWriter, load_ruleset

RULESET_PATH = ROOT / "01_integrity" / "02_quality_validation" / "rulesets" / "macro_daily_v1.json"
FIXTURE = (ROOT / "tests" / "fixtures" / "fred_dgs10.json").read_bytes()

META = {
    "event_id": "abc123",
    "source_id": "fred",
    "connector_id": "fred.rest.v1",
    "instrument_id": "DGS10",
    "provider_event_time": "2026-12-11",
    "received_at": "2026-12-12T10:00:00Z",
}


def payload(values, dates=None):
    dates = dates or [f"2026-12-{d:02d}" for d in range(1, len(values) + 1)]
    return {
        "series_id": "DGS10",
        "count": len(values),
        "observations": [
            {"date": d, "value": v, "realtime_start": d, "realtime_end": d}
            for d, v in zip(dates, values)
        ],
    }


class TestCompleteness(unittest.TestCase):
    def setUp(self):
        self.v = QualityValidator(load_ruleset(RULESET_PATH))

    def test_empty_observations_fails(self):
        check = self.v.check_completeness(payload([]))
        self.assertEqual(check["result"], "fail")

    def test_missing_array_fails(self):
        check = self.v.check_completeness({"series_id": "X"})
        self.assertEqual(check["result"], "fail")

    def test_some_nulls_warn_but_do_not_fail(self):
        check = self.v.check_completeness(payload([1.0, None, 3.0, 4.0]))
        self.assertEqual(check["result"], "warn")

    def test_too_many_nulls_fail(self):
        check = self.v.check_completeness(payload([None, None, None, 4.0]))
        self.assertEqual(check["result"], "fail")

    def test_full_data_passes(self):
        check = self.v.check_completeness(payload([1.0, 2.0, 3.0]))
        self.assertEqual(check["result"], "pass")


class TestValueRange(unittest.TestCase):
    def setUp(self):
        self.v = QualityValidator(load_ruleset(RULESET_PATH))

    def test_out_of_band_fails(self):
        check = self.v.check_value_range(payload([4.1, 999999.0]))
        self.assertEqual(check["result"], "fail")

    def test_large_jump_warns_not_fails(self):
        check = self.v.check_value_range(payload([4.0, 8.0]))
        self.assertEqual(check["result"], "warn")
        self.assertIn("jump", check["detail"])

    def test_small_moves_pass(self):
        check = self.v.check_value_range(payload([4.10, 4.15, 4.09]))
        self.assertEqual(check["result"], "pass")


class TestConsistency(unittest.TestCase):
    def setUp(self):
        self.v = QualityValidator(load_ruleset(RULESET_PATH))

    def test_duplicate_dates_fail(self):
        p = payload([1.0, 2.0], dates=["2026-12-01", "2026-12-01"])
        check = self.v.check_consistency(p)
        self.assertEqual(check["result"], "fail")

    def test_unordered_dates_fail(self):
        p = payload([1.0, 2.0], dates=["2026-12-02", "2026-12-01"])
        check = self.v.check_consistency(p)
        self.assertEqual(check["result"], "fail")

    def test_ordered_unique_passes(self):
        p = payload([1.0, 2.0], dates=["2026-12-01", "2026-12-02"])
        check = self.v.check_consistency(p)
        self.assertEqual(check["result"], "pass")


class TestStaleness(unittest.TestCase):
    def setUp(self):
        self.v = QualityValidator(load_ruleset(RULESET_PATH))

    def test_old_data_fails(self):
        meta = dict(META, provider_event_time="2026-01-01", received_at="2026-12-12T10:00:00Z")
        check = self.v.check_staleness(meta)
        self.assertEqual(check["result"], "fail")

    def test_missing_received_at_fails(self):
        check = self.v.check_staleness({"provider_event_time": "2026-12-11"})
        self.assertEqual(check["result"], "fail")

    def test_missing_provider_time_warns(self):
        check = self.v.check_staleness({"received_at": "2026-12-12T10:00:00Z"})
        self.assertEqual(check["result"], "warn")

    def test_fresh_data_passes(self):
        check = self.v.check_staleness(META)
        self.assertEqual(check["result"], "pass")


class TestVerdict(unittest.TestCase):
    def setUp(self):
        self.v = QualityValidator(load_ruleset(RULESET_PATH))

    def test_clean_record_scores_one(self):
        verdict = self.v.validate(META, payload([4.10, 4.15, 4.09]))
        self.assertEqual(verdict["verdict"], "pass")
        self.assertEqual(verdict["score"], 1.0)
        self.assertFalse(verdict["review"]["required"])
        self.assertEqual(len(verdict["checks"]), 4)

    def test_any_failure_quarantines_with_zero_score(self):
        verdict = self.v.validate(META, payload([4.10, 999999.0]))
        self.assertEqual(verdict["verdict"], "quarantine")
        self.assertEqual(verdict["score"], 0.0)
        self.assertTrue(verdict["review"]["required"])
        self.assertIsNotNone(verdict["review"]["reason"])

    def test_warning_keeps_data_flowing_with_reduced_score(self):
        verdict = self.v.validate(META, payload([4.10, None, 4.09]))
        self.assertEqual(verdict["verdict"], "warn")
        self.assertLess(verdict["score"], 1.0)
        self.assertGreater(verdict["score"], 0.0)

    def test_every_check_is_reported_not_just_the_verdict(self):
        verdict = self.v.validate(META, payload([4.10]))
        names = [c["name"] for c in verdict["checks"]]
        self.assertEqual(
            names, ["completeness", "value_range", "consistency", "staleness"]
        )
        for check in verdict["checks"]:
            self.assertTrue(check["detail"])


class TestVerdictWriter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.writer = VerdictWriter(self.tmp.name)
        self.v = QualityValidator(load_ruleset(RULESET_PATH))

    def test_quarantine_writes_a_record_and_keeps_raw(self):
        verdict = self.v.validate(META, payload([4.10, 999999.0]))
        self.writer.write(verdict, META)

        qfile = Path(self.tmp.name) / "quarantine" / "fred" / "abc123.json"
        self.assertTrue(qfile.exists())
        saved = json.loads(qfile.read_text(encoding="utf-8"))
        self.assertEqual(saved["verdict"]["verdict"], "quarantine")
        self.assertEqual(saved["source_meta"]["event_id"], "abc123")

    def test_passing_verdict_does_not_create_quarantine(self):
        verdict = self.v.validate(META, payload([4.10]))
        self.writer.write(verdict, META)
        self.assertFalse((Path(self.tmp.name) / "quarantine" / "fred").exists())


class TestParserRegistry(unittest.TestCase):
    def test_fred_parser_coerces_string_values(self):
        meta = {"connector_id": "fred.rest.v1", "instrument_id": "DGS10"}
        doc = parse_raw(FIXTURE, meta)
        self.assertEqual(doc["observations"][0]["value"], 4.12)
        self.assertIsNone(doc["observations"][2]["value"])

    def test_unknown_connector_falls_back_and_says_so(self):
        meta = {"connector_id": "mystery.v9"}
        doc = parse_raw(b'{"series_id": "X"}', meta)
        self.assertEqual(doc["_unparsed_connector"], "mystery.v9")


if __name__ == "__main__":
    unittest.main()
