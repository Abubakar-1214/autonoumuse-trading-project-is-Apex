"""Tests for 10_governance/04_policy_compliance.

Sab se ahem baatein:

    * fail-closed: missing evidence is `unavailable`, never `pass`; today the
      real data gives status `paper_only`, `live_ready: false`
    * live_ready is true only when every live-relevant check passes
      (obligations_register, compliance_signoff, legal_review,
      broker_terms_complete, recordkeeping_chain_ok)
    * human sign-off only: llm/agent/service signers are rejected
    * obligations are immutable: same id + same content -> skip, different ->
      conflict (exit 1); waiver needs a human owner (exit 2 otherwise)
    * no look-ahead: mode state, broker config, policy docs, sign-offs and prior
      check sets dated after as_of are ignored
    * policy doc digest drift since the previous check set needs an approved
      change record, otherwise the check fails
    * real captures: policy docs + source notes + audit ledger + mode + broker
      config on disk today
"""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date as _date
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "04_policy_compliance"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "10_audit"))

import audit_ledger  # noqa: E402
from records import (  # noqa: E402
    COMPLIANCE_CHECK,
    COMPLIANCE_OBLIGATION,
    COMPLIANCE_REPORT,
    NULLABLE_BY_SCHEMA,
    SCHEMAS,
    stamp,
    validate,
)
from policy_compliance import (  # noqa: E402
    AREAS,
    AUDIT_DIR,
    BROKER_PATH,
    CHANGES_DIR,
    CHECK_ORDER,
    DISCLAIMER,
    LIVE_RELEVANT_CHECKS,
    MODE_PATH,
    SIGNOFF_DIR,
    PolicyError,
    PolicyInputError,
    build_obligation,
    build_report,
    check_broker_terms,
    check_mode,
    check_obligations,
    check_policy_docs,
    check_recordkeeping,
    check_signoff,
    check_source_approvals,
    is_human_actor,
    load_obligations,
    make_check,
    make_check_id,
    make_obligation_id,
    merge_obligations,
    parse_policy_evidence,
    run_checks,
    run_compliance,
)

RUN_TOOL = APEX / "_tools" / "run_policy_compliance.py"
AS_OF = _date(2026, 12, 30)

SECURITY_DOC = "---\ntitle: Security Policy\ntype: policy\nupdated: 2026-12-12\n---\n\n# Security Policy\n"
DATA_RIGHTS_DOC = "---\ntitle: Data Rights Policy\ntype: policy\nupdated: 2026-12-12\n---\n\n# Data Rights Policy\n"
SOURCE_NOTE = """---
source_id: fred
licence: fred_services_terms
permitted_use: internal_research
redistribution: prohibited
---
"""
SOURCE_NOTE_NO_LICENCE = """---
source_id: broken
permitted_use: internal_research
redistribution: prohibited
---
"""
MODE_DOC = {
    "as_of": "2026-12-29T10:11:51+00:00",
    "available": True,
    "mode": "paper",
    "live_allowed": False,
    "manual_approval_required": True,
}
BROKER_DOC = {
    "broker": "exness",
    "account_currency": "USD",
    "leverage": 500,
    "margin_rate": 0.01,
    "margin_call_level": 50,
    "stop_out_level": 20,
    "commission_schedule": {"per_lot_round_trip": 0},
    "verified_at": "2026-12-13",
    "symbols": {
        "EURUSD": {"contract_size": "100000", "swap_long_points": -6, "swap_short_points": 0},
        "XAUUSD": {"contract_size": "100", "swap_long_points": -476, "swap_short_points": 0},
    },
}
AUDIT_EVENTS = [
    {
        "type": "intent_seen",
        "ts": "2026-12-24T23:59:59Z",
        "actor": "service:decision_gate",
        "mode": "paper",
        "payload": {"instrument": "XAUUSD", "decision": "no_trade", "intents": 0},
    },
    {
        "type": "mode_change",
        "ts": "2026-12-29T10:11:51Z",
        "actor": "service:mode_gate",
        "mode": "paper",
        "payload": {"from": None, "to": "paper", "live_allowed": False},
    },
]
OBLIGATION = {
    "jurisdiction": "EU",
    "area": "recordkeeping",
    "requirement": "Retain order and trade records for five years",
    "source_ref": "human:legal_review/board-minute-2026-12",
    "owner": "human:compliance_officer",
    "status": "open",
    "review_due": "2027-06-30",
}


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def signoff(subject="compliance_signoff", signer="human:compliance_officer", decision="approved", signed_at="2026-12-29", **extra):
    doc = {"kind": subject, "signed_by": signer, "decision": decision, "signed_at": signed_at}
    doc.update(extra)
    return doc


