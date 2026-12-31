"""Tests for 10_governance/05_incident_log.

Sab se ahem baatein:

    * schemas registered: apex.incident.record/v1, apex.incident.postmortem/v1,
      apex.incident.index/v1, with the right nullable fields
    * automatic detection: kill switch trip -> sev1, recon mismatch -> sev2,
      non-baseline mode change -> incident, audit error -> sev3; expected states
      (recon no_book/unavailable, null -> paper baseline, drift alerts) are not
      incidents
    * human review: postmortem reviewed_by must be a human actor
    * immutability: incident and postmortem files are create-only; a differing
      collision is a conflict (exit 1) and nothing is written
    * honest metrics: mttd/mttr/recurrence stay null without data
    * real captures: 2026-12-30 inputs on disk yield no_incidents
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "05_incident_log"))

from records import (  # noqa: E402
    INCIDENT_INDEX,
    INCIDENT_POSTMORTEM,
    INCIDENT_RECORD,
    NULLABLE_BY_SCHEMA,
    SCHEMAS,
    stamp,
    validate,
)
from incident_log import (  # noqa: E402
    IncidentConflict,
    IncidentError,
    IncidentFeedError,
    incident_id_for,
    is_human_actor,
    normalise_incident_feed_item,
    normalise_postmortem_feed_item,
    run_incident_log,
    write_immutable,
)

RUN_TOOL = APEX / "_tools" / "run_incident_log.py"
AS_OF = "2026-12-30"


def run_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL)] + list(args),
        cwd=str(cwd or APEX),
        capture_output=True,
        text=True,
    )


def write_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def audit_line(event_id, seq, event_type, ts, actor, payload, prev_hash="genesis"):
    return {
        "event_id": event_id,
        "ts": ts,
        "seq": seq,
        "type": event_type,
        "order_id": None,
        "trade_id": None,
        "actor": actor,
        "mode": "paper",
        "payload": payload,
        "prev_hash": prev_hash,
        "hash": "0" * 64,
        "schema": "apex.audit.event/v1",
        "schema_version": 1,
    }


def incident_doc(**overrides):
    doc = {
        "detected_at": "2026-12-29T10:00:00Z",
        "opened_at": "2026-12-29T10:05:00Z",
        "severity": "sev3",
        "kind": "manual",
        "status": "open",
        "source": "manual",
        "source_ref": "ops/note-1",
        "affected": {"instruments": ["EURUSD"], "layers": ["07_strategy"], "actors": []},
        "summary": "manual test incident",
        "timeline": [
            {"ts": "2026-12-29T10:00:00Z", "event": "incident_opened", "actor": "human:ops"},
        ],
    }
    doc.update(overrides)
    return doc


def postmortem_doc(incident_id, **overrides):
    doc = {
        "incident_id": incident_id,
        "root_cause": "missing feed guard",
        "contributing": ["stale config"],
        "what_worked": ["alert fired quickly"],
        "action_items": [
            {"item": "add guard", "owner": "human:ops", "due": "2027-01-15", "status": "open"}
        ],
        "reviewed_by": "human:alice",
        "reviewed_at": "2026-12-30T09:00:00Z",
    }
    doc.update(overrides)
    return doc


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(INCIDENT_RECORD, SCHEMAS)
        self.assertIn(INCIDENT_POSTMORTEM, SCHEMAS)
        self.assertIn(INCIDENT_INDEX, SCHEMAS)
        self.assertEqual(INCIDENT_RECORD, "apex.incident.record/v1")
        self.assertEqual(INCIDENT_POSTMORTEM, "apex.incident.postmortem/v1")
        self.assertEqual(INCIDENT_INDEX, "apex.incident.index/v1")

    def test_required_keys(self):
        for key in (
            "incident_id",
            "detected_at",
            "opened_at",
            "severity",
            "kind",
            "status",
            "source",
            "source_ref",
            "affected",
            "summary",
            "timeline",
            "containment",
            "resolution",
            "postmortem_required",
            "recurrence_of",
        ):
            self.assertIn(key, SCHEMAS[INCIDENT_RECORD])
        for key in (
            "incident_id",
            "root_cause",
            "contributing",
            "what_worked",
            "action_items",
            "reviewed_by",
            "reviewed_at",
        ):
            self.assertIn(key, SCHEMAS[INCIDENT_POSTMORTEM])
        for key in (
            "as_of",
            "status",
            "counts",
            "incidents",
            "mttd",
            "mttr",
            "recurrence",
            "postmortem_due",
            "runbooks",
            "spec",
            "limits",
        ):
            self.assertIn(key, SCHEMAS[INCIDENT_INDEX])

    def test_nullable_fields(self):
        self.assertEqual(
            NULLABLE_BY_SCHEMA[INCIDENT_RECORD],
            {"source_ref", "recurrence_of", "containment", "resolution"},
        )
        self.assertEqual(NULLABLE_BY_SCHEMA[INCIDENT_INDEX], {"mttd", "mttr", "recurrence"})

    def test_validate_rejects_missing_key(self):
        record = stamp({"incident_id": "inc-1"}, INCIDENT_RECORD)
        with self.assertRaises(ValueError):
            validate(record)

    def test_validate_rejects_null_non_nullable(self):
        full = {
            "incident_id": "inc-1",
            "detected_at": "2026-12-29T10:00:00Z",
            "opened_at": "2026-12-29T10:00:00Z",
            "severity": "sev3",
            "kind": "manual",
            "status": "open",
            "source": "manual",
            "source_ref": None,
            "affected": {"instruments": [], "layers": [], "actors": []},
            "summary": "test",
            "timeline": [],
            "containment": None,
            "resolution": None,
            "postmortem_required": False,
            "recurrence_of": None,
        }
        validate(stamp(full, INCIDENT_RECORD))
        broken = dict(full, summary=None)
        with self.assertRaises(ValueError):
            validate(stamp(broken, INCIDENT_RECORD))


class ActorTests(unittest.TestCase):
    def test_human_actors(self):
        self.assertTrue(is_human_actor("human:alice"))
        self.assertTrue(is_human_actor("alice"))
        self.assertFalse(is_human_actor("agent:reviewer"))
        self.assertFalse(is_human_actor("service:incident_log"))
        self.assertFalse(is_human_actor("llm:gpt"))
        self.assertFalse(is_human_actor("broker:mt5"))
        self.assertFalse(is_human_actor(""))

    def test_incident_id_deterministic(self):
        one = incident_id_for("2026-12-29T10:00:00Z", "manual", "ops/note-1")
        two = incident_id_for("2026-12-29T10:00:00Z", "manual", "ops/note-1")
        three = incident_id_for("2026-12-29T10:00:00Z", "manual", "ops/note-2")
        self.assertEqual(one, two)
        self.assertNotEqual(one, three)
        self.assertTrue(one.startswith("inc-"))
        self.assertEqual(len(one), 20)


class EmptyAndDetectionTests(unittest.TestCase):
    def test_empty_root_is_no_incidents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            result = run_incident_log(root, AS_OF, write=True, out_root=out)
            index = result["index"]
            self.assertEqual(index["status"], "no_incidents")
            self.assertEqual(index["incidents"], [])
            self.assertEqual(index["counts"]["total"], 0)
            self.assertIsNone(index["mttd"])
            self.assertIsNone(index["mttr"])
            self.assertIsNone(index["recurrence"])
            self.assertEqual(index["postmortem_due"], [])
            self.assertEqual(index["runbooks"], [])
            self.assertTrue((out / "incidents" / "index.json").exists())

    def test_kill_switch_trip_is_sev1_incident(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(
                root / "08_risk_execution/08_kill_switch/state/kill_switch.json",
                {
                    "as_of": "2026-12-29",
                    "available": True,
                    "status": "armed",
                    "armed": True,
                    "trigger": "daily_loss",
                    "actor": "service:kill_switch",
                    "armed_at": "2026-12-29T12:00:00Z",
                    "sequence": 1,
                },
            )
            write_jsonl(
                root / "08_risk_execution/10_audit/audit/2026-12.jsonl",
                [
                    audit_line(
                        "evt-ks",
                        1,
                        "kill_switch_armed",
                        "2026-12-29T12:00:00Z",
                        "service:kill_switch",
                        {"trigger": "daily_loss"},
                    )
                ],
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            incidents = result["new_incidents"]
            self.assertEqual(len(incidents), 1)
            record = incidents[0]
            self.assertEqual(record["severity"], "sev1")
            self.assertEqual(record["kind"], "kill_switch")
            self.assertTrue(record["postmortem_required"])
            self.assertEqual(record["detected_at"], "2026-12-29T12:00:00Z")
            self.assertEqual(record["affected"]["layers"], ["08_risk_execution/08_kill_switch"])
            self.assertIn("kill_switch_armed", [step["event"] for step in record["timeline"]])
            self.assertEqual(result["index"]["postmortem_due"], [record["incident_id"]])
            self.assertEqual(result["index"]["counts"]["by_severity"]["sev1"], 1)
            self.assertIsNotNone(result["index"]["mttd"])

    def test_clear_kill_switch_is_not_incident(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(
                root / "08_risk_execution/08_kill_switch/state/kill_switch.json",
                {
                    "as_of": "2026-12-29",
                    "available": True,
                    "status": "clear",
                    "armed": False,
                    "trigger": None,
                    "sequence": 0,
                },
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            self.assertEqual(result["new_incidents"], [])
            self.assertEqual(result["index"]["status"], "no_incidents")

    def test_recon_mismatch_is_sev2_and_expected_states_are_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recon_dir = root / "08_risk_execution/07_position_reconciliation/recon"
            write_json(
                recon_dir / "2026-12-28.json",
                {"as_of": "2026-12-28", "status": "mismatch", "mismatch_count": 2},
            )
            write_json(
                recon_dir / "2026-12-29.json",
                {"as_of": "2026-12-29", "status": "no_book", "mismatch_count": 0},
            )
            write_json(
                recon_dir / "2026-12-27.json",
                {"as_of": "2026-12-27", "status": "unavailable", "mismatch_count": 0},
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            incidents = result["new_incidents"]
            self.assertEqual(len(incidents), 1)
            self.assertEqual(incidents[0]["severity"], "sev2")
            self.assertEqual(incidents[0]["kind"], "recon_mismatch")
            self.assertTrue(incidents[0]["postmortem_required"])
            self.assertIn("2 mismatch", incidents[0]["summary"])

    def test_baseline_mode_change_is_not_incident(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_jsonl(
                root / "08_risk_execution/10_audit/audit/2026-12.jsonl",
                [
                    audit_line(
                        "evt-mode",
                        1,
                        "mode_change",
                        "2026-12-29T10:11:51Z",
                        "service:mode_gate",
                        {"from": None, "to": "paper", "live_allowed": False},
                    )
                ],
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            self.assertEqual(result["new_incidents"], [])

    def test_live_mode_change_is_sev2_incident(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_jsonl(
                root / "08_risk_execution/10_audit/audit/2026-12.jsonl",
                [
                    audit_line(
                        "evt-mode",
                        1,
                        "mode_change",
                        "2026-12-29T10:11:51Z",
                        "service:mode_gate",
                        {"from": "paper", "to": "micro_live"},
                    )
                ],
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            incidents = result["new_incidents"]
            self.assertEqual(len(incidents), 1)
            self.assertEqual(incidents[0]["severity"], "sev2")
            self.assertEqual(incidents[0]["kind"], "execution_anomaly")
            self.assertEqual(incidents[0]["source"], "audit_ledger")
            self.assertTrue(incidents[0]["postmortem_required"])

    def test_mode_downgrade_is_sev4(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_jsonl(
                root / "08_risk_execution/10_audit/audit/2026-12.jsonl",
                [
                    audit_line(
                        "evt-mode",
                        1,
                        "mode_change",
                        "2026-12-29T10:11:51Z",
                        "service:mode_gate",
                        {"from": "live", "to": "paper"},
                    )
                ],
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            incidents = result["new_incidents"]
            self.assertEqual(len(incidents), 1)
            self.assertEqual(incidents[0]["severity"], "sev4")
            self.assertFalse(incidents[0]["postmortem_required"])

    def test_audit_error_is_error_spike(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_jsonl(
                root / "08_risk_execution/10_audit/audit/2026-12.jsonl",
                [
                    audit_line(
                        "evt-err",
                        1,
                        "error",
                        "2026-12-29T11:00:00Z",
                        "service:order_routing",
                        {"reason": "broker timeout"},
                    )
                ],
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            incidents = result["new_incidents"]
            self.assertEqual(len(incidents), 1)
            self.assertEqual(incidents[0]["kind"], "error_spike")
            self.assertEqual(incidents[0]["severity"], "sev3")
            self.assertFalse(incidents[0]["postmortem_required"])

    def test_drift_alerts_never_auto_incidents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_jsonl(
                root / "09_learning_eval/04_drift_detection/alerts/2026-12-30.jsonl",
                [{"alert_id": "a1", "severity": "high", "level": "alert", "advisory": True}],
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            self.assertEqual(result["new_incidents"], [])
            drift_row = next(row for row in result["index"]["sources_checked"] if row["name"] == "drift_alerts")
            self.assertEqual(drift_row["status"], "advisory")

    def test_look_ahead_ignores_future_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(
                root / "08_risk_execution/08_kill_switch/state/kill_switch.json",
                {
                    "as_of": "2026-12-31",
                    "status": "armed",
                    "armed": True,
                    "trigger": "daily_loss",
                    "armed_at": "2026-12-31T01:00:00Z",
                },
            )
            write_json(
                root / "08_risk_execution/07_position_reconciliation/recon/2026-12-31.json",
                {"as_of": "2026-12-31", "status": "mismatch", "mismatch_count": 1},
            )
            result = run_incident_log(root, AS_OF, write=False, out_root=root / "out")
            self.assertEqual(result["new_incidents"], [])


class FeedValidationTests(unittest.TestCase):
    def test_valid_manual_incident(self):
        record = normalise_incident_feed_item(incident_doc(), AS_OF)
        self.assertEqual(record["schema"], INCIDENT_RECORD)
        self.assertEqual(record["incident_id"], incident_id_for("2026-12-29T10:00:00Z", "manual", "ops/note-1"))
        self.assertFalse(record["postmortem_required"])

    def test_sev1_forces_postmortem_required(self):
        record = normalise_incident_feed_item(incident_doc(severity="sev1", postmortem_required=False), AS_OF)
        self.assertTrue(record["postmortem_required"])

    def test_bad_severity_kind_status_rejected(self):
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(incident_doc(severity="sev9"), AS_OF)
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(incident_doc(kind="mystery"), AS_OF)
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(incident_doc(status="pending"), AS_OF)

    def test_closed_requires_resolution(self):
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(incident_doc(status="closed"), AS_OF)
        resolved = normalise_incident_feed_item(
            incident_doc(
                status="closed",
                resolution={"action": "restored feed", "actor": "human:ops", "at": "2026-12-29T11:00:00Z"},
            ),
            AS_OF,
        )
        self.assertEqual(resolved["status"], "closed")

    def test_contained_requires_containment(self):
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(incident_doc(status="contained"), AS_OF)

    def test_future_incident_is_skipped(self):
        record = normalise_incident_feed_item(incident_doc(detected_at="2026-12-31T00:00:00Z"), AS_OF)
        self.assertIsNone(record)

    def test_timeline_bad_or_future_entry_rejected(self):
        doc = incident_doc(timeline=[{"ts": "2026-12-31T00:00:00Z", "event": "x", "actor": "a"}])
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(doc, AS_OF)
        doc = incident_doc(timeline=[{"ts": "not-a-ts", "event": "x", "actor": "a"}])
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(doc, AS_OF)

    def test_first_signal_after_detected_rejected(self):
        doc = incident_doc(first_signal_at="2026-12-29T10:01:00Z")
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(doc, AS_OF)

    def test_unknown_recurrence_rejected(self):
        doc = incident_doc(recurrence_of="inc-doesnotexist")
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(doc, AS_OF, known_ids=set())

    def test_incident_id_mismatch_rejected(self):
        doc = incident_doc(incident_id="inc-wrong")
        with self.assertRaises(IncidentFeedError):
            normalise_incident_feed_item(doc, AS_OF)


class PostmortemTests(unittest.TestCase):
    def test_valid_postmortem(self):
        record = normalise_postmortem_feed_item(postmortem_doc("inc-1"), AS_OF)
        self.assertEqual(record["schema"], INCIDENT_POSTMORTEM)
        self.assertEqual(record["reviewed_by"], "human:alice")
        self.assertEqual(len(record["action_items"]), 1)

    def test_non_human_reviewer_rejected(self):
        for actor in ("agent:reviewer", "service:incident_log", "llm:gpt", "broker:mt5"):
            with self.assertRaises(IncidentFeedError):
                normalise_postmortem_feed_item(postmortem_doc("inc-1", reviewed_by=actor), AS_OF)

    def test_action_items_required(self):
        with self.assertRaises(IncidentFeedError):
            normalise_postmortem_feed_item(postmortem_doc("inc-1", action_items=[]), AS_OF)
        with self.assertRaises(IncidentFeedError):
            normalise_postmortem_feed_item(
                postmortem_doc("inc-1", action_items=[{"item": "x", "owner": "a", "status": "bogus"}]),
                AS_OF,
            )

    def test_future_review_skipped(self):
        record = normalise_postmortem_feed_item(
            postmortem_doc("inc-1", reviewed_at="2026-12-31T00:00:00Z"), AS_OF
        )
        self.assertIsNone(record)

    def test_postmortem_unknown_incident_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(IncidentFeedError):
                run_incident_log(
                    root,
                    AS_OF,
                    write=False,
                    out_root=root / "out",
                    postmortem_feed_items=[postmortem_doc("inc-missing")],
                )

    def test_postmortem_clears_due_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incident_feed = [incident_doc(severity="sev1")]
            first = run_incident_log(
                root, AS_OF, write=False, out_root=root / "out", incident_feed_items=incident_feed
            )
            incident_id = first["new_incidents"][0]["incident_id"]
            self.assertEqual(first["index"]["postmortem_due"], [incident_id])
            second = run_incident_log(
                root,
                AS_OF,
                write=False,
                out_root=root / "out",
                incident_feed_items=incident_feed,
                postmortem_feed_items=[postmortem_doc(incident_id)],
            )
            self.assertEqual(second["index"]["postmortem_due"], [])
            self.assertTrue(second["index"]["incidents"][0]["has_postmortem"])

    def test_reviewed_before_detected_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incident_feed = [incident_doc(severity="sev1", detected_at="2026-12-30T10:00:00Z")]
            with self.assertRaises(IncidentFeedError):
                run_incident_log(
                    root,
                    AS_OF,
                    write=False,
                    out_root=root / "out",
                    incident_feed_items=incident_feed,
                    postmortem_feed_items=[
                        postmortem_doc("inc-x", reviewed_at="2026-12-29T10:00:00Z")
                    ],
                )


class MetricsTests(unittest.TestCase):
    def test_mttd_mttr_and_recurrence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            feed = [
                incident_doc(
                    detected_at="2026-12-10T10:00:00Z",
                    opened_at="2026-12-10T10:00:00Z",
                    first_signal_at="2026-12-10T09:50:00Z",
                    source_ref="r1",
                    severity="sev2",
                    status="resolved",
                    resolution={"action": "fixed", "actor": "human:ops", "at": "2026-12-10T11:00:00Z"},
                ),
                incident_doc(
                    detected_at="2026-12-20T10:00:00Z",
                    opened_at="2026-12-20T10:00:00Z",
                    first_signal_at="2026-12-20T09:40:00Z",
                    source_ref="r2",
                    severity="sev2",
                    status="resolved",
                    resolution={"action": "fixed", "actor": "human:ops", "at": "2026-12-20T11:30:00Z"},
                ),
            ]
            result = run_incident_log(
                root, AS_OF, write=False, out_root=root / "out", incident_feed_items=feed
            )
            index = result["index"]
            self.assertEqual(index["mttd"]["samples"], 2)
            self.assertEqual(index["mttd"]["mean_seconds"], 900.0)
            self.assertEqual(index["mttr"]["samples"], 2)
            self.assertEqual(index["mttr"]["mean_seconds"], 4500.0)
            self.assertEqual(index["recurrence"]["count"], 1)
            self.assertEqual(index["recurrence"]["links"][0]["recurrence_of"], result["new_incidents"][0]["incident_id"])
            self.assertEqual(result["new_incidents"][1]["recurrence_of"], result["new_incidents"][0]["incident_id"])

    def test_recurrence_outside_window_is_not_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            feed = [
                incident_doc(detected_at="2026-11-01T10:00:00Z", opened_at="2026-11-01T10:00:00Z", source_ref="a"),
                incident_doc(detected_at="2026-12-29T10:00:00Z", opened_at="2026-12-29T10:00:00Z", source_ref="b"),
            ]
            result = run_incident_log(
                root, AS_OF, write=False, out_root=root / "out", incident_feed_items=feed
            )
            self.assertEqual(result["index"]["recurrence"]["count"], 0)

    def test_metrics_null_without_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_incident_log(
                root,
                AS_OF,
                write=False,
                out_root=root / "out",
                incident_feed_items=[incident_doc()],
            )
            index = result["index"]
            self.assertIsNone(index["mttd"])
            self.assertIsNone(index["mttr"])
            self.assertEqual(index["recurrence"]["count"], 0)

    def test_counts_by_severity_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            feed = [
                incident_doc(severity="sev1", source_ref="a"),
                incident_doc(severity="sev1", source_ref="b"),
                incident_doc(severity="sev3", source_ref="c"),
            ]
            result = run_incident_log(
                root, AS_OF, write=False, out_root=root / "out", incident_feed_items=feed
            )
            counts = result["index"]["counts"]
            self.assertEqual(counts["total"], 3)
            self.assertEqual(counts["by_severity"]["sev1"], 2)
            self.assertEqual(counts["by_severity"]["sev3"], 1)
            self.assertEqual(counts["by_status"]["open"], 3)


class WriteAndImmutabilityTests(unittest.TestCase):
    def test_write_then_duplicate_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            feed = [incident_doc(severity="sev1")]
            first = run_incident_log(root, AS_OF, write=True, out_root=out, incident_feed_items=feed)
            self.assertEqual(first["written_incidents"], 1)
            record_path = out / "incidents" / f"{first['new_incidents'][0]['incident_id']}.json"
            self.assertTrue(record_path.exists())
            before = record_path.read_bytes()
            second = run_incident_log(root, AS_OF, write=True, out_root=out, incident_feed_items=feed)
            self.assertEqual(second["written_incidents"], 0)
            self.assertEqual(record_path.read_bytes(), before)
            self.assertTrue((out / "incidents" / "index.json").exists())

    def test_conflicting_incident_exit_conflict_and_no_partial_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            first_feed = [incident_doc(severity="sev2")]
            first = run_incident_log(root, AS_OF, write=True, out_root=out, incident_feed_items=first_feed)
            original = first["new_incidents"][0]
            conflict_doc = incident_doc(severity="sev2", summary="changed summary")
            new_doc = incident_doc(severity="sev3", source_ref="brand-new", summary="new incident")
            with self.assertRaises(IncidentConflict):
                run_incident_log(
                    root, AS_OF, write=True, out_root=out, incident_feed_items=[conflict_doc, new_doc]
                )
            new_id = incident_id_for(new_doc["detected_at"], new_doc["kind"], new_doc["source_ref"])
            self.assertFalse((out / "incidents" / f"{new_id}.json").exists())
            existing = json.loads((out / "incidents" / f"{original['incident_id']}.json").read_text())
            self.assertEqual(existing["summary"], original["summary"])

    def test_postmortem_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            feed = [incident_doc(severity="sev1")]
            result = run_incident_log(root, AS_OF, write=True, out_root=out, incident_feed_items=feed)
            incident_id = result["new_incidents"][0]["incident_id"]
            run_incident_log(
                root,
                AS_OF,
                write=True,
                out_root=out,
                incident_feed_items=feed,
                postmortem_feed_items=[postmortem_doc(incident_id)],
            )
            with self.assertRaises(IncidentConflict):
                run_incident_log(
                    root,
                    AS_OF,
                    write=True,
                    out_root=out,
                    incident_feed_items=feed,
                    postmortem_feed_items=[
                        postmortem_doc(incident_id, root_cause="different cause")
                    ],
                )

    def test_write_immutable_duplicate_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = normalise_incident_feed_item(incident_doc(), AS_OF)
            path = Path(tmp) / "inc.json"
            self.assertEqual(write_immutable(path, record), "written")
            self.assertEqual(write_immutable(path, dict(record)), "duplicate")
            changed = dict(record, summary="other")
            with self.assertRaises(IncidentConflict):
                write_immutable(path, changed)

    def test_runbooks_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            (out / "runbooks").mkdir(parents=True)
            (out / "runbooks" / "feed-outage.md").write_text("# runbook", encoding="utf-8")
            result = run_incident_log(root, AS_OF, write=False, out_root=out)
            self.assertEqual(result["index"]["runbooks"], ["feed-outage.md"])


class CliTests(unittest.TestCase):
    def test_dry_run_exit_0(self):
        proc = run_cli("--date", AS_OF, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("status no_incidents", proc.stdout)
        self.assertIn("dry-run: nothing written", proc.stdout)

    def test_bad_feed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            proc = run_cli("--date", AS_OF, "--incident", str(bad), "--out-dir", tmp)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("nothing written", proc.stdout)

    def test_invalid_incident_feed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "feed.json"
            write_json(feed, [incident_doc(severity="sev9")])
            proc = run_cli("--date", AS_OF, "--incident", str(feed), "--out-dir", tmp)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_bad_date_exit_2(self):
        proc = run_cli("--date", "not-a-date", "--dry-run")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_conflict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = Path(tmp) / "feed.json"
            write_json(feed, [incident_doc(severity="sev2")])
            first = run_cli("--date", AS_OF, "--incident", str(feed), "--out-dir", str(out))
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            write_json(feed, [incident_doc(severity="sev2", summary="mutated")])
            second = run_cli("--date", AS_OF, "--incident", str(feed), "--out-dir", str(out))
            self.assertEqual(second.returncode, 1, second.stdout + second.stderr)
            self.assertIn("nothing written", second.stdout)


class RealCaptureTests(unittest.TestCase):
    def test_real_inputs_2026_12_30_are_no_incidents(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_incident_log(APEX, AS_OF, write=False, out_root=Path(tmp))
            index = result["index"]
            self.assertEqual(index["status"], "no_incidents")
            self.assertEqual(index["counts"]["total"], 0)
            self.assertEqual(index["incidents"], [])
            self.assertIsNone(index["mttd"])
            self.assertIsNone(index["mttr"])
            self.assertIsNone(index["recurrence"])
            self.assertEqual(index["postmortem_due"], [])
            self.assertEqual(index["runbooks"], [])
            rows = {row["name"]: row for row in index["sources_checked"]}
            self.assertEqual(rows["kill_switch"]["status"], "clear")
            self.assertEqual(rows["mode_gate"]["status"], "paper")
            self.assertEqual(rows["audit_ledger"]["detail"], "5 event(s) <= as_of")
            self.assertEqual(rows["drift_alerts"]["status"], "advisory")

    def test_real_cli_dry_run(self):
        proc = run_cli("--date", AS_OF, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("status no_incidents", proc.stdout)
        self.assertIn("audit_ledger available", proc.stdout)


if __name__ == "__main__":
    unittest.main()
