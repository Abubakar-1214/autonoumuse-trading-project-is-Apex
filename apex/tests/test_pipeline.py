"""End-to-end pipeline test: the five steps must actually compose.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Each component has its own tests. This one exists because components that pass
alone can still fail to compose — a path one step writes and another never
looks for, or a date that means different things in different steps.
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

import run_pipeline

FIXTURE = (ROOT / "tests" / "fixtures" / "fred_dgs10.json").read_bytes()
DATE = "2026-12-12"


class TestPipelineComposes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.report = run_pipeline.run_pipeline(cls.root, DATE, fixture=FIXTURE)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_step_passes(self):
        self.assertTrue(self.report["ok"], json.dumps(self.report, indent=2, default=str))
        for step in self.report["steps"]:
            self.assertTrue(step["ok"], f"{step['step']}: {step.get('error')}")

    def test_steps_run_in_dependency_order(self):
        self.assertEqual(
            [s["step"] for s in self.report["steps"]],
            ["ingest", "quality", "align", "asof", "lineage"],
        )

    def test_raw_object_landed(self):
        objects = list((self.root / "00_acquisition/04_raw_landing/objects").rglob("*.json"))
        self.assertEqual(len(objects), 1)

    def test_quality_verdict_written(self):
        verdicts = list(
            (self.root / "01_integrity/02_quality_validation/verdicts").glob("*.jsonl")
        )
        self.assertEqual(len(verdicts), 1)
        line = json.loads(verdicts[0].read_text(encoding="utf-8").strip())
        self.assertIn(line["verdict"], ("pass", "warn", "quarantine"))

    def test_timeline_carries_known_at(self):
        timeline = list((self.root / "01_integrity/03_time_alignment/timeline").glob("*.jsonl"))
        self.assertEqual(len(timeline), 1)
        entry = json.loads(timeline[0].read_text(encoding="utf-8").strip())
        self.assertIsNotNone(entry["known_at_utc"])
        self.assertIsNotNone(entry["received_at_utc"])
        self.assertNotEqual(entry["known_at_utc"], entry["received_at_utc"])

    def test_vintages_expand_to_observations(self):
        vintages = list(
            (self.root / "01_integrity/05_point_in_time/vintages").glob("*.json")
        )
        self.assertEqual(len(vintages), 1)
        doc = json.loads(vintages[0].read_text(encoding="utf-8"))
        self.assertEqual(len(doc["points"]), 5)
        for point in doc["points"]:
            self.assertIsNotNone(point["known_at"])

    def test_lineage_graph_reaches_the_raw_bytes(self):
        graphs = list(
            (self.root / "01_integrity/04_provenance_lineage/graph").glob("*.json")
        )
        self.assertEqual(len(graphs), 1)
        doc = json.loads(graphs[0].read_text(encoding="utf-8"))
        kinds = {node["kind"] for node in doc["nodes"]}
        self.assertTrue({"source", "raw_object", "payload", "verdict", "point"} <= kinds)
        self.assertEqual(doc["nodes"][0]["kind"], "source")


class TestRerunIsIdempotent(unittest.TestCase):
    def test_second_run_adds_no_duplicate_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = run_pipeline.run_pipeline(root, DATE, fixture=FIXTURE)
            second = run_pipeline.run_pipeline(root, DATE, fixture=FIXTURE)

            self.assertTrue(first["ok"])
            self.assertTrue(second["ok"])

            ingest = next(s for s in second["steps"] if s["step"] == "ingest")
            self.assertEqual(ingest["detail"]["new_objects"], 0)

            objects = list((root / "00_acquisition/04_raw_landing/objects").rglob("*.json"))
            self.assertEqual(len(objects), 1)


class TestDateResolution(unittest.TestCase):
    def test_receipt_day_without_new_data_falls_back_and_says_so(self):
        from datetime import datetime, timezone

        receipt_day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_pipeline.run_pipeline(root, receipt_day, fixture=FIXTURE)
            later = run_pipeline.run_pipeline(root, "2099-01-01", fixture=FIXTURE)

            self.assertTrue(later["ok"], later)
            self.assertEqual(later["effective_date"], receipt_day)
            self.assertIn("no index for 2099-01-01", later["date_note"])


if __name__ == "__main__":
    unittest.main()
