"""Record envelope tests: the contract every layer writes through.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

These tests exist so a layer cannot quietly change shape. If a future component
drops a required field, publishing fails here rather than in the decision layer
three months from now.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from records import (  # noqa: E402
    ANOMALY_ALERT,
    ANOMALY_EVIDENCE,
    FLOW_WINDOW,
    SCHEMAS,
    SPREAD_REPORT,
    manifest,
    publish,
    publish_one,
    stamp,
    validate,
)

LAYER2 = ROOT / "02_microstructure"


def flow_payload(**overrides):
    payload = {
        "instrument": "XAUUSD",
        "scope": "broker_only",
        "window_start": "2026-12-18T12:06:00Z",
        "window_end": "2026-12-18T12:14:00Z",
        "imbalance": 0.2,
        "proxies": {"tick_rule": 0.2},
        "uncertainty": {"low": 0.1, "high": 0.3},
        "disagreement": False,
        "volume_basis": "broker tick count",
    }
    payload.update(overrides)
    return payload


class TestStamp(unittest.TestCase):
    def test_stamp_adds_schema_and_version(self):
        record = stamp(flow_payload(), FLOW_WINDOW)
        self.assertEqual(record["schema"], FLOW_WINDOW)
        self.assertEqual(record["schema_version"], 1)
        self.assertEqual(record["instrument"], "XAUUSD")

    def test_unknown_schema_is_refused(self):
        with self.assertRaises(ValueError):
            stamp(flow_payload(), "apex.made.up/v1")

    def test_payload_must_be_a_dict(self):
        with self.assertRaises(TypeError):
            stamp([1, 2, 3], FLOW_WINDOW)

    def test_stamp_does_not_mutate_the_payload(self):
        payload = flow_payload()
        stamp(payload, FLOW_WINDOW)
        self.assertNotIn("schema", payload)


class TestValidate(unittest.TestCase):
    def test_unstamped_record_is_refused(self):
        with self.assertRaises(ValueError):
            validate(flow_payload())

    def test_missing_field_is_refused(self):
        record = stamp(flow_payload(), FLOW_WINDOW)
        del record["uncertainty"]
        with self.assertRaises(ValueError) as caught:
            validate(record)
        self.assertIn("uncertainty", str(caught.exception))

    def test_null_is_refused_unless_whitelisted(self):
        with self.assertRaises(ValueError):
            validate(stamp(flow_payload(volume_basis=None), FLOW_WINDOW))

    def test_nullable_field_may_be_null(self):
        report = {
            "symbol": "XAUUSDm",
            "bars": 0,
            "spread_bps_median": None,
            "cost_per_lot_round_trip": None,
            "baselines": {},
            "widenings": [],
            "rows": [],
        }
        self.assertEqual(validate(stamp(report, SPREAD_REPORT))["bars"], 0)


class TestPublish(unittest.TestCase):
    def setUp(self):
        self.target = ROOT / "tests" / "_tmp_records.jsonl"

    def tearDown(self):
        self.target.unlink(missing_ok=True)
        evidence = ROOT / "tests" / "_tmp_evidence.json"
        evidence.unlink(missing_ok=True)

    def test_publish_writes_one_json_per_line(self):
        publish([stamp(flow_payload(), FLOW_WINDOW) for _ in range(3)], self.target)
        lines = [json.loads(line) for line in self.target.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line["schema"] == FLOW_WINDOW for line in lines))

    def test_publish_refuses_an_unstamped_record(self):
        with self.assertRaises(ValueError):
            publish([stamp(flow_payload(), FLOW_WINDOW), flow_payload()], self.target)

    def test_publish_one_writes_a_stamped_document(self):
        target = ROOT / "tests" / "_tmp_evidence.json"
        publish_one(flow_payload(), FLOW_WINDOW, target)
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(written["schema"], FLOW_WINDOW)

    def test_manifest_counts_by_schema(self):
        counts = manifest([stamp(flow_payload(), FLOW_WINDOW), stamp(flow_payload(), FLOW_WINDOW)])
        self.assertEqual(counts["records"], 2)
        self.assertEqual(counts["by_schema"][FLOW_WINDOW], 2)


class TestRealOutputs(unittest.TestCase):
    """The files the three Layer 02 components actually wrote must satisfy the registry."""

    def test_flow_file_records_validate(self):
        path = LAYER2 / "02_order_flow" / "flow" / "XAUUSD" / "2026-12-18.jsonl"
        if not path.exists():
            self.skipTest("run _tools/run_flow.py first")
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            self.assertEqual(validate(record)["schema"], FLOW_WINDOW)

    def test_alert_file_records_validate(self):
        path = LAYER2 / "10_integrity_anomaly" / "alerts" / "2026-12-18.jsonl"
        if not path.exists():
            self.skipTest("run _tools/run_anomaly.py first")
        for line in path.read_text(encoding="utf-8").splitlines():
            self.assertEqual(validate(json.loads(line))["schema"], ANOMALY_ALERT)

    def test_evidence_files_validate(self):
        folder = LAYER2 / "10_integrity_anomaly" / "evidence" / "2026-12-18"
        if not folder.exists():
            self.skipTest("run _tools/run_anomaly.py first")
        for path in folder.glob("*.json"):
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(validate(record)["schema"], ANOMALY_EVIDENCE)

    def test_spread_report_validates(self):
        path = LAYER2 / "05_spread_state" / "spread" / "XAUUSD" / "2026-12-18.json"
        if not path.exists():
            self.skipTest("run _tools/run_spread.py first")
        record = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(validate(record)["schema"], SPREAD_REPORT)

    def test_every_layer2_output_knows_its_schema(self):
        for schema in (FLOW_WINDOW, SPREAD_REPORT, ANOMALY_ALERT, ANOMALY_EVIDENCE):
            self.assertIn(schema, SCHEMAS)


if __name__ == "__main__":
    unittest.main()