def make_root(tmp, *, docs=True, notes=True, audit=True, mode=True, broker=True, signoffs=None, changes=None):
    root = Path(tmp) / "apex"
    if docs:
        write_text(root / "_shared/policies/security.md", SECURITY_DOC)
        write_text(root / "_shared/policies/data-rights.md", DATA_RIGHTS_DOC)
    if notes:
        write_text(root / "00_acquisition/01_source_registry/sources/fred.md", SOURCE_NOTE)
    if audit:
        audit_ledger.append_events(root / AUDIT_DIR, AUDIT_EVENTS)
    if mode is True:
        write_json(root / MODE_PATH, MODE_DOC)
    elif isinstance(mode, dict):
        write_json(root / MODE_PATH, mode)
    if broker is True:
        write_json(root / BROKER_PATH, BROKER_DOC)
    elif isinstance(broker, dict):
        write_json(root / BROKER_PATH, broker)
    for signoff_id, doc in (signoffs or {}).items():
        write_json(root / SIGNOFF_DIR / f"{signoff_id}.json", doc)
    for change_id, doc in (changes or {}).items():
        write_json(root / CHANGES_DIR / f"{change_id}.json", doc)
    return root


def by_name(checks):
    return {check["name"]: check for check in checks}


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL)] + list(args),
        cwd=str(APEX),
        capture_output=True,
        text=True,
    )


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        for schema in (COMPLIANCE_OBLIGATION, COMPLIANCE_CHECK, COMPLIANCE_REPORT):
            self.assertIn(schema, SCHEMAS)
        self.assertEqual(NULLABLE_BY_SCHEMA[COMPLIANCE_OBLIGATION], {"review_due"})
        self.assertEqual(NULLABLE_BY_SCHEMA[COMPLIANCE_CHECK], {"evidence_ref", "reason"})
        self.assertEqual(NULLABLE_BY_SCHEMA[COMPLIANCE_REPORT], {"reason"})

    def test_check_record_validates(self):
        check = make_check("mode_is_paper", "pass", evidence_ref="mode:paper", reason=None)
        self.assertEqual(check["schema"], COMPLIANCE_CHECK)
        self.assertEqual(check["check_id"], make_check_id("mode_is_paper"))
        validate(check)

    def test_check_id_stable(self):
        self.assertEqual(make_check_id("mode_is_paper"), make_check_id("mode_is_paper"))
        self.assertNotEqual(make_check_id("mode_is_paper"), make_check_id("legal_review"))
        self.assertTrue(make_check_id("mode_is_paper").startswith("chk-"))

    def test_invalid_check_status_rejected(self):
        with self.assertRaises(PolicyError):
            make_check("mode_is_paper", "maybe")

    def test_obligation_record_validates(self):
        record = build_obligation(OBLIGATION)
        self.assertEqual(record["schema"], COMPLIANCE_OBLIGATION)
        self.assertEqual(record["status"], "open")
        self.assertEqual(record["review_due"], "2027-06-30")
        validate(record)

    def test_obligation_id_deterministic(self):
        first = build_obligation(OBLIGATION)["obligation_id"]
        second = build_obligation(dict(OBLIGATION, owner="human:someone_else"))["obligation_id"]
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("obl-"))
        self.assertEqual(
            first,
            make_obligation_id(
                OBLIGATION["jurisdiction"], OBLIGATION["area"], OBLIGATION["requirement"], OBLIGATION["source_ref"]
            ),
        )

    def test_obligation_review_due_nullable(self):
        record = build_obligation(dict(OBLIGATION, review_due=None))
        self.assertIsNone(record["review_due"])
        validate(record)


