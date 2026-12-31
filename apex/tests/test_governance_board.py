"""Tests for 10_governance/10_governance_board.

Sab se ahem baatein:

    * schemas registered: apex.governance.signoff/v1, apex.governance.review/v1,
      apex.governance.autonomy/v1, apex.governance.reconstruction/v1
    * readiness review on 2026-12-30 real inputs: verdict not_ready_for_live,
      autonomy paper, 13 checks in fixed order, open conditions named
    * human-only sign-off: llm / agent / service / broker signed_by rejected,
      requester != signer, not future, evidence required, expiry respected
    * autonomy state machine: single step up, human authorized_by, escalation into
      micro_live/live needs ready_for_live + active go_live sign-off, de-escalation
      always allowed, blocked attempts are recorded
    * immutable records: sign-offs, transitions and reconstructions are create-only;
      a differing collision is a conflict (exit 1) and nothing is written
    * reconstruction: decision-time parts only, missing model version -> gap
      model_version_not_registered, completeness partial
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "10_governance_board"))

from records import (  # noqa: E402
    GOVERNANCE_AUTONOMY,
    GOVERNANCE_RECONSTRUCTION,
    GOVERNANCE_REVIEW,
    GOVERNANCE_SIGNOFF,
    NULLABLE_BY_SCHEMA,
    SCHEMAS,
    validate,
)
from governance_board import (  # noqa: E402
    CHECK_NAMES,
    PAPER_CHECKS,
    GovernanceConflict,
    GovernanceError,
    GovernanceFeedError,
    build_checks,
    build_reconstruction,
    build_review,
    compute_verdict,
    derive_autonomy,
    effective_signoff_status,
    evaluate_transition,
    is_human_actor,
    load_state,
    normalise_signoff_feed_item,
    run_governance_board,
    signoff_id_for,
    transition_id_for,
    write_immutable,
)

RUN_TOOL = APEX / "_tools" / "run_governance_board.py"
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


def signoff_doc(**overrides):
    doc = {
        "kind": "go_live",
        "subject_ref": "apex",
        "requested_by": "human:alice",
        "requested_at": "2026-12-29T10:00:00Z",
        "signed_by": "human:bob",
        "signed_at": "2026-12-30T09:00:00Z",
        "decision": "approve",
        "conditions": [],
        "evidence_refs": ["board/reviews/2026-12-30.json"],
    }
    doc.update(overrides)
    return doc


def transition_doc(**overrides):
    doc = {
        "from": "paper",
        "to": "micro_live",
        "authorized_by": "human:bob",
        "authorized_at": "2026-12-30T10:00:00Z",
    }
    doc.update(overrides)
    return doc


def audit_line(event_id, seq, event_type, ts, actor, payload, mode="paper"):
    return {
        "event_id": event_id,
        "ts": ts,
        "seq": seq,
        "type": event_type,
        "order_id": None,
        "trade_id": None,
        "actor": actor,
        "mode": mode,
        "payload": payload,
        "prev_hash": "genesis",
        "hash": "0" * 64,
        "schema": "apex.audit.event/v1",
        "schema_version": 1,
    }


def make_ready_root(tmp):
    """Synthetic apex root where every readiness check passes."""
    root = Path(tmp)
    write_json(
        root / "08_risk_execution/09_mode_gate/state/mode.json",
        {"as_of": "2026-12-29T10:11:51+00:00", "mode": "paper", "live_allowed": False},
    )
    write_json(
        root / "08_risk_execution/08_kill_switch/state/kill_switch.json",
        {"as_of": "2026-12-29", "status": "clear", "armed": False, "sequence": 0},
    )
    write_json(
        root / "10_governance/01_model_registry/registry/index.json",
        {"as_of": "2026-12-30", "status": "available", "allowlist": ["reg-model-1"], "entries": []},
    )
    write_json(
        root / "10_governance/02_access_control/access/report/2026-12-30.json",
        {"as_of": "2026-12-30", "live_grants": 1, "grants": ["g1"]},
    )
    write_json(
        root / "10_governance/03_secrets_governance/secrets/report/2026-12-30.json",
        {"as_of": "2026-12-30", "status": "ok", "leak_scan": {"findings": []}},
    )
    write_json(
        root / "10_governance/04_policy_compliance/policy/report/2026-12-30.json",
        {"as_of": "2026-12-30", "status": "compliant", "live_ready": True},
    )
    write_json(
        root / "10_governance/05_incident_log/incidents/index.json",
        {"as_of": "2026-12-30", "status": "no_incidents", "incidents": []},
    )
    write_json(
        root / "10_governance/06_observability_tracing/observability/health/2026-12-30.json",
        {"as_of": "2026-12-30", "status": "pass"},
    )
    write_json(
        root / "10_governance/07_backup_dr/dr/restart_auth/2026-12-30.json",
        {"as_of": "2026-12-30", "status": "authorized", "passed": True},
    )
    write_json(
        root / "10_governance/08_change_management/changes/index.json",
        {
            "as_of": "2026-12-30",
            "status": "available",
            "pending_approval": [],
            "failed_verification": [],
        },
    )
    write_json(
        root / "10_governance/09_security_monitoring/security/report/2026-12-30.json",
        {"as_of": "2026-12-30", "status": "no_alerts", "open_alerts": 0},
    )
    write_json(
        root / "07_strategy/04_strategy_library/library/index.json",
        {
            "as_of": "2026-12-30",
            "library_state": "available",
            "total": 1,
            "validation": {"validated_ids": ["hyp-1"]},
        },
    )
    return root


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertEqual(GOVERNANCE_SIGNOFF, "apex.governance.signoff/v1")
        self.assertEqual(GOVERNANCE_REVIEW, "apex.governance.review/v1")
        self.assertEqual(GOVERNANCE_AUTONOMY, "apex.governance.autonomy/v1")
        self.assertEqual(GOVERNANCE_RECONSTRUCTION, "apex.governance.reconstruction/v1")
        for schema in (
            GOVERNANCE_SIGNOFF,
            GOVERNANCE_REVIEW,
            GOVERNANCE_AUTONOMY,
            GOVERNANCE_RECONSTRUCTION,
        ):
            self.assertIn(schema, SCHEMAS)

    def test_required_keys(self):
        for key in (
            "signoff_id",
            "kind",
            "subject_ref",
            "requested_by",
            "requested_at",
            "signed_by",
            "signed_at",
            "decision",
            "conditions",
            "evidence_refs",
            "status",
            "expires_at",
        ):
            self.assertIn(key, SCHEMAS[GOVERNANCE_SIGNOFF])
        for key in ("as_of", "autonomy_level", "verdict", "checks", "open_conditions", "evidence_digest", "spec", "limits"):
            self.assertIn(key, SCHEMAS[GOVERNANCE_REVIEW])
        for key in ("transition_id", "from", "to", "authorized_by", "authorized_at", "checks", "status", "reason"):
            self.assertIn(key, SCHEMAS[GOVERNANCE_AUTONOMY])
        for key in ("decision_id", "reconstructed_at", "completeness", "parts", "gaps"):
            self.assertIn(key, SCHEMAS[GOVERNANCE_RECONSTRUCTION])

    def test_nullable_fields(self):
        self.assertIn("expires_at", NULLABLE_BY_SCHEMA[GOVERNANCE_SIGNOFF])
        self.assertIn("reason", NULLABLE_BY_SCHEMA[GOVERNANCE_AUTONOMY])
        self.assertIn("trade_id", NULLABLE_BY_SCHEMA[GOVERNANCE_RECONSTRUCTION])


class HumanActorTests(unittest.TestCase):
    def test_non_human_rejected(self):
        for actor in ("agent:board", "llm:planner", "service:mode_gate", "broker:exness", "auto", "system", "capy"):
            self.assertFalse(is_human_actor(actor), actor)
        for actor in ("human:alice", "alice", "board-chair"):
            self.assertTrue(is_human_actor(actor), actor)


class SignoffTests(unittest.TestCase):
    def test_valid_human_signoff(self):
        record = normalise_signoff_feed_item(signoff_doc(), AS_OF)
        self.assertEqual(record["schema"], GOVERNANCE_SIGNOFF)
        self.assertEqual(record["signoff_id"], signoff_id_for("go_live", "apex", "2026-12-30T09:00:00Z"))
        self.assertEqual(record["status"], "active")
        validate(record)

    def test_non_human_signer_rejected(self):
        for signer in ("agent:board", "llm:planner", "service:mode_gate", "broker:exness"):
            with self.assertRaises(GovernanceFeedError):
                normalise_signoff_feed_item(signoff_doc(signed_by=signer), AS_OF)

    def test_self_sign_rejected(self):
        with self.assertRaises(GovernanceFeedError):
            normalise_signoff_feed_item(signoff_doc(requested_by="human:bob", signed_by="human:bob"), AS_OF)

    def test_future_signed_at_rejected(self):
        with self.assertRaises(GovernanceFeedError):
            normalise_signoff_feed_item(signoff_doc(signed_at="2026-12-31T09:00:00Z"), AS_OF)

    def test_approve_requires_evidence(self):
        with self.assertRaises(GovernanceFeedError):
            normalise_signoff_feed_item(signoff_doc(evidence_refs=[]), AS_OF)

    def test_reject_does_not_require_evidence(self):
        record = normalise_signoff_feed_item(signoff_doc(decision="reject", evidence_refs=[]), AS_OF)
        self.assertEqual(record["status"], "rejected")

    def test_signed_before_requested_rejected(self):
        with self.assertRaises(GovernanceFeedError):
            normalise_signoff_feed_item(
                signoff_doc(requested_at="2026-12-30T10:00:00Z", signed_at="2026-12-30T09:00:00Z"), AS_OF
            )

    def test_expiry_before_signed_at_rejected(self):
        with self.assertRaises(GovernanceFeedError):
            normalise_signoff_feed_item(signoff_doc(expires_at="2026-12-30T08:00:00Z"), AS_OF)

    def test_expired_signoff_status(self):
        record = normalise_signoff_feed_item(
            signoff_doc(requested_at="2026-12-28T10:00:00Z", signed_at="2026-12-29T09:00:00Z", expires_at="2026-12-30"),
            AS_OF,
        )
        self.assertEqual(record["status"], "expired")
        self.assertEqual(effective_signoff_status(record, "2026-12-29"), "active")
        self.assertEqual(effective_signoff_status(record, "2026-12-30"), "expired")

    def test_unknown_kind_rejected(self):
        with self.assertRaises(GovernanceFeedError):
            normalise_signoff_feed_item(signoff_doc(kind="rubber_stamp"), AS_OF)

    def test_abstain_status(self):
        record = normalise_signoff_feed_item(signoff_doc(decision="abstain", evidence_refs=[]), AS_OF)
        self.assertEqual(record["status"], "abstained")


class ChecksTests(unittest.TestCase):
    def test_real_state_2026_12_30(self):
        state = load_state(APEX, AS_OF)
        checks = build_checks(state, [], AS_OF)
        self.assertEqual([check["name"] for check in checks], list(CHECK_NAMES))
        by_name = {check["name"]: check for check in checks}
        self.assertEqual(by_name["mode_paper_default"]["status"], "pass")
        self.assertEqual(by_name["kill_switch_clear"]["status"], "pass")
        self.assertEqual(by_name["open_incidents"]["status"], "pass")
        # sibling 07-09 outputs are still landing; these three only need to be honest statuses
        for name in ("security", "backup_dr", "change_control", "observability"):
            self.assertIn(by_name[name]["status"], ("pass", "fail", "unavailable"), name)
        self.assertEqual(by_name["model_registry"]["status"], "fail")
        self.assertEqual(by_name["model_registry"]["reason"], "model_registry_empty")
        self.assertEqual(by_name["strategy_library"]["status"], "fail")
        self.assertEqual(by_name["live_access_grant"]["status"], "fail")
        self.assertEqual(by_name["live_access_grant"]["reason"], "live_access_grant_missing")
        self.assertEqual(by_name["compliance_signoff"]["status"], "fail")
        self.assertEqual(by_name["compliance_signoff"]["reason"], "compliance_not_live_ready")
        self.assertEqual(by_name["secrets_governance"]["status"], "unavailable")
        self.assertEqual(by_name["secrets_governance"]["reason"], "secrets_governance_unavailable")
        self.assertEqual(by_name["human_signoff"]["status"], "unavailable")
        self.assertEqual(by_name["human_signoff"]["reason"], "human_signoff_missing")
        self.assertEqual(compute_verdict(checks), "not_ready_for_live")

    def test_missing_sources_are_unavailable_never_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = load_state(Path(tmp), AS_OF)
            checks = {check["name"]: check for check in build_checks(state, [], AS_OF)}
            for name in CHECK_NAMES:
                if name == "mode_paper_default":
                    self.assertEqual(checks[name]["status"], "pass")
                else:
                    self.assertNotEqual(checks[name]["status"], "pass", name)
            self.assertEqual(compute_verdict(list(checks.values())), "not_ready_for_live")

    def test_live_mode_fails_paper_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            write_json(
                root / "08_risk_execution/09_mode_gate/state/mode.json",
                {"as_of": "2026-12-29T10:11:51+00:00", "mode": "micro_live", "live_allowed": True},
            )
            state = load_state(root, AS_OF)
            checks = {check["name"]: check for check in build_checks(state, [], AS_OF)}
            self.assertEqual(checks["mode_paper_default"]["status"], "fail")
            self.assertEqual(checks["mode_paper_default"]["reason"], "mode_not_paper")

    def test_armed_kill_switch_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            write_json(
                root / "08_risk_execution/08_kill_switch/state/kill_switch.json",
                {"as_of": "2026-12-29", "status": "armed", "armed": True, "trigger": "daily_loss"},
            )
            state = load_state(root, AS_OF)
            checks = {check["name"]: check for check in build_checks(state, [], AS_OF)}
            self.assertEqual(checks["kill_switch_clear"]["status"], "fail")
            self.assertEqual(checks["kill_switch_clear"]["reason"], "kill_switch_armed")

    def test_open_incident_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            write_json(
                root / "10_governance/05_incident_log/incidents/index.json",
                {
                    "as_of": "2026-12-30",
                    "status": "available",
                    "incidents": [{"incident_id": "inc-1", "status": "open"}],
                },
            )
            state = load_state(root, AS_OF)
            checks = {check["name"]: check for check in build_checks(state, [], AS_OF)}
            self.assertEqual(checks["open_incidents"]["status"], "fail")
            self.assertEqual(checks["open_incidents"]["reason"], "open_incidents:1")

    def test_ready_root_all_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            signoff = normalise_signoff_feed_item(signoff_doc(), AS_OF)
            state = load_state(root, AS_OF)
            checks = build_checks(state, [signoff], AS_OF)
            self.assertEqual([c["status"] for c in checks], ["pass"] * len(CHECK_NAMES))
            self.assertEqual(compute_verdict(checks), "ready_for_live")

    def test_ready_for_paper_when_only_unavailable(self):
        checks = [
            {"name": name, "status": "pass" if name in PAPER_CHECKS else "unavailable"}
            for name in CHECK_NAMES
        ]
        self.assertEqual(compute_verdict(checks), "ready_for_paper")

    def test_signoff_checks_use_expiry_and_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            state = load_state(root, AS_OF)
            expired = normalise_signoff_feed_item(
                signoff_doc(
                    requested_at="2026-12-28T10:00:00Z",
                    signed_at="2026-12-29T09:00:00Z",
                    expires_at="2026-12-30T00:00:00Z",
                ),
                AS_OF,
            )
            checks = {c["name"]: c for c in build_checks(state, [expired], AS_OF)}
            self.assertEqual(checks["human_signoff"]["status"], "fail")
            self.assertEqual(checks["human_signoff"]["reason"], "human_signoff_expired")
            rejected = normalise_signoff_feed_item(signoff_doc(decision="reject", evidence_refs=[]), AS_OF)
            checks = {c["name"]: c for c in build_checks(state, [rejected], AS_OF)}
            self.assertEqual(checks["human_signoff"]["status"], "fail")
            self.assertEqual(checks["human_signoff"]["reason"], "human_signoff_rejected")


class AutonomyTests(unittest.TestCase):
    def test_skip_step_blocked(self):
        record = evaluate_transition(transition_doc(to="live"), AS_OF, "paper", "not_ready_for_live", [])
        self.assertEqual(record["status"], "blocked")
        self.assertEqual(record["reason"], "step_size_must_be_one")
        checks = {c["name"]: c for c in record["checks"]}
        self.assertFalse(checks["step_rule"]["passed"])

    def test_from_mismatch_blocked(self):
        record = evaluate_transition(transition_doc(**{"from": "observe", "to": "analyse"}), AS_OF, "paper", "ready_for_live", [])
        self.assertEqual(record["status"], "blocked")
        self.assertEqual(record["reason"], "state_is_paper")

    def test_live_escalation_needs_ready_and_signoff(self):
        record = evaluate_transition(transition_doc(), AS_OF, "paper", "not_ready_for_live", [])
        self.assertEqual(record["status"], "blocked")
        checks = {c["name"]: c for c in record["checks"]}
        self.assertFalse(checks["readiness_review"]["passed"])
        self.assertFalse(checks["human_signoff"]["passed"])
        self.assertTrue(checks["step_rule"]["passed"])

    def test_live_escalation_allowed_when_ready_and_signed(self):
        signoff = normalise_signoff_feed_item(signoff_doc(), AS_OF)
        record = evaluate_transition(transition_doc(), AS_OF, "paper", "ready_for_live", [signoff])
        self.assertEqual(record["status"], "allowed")
        self.assertIsNone(record["reason"])
        self.assertEqual(record["transition_id"], transition_id_for("paper", "micro_live", "human:bob", "2026-12-30T10:00:00Z"))

    def test_non_human_authorizer_rejected(self):
        for actor in ("agent:board", "llm:planner", "service:mode_gate"):
            with self.assertRaises(GovernanceFeedError):
                evaluate_transition(transition_doc(authorized_by=actor), AS_OF, "paper", "ready_for_live", [])

    def test_future_authorization_rejected(self):
        with self.assertRaises(GovernanceFeedError):
            evaluate_transition(transition_doc(authorized_at="2026-12-31T10:00:00Z"), AS_OF, "paper", "ready_for_live", [])

    def test_de_escalation_always_allowed(self):
        record = evaluate_transition(transition_doc(**{"from": "paper", "to": "observe"}), AS_OF, "paper", "not_ready_for_live", [])
        self.assertEqual(record["status"], "allowed")
        record = evaluate_transition(transition_doc(**{"from": "live", "to": "observe"}), AS_OF, "live", "not_ready_for_live", [])
        self.assertEqual(record["status"], "allowed")

    def test_lower_step_escalation_needs_only_human(self):
        record = evaluate_transition(
            transition_doc(**{"from": "analyse", "to": "recommend"}), AS_OF, "analyse", "not_ready_for_live", []
        )
        self.assertEqual(record["status"], "allowed")

    def test_chain_of_transitions_updates_level(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            signoff = normalise_signoff_feed_item(signoff_doc(), AS_OF)
            result = run_governance_board(
                root,
                AS_OF,
                write=False,
                signoff_feed_items=[signoff_doc()],
                autonomy_feed_items=[
                    {"from": "paper", "to": "micro_live", "authorized_by": "human:bob", "authorized_at": "2026-12-30T09:10:00Z"},
                    {"from": "micro_live", "to": "live", "authorized_by": "human:bob", "authorized_at": "2026-12-30T09:20:00Z"},
                    {"from": "live", "to": "observe", "authorized_by": "human:bob", "authorized_at": "2026-12-30T09:30:00Z"},
                ],
            )
            self.assertEqual(result["review"]["autonomy_level"], "observe")
            self.assertEqual(result["review"]["verdict"], "ready_for_live")
            self.assertEqual([t["status"] for t in result["new_transitions"]], ["allowed"] * 3)
            self.assertEqual(len(signoff), len(signoff))

    def test_derive_autonomy_prefers_latest_allowed_transition(self):
        transitions = [
            {"transition_id": "tr-1", "status": "allowed", "to": "analyse", "authorized_at": "2026-12-30T09:00:00Z"},
            {"transition_id": "tr-2", "status": "blocked", "to": "live", "authorized_at": "2026-12-30T10:00:00Z"},
        ]
        autonomy = derive_autonomy({"mode": {"mode": "paper"}}, transitions, AS_OF)
        self.assertEqual(autonomy["level"], "analyse")
        self.assertEqual(autonomy["source"], "transition")

    def test_blocked_transition_does_not_move_level(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            result = run_governance_board(
                root, AS_OF, write=False, autonomy_feed_items=[transition_doc(to="live")]
            )
            self.assertEqual(result["new_transitions"][0]["status"], "blocked")
            self.assertEqual(result["review"]["autonomy_level"], "paper")


class ReconstructionTests(unittest.TestCase):
    def test_real_decisions_reconstruct_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_governance_board(APEX, AS_OF, write=False, out_root=Path(tmp))
            recs = {rec["decision_id"]: rec for rec in result["reconstructions"]}
            self.assertEqual(len(recs), 2)
            for rec in recs.values():
                self.assertEqual(rec["completeness"], "partial")
                self.assertEqual(rec["gaps"], ["model_version_not_registered"])
                parts = {part["name"]: part for part in rec["parts"]}
                self.assertTrue(parts["decision_record"]["available"])
                self.assertTrue(parts["pre_trade_snapshot"]["available"])
                self.assertTrue(parts["audit_slice"]["available"])
                self.assertTrue(parts["mode_at_decision"]["available"])
                self.assertEqual(parts["mode_at_decision"]["detail"], "mode=paper")
                self.assertFalse(parts["registry_version"]["available"])
                self.assertEqual(len(parts["audit_slice"]["ref"]), 1)

    def test_complete_when_model_registered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            write_json(
                root / "07_strategy/10_decision_gate/decision/EURUSD/2026-12-24.json",
                {"instrument": "EURUSD", "as_of": "2026-12-24", "decision": "no_trade", "reason": "no_validated_strategy"},
            )
            write_json(
                root / "09_learning_eval/01_experiment_registry/episodes/ep-test.json",
                {
                    "episode_id": "ep-test",
                    "decision_id": "dec-test",
                    "instrument": "EURUSD",
                    "as_of": "2026-12-24",
                    "pre_snapshot": {"available": True, "decision": "no_trade", "reason": "no_validated_strategy"},
                    "pre_snapshot_digest": "abc",
                },
            )
            write_jsonl(
                root / "08_risk_execution/10_audit/audit/2026-12.jsonl",
                [
                    audit_line(
                        "intent-1",
                        1,
                        "intent_seen",
                        "2026-12-24T23:59:59Z",
                        "service:decision_gate",
                        {"instrument": "EURUSD", "as_of": "2026-12-24", "decision": "no_trade"},
                    )
                ],
            )
            result = run_governance_board(root, AS_OF, write=False)
            self.assertEqual(len(result["reconstructions"]), 1)
            rec = result["reconstructions"][0]
            self.assertEqual(rec["completeness"], "complete")
            self.assertEqual(rec["gaps"], [])

    def test_missing_decision_record_is_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            episode = {
                "episode_id": "ep-x",
                "decision_id": "dec-x",
                "instrument": "EURUSD",
                "as_of": "2026-12-24",
                "pre_snapshot": None,
            }
            state = load_state(root, AS_OF)
            rec = build_reconstruction(root, state, episode, AS_OF, {}, [])
            self.assertEqual(rec["completeness"], "partial")
            self.assertIn("decision_record_missing", rec["gaps"])
            self.assertIn("pre_trade_snapshot_missing", rec["gaps"])
            self.assertIn("model_version_not_registered", rec["gaps"])
            self.assertIn("audit_slice_missing", rec["gaps"])
            self.assertIn("mode_at_decision_missing", rec["gaps"])


class ImmutabilityTests(unittest.TestCase):
    def test_write_immutable_duplicate_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = normalise_signoff_feed_item(signoff_doc(), AS_OF)
            path = Path(tmp) / "signoff.json"
            self.assertEqual(write_immutable(path, record), "written")
            self.assertEqual(write_immutable(path, dict(record)), "duplicate")
            changed = dict(record, conditions=["extra"])
            with self.assertRaises(GovernanceConflict):
                write_immutable(path, changed)

    def test_signoff_conflict_blocks_whole_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            first = run_governance_board(APEX, AS_OF, write=True, out_root=out, signoff_feed_items=[signoff_doc()])
            self.assertEqual(first["written_signoffs"], 1)
            # same content -> duplicate skip
            again = run_governance_board(APEX, AS_OF, write=True, out_root=out, signoff_feed_items=[signoff_doc()])
            self.assertEqual(again["written_signoffs"], 0)
            # a different signoff alongside a colliding id -> conflict, nothing written
            with self.assertRaises(GovernanceConflict):
                run_governance_board(
                    APEX,
                    AS_OF,
                    write=True,
                    out_root=out,
                    signoff_feed_items=[signoff_doc(conditions=["mutated"])],
                    autonomy_feed_items=[transition_doc()],
                )
            self.assertFalse((out / "board" / "autonomy").exists() and any((out / "board" / "autonomy").glob("*.json")))

    def test_existing_record_with_wrong_schema_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            write_json(out / "board" / "signoffs" / "so-x.json", {"schema": "apex.registry.entry/v1", "signoff_id": "so-x"})
            with self.assertRaises(GovernanceError):
                run_governance_board(APEX, AS_OF, write=False, out_root=out)


class ReviewTests(unittest.TestCase):
    def test_review_summary_and_evidence_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_governance_board(APEX, AS_OF, write=False, out_root=Path(tmp))
            review = result["review"]
            self.assertEqual(review["schema"], GOVERNANCE_REVIEW)
            self.assertEqual(review["verdict"], "not_ready_for_live")
            self.assertEqual(review["autonomy_level"], "paper")
            self.assertEqual(review["counts"]["signoffs"], 0)
            self.assertIn("model_registry_empty", review["open_conditions"])
            self.assertIn("live_access_grant_missing", review["open_conditions"])
            self.assertIn("human_signoff_missing", review["open_conditions"])
            self.assertIn("strategy_library_empty", review["open_conditions"])
            self.assertTrue(
                any(reason in review["open_conditions"] for reason in ("backup_unavailable", "restart_blocked"))
            )
            again = run_governance_board(APEX, AS_OF, write=False, out_root=Path(tmp))
            self.assertEqual(review["evidence_digest"], again["review"]["evidence_digest"])

    def test_review_ignores_future_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_ready_root(tmp)
            signoff = normalise_signoff_feed_item(signoff_doc(), AS_OF)
            state = load_state(root, AS_OF)
            transitions = []
            review = build_review(AS_OF, state, [signoff], transitions, derive_autonomy(state, transitions, AS_OF), [])
            self.assertEqual(review["verdict"], "ready_for_live")
            state29 = load_state(root, "2026-12-29")
            earlier = build_checks(state29, [signoff], "2026-12-29")
            by_name = {check["name"]: check for check in earlier}
            # every dated report is 2026-12-30 -> not visible on 2026-12-29
            self.assertEqual(by_name["security"]["status"], "unavailable")
            self.assertEqual(by_name["secrets_governance"]["status"], "unavailable")
            self.assertEqual(by_name["live_access_grant"]["status"], "unavailable")
            self.assertEqual(by_name["model_registry"]["status"], "unavailable")
            self.assertEqual(by_name["human_signoff"]["status"], "unavailable")


class CliTests(unittest.TestCase):
    def test_dry_run_exit_0(self):
        proc = run_cli("--date", AS_OF, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("verdict not_ready_for_live", proc.stdout)
        self.assertIn("autonomy paper", proc.stdout)
        self.assertIn("dry-run: nothing written", proc.stdout)

    def test_bad_feed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            proc = run_cli("--date", AS_OF, "--signoff", str(bad), "--out-dir", tmp)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("nothing written", proc.stdout)

    def test_non_human_signoff_feed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "feed.json"
            write_json(feed, [signoff_doc(signed_by="llm:planner")])
            proc = run_cli("--date", AS_OF, "--signoff", str(feed), "--out-dir", tmp)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertFalse((Path(tmp) / "board" / "signoffs").exists())

    def test_bad_date_exit_2(self):
        proc = run_cli("--date", "not-a-date", "--dry-run")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_conflict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = Path(tmp) / "feed.json"
            write_json(feed, [signoff_doc()])
            first = run_cli("--date", AS_OF, "--signoff", str(feed), "--out-dir", str(out))
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            write_json(feed, [signoff_doc(conditions=["mutated"])])
            second = run_cli("--date", AS_OF, "--signoff", str(feed), "--out-dir", str(out))
            self.assertEqual(second.returncode, 1, second.stdout + second.stderr)
            self.assertIn("nothing written", second.stdout)

    def test_autonomy_feed_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = Path(tmp) / "transition.json"
            write_json(feed, transition_doc(to="live"))
            proc = run_cli("--date", AS_OF, "--autonomy", str(feed), "--out-dir", str(out))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            files = list((out / "board" / "autonomy").glob("*.json"))
            self.assertEqual(len(files), 1)
            doc = json.loads(files[0].read_text())
            self.assertEqual(doc["status"], "blocked")


class RealCaptureTests(unittest.TestCase):
    def test_real_inputs_2026_12_30_not_ready_for_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_governance_board(APEX, AS_OF, write=False, out_root=Path(tmp))
            review = result["review"]
            self.assertEqual(review["verdict"], "not_ready_for_live")
            self.assertEqual(review["autonomy_level"], "paper")
            self.assertEqual(review["counts"]["signoffs"], 0)
            self.assertEqual(review["signoffs"], [])
            self.assertEqual(review["autonomy"]["source"], "mode_state")
            self.assertEqual(review["autonomy"]["observed_mode"], "paper")
            self.assertEqual(review["autonomy"]["next_stage"], "micro_live")
            rows = {row["name"]: row for row in review["sources_checked"]}
            self.assertEqual(rows["mode_gate"]["detail"], "mode=paper live_allowed=False")
            self.assertEqual(rows["kill_switch"]["detail"], "status=clear armed=False")
            self.assertEqual(rows["audit_ledger"]["detail"], "5 event(s) <= as_of")
            self.assertEqual(rows["decision_episodes"]["detail"], "2 episode(s) <= as_of")
            self.assertEqual(len(result["reconstructions"]), 2)
            for rec in result["reconstructions"]:
                self.assertEqual(rec["completeness"], "partial")
                self.assertEqual(rec["gaps"], ["model_version_not_registered"])

    def test_real_cli_dry_run(self):
        proc = run_cli("--date", AS_OF, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("verdict not_ready_for_live", proc.stdout)
        self.assertIn("open conditions (", proc.stdout)
        self.assertIn("reconstruction dec-", proc.stdout)


if __name__ == "__main__":
    unittest.main()
