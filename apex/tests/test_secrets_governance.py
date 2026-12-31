"""Tests for 10_governance/03_secrets_governance.

Real-capture (2026-12-30): no secret store on disk; 4 config-observed references
(2 vault refs in ops control plane secrets.yaml, 2 env auth refs in source
approvals), 0 feed refs, 0 rotation records, 0 leak findings across the real
record folders -> status unavailable.

Sab se ahem baatein:

    * references only: value-shaped key or non vault:///env: reference -> refused
    * no value ever: finding preview is masked, sha256 only, report self-scanned
    * create-only refs/rotations; differing collision refused, nothing written
    * rotation due: next_rotation_due = last_rotated + rotation_days, overdue -> fail + alert
    * no look-ahead: future last_rotated / rotated_at refused, scan skips future records
    * honest unavailable: no store -> unavailable + secret_store_unavailable, not "clean"
    * real data run: 4 observed refs, leak scan 0 findings, unavailable
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "03_secrets_governance"))

from records import (  # noqa: E402
    SCHEMAS,
    SECRET_REF,
    SECRET_REPORT,
    SECRET_ROTATION,
)
from secrets_governance import (  # noqa: E402
    SecretError,
    apply_rotations,
    build_ref,
    build_report,
    build_rotation,
    check_ref_conflicts,
    discover_config_refs,
    is_reference,
    load_egress_allowlist,
    looks_high_entropy,
    mask_value,
    record_ref,
    record_rotation,
    rotation_due_entries,
    scan_records,
    scan_string,
    secret_id_for,
)

RUN_TOOL = APEX / "_tools" / "run_secrets_governance.py"
AS_OF = "2026-12-30"


def run_tool(*extra):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL), "--date", AS_OF, *extra],
        cwd=str(APEX),
        capture_output=True,
        text=True,
    )


def feed_item(**overrides):
    item = {
        "name": "fred_api_key",
        "reference": "vault://apex/providers/fred",
        "owner": "human:abubakar",
        "purpose": "FRED API key",
        "scope": ["provider:fred"],
        "rotation_days": 30,
        "last_rotated": "2026-12-01T00:00:00Z",
    }
    item.update(overrides)
    return item


def write_feed(directory, name, items):
    path = Path(directory) / name
    path.write_text(json.dumps(items), encoding="utf-8")
    return str(path)


class SchemaAndReferenceTests(unittest.TestCase):
    def test_schemas_registered(self):
        for schema in (SECRET_REF, SECRET_ROTATION, SECRET_REPORT):
            self.assertIn(schema, SCHEMAS)

    def test_reference_shape(self):
        self.assertTrue(is_reference("vault://apex/providers/fred"))
        self.assertTrue(is_reference("env:FRED_API_KEY"))
        self.assertFalse(is_reference("fred-api-key-value"))
        self.assertFalse(is_reference("env:lower_case"))
        self.assertFalse(is_reference("http://example.com/key"))
        self.assertFalse(is_reference(""))

    def test_secret_id_deterministic(self):
        a = secret_id_for("fred_api_key", "vault://apex/providers/fred")
        b = secret_id_for("fred_api_key", "vault://apex/providers/fred")
        c = secret_id_for("fred_api_key", "env:FRED_API_KEY")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertTrue(a.startswith("sec-"))

    def test_build_ref_feed(self):
        ref = build_ref(feed_item(), AS_OF, origin="feed")
        self.assertEqual(ref["schema"], SECRET_REF)
        self.assertEqual(ref["status"], "active")
        self.assertEqual(ref["next_rotation_due"], "2026-12-31T00:00:00Z")
        self.assertEqual(ref["secret_id"], secret_id_for("fred_api_key", "vault://apex/providers/fred"))

    def test_build_ref_rejects_value_shaped_key(self):
        for key in ("value", "secret", "token", "password", "api_key", "key", "credential"):
            item = feed_item()
            item[key] = "not allowed"
            with self.assertRaises(SecretError):
                build_ref(item, AS_OF)
        nested = feed_item(metadata={"api_key": "x"})
        with self.assertRaises(SecretError):
            build_ref(nested, AS_OF)

    def test_build_ref_rejects_raw_value_reference(self):
        with self.assertRaises(SecretError):
            build_ref(feed_item(reference="sk-live-0123456789abcdef"), AS_OF)
        with self.assertRaises(SecretError):
            build_ref(feed_item(reference="plain_api_key_123"), AS_OF)

    def test_build_ref_rejects_future_last_rotated(self):
        with self.assertRaises(SecretError):
            build_ref(feed_item(last_rotated="2027-01-02T00:00:00Z"), AS_OF)

    def test_build_ref_rejects_bad_rotation_days(self):
        with self.assertRaises(SecretError):
            build_ref(feed_item(rotation_days=0), AS_OF)
        with self.assertRaises(SecretError):
            build_ref(feed_item(rotation_days="30"), AS_OF)

    def test_build_ref_feed_without_rotation_is_unverified(self):
        item = feed_item()
        del item["last_rotated"]
        del item["rotation_days"]
        ref = build_ref(item, AS_OF)
        self.assertEqual(ref["status"], "unverified")
        self.assertIsNone(ref["next_rotation_due"])


class ObservedConfigRefsTests(unittest.TestCase):
    def test_real_config_refs(self):
        refs = discover_config_refs(APEX, AS_OF)
        self.assertEqual(len(refs), 4)
        by_name = {ref["name"]: ref for ref in refs}
        self.assertEqual(
            set(by_name),
            {"fred.api_key", "tradingview.api_key", "fred.auth", "mt5.auth"},
        )
        self.assertEqual(by_name["fred.api_key"]["reference"], "vault://apex/providers/fred")
        self.assertEqual(by_name["tradingview.api_key"]["reference"], "vault://apex/providers/tradingview")
        self.assertEqual(by_name["fred.auth"]["reference"], "env:FRED_API_KEY")
        self.assertEqual(by_name["mt5.auth"]["reference"], "env:MT5_TERMINAL_PATH")
        for ref in refs:
            self.assertEqual(ref["origin"], "config_observed")
            self.assertEqual(ref["status"], "unverified")
            self.assertIsNone(ref["last_rotated"])
            self.assertIsNone(ref["next_rotation_due"])
            self.assertTrue(is_reference(ref["reference"]))


class RotationTests(unittest.TestCase):
    def test_rotation_updates_last_rotated(self):
        ref = build_ref(feed_item(last_rotated="2026-10-01T00:00:00Z"), AS_OF)
        self.assertEqual(ref["status"], "overdue")
        rotation = build_rotation(
            {"secret_id": ref["secret_id"], "rotated_at": "2026-12-20T00:00:00Z", "actor": "human:abubakar"},
            AS_OF,
            {ref["secret_id"]},
        )
        updated = apply_rotations([ref], {rotation["rotation_id"]: rotation}, AS_OF)[0]
        self.assertEqual(updated["last_rotated"], "2026-12-20T00:00:00Z")
        self.assertEqual(updated["status"], "active")
        self.assertEqual(updated["next_rotation_due"], "2027-01-19T00:00:00Z")

    def test_rotation_future_refused(self):
        ref = build_ref(feed_item(), AS_OF)
        with self.assertRaises(SecretError):
            build_rotation(
                {"secret_id": ref["secret_id"], "rotated_at": "2027-01-01T00:00:00Z", "actor": "human:abubakar"},
                AS_OF,
                {ref["secret_id"]},
            )

    def test_rotation_unknown_secret_refused(self):
        with self.assertRaises(SecretError):
            build_rotation(
                {"secret_id": "sec-unknown", "rotated_at": "2026-12-20T00:00:00Z", "actor": "human:abubakar"},
                AS_OF,
                set(),
            )

    def test_overdue_rotation_due_entry(self):
        ref = build_ref(feed_item(last_rotated="2026-10-01T00:00:00Z"), AS_OF)
        due = rotation_due_entries([ref], AS_OF)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["alert"], "secret_rotation_overdue")
        self.assertEqual(due[0]["secret_id"], ref["secret_id"])
        self.assertGreaterEqual(due[0]["days_overdue"], 0)

    def test_no_look_ahead_rotation_applied(self):
        ref = build_ref(feed_item(last_rotated="2026-10-01T00:00:00Z"), "2026-12-15")
        rotation = build_rotation(
            {"secret_id": ref["secret_id"], "rotated_at": "2026-12-20T00:00:00Z", "actor": "human:abubakar"},
            "2026-12-30",
            {ref["secret_id"]},
        )
        updated = apply_rotations([ref], {rotation["rotation_id"]: rotation}, "2026-12-15")[0]
        self.assertEqual(updated["last_rotated"], "2026-10-01T00:00:00Z")


class ImmutabilityTests(unittest.TestCase):
    def test_record_ref_create_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref = build_ref(feed_item(), AS_OF)
            self.assertEqual(record_ref(tmp, ref), "written")
            self.assertEqual(record_ref(tmp, ref), "duplicate")
            changed = build_ref(feed_item(owner="human:someone_else"), AS_OF)
            with self.assertRaises(SecretError):
                record_ref(tmp, changed)

    def test_conflict_detected(self):
        existing = {build_ref(feed_item(), AS_OF)["secret_id"]: build_ref(feed_item(), AS_OF)}
        conflicts = check_ref_conflicts(existing, [build_ref(feed_item(purpose="other"), AS_OF)])
        self.assertEqual(len(conflicts), 1)

    def test_record_rotation_create_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref = build_ref(feed_item(), AS_OF)
            rotation = build_rotation(
                {"secret_id": ref["secret_id"], "rotated_at": "2026-12-20T00:00:00Z", "actor": "human:abubakar"},
                AS_OF,
                {ref["secret_id"]},
            )
            self.assertEqual(record_rotation(tmp, rotation), "written")
            self.assertEqual(record_rotation(tmp, rotation), "duplicate")


class LeakScanTests(unittest.TestCase):
    def test_pattern_rules(self):
        self.assertTrue(scan_string("bearer " + "A" * 20, "note"))
        self.assertTrue(scan_string("key sk-" + "a1B2" * 6, "note"))
        self.assertTrue(scan_string("AKIA" + "ABCDEFGHIJKLMNOP", "note"))
        self.assertTrue(scan_string("ghp_" + "a1B2" * 8, "note"))
        self.assertTrue(scan_string("token=abc12345XYZ", "note"))
        self.assertFalse(scan_string("vault://apex/providers/fred", "reference"))
        self.assertFalse(scan_string("env:FRED_API_KEY", "reference"))
        self.assertFalse(scan_string('"api_key": "vault://apex/providers/fred"', "note"))

    def test_entropy_rule(self):
        self.assertTrue(looks_high_entropy("aB3dE6fG9hJ2kL5mN8pQ1rS4tU7vW0xY"))
        self.assertFalse(looks_high_entropy("a" * 40))
        self.assertFalse(looks_high_entropy("0123456789abcdef" * 3))
        self.assertFalse(looks_high_entropy("accuracy_calibration_error_EURUSD_1m"))
        self.assertFalse(looks_high_entropy("09_learning_eval/CONTEXT.md"))
        self.assertEqual(scan_string("aB3dE6fG9hJ2kL5mN8pQ1rS4tU7vW0xY", "case_id"), [])

    def test_finding_is_masked(self):
        secret = "sk-" + "Qz7" * 8
        hits = scan_string(secret, "note")
        self.assertTrue(hits)
        preview = mask_value(secret)
        self.assertNotIn(secret, preview)
        self.assertIn("…", preview)

    def test_real_records_clean(self):
        scan = scan_records(APEX, AS_OF)
        self.assertGreater(scan["scanned"], 50)
        self.assertEqual(scan["findings"], [])
        self.assertTrue(scan["targets"])

    def test_report_self_scan_rejects_secret(self):
        report = {
            "as_of": AS_OF,
            "status": "unavailable",
            "inventory_status": "unavailable",
            "references": [],
            "rotation_due": [],
            "egress_allowlist": {"status": "unavailable", "hosts": []},
            "leak_scan": {"scanned": 0, "findings": [], "targets": []},
            "checks": [],
            "reason": "secret_store_unavailable",
            "spec": {"note": "sk-" + "Qz7" * 8},
            "limits": {},
        }
        from secrets_governance import assert_no_value_leak

        with self.assertRaises(SecretError):
            assert_no_value_leak(report)


class ReportTests(unittest.TestCase):
    def test_unavailable_without_feed(self):
        refs = discover_config_refs(APEX, AS_OF)
        egress = load_egress_allowlist(APEX)
        leak_scan = {"scanned": 0, "records_scanned": 0, "findings": [], "targets": []}
        report = build_report(AS_OF, refs, {}, egress, leak_scan, 0)
        self.assertEqual(report["schema"], SECRET_REPORT)
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["reason"], "secret_store_unavailable")
        self.assertEqual(report["references_observed"], 4)
        self.assertEqual(report["rotation_due"], [])
        self.assertEqual(egress["status"], "unavailable")
        checks = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(checks["reference_only"], "pass")
        self.assertEqual(checks["value_key_absent"], "pass")
        self.assertEqual(checks["rotation_current"], "unavailable")
        self.assertEqual(checks["egress_allowlist"], "unavailable")
        self.assertEqual(checks["leak_scan_clean"], "pass")

    def test_available_with_feed(self):
        ref = build_ref(feed_item(), AS_OF)
        egress = {"status": "unavailable", "hosts": [], "reason": "absent"}
        leak_scan = {"scanned": 1, "records_scanned": 1, "findings": [], "targets": []}
        report = build_report(AS_OF, [ref], {}, egress, leak_scan, 1)
        self.assertEqual(report["status"], "available")
        self.assertIsNone(report["reason"])
        checks = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(checks["rotation_current"], "pass")


class RunToolRealDataTests(unittest.TestCase):
    def test_real_data_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_tool("--out-dir", tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("4 ref(s) (4 observed, 0 feed)", result.stdout)
            self.assertIn("status: unavailable (secret_store_unavailable)", result.stdout)
            self.assertIn("leak scan: 0 finding(s)", result.stdout)
            report = json.loads((Path(tmp) / "secrets" / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], SECRET_REPORT)
            self.assertEqual(report["status"], "unavailable")
            self.assertEqual(len(report["references"]), 4)
            for ref in report["references"]:
                self.assertEqual(ref["schema"], SECRET_REF)
            inventory = json.loads((Path(tmp) / "secrets" / "inventory.json").read_text(encoding="utf-8"))
            self.assertEqual(len(inventory), 4)
            self.assertEqual(len(list((Path(tmp) / "secrets" / "refs").glob("*.json"))), 4)

    def test_rerun_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = run_tool("--out-dir", tmp)
            self.assertEqual(first.returncode, 0)
            second = run_tool("--out-dir", tmp)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("+0 ref file(s) written (4 existing)", second.stdout)

    def test_value_shaped_feed_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = write_feed(tmp, "bad.json", [feed_item(value="raw-secret-value")])
            out = Path(tmp) / "out"
            result = run_tool("--out-dir", str(out), "--secrets", feed)
            self.assertEqual(result.returncode, 2)
            self.assertIn("value-shaped key", result.stdout)
            self.assertFalse((out / "secrets").exists())

    def test_overdue_and_rotation_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = write_feed(tmp, "refs.json", [feed_item(last_rotated="2026-10-01T00:00:00Z")])
            result = run_tool("--out-dir", str(out), "--secrets", feed)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((out / "secrets" / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "available")
            self.assertEqual(len(report["rotation_due"]), 1)
            self.assertEqual(report["rotation_due"][0]["alert"], "secret_rotation_overdue")
            checks = {check["name"]: check["status"] for check in report["checks"]}
            self.assertEqual(checks["rotation_current"], "fail")

            secret_id = secret_id_for("fred_api_key", "vault://apex/providers/fred")
            rotation_feed = write_feed(
                tmp,
                "rotations.json",
                [{"secret_id": secret_id, "rotated_at": "2026-12-20T00:00:00Z", "actor": "human:abubakar"}],
            )
            rotated = run_tool("--out-dir", str(out), "--rotation", rotation_feed)
            self.assertEqual(rotated.returncode, 0, rotated.stderr)
            report = json.loads((out / "secrets" / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["rotation_due"], [])
            checks = {check["name"]: check["status"] for check in report["checks"]}
            self.assertEqual(checks["rotation_current"], "pass")
            self.assertEqual(len(list((out / "secrets" / "rotations").glob("*.json"))), 1)

    def test_conflicting_ref_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = write_feed(tmp, "refs.json", [feed_item()])
            self.assertEqual(run_tool("--out-dir", str(out), "--secrets", feed).returncode, 0)
            conflict = write_feed(tmp, "conflict.json", [feed_item(owner="human:other")])
            result = run_tool("--out-dir", str(out), "--secrets", conflict)
            self.assertEqual(result.returncode, 1)
            self.assertIn("different content", result.stdout)

    def test_future_rotation_feed_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            feed = write_feed(tmp, "refs.json", [feed_item()])
            self.assertEqual(run_tool("--out-dir", str(out), "--secrets", feed).returncode, 0)
            secret_id = secret_id_for("fred_api_key", "vault://apex/providers/fred")
            rotation_feed = write_feed(
                tmp,
                "rotations.json",
                [{"secret_id": secret_id, "rotated_at": "2027-01-05T00:00:00Z", "actor": "human:abubakar"}],
            )
            result = run_tool("--out-dir", str(out), "--rotation", rotation_feed)
            self.assertEqual(result.returncode, 2)
            self.assertIn("after as_of", result.stdout)


if __name__ == "__main__":
    unittest.main()