class ObligationValidationTests(unittest.TestCase):
    def test_required_fields(self):
        for field in ("jurisdiction", "area", "requirement", "source_ref", "owner"):
            with self.subTest(field=field):
                item = dict(OBLIGATION)
                item.pop(field)
                with self.assertRaises(PolicyInputError):
                    build_obligation(item)

    def test_unknown_area_rejected(self):
        with self.assertRaises(PolicyInputError):
            build_obligation(dict(OBLIGATION, area="marketing"))
        self.assertIn("recordkeeping", AREAS)

    def test_unknown_status_rejected(self):
        with self.assertRaises(PolicyInputError):
            build_obligation(dict(OBLIGATION, status="done"))

    def test_bad_review_due_rejected(self):
        with self.assertRaises(PolicyInputError):
            build_obligation(dict(OBLIGATION, review_due="next quarter"))

    def test_waiver_requires_human_owner(self):
        with self.assertRaises(PolicyInputError):
            build_obligation(dict(OBLIGATION, status="waived", owner="agent:research_bot"))
        with self.assertRaises(PolicyInputError):
            build_obligation(dict(OBLIGATION, status="waived", owner="service:policy"))
        record = build_obligation(dict(OBLIGATION, status="waived", owner="human:compliance_officer"))
        self.assertEqual(record["status"], "waived")

    def test_merge_duplicate_skipped(self):
        record = build_obligation(OBLIGATION)
        merged, new = merge_obligations([record], [dict(OBLIGATION)])
        self.assertEqual(new, [])
        self.assertEqual(len(merged), 1)

    def test_merge_conflict_raises(self):
        record = build_obligation(OBLIGATION)
        with self.assertRaises(PolicyError):
            merge_obligations([record], [dict(OBLIGATION, owner="human:other_owner")])

    def test_load_obligations_corrupt_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "obligations.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(PolicyError):
                load_obligations(path)


class ObligationCheckTests(unittest.TestCase):
    def test_empty_register_unavailable(self):
        check = check_obligations([], AS_OF)
        self.assertEqual(check["status"], "unavailable")
        self.assertEqual(check["reason"], "obligations_register_empty")

    def test_open_with_future_due_passes(self):
        record = build_obligation(OBLIGATION)
        check = check_obligations([record], AS_OF)
        self.assertEqual(check["status"], "pass")
        self.assertIn("open:1", check["evidence_ref"])

    def test_met_and_waived_pass(self):
        met = build_obligation(dict(OBLIGATION, status="met"))
        waived = build_obligation(dict(OBLIGATION, requirement="Quarterly broker statement", status="waived"))
        check = check_obligations([met, waived], AS_OF)
        self.assertEqual(check["status"], "pass")

    def test_overdue_open_fails(self):
        record = build_obligation(dict(OBLIGATION, review_due="2026-12-01"))
        check = check_obligations([record], AS_OF)
        self.assertEqual(check["status"], "fail")
        self.assertIn("overdue_obligations: 1", check["reason"])

    def test_open_without_due_passes(self):
        record = build_obligation(dict(OBLIGATION, review_due=None))
        check = check_obligations([record], AS_OF)
        self.assertEqual(check["status"], "pass")


