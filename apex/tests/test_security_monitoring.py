"""Tests for 10_governance/09_security_monitoring.

Sab se ahem baatein:

    * observe-and-alert only: alerts and tasks, never an order / kill switch / mode change
    * deterministic alert ids: same evidence -> same alert_id, duplicate skipped
    * append-only alerts, create-only task files, immutable existing alert
    * a missing source is `unavailable`, never `pass`; every source missing -> report unavailable
    * human closes critical: a critical alert task refuses an llm/agent closer
    * no secrets: leak findings are referenced by finding id / path / rule only
    * recurrence: a closed alert that re-fires becomes a new alert with recurrence_of
    * no look-ahead: a finding dated after as_of is refused (exit 2)
    * real capture: audit ledger + access log + secrets report + recon + account on disk today
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "09_security_monitoring"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "10_audit"))

import audit_ledger  # noqa: E402
from records import (  # noqa: E402
    SECURITY_ALERT,
    SECURITY_REPORT,
    SECURITY_TASK,
    SCHEMAS,
    validate,
)
from security_monitoring import (  # noqa: E402
    ACCESS_DIR,
    ALERT_KINDS,
    AUDIT_DIR,
    CHECK_NAMES,
    COMPONENT_DIR,
    RECON_DIR,
    REGISTRY_DIR,
    SECRETS_DIR,
    SecurityError,
    alert_digest,
    alert_key,
    canonical_json,
    check_audit_chain,
    check_credential_overdue,
    check_non_human_privileged,
    check_out_of_scope_actor,
    check_recon_mismatch,
    check_secret_leak,
    check_unexpected_broker_activity,
    check_unapproved_change,
    check_vulnerability_scan,
    close_task,
    collect_checks,
    is_human,
    is_non_human,
    load_access,
    load_audit,
    load_findings,
    load_secrets,
    normalise_finding,
    run_monitoring,
    task_digest,
)

RUN_TOOL = APEX / "_tools" / "run_security_monitoring.py"
AS_OF = "2026-12-30"


def write_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL)] + list(args),
        cwd=str(APEX),
        capture_output=True,
        text=True,
    )


AUDIT_EVENTS = [
    {
        "type": "intent_seen",
        "ts": "2026-12-24T23:59:59Z",
        "actor": "service:decision_gate",
        "mode": "paper",
        "payload": {"instrument": "XAUUSD", "decision": "no_trade"},
    },
    {
        "type": "reconciliation",
        "ts": "2026-12-29T23:59:59Z",
        "actor": "service:position_reconciliation",
        "mode": "paper",
        "payload": {"as_of": "2026-12-29", "status": "no_book", "mismatch_count": 0},
    },
]

ACCESS_ENTRIES = [
    {
        "ts": "2026-12-20T00:00:00Z",
        "actor": "agent:abstention_reviewer",
        "action": "decision_brief",
        "scope": "data:read",
        "decision": "deny",
        "reason": "no_grant",
        "entry_id": "acc-1",
    },
    {
        "ts": "2026-12-29T23:59:59Z",
        "actor": "service:decision_gate",
        "action": "intent_seen",
        "scope": "paper:order",
        "decision": "deny",
        "reason": "no_grant",
        "entry_id": "acc-2",
    },
]

ACCESS_REPORT = {
    "as_of": AS_OF,
    "status": "default_deny",
    "actors": [
        {"actor_id": "agent:abstention_reviewer", "kind": "agent"},
        {"actor_id": "service:decision_gate", "kind": "service"},
    ],
    "grants": [],
    "denied": ACCESS_ENTRIES,
    "allowed": [],
}

SECRETS_REPORT = {
    "as_of": AS_OF,
    "status": "unavailable",
    "references": [],
    "rotation_due": [],
    "leak_scan": {"scanned": 12, "records_scanned": 40, "findings": []},
    "checks": [
        {"name": "rotation_current", "status": "unavailable", "detail": "0 ref(s) carry rotation state"},
        {"name": "leak_scan_clean", "status": "pass", "detail": "0 findings across 12 scanned file(s)"},
    ],
}

RECON_DOC = {
    "as_of": "2026-12-29",
    "available": True,
    "status": "no_book",
    "mismatch_count": 0,
    "mismatches": [],
    "internal": {"open_trades": 0},
    "internal_open_orders": [],
}

ACCOUNT_DOC = {
    "as_of": "2026-12-29T23:59:59Z",
    "available": True,
    "connected": True,
    "positions_count": 0,
    "orders_count": 0,
    "equity": 100000.0,
    "currency": "USD",
}

REGISTRY_INDEX = {
    "as_of": AS_OF,
    "status": "registry_empty",
    "allowlist": [],
    "entries": [],
    "counts": {"models": 0, "strategies": 0, "configs": 0, "allowlisted": 0},
}


def make_root(
    tmp,
    *,
    events=None,
    access_entries=None,
    access_report=None,
    access=True,
    secrets=None,
    recon=None,
    account=None,
    account_day="2026-12-29",
    registry=None,
    change_records=None,
):
    root = Path(tmp)
    audit_ledger.append_events(root / AUDIT_DIR, events if events is not None else AUDIT_EVENTS)
    if access:
        write_jsonl(
            root / ACCESS_DIR / "log" / f"{AS_OF}.jsonl",
            access_entries if access_entries is not None else ACCESS_ENTRIES,
        )
        write_json(root / ACCESS_DIR / "report" / f"{AS_OF}.json", access_report or ACCESS_REPORT)
    if secrets is not False:
        write_json(root / SECRETS_DIR / "report" / f"{AS_OF}.json", secrets or SECRETS_REPORT)
    if recon is not False:
        write_json(root / RECON_DIR / "2026-12-29.json", recon or RECON_DOC)
    if account is not False:
        write_json(root / RECON_DIR / "account" / f"{account_day}.json", account or ACCOUNT_DOC)
    if registry is not False:
        write_json(root / REGISTRY_DIR / "index.json", registry or REGISTRY_INDEX)
    if change_records:
        for record in change_records:
            write_json(
                root / "10_governance" / "08_change_management" / "changes" / f"{record['change_id']}.json",
                record,
            )
    return root


def by_name(checks):
    return {check["name"]: check for check in checks}


# ------------------------------------------------------------------ real capture


class RealCaptureTest(unittest.TestCase):
    """The apex tree as it stands today: audit ledger, access log, secrets, recon."""

    def test_real_run_is_no_alerts(self):
        result = run_monitoring(APEX, AS_OF, write=False)
        report = result["report"]
        checks = by_name(report["checks"])
        self.assertEqual([check["name"] for check in report["checks"]], list(CHECK_NAMES))
        self.assertEqual(checks["audit_chain"]["status"], "pass")
        self.assertEqual(checks["out_of_scope_actor"]["status"], "pass")
        self.assertEqual(checks["non_human_privileged"]["status"], "pass")
        self.assertEqual(checks["secret_leak"]["status"], "pass")
        self.assertEqual(checks["credential_overdue"]["status"], "unavailable")
        self.assertEqual(checks["recon_mismatch"]["status"], "pass")
        self.assertEqual(checks["unexpected_broker_activity"]["status"], "pass")
        self.assertEqual(checks["vulnerability_scan"]["status"], "unavailable")
        self.assertEqual(report["status"], "no_alerts")
        self.assertEqual(report["open_alerts"], 0)
        self.assertEqual(result["new_alerts"], [])
        validate(report)

    def test_real_audit_chain_verifies(self):
        events, report = load_audit(APEX, AS_OF)
        self.assertTrue(report["available"])
        self.assertTrue(report["ok"], report.get("problems"))
        self.assertGreaterEqual(len(events), 5)

    def test_real_access_log_has_no_violations(self):
        access = load_access(APEX, AS_OF)
        self.assertTrue(access["log"])
        self.assertTrue(all(entry["decision"] == "deny" for entry in access["log"]))
        check, candidates = check_out_of_scope_actor(access, AS_OF)
        self.assertEqual(check["status"], "pass")
        self.assertEqual(candidates, [])

    def test_real_secrets_report_scan_is_clean(self):
        secrets = load_secrets(APEX, AS_OF)
        self.assertIsNotNone(secrets)
        check, candidates = check_secret_leak(secrets, AS_OF)
        self.assertEqual(check["status"], "pass")
        self.assertEqual(candidates, [])
        overdue_check, overdue = check_credential_overdue(secrets, AS_OF)
        self.assertEqual(overdue_check["status"], "unavailable")
        self.assertEqual(overdue, [])

    def test_cli_dry_run_on_real_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = run_cli("--date", AS_OF, "--out", tmp, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("security monitoring | as_of 2026-12-30", proc.stdout)
        self.assertIn("status: ", proc.stdout)

    def test_cli_writes_report_and_alert_file_into_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = run_cli("--date", AS_OF, "--out", tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report_path = Path(tmp) / "security" / "report" / f"{AS_OF}.json"
            self.assertTrue(report_path.exists())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], SECURITY_REPORT)
            validate(report)


# -------------------------------------------------------------------- schemas


class SchemaTest(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(SECURITY_ALERT, SCHEMAS)
        self.assertIn(SECURITY_TASK, SCHEMAS)
        self.assertIn(SECURITY_REPORT, SCHEMAS)

    def test_alert_kinds_and_checks_are_stable(self):
        self.assertEqual(len(ALERT_KINDS), 9)
        self.assertEqual(
            list(CHECK_NAMES),
            [
                "audit_chain",
                "out_of_scope_actor",
                "non_human_privileged",
                "secret_leak",
                "credential_overdue",
                "recon_mismatch",
                "unexpected_broker_activity",
                "unapproved_change",
                "vulnerability_scan",
            ],
        )


# ----------------------------------------------------------------- audit chain


class AuditChainTest(unittest.TestCase):
    def test_tampered_ledger_raises_critical_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            ledger = sorted((root / AUDIT_DIR).glob("*.jsonl"))[-1]
            lines = ledger.read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[0])
            record["payload"]["decision"] = "trade"
            lines[0] = json.dumps(record)
            ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")

            result = run_monitoring(root, AS_OF, write=True)
            checks = by_name(result["checks"])
            self.assertEqual(checks["audit_chain"]["status"], "fail")
            self.assertEqual(len(result["new_alerts"]), 1)
            alert = result["new_alerts"][0]
            self.assertEqual(alert["kind"], "audit_chain_break")
            self.assertEqual(alert["severity"], "critical")
            self.assertEqual(alert["status"], "open")
            self.assertTrue(alert["evidence_refs"])
            self.assertEqual(alert["remediation"]["owner"], "security")
            self.assertEqual(result["report"]["status"], "alerts_open")
            validate(alert)
            task = result["new_tasks"][0]
            self.assertEqual(task["alert_id"], alert["alert_id"])
            self.assertTrue(task["due"] > AS_OF)

    def test_second_run_skips_duplicate_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, recon=dict(RECON_DOC, status="mismatch", mismatch_count=1))
            first = run_monitoring(root, AS_OF, write=True)
            self.assertEqual(len(first["new_alerts"]), 1)
            second = run_monitoring(root, AS_OF, write=True)
            self.assertEqual(second["new_alerts"], [])
            self.assertEqual(second["duplicates"], 1)
            alerts_file = Path(root) / COMPONENT_DIR / "security" / "alerts" / f"{AS_OF}.jsonl"
            lines = [line for line in alerts_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 1)

    def test_missing_ledger_is_unavailable_not_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            check, candidates = check_audit_chain(root, [], {"available": False, "reason": "not found"}, AS_OF)
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(candidates, [])


# --------------------------------------------------------------- access checks


class OutOfScopeTest(unittest.TestCase):
    def test_expected_default_deny_is_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            access = load_access(root, AS_OF)
            check, candidates = check_out_of_scope_actor(access, AS_OF)
            self.assertEqual(check["status"], "pass")
            self.assertEqual(candidates, [])

    def test_deny_outside_grant_raises_high_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries = [
                {
                    "ts": "2026-12-29T10:00:00Z",
                    "actor": "service:decision_gate",
                    "action": "live_order",
                    "scope": "live:order",
                    "decision": "deny",
                    "reason": "expired",
                    "entry_id": "acc-x",
                }
            ]
            root = make_root(tmp, access_entries=entries)
            result = run_monitoring(root, AS_OF, write=False)
            alerts = [alert for alert in result["new_alerts"] if alert["kind"] == "out_of_scope_actor"]
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["severity"], "high")
            self.assertIn("deny_outside_grant", alerts[0]["details"]["categories"])
            self.assertTrue(alerts[0]["evidence_refs"][0].endswith("#acc-x"))

    def test_repeated_denies_by_one_actor_raise_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries = [
                {
                    "ts": "2026-12-29T10:00:00Z",
                    "actor": "agent:abstention_reviewer",
                    "action": "decision_brief",
                    "scope": "data:read",
                    "decision": "deny",
                    "reason": "no_grant",
                    "entry_id": f"acc-{index}",
                }
                for index in range(6)
            ]
            root = make_root(tmp, access_entries=entries)
            access = load_access(root, AS_OF)
            check, candidates = check_out_of_scope_actor(access, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["severity"], "medium")
            self.assertIn("deny_spike", candidates[0]["details"]["categories"])

    def test_unknown_actor_raises_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries = [
                {
                    "ts": "2026-12-29T10:00:00Z",
                    "actor": "service:stranger",
                    "action": "read",
                    "scope": "data:read",
                    "decision": "deny",
                    "reason": "no_grant",
                    "entry_id": "acc-u",
                }
            ]
            root = make_root(tmp, access_entries=entries)
            access = load_access(root, AS_OF)
            check, candidates = check_out_of_scope_actor(access, AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertEqual(candidates[0]["details"]["categories"], ["unknown_actor"])

    def test_no_access_log_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, access=False)
            access = load_access(root, AS_OF)
            check, candidates = check_out_of_scope_actor(access, AS_OF)
            self.assertEqual(check["status"], "unavailable")
            self.assertEqual(candidates, [])


class NonHumanPrivilegedTest(unittest.TestCase):
    def test_agent_allowed_governance_sign_is_critical(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries = [
                {
                    "ts": "2026-12-29T10:00:00Z",
                    "actor": "agent:abstention_reviewer",
                    "action": "signoff",
                    "scope": "governance:sign",
                    "decision": "allow",
                    "reason": "granted",
                    "entry_id": "acc-p",
                }
            ]
            root = make_root(tmp, access_entries=entries)
            access = load_access(root, AS_OF)
            check, candidates = check_non_human_privileged(access, [], AS_OF)
            self.assertEqual(check["status"], "fail")
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["severity"], "critical")
            self.assertEqual(candidates[0]["kind"], "non_human_privileged")

    def test_human_allowed_governance_sign_is_not_an_alert(self):
        entries = [
            {
                "ts": "2026-12-29T10:00:00Z",
                "actor": "human:owner",
                "action": "signoff",
                "scope": "governance:sign",
                "decision": "allow",
                "reason": "granted",
                "entry_id": "acc-h",
            }
        ]
        access = {"log": entries, "log_files": [], "report": None}
        check, candidates = check_non_human_privileged(access, [], AS_OF)
        self.assertEqual(check["status"], "pass")
        self.assertEqual(candidates, [])

    def test_live_mode_change_by_service_raises(self):
        events = [
            {
                "type": "mode_change",
                "ts": "2026-12-29T10:11:51Z",
                "actor": "service:mode_gate",
                "seq": 3,
                "payload": {"from": "paper", "to": "live"},
            }
        ]
        check, candidates = check_non_human_privileged({"log": [], "log_files": [], "report": None}, events, AS_OF)
        self.assertEqual(check["status"], "fail")
        self.assertEqual(candidates[0]["severity"], "critical")
        self.assertIn("mode change to live", candidates[0]["summary"])

    def test_paper_mode_change_by_service_is_not_an_alert(self):
        events = [
            {
                "type": "mode_change",
                "ts": "2026-12-29T10:11:51Z",
                "actor": "service:mode_gate",
                "seq": 3,
                "payload": {"from": None, "to": "paper"},
            }
        ]
        check, candidates = check_non_human_privileged({"log": [], "log_files": [], "report": None}, events, AS_OF)
        self.assertEqual(check["status"], "pass")
        self.assertEqual(candidates, [])


# --------------------------------------------------------------------- secrets


class SecretsChecksTest(unittest.TestCase):
    def test_leak_finding_raises_critical_alert_without_the_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = dict(SECRETS_REPORT)
            report["leak_scan"] = {
                "scanned": 12,
                "findings": [
                    {
                        "finding_id": "leak-abc",
                        "rule": "provider_key",
                        "kind": "api_key",
                        "path": "agents/records/decision_brief/EURUSD/2026-12-20.json",
                        "line": None,
                        "field": "note",
                        "preview": "sk-***",
                        "value_sha256": "deadbeef",
                        "value_length": 40,
                    }
                ],
            }
            root = make_root(tmp, secrets=report)
            result = run_monitoring(root, AS_OF, write=False)
            alerts = [alert for alert in result["new_alerts"] if alert["kind"] == "secret_leak"]
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["severity"], "critical")
            self.assertIn("leak-abc", alerts[0]["evidence_refs"][0])
            text = canonical_json(alerts[0])
            self.assertNotIn("value_sha256", text)
            self.assertNotIn("preview", text)

    def test_rotation_due_raises_credential_overdue(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = dict(SECRETS_REPORT)
            report["rotation_due"] = [{"name": "fred.api_key", "secret_id": "sec-1"}]
            root = make_root(tmp, secrets=report)
            result = run_monitoring(root, AS_OF, write=False)
            alerts = [alert for alert in result["new_alerts"] if alert["kind"] == "credential_overdue"]
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["severity"], "high")
            self.assertIn("fred.api_key", alerts[0]["summary"])

    def test_missing_secrets_report_is_unavailable(self):
        check, candidates = check_secret_leak(None, AS_OF)
        self.assertEqual(check["status"], "unavailable")
        check, candidates = check_credential_overdue(None, AS_OF)
        self.assertEqual(check["status"], "unavailable")


# ------------------------------------------------------------- recon + broker


class ReconBrokerTest(unittest.TestCase):
    def test_recon_mismatch_raises_high_alert(self):
        recon = ("2026-12-29", Path("x"), dict(RECON_DOC, status="mismatch", mismatch_count=1, mismatches=[{"id": 1}]))
        check, candidates = check_recon_mismatch(recon, AS_OF)
        self.assertEqual(check["status"], "fail")
        self.assertEqual(candidates[0]["kind"], "recon_mismatch")
        self.assertEqual(candidates[0]["severity"], "high")

    def test_no_book_recon_is_pass(self):
        recon = ("2026-12-29", Path("x"), RECON_DOC)
        check, candidates = check_recon_mismatch(recon, AS_OF)
        self.assertEqual(check["status"], "pass")
        self.assertEqual(candidates, [])

    def test_broker_positions_without_internal_trade_raise(self):
        account = dict(ACCOUNT_DOC, positions_count=2)
        recon = ("2026-12-29", Path("x"), RECON_DOC)
        check, candidates = check_unexpected_broker_activity(
            APEX, AS_OF, recon, [("2026-12-29", Path("x"), account)], []
        )
        self.assertEqual(check["status"], "fail")
        self.assertEqual(candidates[0]["severity"], "high")
        self.assertEqual(candidates[0]["kind"], "unexpected_broker_activity")

    def test_flat_account_with_no_internal_trade_is_pass(self):
        recon = ("2026-12-29", Path("x"), RECON_DOC)
        check, candidates = check_unexpected_broker_activity(
            APEX, AS_OF, recon, [("2026-12-29", Path("x"), ACCOUNT_DOC)], []
        )
        self.assertEqual(check["status"], "pass")
        self.assertEqual(candidates, [])

    def test_equity_move_without_fills_raises(self):
        earlier = dict(ACCOUNT_DOC, equity=100000.0)
        later = dict(ACCOUNT_DOC, equity=150000.0)
        accounts = [("2026-12-28", Path("a"), earlier), ("2026-12-29", Path("b"), later)]
        recon = ("2026-12-29", Path("x"), RECON_DOC)
        check, candidates = check_unexpected_broker_activity(APEX, AS_OF, recon, accounts, [])
        self.assertEqual(check["status"], "fail")
        self.assertEqual(candidates[0]["severity"], "medium")
        self.assertEqual(candidates[0]["source_ref"], "account:2026-12-29:equity")

    def test_account_unavailable_is_unavailable(self):
        account = dict(ACCOUNT_DOC, available=False, connected=False)
        check, candidates = check_unexpected_broker_activity(
            APEX, AS_OF, None, [("2026-12-29", Path("x"), account)], []
        )
        self.assertEqual(check["status"], "unavailable")
        self.assertEqual(candidates, [])


# --------------------------------------------------------------- change checks


class UnapprovedChangeTest(unittest.TestCase):
    def test_applied_change_without_approval_raises(self):
        changes = {
            "index": None,
            "records": [
                (
                    Path("chg-1.json"),
                    {
                        "change_id": "chg-1",
                        "status": "applied",
                        "approval": None,
                        "requested_at": "2026-12-29T00:00:00Z",
                    },
                )
            ],
        }
        check, candidates = check_unapproved_change(changes, None, {}, AS_OF)
        self.assertEqual(check["status"], "fail")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["kind"], "unapproved_change")

    def test_applied_change_with_human_approval_is_pass(self):
        changes = {
            "index": None,
            "records": [
                (
                    Path("chg-1.json"),
                    {
                        "change_id": "chg-1",
                        "status": "applied",
                        "approval": {"decision": "approved", "approved_by": "human:owner"},
                    },
                )
            ],
        }
        check, candidates = check_unapproved_change(changes, None, {}, AS_OF)
        self.assertEqual(check["status"], "pass")
        self.assertEqual(candidates, [])

    def test_no_change_records_and_no_registry_is_unavailable(self):
        check, candidates = check_unapproved_change(None, None, {}, AS_OF)
        self.assertEqual(check["status"], "unavailable")

    def test_allowlisted_entry_with_non_human_approver_raises(self):
        registry = dict(REGISTRY_INDEX, allowlist=[{"entry_id": "ent-1"}])
        entries = {
            "ent-1": {"entry_id": "ent-1", "approval": {"approved_by": "agent:reviewer"}},
        }
        check, candidates = check_unapproved_change(None, registry, entries, AS_OF)
        self.assertEqual(check["status"], "fail")
        self.assertEqual(candidates[0]["severity"], "high")


# --------------------------------------------------------------- finding feed


class FindingsFeedTest(unittest.TestCase):
    def test_finding_normalises_evidence(self):
        item = normalise_finding({"kind": "vulnerability", "severity": "high"}, AS_OF)
        self.assertEqual(item["kind"], "vulnerability")
        self.assertEqual(item["evidence_refs"], ["finding:finding:vulnerability"])

    def test_bad_kind_is_refused(self):
        with self.assertRaises(SecurityError):
            normalise_finding({"kind": "not_a_kind", "severity": "high"}, AS_OF)

    def test_future_finding_is_refused(self):
        with self.assertRaises(SecurityError):
            normalise_finding(
                {"kind": "vulnerability", "severity": "high", "detected_at": "2027-01-01T00:00:00Z"},
                AS_OF,
            )

    def test_vulnerability_feed_creates_alert_and_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            finding_path = Path(tmp) / "finding.json"
            write_json(
                finding_path,
                {
                    "kind": "vulnerability",
                    "severity": "high",
                    "title": "Outdated broker SDK",
                    "summary": "mt5 bridge dependency with a known CVE",
                    "evidence_refs": ["scan/mt5-bridge-2026-12-30.json"],
                    "source_ref": "vuln-scan-2026-12-30",
                    "discovered_at": "2026-12-30",
                },
            )
            findings = load_findings(finding_path, AS_OF)
            result = run_monitoring(root, AS_OF, write=True, findings=findings)
            checks = by_name(result["checks"])
            self.assertEqual(checks["vulnerability_scan"]["status"], "fail")
            alerts = [alert for alert in result["new_alerts"] if alert["kind"] == "vulnerability"]
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["severity"], "high")
            self.assertEqual(alerts[0]["details"]["age_days"], 0)
            task = result["new_tasks"][0]
            self.assertEqual(task["owner"], "security")
            task_file = Path(root) / COMPONENT_DIR / "security" / "tasks" / f"{task['task_id']}.json"
            self.assertTrue(task_file.exists())
            self.assertEqual(result["report"]["status"], "alerts_open")

    def test_cli_rejects_unusable_finding_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            write_json(bad, {"kind": "vulnerability", "severity": "catastrophic"})
            proc = run_cli("--date", AS_OF, "--finding", str(bad), "--out", tmp, "--dry-run")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("findings feed unusable", proc.stdout)

    def test_cli_accepts_valid_finding_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"
            write_json(
                good,
                {
                    "kind": "vulnerability",
                    "severity": "low",
                    "evidence_refs": ["scan/1.json"],
                    "source_ref": "vuln-scan",
                },
            )
            proc = run_cli("--date", AS_OF, "--finding", str(good), "--out", tmp, "--dry-run")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("vulnerability", proc.stdout)

    def test_no_feed_is_unavailable(self):
        check, candidates = check_vulnerability_scan(None, AS_OF)
        self.assertEqual(check["status"], "unavailable")
        self.assertEqual(candidates, [])


# ------------------------------------------------------------ identity / tasks


class AlertIdentityTest(unittest.TestCase):
    def test_digest_is_deterministic_and_order_free(self):
        first = alert_digest("recon_mismatch", "recon:2026-12-29", ["a", "b"])
        second = alert_digest("recon_mismatch", "recon:2026-12-29", ["b", "a", "a"])
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sec-"))
        self.assertEqual(alert_key("recon_mismatch", "recon:2026-12-29", ["b", "a"]), alert_key("recon_mismatch", "recon:2026-12-29", ["a", "b"]))

    def test_recurrence_gets_a_new_id(self):
        base = alert_digest("recon_mismatch", "recon:2026-12-29", ["x"])
        again = alert_digest("recon_mismatch", "recon:2026-12-29", ["x"], recurrence_of=base)
        self.assertNotEqual(base, again)
        self.assertTrue(again.startswith("sec-"))

    def test_closed_alert_recurrence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, recon=dict(RECON_DOC, status="mismatch", mismatch_count=1))
            first = run_monitoring(root, AS_OF, write=True)
            first_alert = first["new_alerts"][0]
            alerts_file = Path(root) / COMPONENT_DIR / "security" / "alerts" / f"{AS_OF}.jsonl"
            closed = dict(first_alert, status="closed")
            write_jsonl(alerts_file, [closed])

            second = run_monitoring(root, AS_OF, write=True)
            self.assertEqual(len(second["new_alerts"]), 1)
            again = second["new_alerts"][0]
            self.assertNotEqual(again["alert_id"], first_alert["alert_id"])
            self.assertEqual(again["recurrence_of"], first_alert["alert_id"])
            self.assertEqual(again["status"], "open")

    def test_task_id_derives_from_alert_id(self):
        self.assertEqual(task_digest("sec-abc"), "task-" + task_digest("sec-abc").split("task-", 1)[1])
        self.assertTrue(task_digest("sec-abc").startswith("task-"))

    def test_critical_task_needs_a_human_closer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, recon=dict(RECON_DOC, status="mismatch", mismatch_count=3))
            # force a critical alert via the audit chain break
            ledger = sorted((root / AUDIT_DIR).glob("*.jsonl"))[-1]
            lines = ledger.read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[0])
            record["payload"]["decision"] = "trade"
            lines[0] = json.dumps(record)
            ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")

            result = run_monitoring(root, AS_OF, write=True)
            critical = [task for task in result["new_tasks"] if task["severity"] == "critical"]
            self.assertEqual(len(critical), 1)
            task = critical[0]
            with self.assertRaises(SecurityError):
                close_task(task, "agent:reviewer")
            with self.assertRaises(SecurityError):
                close_task(task, "service:ops")
            closed = close_task(task, "human:owner")
            self.assertEqual(closed["status"], "done")
            self.assertEqual(closed["closed_by"], "human:owner")

    def test_non_critical_task_can_be_closed_by_service(self):
        task = {
            "task_id": "task-x",
            "alert_id": "sec-x",
            "kind": "recon_mismatch",
            "severity": "high",
            "title": "x",
            "owner": "operations",
            "due": AS_OF,
            "created_at": AS_OF + "T23:59:59Z",
            "status": "open",
            "closed_by": None,
            "schema": SECURITY_TASK,
            "schema_version": 1,
        }
        validate(task)
        closed = close_task(task, "service:ops")
        self.assertEqual(closed["closed_by"], "service:ops")
        with self.assertRaises(SecurityError):
            close_task(task, "service:ops", status="nonsense")

    def test_actor_kind_classification(self):
        self.assertTrue(is_non_human("agent:x"))
        self.assertTrue(is_non_human("service:decision_gate"))
        self.assertTrue(is_non_human("llm:reviewer"))
        self.assertTrue(is_non_human(""))
        self.assertFalse(is_non_human("human:owner"))
        self.assertTrue(is_human("owner"))


class ReportStatusTest(unittest.TestCase):
    def test_every_source_missing_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_monitoring(root, AS_OF, write=False)
            report = result["report"]
            self.assertEqual(report["status"], "unavailable")
            self.assertTrue(report["reason"])
            self.assertTrue(all(check["status"] == "unavailable" for check in report["checks"]))

    def test_baseline_root_is_no_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            result = run_monitoring(root, AS_OF, write=False)
            self.assertEqual(result["report"]["status"], "no_alerts")
            self.assertEqual(result["new_alerts"], [])
            self.assertEqual(result["report"]["open_alerts"], 0)

    def test_alerts_open_when_a_check_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, secrets=dict(SECRETS_REPORT, rotation_due=[{"name": "fred.api_key"}]))
            result = run_monitoring(root, AS_OF, write=False)
            self.assertEqual(result["report"]["status"], "alerts_open")
            self.assertEqual(result["report"]["open_alerts"], 1)

    def test_no_look_ahead_inputs_after_as_of_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(
                tmp,
                recon=dict(RECON_DOC, status="mismatch", mismatch_count=1),
            )
            # a mismatch record dated after as_of is not read
            write_json(root / RECON_DIR / "2027-01-02.json", dict(RECON_DOC, status="mismatch", mismatch_count=5))
            result = run_monitoring(root, "2026-12-29", write=False)
            kinds = [alert["kind"] for alert in result["new_alerts"]]
            self.assertEqual(kinds, ["recon_mismatch"])
            self.assertEqual(result["new_alerts"][0]["source_ref"], "recon:2026-12-29")

    def test_collect_checks_returns_all_nine_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            checks, candidates, context = collect_checks(root, AS_OF)
            self.assertEqual([check["name"] for check in checks], list(CHECK_NAMES))
            self.assertEqual(candidates, [])
            self.assertEqual(len(context["audit_events"]), 2)
            self.assertEqual(len(context["access"]["log"]), 2)


if __name__ == "__main__":
    unittest.main()
