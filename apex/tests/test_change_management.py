"""Tests for 10_governance/08_change_management.

Sab se ahem baatein:

    * schemas registered: apex.change.record/v1, apex.change.verification/v1,
      apex.change.index/v1, with the right nullable fields
    * human approval only: approved_by must be a human actor; self-approval,
      llm / agent / service actors are rejected
    * separation of duties: approved_by != requested_by
    * rollback plan required for high / live_affecting; live_affecting also
      needs compliance live_ready=true and a human governance sign-off
    * freeze window active -> blocked
    * immutable records: change and verification files are create-only; a
      differing collision is a conflict (exit 1) and nothing is written
    * verification requires an applied change; failed checks land in
      failed_verification[]
    * real captures: 2026-12-30 inputs on disk yield no_changes
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "08_change_management"))

from records import (  # noqa: E402
    CHANGE_INDEX,
    CHANGE_RECORD,
    CHANGE_VERIFICATION,
    NULLABLE_BY_SCHEMA,
    SCHEMAS,
    stamp,
    validate,
)
from change_management import (  # noqa: E402
    ChangeConflict,
    ChangeError,
    ChangeFeedError,
    approval_id_for,
    change_id_for,
    is_human_actor,
    load_sources,
    normalise_freeze,
    normalise_verification_feed_item,
    run_change_management,
    write_immutable,
)

RUN_TOOL = APEX / "_tools" / "run_change_management.py"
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


def make_apex(tmp, *, compliance=True, live_ready=False, signoff=None):
    apex = Path(tmp) / "apex"
    report_dir = apex / "10_governance" / "04_policy_compliance" / "policy" / "report"
    report_dir.mkdir(parents=True, exist_ok=True)
    if compliance:
        write_json(
            report_dir / f"{AS_OF}.json",
            {"as_of": AS_OF, "status": "paper_only", "live_ready": live_ready},
        )
    if signoff is not None:
        write_json(
            apex / "10_governance" / "10_governance_board" / "board" / "signoffs" / "so-1.json",
            signoff,
        )
    return apex


def change_doc(**overrides):
    doc = {
        "kind": "config",
        "summary": "raise max lot cap",
        "subject_ref": "config/risk_limits.json",
        "requested_by": "human:requester",
        "requested_at": "2026-12-29T10:00:00Z",
        "risk_level": "medium",
        "evidence_refs": ["09_learning_eval/02_evaluation_harness/evals/2026-12-29.json"],
        "tests": ["tests/test_change_management.py"],
        "rollback_plan": {"type": "git_revert", "ref": "abc1234"},
    }
    doc.update(overrides)
    return doc


def approval_doc(**overrides):
    doc = {
        "decision": "approve",
        "approved_by": "human:approver",
        "approved_at": "2026-12-29T12:00:00Z",
        "reason": "evidence reviewed",
    }
    doc.update(overrides)
    return doc


def change_with_approval(**overrides):
    overrides.setdefault("approval", approval_doc())
    return change_doc(**overrides)


def applied_doc(**overrides):
    overrides.setdefault("applied_at", "2026-12-30T08:00:00Z")
    overrides.setdefault("linked_version", "config/risk_limits.json@v2")
    return change_with_approval(**overrides)


def verification_doc(change_id, **overrides):
    doc = {
        "change_id": change_id,
        "verified_at": "2026-12-30T09:00:00Z",
        "verified_by": "human:verifier",
        "checks": [
            {"name": "config_loads", "passed": True, "evidence_ref": "logs/config.json", "reason": None}
        ],
    }
    doc.update(overrides)
    return doc


def run(apex, out, **kwargs):
    return run_change_management(apex, AS_OF, out_root=out, **kwargs)


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(CHANGE_RECORD, SCHEMAS)
        self.assertIn(CHANGE_VERIFICATION, SCHEMAS)
        self.assertIn(CHANGE_INDEX, SCHEMAS)
        self.assertEqual(CHANGE_RECORD, "apex.change.record/v1")
        self.assertEqual(CHANGE_VERIFICATION, "apex.change.verification/v1")
        self.assertEqual(CHANGE_INDEX, "apex.change.index/v1")

    def test_required_keys(self):
        for key in (
            "change_id",
            "kind",
            "summary",
            "subject_ref",
            "requested_by",
            "requested_at",
            "risk_level",
            "evidence_refs",
            "tests",
            "rollback_plan",
            "freeze_window",
            "approval",
            "status",
            "linked_version",
            "applied_at",
        ):
            self.assertIn(key, SCHEMAS[CHANGE_RECORD])
        for key in ("change_id", "verified_at", "checks", "status", "verified_by"):
            self.assertIn(key, SCHEMAS[CHANGE_VERIFICATION])
        for key in (
            "as_of",
            "status",
            "counts",
            "changes",
            "pending_approval",
            "failed_verification",
            "freeze",
            "spec",
            "limits",
        ):
            self.assertIn(key, SCHEMAS[CHANGE_INDEX])

    def test_nullable_fields(self):
        nullable = NULLABLE_BY_SCHEMA[CHANGE_RECORD]
        for key in ("rollback_plan", "approval", "linked_version", "applied_at"):
            self.assertIn(key, nullable)

    def test_validation_rejects_null_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc()])
            record = result["changes"][0]
            self.assertEqual(record["status"], "requested")
            with self.assertRaises(ValueError):
                validate({**record, "status": None})

    def test_stamp_sets_schema_and_version(self):
        record = stamp({"a": 1}, CHANGE_RECORD)
        self.assertEqual(record["schema"], CHANGE_RECORD)
        self.assertEqual(record["schema_version"], 1)


class PrimitiveTests(unittest.TestCase):
    def test_change_id_deterministic(self):
        first = change_id_for("config", "config/risk_limits.json", "2026-12-29T10:00:00Z")
        second = change_id_for("config", "config/risk_limits.json", "2026-12-29T10:00:00Z")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("chg-"))
        self.assertEqual(len(first), 20)

    def test_human_actor_detection(self):
        self.assertTrue(is_human_actor("human:alice"))
        self.assertTrue(is_human_actor("alice"))
        for actor in ("llm:gpt", "agent:researcher", "service:mode_gate", "auto:system", "bot", "capy"):
            self.assertFalse(is_human_actor(actor), actor)

    def test_approval_id_deterministic(self):
        a = approval_id_for("chg-1", "approve", "human:alice", "2026-12-29T12:00:00Z")
        b = approval_id_for("chg-1", "approve", "human:alice", "2026-12-29T12:00:00Z")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("apv-"))

    def test_normalise_freeze(self):
        self.assertFalse(normalise_freeze(None)["available"])
        active = normalise_freeze({"active": True, "reason": "quarter end"})
        self.assertTrue(active["available"])
        self.assertTrue(active["active"])
        self.assertEqual(active["reason"], "quarter end")
        with self.assertRaises(ChangeFeedError):
            normalise_freeze({"reason": "no bool"})

    def test_load_sources_real(self):
        sources = load_sources(APEX, AS_OF)
        self.assertEqual(len(sources["retrain_candidates"]), 1)
        self.assertEqual(sources["retrain_candidates"][0]["status"], "blocked")
        self.assertEqual(sources["retrain_promotions"], [])
        self.assertEqual(sources["library"]["library_state"], "empty")
        self.assertGreaterEqual(sources["experiments"], 33)
        self.assertEqual(sources["mode"]["mode"], "paper")
        self.assertEqual(len(sources["audit"]), 5)
        self.assertEqual(sources["registry"]["status"], "registry_empty")
        self.assertFalse(sources["compliance"]["live_ready"])
        self.assertEqual(sources["signoffs"], [])


class RequestStatusTests(unittest.TestCase):
    def test_request_without_approval_is_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "comp"
            result = run(make_apex(tmp), out, change_feed_items=[change_doc()])
            record = result["changes"][0]
            self.assertEqual(record["status"], "requested")
            self.assertIsNone(record["approval"])
            self.assertEqual(result["index"]["counts"]["requested"], 1)
            self.assertEqual(result["index"]["pending_approval"], [record["change_id"]])
            self.assertTrue((out / "changes" / f"{record['change_id']}.json").exists())

    def test_approved_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "comp"
            result = run(make_apex(tmp), out, change_feed_items=[change_doc(approval=approval_doc())])
            record = result["changes"][0]
            self.assertEqual(record["status"], "approved")
            self.assertEqual(record["approval"]["decision"], "approve")
            self.assertEqual(record["approval"]["approved_by"], "human:approver")
            self.assertEqual(record["approval"]["approval_id"], approval_id_for(
                record["change_id"], "approve", "human:approver", "2026-12-29T12:00:00Z"
            ))
            self.assertEqual(result["index"]["counts"]["approved"], 1)
            self.assertEqual(result["index"]["pending_approval"], [])

    def test_rejected_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(
                make_apex(tmp),
                Path(tmp) / "comp",
                change_feed_items=[change_doc(approval=approval_doc(decision="reject", reason="risk too high"))],
            )
            record = result["changes"][0]
            self.assertEqual(record["status"], "rejected")
            self.assertEqual(result["index"]["counts"]["rejected"], 1)
            self.assertEqual(result["index"]["pending_approval"], [])

    def test_idempotent_second_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            feed = [change_doc(approval=approval_doc())]
            first = run(apex, out, change_feed_items=feed)
            second = run(apex, out, change_feed_items=feed)
            self.assertEqual(first["written_changes"], 1)
            self.assertEqual(second["written_changes"], 0)
            self.assertEqual(second["duplicate_changes"], 0)
            self.assertEqual(len(second["changes"]), 1)

    def test_duplicate_item_in_feed_is_deduped(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc(), change_doc()])
            self.assertEqual(len(result["changes"]), 1)
            self.assertEqual(result["written_changes"], 1)

    def test_future_request_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(requested_at="2027-01-05T10:00:00Z")
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            self.assertEqual(result["changes"], [])
            self.assertEqual(result["index"]["status"], "no_changes")

    def test_provided_change_id_must_match_derived(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(change_id="chg-deadbeefdeadbeef")
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_provided_matching_change_id_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            derived = change_id_for("config", "config/risk_limits.json", "2026-12-29T10:00:00Z")
            result = run(
                make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc(change_id=derived)]
            )
            self.assertEqual(result["changes"][0]["change_id"], derived)

    def test_bad_kind_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc(kind="magic")])

    def test_bad_risk_level_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc(risk_level="extreme")])

    def test_missing_required_fields_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for field in ("summary", "subject_ref", "requested_by", "requested_at"):
                doc = change_doc()
                doc.pop(field)
                with self.assertRaises(ChangeFeedError, msg=field):
                    run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])


class ApprovalRuleTests(unittest.TestCase):
    def test_self_approval_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(approval=approval_doc(approved_by="human:requester"))
            with self.assertRaises(ChangeFeedError) as ctx:
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            self.assertIn("separation of duties", str(ctx.exception))

    def test_llm_approval_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(approval=approval_doc(approved_by="llm:gpt"))
            with self.assertRaises(ChangeFeedError) as ctx:
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            self.assertIn("human actor", str(ctx.exception))

    def test_agent_and_service_approval_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for actor in ("agent:reviewer", "service:mode_gate", "auto:bot"):
                doc = change_doc(approval=approval_doc(approved_by=actor))
                with self.assertRaises(ChangeFeedError, msg=actor):
                    run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_approval_before_request_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(approval=approval_doc(approved_at="2026-12-29T09:00:00Z"))
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_future_approval_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(approval=approval_doc(approved_at="2026-12-31T09:00:00Z"))
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_wrong_approval_id_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(approval=approval_doc(approval_id="apv-0000000000000000"))
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_separate_approval_feed_merges(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            change = change_doc()
            cid = change_id_for(change["kind"], change["subject_ref"], change["requested_at"])
            result = run(
                apex,
                Path(tmp) / "comp",
                change_feed_items=[change],
                approval_feed_items=[{"change_id": cid, **approval_doc()}],
            )
            self.assertEqual(result["changes"][0]["status"], "approved")

    def test_approval_for_unknown_change_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ChangeFeedError):
                run(
                    make_apex(tmp),
                    Path(tmp) / "comp",
                    approval_feed_items=[{"change_id": "chg-0000000000000000", **approval_doc()}],
                )

    def test_late_approval_for_persisted_change_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            change = change_doc()
            first = run(apex, out, change_feed_items=[change])
            cid = first["changes"][0]["change_id"]
            with self.assertRaises(ChangeConflict):
                run(
                    apex,
                    out,
                    approval_feed_items=[{"change_id": cid, **approval_doc()}],
                )

    def test_conflicting_content_for_same_change_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            run(apex, out, change_feed_items=[change_doc()])
            with self.assertRaises(ChangeConflict):
                run(apex, out, change_feed_items=[change_doc(summary="different summary")])


class FreezeTests(unittest.TestCase):
    def test_freeze_active_blocks_approved_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(
                make_apex(tmp),
                Path(tmp) / "comp",
                change_feed_items=[change_doc(approval=approval_doc())],
                freeze_feed={"active": True, "reason": "quarter end"},
            )
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("freeze_window_active", record["blocked_reasons"])
            self.assertEqual(record["freeze_window"], {"active": True, "reason": "quarter end"})
            self.assertEqual(result["index"]["freeze"]["status"], "active")

    def test_freeze_active_blocks_requested_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(
                make_apex(tmp),
                Path(tmp) / "comp",
                change_feed_items=[change_doc()],
                freeze_feed={"active": True, "reason": "quarter end"},
            )
            self.assertEqual(result["changes"][0]["status"], "blocked")

    def test_freeze_file_loaded_from_changes_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            write_json(out / "changes" / "freeze.json", {"active": True, "reason": "quarter end"})
            result = run(apex, out, change_feed_items=[change_doc(approval=approval_doc())])
            self.assertEqual(result["changes"][0]["status"], "blocked")
            self.assertIn("freeze_window_active", result["changes"][0]["blocked_reasons"])

    def test_freeze_clear_allows_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(
                make_apex(tmp),
                Path(tmp) / "comp",
                change_feed_items=[change_doc(approval=approval_doc())],
                freeze_feed={"active": False},
            )
            self.assertEqual(result["changes"][0]["status"], "approved")
            self.assertEqual(result["index"]["freeze"]["status"], "clear")

    def test_freeze_unavailable_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc()])
            self.assertEqual(result["index"]["freeze"]["status"], "unavailable")
            self.assertFalse(result["index"]["freeze"]["active"])
            self.assertEqual(result["changes"][0]["freeze_window"], {"active": False, "reason": None})


class RollbackTests(unittest.TestCase):
    def test_high_risk_missing_rollback_plan_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(risk_level="high", approval=approval_doc())
            doc.pop("rollback_plan")
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("rollback_plan_missing", record["blocked_reasons"])
            self.assertIsNone(record["rollback_plan"])

    def test_live_affecting_missing_rollback_plan_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(risk_level="live_affecting", approval=approval_doc())
            doc.pop("rollback_plan")
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("rollback_plan_missing", record["blocked_reasons"])

    def test_low_risk_missing_rollback_plan_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(risk_level="low", approval=approval_doc())
            doc.pop("rollback_plan")
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            self.assertEqual(result["changes"][0]["status"], "approved")
            self.assertIsNone(result["changes"][0]["rollback_plan"])

    def test_rollback_plan_ref_nullable(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(rollback_plan={"type": "manual", "ref": None})
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            self.assertEqual(result["changes"][0]["rollback_plan"], {"type": "manual", "ref": None})

    def test_invalid_rollback_plan_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ChangeFeedError):
                run(
                    make_apex(tmp),
                    Path(tmp) / "comp",
                    change_feed_items=[change_doc(rollback_plan={"ref": "x"})],
                )


class LiveAffectingTests(unittest.TestCase):
    def test_live_affecting_blocked_without_compliance_and_signoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(kind="mode", risk_level="live_affecting", approval=approval_doc())
            result = run(make_apex(tmp, compliance=False), Path(tmp) / "comp", change_feed_items=[doc])
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("compliance_not_live_ready", record["blocked_reasons"])
            self.assertIn("governance_signoff_missing", record["blocked_reasons"])

    def test_live_affecting_blocked_when_paper_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(kind="mode", risk_level="live_affecting", approval=approval_doc())
            result = run(
                make_apex(tmp, live_ready=False, signoff={"decision": "approve", "signed_by": "human:alice"}),
                Path(tmp) / "comp",
                change_feed_items=[doc],
            )
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("compliance_not_live_ready", record["blocked_reasons"])

    def test_live_affecting_blocked_without_signoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(kind="mode", risk_level="live_affecting", approval=approval_doc())
            result = run(
                make_apex(tmp, live_ready=True),
                Path(tmp) / "comp",
                change_feed_items=[doc],
            )
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("governance_signoff_missing", record["blocked_reasons"])

    def test_live_affecting_non_human_signoff_does_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(kind="mode", risk_level="live_affecting", approval=approval_doc())
            result = run(
                make_apex(tmp, live_ready=True, signoff={"decision": "approve", "signed_by": "agent:reviewer"}),
                Path(tmp) / "comp",
                change_feed_items=[doc],
            )
            self.assertEqual(result["changes"][0]["status"], "blocked")

    def test_live_affecting_approved_with_compliance_and_human_signoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(kind="mode", risk_level="live_affecting", approval=approval_doc())
            result = run(
                make_apex(tmp, live_ready=True, signoff={"decision": "approve", "signed_by": "human:alice"}),
                Path(tmp) / "comp",
                change_feed_items=[doc],
            )
            record = result["changes"][0]
            self.assertEqual(record["status"], "approved")
            self.assertEqual(record["blocked_reasons"], [])


class ApplyRollbackTests(unittest.TestCase):
    def test_applied_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[applied_doc()])
            record = result["changes"][0]
            self.assertEqual(record["status"], "applied")
            self.assertEqual(record["linked_version"], "config/risk_limits.json@v2")
            self.assertEqual(record["applied_at"], "2026-12-30T08:00:00Z")
            self.assertEqual(result["index"]["counts"]["applied"], 1)

    def test_applied_without_approval_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(applied_at="2026-12-30T08:00:00Z", linked_version="config@v2")
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("applied_without_valid_approval", record["blocked_reasons"])

    def test_applied_at_without_linked_version_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_with_approval(applied_at="2026-12-30T08:00:00Z")
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_linked_version_without_applied_at_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_with_approval(linked_version="config@v2")
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_rejected_change_with_applied_evidence_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(
                approval=approval_doc(decision="reject"),
                applied_at="2026-12-30T08:00:00Z",
                linked_version="config@v2",
            )
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_rolled_back_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = applied_doc(rolled_back_at="2026-12-30T08:30:00Z")
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            self.assertEqual(result["changes"][0]["status"], "rolled_back")
            self.assertEqual(result["index"]["counts"]["rolled_back"], 1)

    def test_rolled_back_at_without_apply_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_with_approval(rolled_back_at="2026-12-30T08:30:00Z")
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])

    def test_rolled_back_before_applied_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = applied_doc(rolled_back_at="2026-12-30T07:00:00Z")
            with self.assertRaises(ChangeFeedError):
                run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])


class EmergencyTests(unittest.TestCase):
    def test_emergency_without_approval_review_due(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc(emergency=True)])
            record = result["changes"][0]
            self.assertTrue(record["review_due"])
            self.assertEqual(record["status"], "requested")
            self.assertIn(record["change_id"], result["index"]["pending_approval"])

    def test_emergency_with_approval_not_review_due(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(emergency=True, approval=approval_doc())
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[doc])
            record = result["changes"][0]
            self.assertEqual(record["status"], "approved")
            self.assertFalse(record["review_due"])
            self.assertEqual(result["index"]["pending_approval"], [])

    def test_normal_change_not_review_due(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc()])
            self.assertFalse(result["changes"][0]["review_due"])


class VerificationTests(unittest.TestCase):
    def test_verification_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[applied_doc()])
            cid = first["changes"][0]["change_id"]
            result = run(apex, out, verification_feed_items=[verification_doc(cid)])
            self.assertEqual(result["written_verifications"], 1)
            self.assertEqual(result["verifications"][0]["status"], "pass")
            self.assertEqual(result["index"]["failed_verification"], [])
            self.assertTrue((out / "changes" / "verifications" / f"{cid}.json").exists())

    def test_verification_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[applied_doc()])
            cid = first["changes"][0]["change_id"]
            checks = [
                {"name": "config_loads", "passed": True, "evidence_ref": None, "reason": None},
                {"name": "risk_limits_active", "passed": False, "evidence_ref": None, "reason": "still paper"},
            ]
            result = run(apex, out, verification_feed_items=[verification_doc(cid, checks=checks)])
            self.assertEqual(result["verifications"][0]["status"], "fail")
            self.assertEqual(result["index"]["failed_verification"], [cid])

    def test_verification_requires_applied_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[change_doc(approval=approval_doc())])
            cid = first["changes"][0]["change_id"]
            with self.assertRaises(ChangeFeedError):
                run(apex, out, verification_feed_items=[verification_doc(cid)])

    def test_verification_same_run_as_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            doc = applied_doc()
            cid = change_id_for(doc["kind"], doc["subject_ref"], doc["requested_at"])
            result = run(
                apex,
                out,
                change_feed_items=[doc],
                verification_feed_items=[verification_doc(cid)],
            )
            self.assertEqual(result["written_changes"], 1)
            self.assertEqual(result["written_verifications"], 1)

    def test_verification_status_contradiction_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[applied_doc()])
            cid = first["changes"][0]["change_id"]
            with self.assertRaises(ChangeFeedError):
                run(apex, out, verification_feed_items=[verification_doc(cid, status="fail")])

    def test_verification_empty_checks_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[applied_doc()])
            cid = first["changes"][0]["change_id"]
            with self.assertRaises(ChangeFeedError):
                run(apex, out, verification_feed_items=[verification_doc(cid, checks=[])])

    def test_verification_before_applied_at_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[applied_doc()])
            cid = first["changes"][0]["change_id"]
            with self.assertRaises(ChangeFeedError):
                run(
                    apex,
                    out,
                    verification_feed_items=[verification_doc(cid, verified_at="2026-12-30T07:00:00Z")],
                )

    def test_verification_unknown_change_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ChangeFeedError):
                run(
                    make_apex(tmp),
                    Path(tmp) / "comp",
                    verification_feed_items=[verification_doc("chg-0000000000000000")],
                )

    def test_verification_immutable_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[applied_doc()])
            cid = first["changes"][0]["change_id"]
            run(apex, out, verification_feed_items=[verification_doc(cid)])
            changed = verification_doc(
                cid,
                checks=[{"name": "other", "passed": True, "evidence_ref": None, "reason": None}],
            )
            with self.assertRaises(ChangeConflict):
                run(apex, out, verification_feed_items=[changed])

    def test_verification_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[applied_doc()])
            cid = first["changes"][0]["change_id"]
            run(apex, out, verification_feed_items=[verification_doc(cid)])
            second = run(apex, out, verification_feed_items=[verification_doc(cid)])
            self.assertEqual(second["written_verifications"], 0)


class ImmutabilityTests(unittest.TestCase):
    def test_write_immutable_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc()])
            record = source["changes"][0]
            path = Path(tmp) / "copy.json"
            self.assertEqual(write_immutable(path, record), "written")
            self.assertEqual(write_immutable(path, record), "duplicate")
            with self.assertRaises(ChangeConflict):
                write_immutable(path, {**record, "summary": "changed"})

    def test_index_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp")
            index = result["index"]
            self.assertEqual(index["status"], "no_changes")
            self.assertEqual(
                index["counts"],
                {
                    "total": 0,
                    "requested": 0,
                    "approved": 0,
                    "rejected": 0,
                    "blocked": 0,
                    "applied": 0,
                    "rolled_back": 0,
                },
            )
            self.assertEqual(index["changes"], [])
            self.assertEqual(index["pending_approval"], [])
            self.assertEqual(index["failed_verification"], [])
            validate(index)

    def test_index_row_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(make_apex(tmp), Path(tmp) / "comp", change_feed_items=[change_doc()])
            row = result["index"]["changes"][0]
            for key in (
                "change_id",
                "kind",
                "summary",
                "subject_ref",
                "requested_by",
                "requested_at",
                "risk_level",
                "status",
                "approval_decision",
                "approved_by",
                "rollback_plan",
                "linked_version",
                "applied_at",
                "review_due",
                "blocked_reasons",
                "has_verification",
                "verification_status",
            ):
                self.assertIn(key, row)

    def test_original_change_record_kept_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp)
            out = Path(tmp) / "comp"
            first = run(apex, out, change_feed_items=[change_doc()])
            cid = first["changes"][0]["change_id"]
            path = out / "changes" / f"{cid}.json"
            before = path.read_text(encoding="utf-8")
            run(apex, out, change_feed_items=[change_doc()])
            self.assertEqual(path.read_text(encoding="utf-8"), before)


class CliTests(unittest.TestCase):
    def test_cli_no_changes(self):
        result = run_cli("--date", AS_OF, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("status no_changes", result.stdout)
        self.assertIn("freeze unavailable", result.stdout)
        self.assertIn("dry-run: nothing written", result.stdout)

    def test_cli_bad_date_exit_2(self):
        result = run_cli("--date", "not-a-date")
        self.assertEqual(result.returncode, 2)
        self.assertIn("nothing written", result.stdout)

    def test_cli_missing_feed_exit_2(self):
        result = run_cli("--date", AS_OF, "--change", "does/not/exist.json")
        self.assertEqual(result.returncode, 2)

    def test_cli_llm_approval_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = write_json(
                Path(tmp) / "feed.json",
                [change_doc(approval=approval_doc(approved_by="llm:gpt"))],
            )
            out = Path(tmp) / "comp"
            result = run_cli("--date", AS_OF, "--change", str(feed), "--out-dir", str(out))
            self.assertEqual(result.returncode, 2)
            self.assertFalse((out / "changes").exists())

    def test_cli_conflict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "comp"
            cid = change_id_for("config", "config/risk_limits.json", "2026-12-29T10:00:00Z")
            write_json(out / "changes" / f"{cid}.json", {"schema": CHANGE_RECORD, "change_id": cid, "different": True})
            feed = write_json(Path(tmp) / "feed.json", [change_doc()])
            result = run_cli("--date", AS_OF, "--change", str(feed), "--out-dir", str(out))
            self.assertEqual(result.returncode, 1)
            self.assertIn("nothing written", result.stdout)

    def test_unreadable_source_raises_change_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            apex = make_apex(tmp, compliance=False)
            report_dir = apex / "10_governance" / "04_policy_compliance" / "policy" / "report"
            report_dir.mkdir(parents=True, exist_ok=True)
            (report_dir / f"{AS_OF}.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(ChangeError):
                run_change_management(apex, AS_OF, out_root=Path(tmp) / "comp", write=False)

    def test_cli_change_and_approval_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            change = change_doc()
            cid = change_id_for(change["kind"], change["subject_ref"], change["requested_at"])
            change_file = write_json(Path(tmp) / "change.json", change)
            approval_file = write_json(Path(tmp) / "approval.json", {"change_id": cid, **approval_doc()})
            out = Path(tmp) / "comp"
            result = run_cli(
                "--date",
                AS_OF,
                "--change",
                str(change_file),
                "--approval",
                str(approval_file),
                "--out-dir",
                str(out),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("approved 1", result.stdout)
            self.assertTrue((out / "changes" / f"{cid}.json").exists())
            self.assertTrue((out / "changes" / "index.json").exists())

    def test_cli_freeze_feed_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            change_file = write_json(Path(tmp) / "change.json", change_doc(approval=approval_doc()))
            freeze_file = write_json(Path(tmp) / "freeze.json", {"active": True, "reason": "release freeze"})
            out = Path(tmp) / "comp"
            result = run_cli(
                "--date",
                AS_OF,
                "--change",
                str(change_file),
                "--freeze",
                str(freeze_file),
                "--out-dir",
                str(out),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("blocked 1", result.stdout)


class RealCaptureTests(unittest.TestCase):
    def test_real_inputs_no_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "comp"
            result = run_change_management(APEX, AS_OF, out_root=out, write=False)
            index = result["index"]
            self.assertEqual(index["status"], "no_changes")
            self.assertEqual(index["counts"]["total"], 0)
            self.assertEqual(index["freeze"]["status"], "unavailable")
            sources = {row["name"]: row for row in index["sources_checked"]}
            self.assertEqual(sources["retraining_queue"]["status"], "available")
            self.assertIn("1 candidate", sources["retraining_queue"]["detail"])
            self.assertEqual(sources["strategy_library"]["status"], "empty")
            self.assertEqual(sources["experiment_registry"]["status"], "available")
            self.assertEqual(sources["mode_gate"]["status"], "paper")
            self.assertEqual(sources["audit_ledger"]["status"], "available")
            self.assertEqual(sources["registry_index"]["status"], "registry_empty")
            self.assertEqual(sources["compliance_report"]["status"], "paper_only")
            self.assertEqual(sources["governance_signoffs"]["status"], "unavailable")
            self.assertEqual(sources["existing_changes"]["status"], "empty")

    def test_real_component_index_on_disk(self):
        index_path = APEX / "10_governance" / "08_change_management" / "changes" / "index.json"
        self.assertTrue(index_path.exists(), "run _tools/run_change_management.py --date 2026-12-30 once")
        doc = json.loads(index_path.read_text(encoding="utf-8"))
        self.assertEqual(doc["schema"], CHANGE_INDEX)
        self.assertEqual(doc["as_of"], AS_OF)
        self.assertEqual(doc["status"], "no_changes")
        self.assertEqual(doc["counts"]["total"], 0)
        self.assertEqual(doc["changes"], [])
        validate(doc)

    def test_real_approval_rules_use_actual_compliance(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = change_doc(kind="mode", risk_level="live_affecting", approval=approval_doc())
            result = run_change_management(APEX, AS_OF, out_root=Path(tmp) / "comp", write=False,
                                           change_feed_items=[doc])
            record = result["changes"][0]
            self.assertEqual(record["status"], "blocked")
            self.assertIn("compliance_not_live_ready", record["blocked_reasons"])
            self.assertIn("governance_signoff_missing", record["blocked_reasons"])


if __name__ == "__main__":
    unittest.main()