class InputCheckTests(unittest.TestCase):
    def test_policy_docs_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            check = check_policy_docs(root, AS_OF)
            self.assertEqual(check["status"], "pass")
            digests = parse_policy_evidence(check["evidence_ref"])
            self.assertIn("_shared/policies/security.md", digests)
            self.assertIn("_shared/policies/data-rights.md", digests)

    def test_policy_doc_missing_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, docs=False, audit=False)
            check = check_policy_docs(root, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertIn("policy_doc_missing", check["reason"])

    def test_policy_doc_wrong_type_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            write_text(root / "_shared/policies/security.md", "---\ntitle: Notes\nupdated: 2026-12-12\n---\ntext\n")
            check = check_policy_docs(root, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertIn("policy_doc_invalid", check["reason"])

    def test_policy_doc_future_updated_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            write_text(
                root / "_shared/policies/security.md",
                "---\ntitle: Security Policy\ntype: policy\nupdated: 2027-01-05\n---\n",
            )
            check = check_policy_docs(root, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertIn("future_updated", check["reason"])

    def test_policy_doc_change_needs_approved_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            first = run_compliance(root, AS_OF)
            self.assertEqual(first["checks"][0]["status"], "pass")
            write_text(
                root / "_shared/policies/security.md",
                "---\ntitle: Security Policy\ntype: policy\nupdated: 2026-12-30\n---\n\n# Security Policy v2\n",
            )
            second = run_compliance(root, _date(2026, 12, 31))
            policy_check = by_name(second["checks"])["policy_docs_present"]
            self.assertEqual(policy_check["status"], "fail")
            self.assertEqual(policy_check["reason"], "policy_doc_changed_without_change: _shared/policies/security.md")
            self.assertEqual(second["report"]["status"], "fail")
            write_json(
                root / CHANGES_DIR / "chg-001.json",
                {
                    "status": "approved",
                    "as_of": "2026-12-31",
                    "target": "_shared/policies/security.md",
                },
            )
            third = run_compliance(root, _date(2026, 12, 31))
            policy_check = by_name(third["checks"])["policy_docs_present"]
            self.assertEqual(policy_check["status"], "pass")
            self.assertEqual(policy_check["reason"], "policy_doc_changed_with_approved_change")

    def test_policy_change_record_future_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            run_compliance(root, AS_OF)
            write_text(
                root / "_shared/policies/security.md",
                "---\ntitle: Security Policy\ntype: policy\nupdated: 2026-12-30\n---\n\nchanged\n",
            )
            write_json(
                root / CHANGES_DIR / "chg-002.json",
                {"status": "approved", "as_of": "2027-02-01", "target": "_shared/policies/security.md"},
            )
            result = run_compliance(root, _date(2026, 12, 31))
            self.assertEqual(by_name(result["checks"])["policy_docs_present"]["status"], "fail")

    def test_sources_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            check = check_source_approvals(root)
            self.assertEqual(check["status"], "pass")
            self.assertIn("fred=fred_services_terms", check["evidence_ref"])

    def test_source_without_licence_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            write_text(root / "00_acquisition/01_source_registry/sources/broken.md", SOURCE_NOTE_NO_LICENCE)
            check = check_source_approvals(root)
            self.assertEqual(check["status"], "fail")
            self.assertIn("broken missing licence", check["reason"])

    def test_no_sources_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, notes=False, audit=False)
            check = check_source_approvals(root)
            self.assertEqual(check["status"], "unavailable")

    def test_recordkeeping_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            check = check_recordkeeping(root, AS_OF)
            self.assertEqual(check["status"], "pass")
            self.assertIn("events=2", check["evidence_ref"])
            self.assertIn("visible_le_2026-12-30=2", check["evidence_ref"])

    def test_recordkeeping_tamper_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            path = sorted((root / AUDIT_DIR).glob("*.jsonl"))[0]
            lines = path.read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[0])
            record["payload"]["intents"] = 99
            lines[0] = json.dumps(record)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            check = check_recordkeeping(root, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertIn("audit_chain_broken", check["reason"])

    def test_recordkeeping_missing_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            check = check_recordkeeping(root, AS_OF)
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(check["reason"], "audit_ledger_missing")

    def test_mode_paper_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            check = check_mode(root, AS_OF)
            self.assertEqual(check["status"], "pass")

    def test_mode_live_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, mode=dict(MODE_DOC, mode="live", live_allowed=True), audit=False)
            check = check_mode(root, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertIn("mode_not_paper", check["reason"])

    def test_mode_live_allowed_true_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, mode=dict(MODE_DOC, live_allowed=True), audit=False)
            check = check_mode(root, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertEqual(check["reason"], "live_allowed_true")

    def test_mode_missing_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, mode=False, audit=False)
            check = check_mode(root, AS_OF)
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(check["reason"], "mode_state_missing")

    def test_mode_future_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, mode=dict(MODE_DOC, as_of="2027-01-05T10:00:00+00:00"), audit=False)
            check = check_mode(root, AS_OF)
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(check["reason"], "mode_state_future")

    def test_mode_unavailable_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, mode=dict(MODE_DOC, available=False), audit=False)
            check = check_mode(root, AS_OF)
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(check["reason"], "mode_state_unavailable")

    def test_broker_complete_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            check = check_broker_terms(root, AS_OF)
            self.assertEqual(check["status"], "pass")

    def test_broker_missing_terms_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, audit=False)
            doc = dict(BROKER_DOC)
            for field in ("margin_rate", "margin_call_level", "stop_out_level", "commission_schedule"):
                doc.pop(field)
            doc["symbols"] = {"EURUSD": {"contract_size": "100000", "swap_long_points": -6}}
            write_json(root / BROKER_PATH, doc)
            check = check_broker_terms(root, AS_OF)
            self.assertEqual(check["status"], "fail")
            for name in ("margin_rate", "margin_call_level", "stop_out_level", "commission_schedule", "EURUSD.swap_short_points"):
                self.assertIn(name, check["reason"])

    def test_broker_missing_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, broker=False, audit=False)
            check = check_broker_terms(root, AS_OF)
            self.assertEqual(check["status"], "unavailable")

    def test_broker_future_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, broker=dict(BROKER_DOC, verified_at="2027-01-04"), audit=False)
            check = check_broker_terms(root, AS_OF)
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(check["reason"], "broker_config_future")


class SignoffTests(unittest.TestCase):
    def test_human_signoff_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, signoffs={"so-1": signoff()}, audit=False)
            from policy_compliance import load_signoffs

            check = check_signoff(load_signoffs(root), AS_OF, "compliance_signoff", ("compliance",))
            self.assertEqual(check["status"], "pass")

    def test_non_human_signoff_fails(self):
        for actor in ("agent:research", "llm:claude", "service:mode_gate", "auto"):
            with self.subTest(actor=actor):
                with tempfile.TemporaryDirectory() as tmp:
                    root = make_root(tmp, signoffs={"so-bad": signoff(signer=actor)}, audit=False)
                    from policy_compliance import load_signoffs

                    check = check_signoff(load_signoffs(root), AS_OF, "compliance_signoff", ("compliance",))
                    self.assertEqual(check["status"], "fail")
                    self.assertIn("non_human_signoff", check["reason"])

    def test_expired_signoff_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, signoffs={"so-old": signoff(expires_at="2026-12-29")}, audit=False)
            from policy_compliance import load_signoffs

            check = check_signoff(load_signoffs(root), AS_OF, "compliance_signoff", ("compliance",))
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(check["reason"], "compliance_signoff_expired_or_undated")

    def test_future_signoff_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, signoffs={"so-future": signoff(signed_at="2027-01-02")}, audit=False)
            from policy_compliance import load_signoffs

            check = check_signoff(load_signoffs(root), AS_OF, "compliance_signoff", ("compliance",))
            self.assertEqual(check["status"], "unavailable")

    def test_denied_signoff_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, signoffs={"so-no": signoff(decision="denied")}, audit=False)
            from policy_compliance import load_signoffs

            check = check_signoff(load_signoffs(root), AS_OF, "compliance_signoff", ("compliance",))
            self.assertEqual(check["status"], "unavailable")

    def test_unsigned_signoff_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, signoffs={"so-empty": {"kind": "compliance_signoff", "signed_at": "2026-12-29"}}, audit=False)
            from policy_compliance import load_signoffs

            check = check_signoff(load_signoffs(root), AS_OF, "compliance_signoff", ("compliance",))
            self.assertEqual(check["status"], "unavailable")

    def test_legal_review_matches_legal_subject(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, signoffs={"so-legal": signoff(subject="legal_review")}, audit=False)
            from policy_compliance import load_signoffs

            signoffs = load_signoffs(root)
            check = check_signoff(
                signoffs, AS_OF, "legal_review", ("legal_review", "legal-review", "legal review", "legal")
            )
            self.assertEqual(check["status"], "pass")

    def test_is_human_actor(self):
        self.assertTrue(is_human_actor("human:compliance_officer"))
        self.assertTrue(is_human_actor("ops_desk"))
        for actor in ("agent:x", "llm:x", "service:x", "system", "auto", "bot", "", None):
            self.assertFalse(is_human_actor(actor))


class VerdictTests(unittest.TestCase):
    def test_clean_fixture_is_paper_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            result = run_compliance(root, AS_OF)
            report = result["report"]
            checks = by_name(result["checks"])
            self.assertEqual(report["status"], "paper_only")
            self.assertFalse(report["live_ready"])
            self.assertEqual(checks["policy_docs_present"]["status"], "pass")
            self.assertEqual(checks["source_approvals_present"]["status"], "pass")
            self.assertEqual(checks["recordkeeping_chain_ok"]["status"], "pass")
            self.assertEqual(checks["mode_is_paper"]["status"], "pass")
            self.assertEqual(checks["broker_terms_complete"]["status"], "pass")
            self.assertEqual(checks["obligations_register"]["status"], "unavailable")
            self.assertEqual(checks["compliance_signoff"]["status"], "unavailable")
            self.assertEqual(checks["legal_review"]["status"], "unavailable")
            self.assertEqual(report["obligations_count"], 0)
            self.assertEqual(report["open_issues"], 0)
            self.assertEqual([c["name"] for c in result["checks"]], list(CHECK_ORDER))
            self.assertEqual(report["disclaimer"], DISCLAIMER)

    def test_full_live_ready_compliant(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(
                tmp,
                signoffs={
                    "so-1": signoff(subject="compliance_signoff"),
                    "so-2": signoff(subject="legal_review", signer="human:counsel"),
                },
            )
            result = run_compliance(root, AS_OF, obligation_feed=[dict(OBLIGATION)])
            report = result["report"]
            self.assertTrue(report["live_ready"])
            self.assertEqual(report["status"], "compliant")
            self.assertEqual(report["obligations_count"], 1)
            self.assertEqual(report["open_issues"], 1)
            self.assertEqual(report["reason"], "all live-relevant checks pass")
            self.assertEqual(result["prior_check_day"], None)

    def test_live_ready_false_when_one_live_check_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = dict(BROKER_DOC)
            doc.pop("margin_rate")
            root = make_root(
                tmp,
                broker=doc,
                signoffs={
                    "so-1": signoff(subject="compliance_signoff"),
                    "so-2": signoff(subject="legal_review"),
                },
            )
            result = run_compliance(root, AS_OF, obligation_feed=[dict(OBLIGATION)])
            self.assertFalse(result["report"]["live_ready"])
            self.assertEqual(result["report"]["status"], "paper_only")
            self.assertIn("broker_terms_complete=fail", result["report"]["reason"])

    def test_mode_live_while_not_ready_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, mode=dict(MODE_DOC, mode="live", live_allowed=True))
            result = run_compliance(root, AS_OF)
            self.assertEqual(result["report"]["status"], "fail")
            self.assertIn("mode_is_paper", result["report"]["reason"])

    def test_mode_live_while_live_ready_compliant(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(
                tmp,
                mode=dict(MODE_DOC, mode="live", live_allowed=True),
                signoffs={
                    "so-1": signoff(subject="compliance_signoff"),
                    "so-2": signoff(subject="legal_review"),
                },
            )
            result = run_compliance(root, AS_OF, obligation_feed=[dict(OBLIGATION)])
            self.assertTrue(result["report"]["live_ready"])
            self.assertEqual(result["report"]["status"], "compliant")

    def test_mode_missing_status_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, mode=False)
            result = run_compliance(root, AS_OF)
            self.assertEqual(result["report"]["status"], "unavailable")
            self.assertFalse(result["report"]["live_ready"])
            self.assertIn("mode_is_paper: mode_state_missing", result["report"]["reason"])

    def test_audit_violation_sets_status_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            path = sorted((root / AUDIT_DIR).glob("*.jsonl"))[0]
            path.write_text(path.read_text(encoding="utf-8") + "{broken line}\n", encoding="utf-8")
            result = run_compliance(root, AS_OF)
            self.assertEqual(by_name(result["checks"])["recordkeeping_chain_ok"]["status"], "fail")
            self.assertEqual(result["report"]["status"], "fail")

    def test_live_ready_rule_set(self):
        self.assertEqual(
            set(LIVE_RELEVANT_CHECKS),
            {"obligations_register", "compliance_signoff", "legal_review", "broker_terms_complete", "recordkeeping_chain_ok"},
        )

    def test_report_schema_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            result = run_compliance(root, AS_OF)
            validate(result["report"])
            self.assertEqual(result["report"]["schema"], COMPLIANCE_REPORT)

    def test_sources_checked_includes_entitlement_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            ledger = root / "01_integrity/10_entitlement_cost/ledger/2026-12.jsonl"
            write_text(
                ledger,
                json.dumps({"at": "2026-12-13T20:01:33+05:00", "source_id": "mt5", "allowed": True}) + "\n"
                + json.dumps({"at": "2026-12-13T20:01:37+05:00", "source_id": "ecb", "allowed": False}) + "\n",
            )
            result = run_compliance(root, AS_OF)
            sources = {item["name"]: item for item in result["report"]["sources_checked"]}
            self.assertTrue(sources["entitlement_ledger"]["available"])
            self.assertIn("records=2 allowed=1 denied=1", sources["entitlement_ledger"]["detail"])


class WriteAndCliTests(unittest.TestCase):
    def test_writes_and_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            first = run_compliance(root, AS_OF, obligation_feed=[dict(OBLIGATION)])
            report_path = Path(first["report_path"])
            checks_path = Path(first["checks_path"])
            obligations_path = Path(first["obligations_path"])
            self.assertTrue(report_path.exists())
            self.assertTrue(checks_path.exists())
            self.assertTrue(obligations_path.exists())
            report_bytes = report_path.read_bytes()
            checks_bytes = checks_path.read_bytes()
            obligations_bytes = obligations_path.read_bytes()
            second = run_compliance(root, AS_OF, obligation_feed=[dict(OBLIGATION)])
            self.assertEqual(second["new_obligations"], [])
            self.assertEqual(report_path.read_bytes(), report_bytes)
            self.assertEqual(checks_path.read_bytes(), checks_bytes)
            self.assertEqual(obligations_path.read_bytes(), obligations_bytes)
            stored = json.loads(obligations_path.read_text(encoding="utf-8"))
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0]["schema"], COMPLIANCE_OBLIGATION)
            stored_checks = json.loads(checks_path.read_text(encoding="utf-8"))
            self.assertEqual(len(stored_checks), len(CHECK_ORDER))
            for record in stored_checks:
                self.assertEqual(record["schema"], COMPLIANCE_CHECK)
                validate(record)
            stored_report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(stored_report["schema"], COMPLIANCE_REPORT)
            validate(stored_report)

    def test_second_day_uses_prior_checks_for_drift_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            run_compliance(root, AS_OF)
            second = run_compliance(root, _date(2026, 12, 31))
            self.assertEqual(second["prior_check_day"], "2026-12-30")
            self.assertEqual(by_name(second["checks"])["policy_docs_present"]["status"], "pass")

    def test_cli_real_run_temp_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            proc = run_cli("--date", "2026-12-30", "--out-dir", str(out))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("status paper_only", proc.stdout)
            self.assertIn("live_ready false", proc.stdout)
            report = json.loads((out / "policy/report/2026-12-30.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "paper_only")
            self.assertFalse(report["live_ready"])
            checks = json.loads((out / "policy/checks/2026-12-30.json").read_text(encoding="utf-8"))
            self.assertEqual(len(checks), 8)
            obligations = json.loads((out / "policy/obligations.json").read_text(encoding="utf-8"))
            self.assertEqual(obligations, [])

    def test_cli_bad_date_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = run_cli("--date", "not-a-date", "--out-dir", str(Path(tmp) / "out"))
            self.assertEqual(proc.returncode, 2)
            self.assertFalse((Path(tmp) / "out").exists())

    def test_cli_bad_feed_exit_2_nothing_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "feed.json"
            feed.write_text(json.dumps([{"jurisdiction": "EU", "area": "recordkeeping", "requirement": "x"}]), encoding="utf-8")
            out = Path(tmp) / "out"
            proc = run_cli("--date", "2026-12-30", "--obligations", str(feed), "--out-dir", str(out))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("missing source_ref", proc.stdout)
            self.assertFalse(out.exists())

    def test_cli_obligation_feed_round_trip_and_conflict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed1 = Path(tmp) / "feed1.json"
            feed1.write_text(json.dumps({"obligations": [OBLIGATION]}), encoding="utf-8")
            proc = run_cli("--date", "2026-12-30", "--obligations", str(feed1), "--out-dir", str(out))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("obligations: 1", proc.stdout)
            before = (out / "policy/obligations.json").read_bytes()
            feed2 = Path(tmp) / "feed2.json"
            feed2.write_text(json.dumps([dict(OBLIGATION, owner="human:different_owner")]), encoding="utf-8")
            proc = run_cli("--date", "2026-12-30", "--obligations", str(feed2), "--out-dir", str(out))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("conflicting obligation", proc.stdout)
            self.assertEqual((out / "policy/obligations.json").read_bytes(), before)

    def test_cli_overdue_obligation_report_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = Path(tmp) / "feed.json"
            feed.write_text(json.dumps([dict(OBLIGATION, review_due="2026-12-01")]), encoding="utf-8")
            proc = run_cli("--date", "2026-12-30", "--obligations", str(feed), "--out-dir", str(out))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads((out / "policy/report/2026-12-30.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "fail")
            self.assertEqual(report["open_issues"], 1)
            checks = {c["name"]: c for c in report["checks"]}
            self.assertEqual(checks["obligations_register"]["status"], "fail")


class RealCaptureTests(unittest.TestCase):
    """Pins the real on-disk captures as of 2026-12-30."""

    def test_real_run_checks(self):
        from policy_compliance import COMPONENT_DIR, load_prior_checks, load_signoffs

        signoffs = load_signoffs(APEX)
        obligations_path = APEX / COMPONENT_DIR / "policy" / "obligations.json"
        obligations = load_obligations(obligations_path) if obligations_path.exists() else []
        _, prior = load_prior_checks(APEX / COMPONENT_DIR / "policy", AS_OF)
        checks = by_name(run_checks(APEX, AS_OF, obligations, prior_checks=prior, signoffs=signoffs))
        self.assertEqual(checks["policy_docs_present"]["status"], "pass")
        self.assertEqual(checks["source_approvals_present"]["status"], "pass")
        self.assertIn("sources:4", checks["source_approvals_present"]["evidence_ref"])
        self.assertIn("mt5=broker_agreement", checks["source_approvals_present"]["evidence_ref"])
        self.assertEqual(checks["recordkeeping_chain_ok"]["status"], "pass")
        self.assertIn("events=5", checks["recordkeeping_chain_ok"]["evidence_ref"])
        self.assertIn("visible_le_2026-12-30=5", checks["recordkeeping_chain_ok"]["evidence_ref"])
        self.assertEqual(checks["mode_is_paper"]["status"], "pass")
        self.assertIn("mode:paper", checks["mode_is_paper"]["evidence_ref"])
        self.assertEqual(checks["broker_terms_complete"]["status"], "fail")
        for field in ("margin_rate", "margin_call_level", "stop_out_level", "commission_schedule"):
            self.assertIn(field, checks["broker_terms_complete"]["reason"])
        self.assertEqual(checks["compliance_signoff"]["status"], "unavailable")
        self.assertEqual(checks["legal_review"]["status"], "unavailable")

    def test_real_report_is_paper_only(self):
        from policy_compliance import COMPONENT_DIR, load_prior_checks, load_signoffs

        signoffs = load_signoffs(APEX)
        obligations_path = APEX / COMPONENT_DIR / "policy" / "obligations.json"
        obligations = load_obligations(obligations_path) if obligations_path.exists() else []
        _, prior = load_prior_checks(APEX / COMPONENT_DIR / "policy", AS_OF)
        checks = run_checks(APEX, AS_OF, obligations, prior_checks=prior, signoffs=signoffs)
        report = build_report(AS_OF, checks, obligations, signoffs=signoffs)
        self.assertEqual(report["status"], "paper_only")
        self.assertEqual(report["obligations_count"], 0)
        self.assertEqual(report["open_issues"], 0)
        self.assertFalse(report["live_ready"])
        self.assertEqual(report["disclaimer"], DISCLAIMER)
        self.assertIn("live_ready false:", report["reason"])


if __name__ == "__main__":
    unittest.main()
