"""Tests for 10_governance/07_backup_dr.

Sab se ahem baatein:

    * schemas: four records (manifest, restore test, recovery plan, restart auth)
      are registered and validate
    * verify, do not trust: manifest digests are recomputed from disk; a missing
      file, changed digest or chain-head mismatch fails integrity
    * fail-closed restart: an authorized restart needs all 8 preconditions; one
      miss blocks it with a reason code
    * human signs: restart approval and restore tests reject llm / agent /
      service actors
    * immutability: manifests, restore tests and plans are create-only; a
      differing collision is a conflict (exit 1)
    * no invented numbers: rpo/rto null without a plan, restore pass rate null
      with zero tests
    * look-ahead: only inputs dated <= as_of are read
    * real captures: today the workspace is no_backups, restart blocked with
      audit chain ok, broker reconciled, kill switch readable, mode paper
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "07_backup_dr"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "10_audit"))

import audit_ledger  # noqa: E402
from records import (  # noqa: E402
    BACKUP_MANIFEST,
    BACKUP_RESTORE_TEST,
    DR_PLAN,
    DR_RESTART_AUTH,
    SCHEMAS,
    stamp,
    validate,
)
import backup_dr  # noqa: E402
from backup_dr import (  # noqa: E402
    AUTH_STATUSES,
    BackupConflict,
    BackupFeedError,
    COMPONENT_DIR,
    PRECONDITIONS,
    BackupError,
    audit_state,
    backup_id_for,
    build_plan,
    build_restart_auth,
    build_restore_test,
    canonical_json,
    date_part,
    default_as_of,
    digest_file,
    file_rows,
    is_human_actor,
    latest_recon,
    normalise_approval,
    normalise_manifest_candidate,
    normalise_plan_candidate,
    normalise_restore_candidate,
    parse_ts,
    plan_id_for,
    restore_test_id_for,
    run_backup_dr,
    state_inventory,
    verify_manifest,
    write_immutable,
    check_conflict,
)

AS_OF = "2026-12-30"
MODE_REL = "08_risk_execution/09_mode_gate/state/mode.json"


def write_path(root, relative, payload):
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, (dict, list)):
        path.write_text(json.dumps(payload), encoding="utf-8")
    else:
        path.write_text(payload, encoding="utf-8")
    return path


def make_apex(tmp, *, recon_status="no_book", mode="paper", kill_status="clear", live_allowed=False):
    """A tiny apex tree that can satisfy every restart precondition."""
    root = Path(tmp) / "apex"
    audit_dir = root / "08_risk_execution" / "10_audit" / "audit"
    audit_ledger.append_event(
        audit_dir,
        type="mode_change",
        ts="2026-12-29T10:00:00Z",
        actor="service:mode_gate",
        payload={"from": None, "to": "paper"},
        mode="paper",
    )
    write_path(
        root,
        MODE_REL,
        {"as_of": "2026-12-29T10:00:00+00:00", "mode": mode, "live_allowed": live_allowed},
    )
    write_path(
        root,
        "08_risk_execution/08_kill_switch/state/kill_switch.json",
        {"as_of": "2026-12-29", "available": True, "status": kill_status, "armed": kill_status == "armed"},
    )
    write_path(
        root,
        "08_risk_execution/07_position_reconciliation/recon/2026-12-29.json",
        {
            "as_of": "2026-12-29",
            "available": True,
            "status": recon_status,
            "mismatch_count": 0 if recon_status in ("clean", "no_book") else 1,
            "internal_open_orders": [],
        },
    )
    return root


def manifest_feed(root, created_at="2026-12-29T12:00:00Z", chain_head=None, paths=None):
    paths = paths or [MODE_REL]
    sources = []
    for relative in paths:
        sha, size = digest_file(Path(root) / relative)
        sources.append({"path": relative, "sha256": sha, "bytes": size})
    feed = {"created_at": created_at, "sources": sources}
    if chain_head is not None:
        feed["chain_head"] = chain_head
    return feed


def full_feeds(root, as_of=AS_OF):
    """Manifest + restore pass + plan + human approval for a temp apex tree."""
    head = audit_state(root, as_of)["head_hash"]
    manifest = manifest_feed(root, chain_head=head)
    candidate = normalise_manifest_candidate(manifest, as_of)
    restore = {
        "backup_id": candidate["backup_id"],
        "tested_at": "2026-12-29T13:00:00Z",
        "performed_by": "human:abubakar",
        "restored": [
            {"path": source["path"], "sha256": source["sha256"]} for source in candidate["sources"]
        ],
    }
    plan = {
        "owner": "human:abubakar",
        "rpo_target": 60,
        "rto_target": 240,
        "updated_at": "2026-12-29T09:00:00Z",
    }
    approval = {
        "approved_by": "human:abubakar",
        "approved_at": "2026-12-29T14:00:00Z",
        "backup_id": candidate["backup_id"],
    }
    return {
        "backup_id": candidate["backup_id"],
        "backup": [manifest],
        "restore": [restore],
        "plan": [plan],
        "approval": approval,
    }


def check_by_name(auth, name):
    return next(check for check in auth["checks"] if check["name"] == name)


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        for schema in (BACKUP_MANIFEST, BACKUP_RESTORE_TEST, DR_PLAN, DR_RESTART_AUTH):
            self.assertIn(schema, SCHEMAS)

    def test_manifest_validates_and_requires_keys(self):
        payload = {
            "backup_id": "bk-abc123",
            "created_at": "2026-12-29T12:00:00Z",
            "sources": [],
            "total_bytes": 0,
            "chain_head": None,
            "integrity_ok": False,
            "status": "integrity_failed",
            "missing": [],
            "mismatched": [],
            "spec": {},
            "limits": {},
        }
        record = validate(stamp(payload, BACKUP_MANIFEST))
        self.assertEqual(record["schema"], BACKUP_MANIFEST)
        self.assertEqual(record["schema_version"], 1)
        broken = dict(payload)
        del broken["sources"]
        with self.assertRaises(ValueError):
            validate(stamp(broken, BACKUP_MANIFEST))

    def test_restore_test_validates_and_nullable_performer(self):
        payload = {
            "test_id": "rt-abc",
            "backup_id": "bk-abc",
            "tested_at": "2026-12-29T13:00:00Z",
            "status": "fail",
            "matched": False,
            "mismatches": [],
            "performed_by": None,
            "spec": {},
        }
        record = validate(stamp(payload, BACKUP_RESTORE_TEST))
        self.assertEqual(record["schema"], BACKUP_RESTORE_TEST)

    def test_plan_allows_null_targets(self):
        payload = {
            "plan_id": "plan-abc",
            "rpo_target": None,
            "rto_target": None,
            "restart_preconditions": list(PRECONDITIONS),
            "updated_at": "2026-12-30T00:00:00Z",
            "owner": "human:abubakar",
            "spec": {},
            "limits": {},
        }
        record = validate(stamp(payload, DR_PLAN))
        self.assertIsNone(record["rpo_target"])
        self.assertIsNone(record["rto_target"])

    def test_restart_auth_allows_null_authorizer(self):
        payload = {
            "as_of": AS_OF,
            "status": "blocked",
            "passed": False,
            "checks": [],
            "authorized_by": None,
            "blocked_by": [],
            "spec": {},
            "limits": {},
        }
        record = validate(stamp(payload, DR_RESTART_AUTH))
        self.assertEqual(record["schema"], DR_RESTART_AUTH)


class PrimitiveTests(unittest.TestCase):
    def test_date_and_timestamp_helpers(self):
        self.assertEqual(date_part("2026-12-30T10:00:00Z"), "2026-12-30")
        self.assertIsNone(date_part("nope"))
        self.assertIsNotNone(parse_ts("2026-12-30T10:00:00Z"))
        self.assertIsNone(parse_ts("not-a-time"))
        self.assertTrue(backup_dr.within_as_of("2026-12-30T23:00:00Z", "2026-12-30"))
        self.assertFalse(backup_dr.within_as_of("2026-12-31T00:00:00Z", "2026-12-30"))

    def test_human_actor_check(self):
        self.assertTrue(is_human_actor("human:abubakar"))
        for actor in ("agent:research", "llm:claude", "service:backup", "bot", "particle-1", "model:x", "", None):
            self.assertFalse(is_human_actor(actor), actor)

    def test_digest_file_and_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_path(tmp, "a.jsonl", '{"a":1}\n\n{"a":2}\n')
            sha, size = digest_file(path)
            self.assertEqual(len(sha), 64)
            self.assertEqual(size, path.stat().st_size)
            self.assertEqual(file_rows(path), 2)
            doc = write_path(tmp, "b.json", {"a": 1})
            self.assertEqual(file_rows(doc), 1)
            bad = write_path(tmp, "c.json", "{not json")
            self.assertEqual(file_rows(bad), 0)


class IdentityTests(unittest.TestCase):
    def test_backup_id_is_deterministic_and_content_addressed(self):
        sources = [{"path": MODE_REL, "sha256": "a" * 64, "bytes": 10}]
        first = backup_id_for("2026-12-29T12:00:00Z", sources)
        second = backup_id_for("2026-12-29T12:00:00Z", sources)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("bk-"))
        changed = backup_id_for("2026-12-29T12:00:00Z", [dict(sources[0], sha256="b" * 64)])
        self.assertNotEqual(first, changed)

    def test_restore_test_and_plan_ids(self):
        self.assertTrue(restore_test_id_for("bk-1", "t", "human:a").startswith("rt-"))
        self.assertNotEqual(
            restore_test_id_for("bk-1", "t", "human:a"), restore_test_id_for("bk-1", "t", "human:b")
        )
        self.assertTrue(plan_id_for("human:a", 60, None, "t").startswith("plan-"))


class ManifestFeedTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 64
        self.base = {"created_at": "2026-12-29T12:00:00Z", "sources": [{"path": MODE_REL, "sha256": self.sha, "bytes": 10}]}

    def test_valid_feed_derives_backup_id(self):
        candidate = normalise_manifest_candidate(self.base, AS_OF)
        self.assertTrue(candidate["backup_id"].startswith("bk-"))
        self.assertIsNone(candidate["declared_chain_head"])

    def test_missing_created_at_rejected(self):
        bad = dict(self.base)
        del bad["created_at"]
        with self.assertRaises(BackupFeedError):
            normalise_manifest_candidate(bad, AS_OF)

    def test_empty_sources_rejected(self):
        with self.assertRaises(BackupFeedError):
            normalise_manifest_candidate(dict(self.base, sources=[]), AS_OF)

    def test_bad_sha_rejected(self):
        with self.assertRaises(BackupFeedError):
            normalise_manifest_candidate(
                dict(self.base, sources=[{"path": MODE_REL, "sha256": "xyz", "bytes": 10}]), AS_OF
            )

    def test_absolute_and_parent_paths_rejected(self):
        for path in ("/etc/passwd", "../outside.json", "C:/state.json", "a/../../b.json"):
            with self.assertRaises(BackupFeedError):
                normalise_manifest_candidate(
                    dict(self.base, sources=[{"path": path, "sha256": self.sha, "bytes": 10}]), AS_OF
                )

    def test_non_state_suffix_rejected(self):
        with self.assertRaises(BackupFeedError):
            normalise_manifest_candidate(
                dict(self.base, sources=[{"path": "README.md", "sha256": self.sha, "bytes": 10}]), AS_OF
            )

    def test_negative_bytes_rejected(self):
        with self.assertRaises(BackupFeedError):
            normalise_manifest_candidate(
                dict(self.base, sources=[{"path": MODE_REL, "sha256": self.sha, "bytes": -1}]), AS_OF
            )

    def test_duplicate_paths_rejected(self):
        source = {"path": MODE_REL, "sha256": self.sha, "bytes": 10}
        with self.assertRaises(BackupFeedError):
            normalise_manifest_candidate(dict(self.base, sources=[source, dict(source)]), AS_OF)

    def test_bad_backup_id_rejected(self):
        with self.assertRaises(BackupFeedError):
            normalise_manifest_candidate(dict(self.base, backup_id="has space"), AS_OF)

    def test_future_manifest_skipped(self):
        self.assertIsNone(normalise_manifest_candidate(dict(self.base, created_at="2026-12-31T00:00:00Z"), AS_OF))


class ManifestVerifyTests(unittest.TestCase):
    def test_verified_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            head = audit_state(root, AS_OF)["head_hash"]
            feed = manifest_feed(root, chain_head=head)
            record = verify_manifest(normalise_manifest_candidate(feed, AS_OF), root, head)
            self.assertTrue(record["integrity_ok"])
            self.assertEqual(record["status"], "verified")
            self.assertTrue(record["chain_head_ok"])
            self.assertEqual(record["missing"], [])
            self.assertEqual(record["mismatched"], [])
            self.assertEqual(record["chain_head"], head)
            self.assertEqual(record["total_bytes"], (root / MODE_REL).stat().st_size)
            self.assertEqual(record["sources"][0]["rows"], 1)

    def test_missing_file_fails_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feed = manifest_feed(root)
            (root / MODE_REL).unlink()
            record = verify_manifest(normalise_manifest_candidate(feed, AS_OF), root, None)
            self.assertFalse(record["integrity_ok"])
            self.assertEqual(record["status"], "integrity_failed")
            self.assertEqual(record["missing"], [MODE_REL])
            self.assertFalse(record["sources"][0]["present"])

    def test_changed_digest_fails_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feed = manifest_feed(root)
            path = root / MODE_REL
            path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
            record = verify_manifest(normalise_manifest_candidate(feed, AS_OF), root, None)
            self.assertFalse(record["integrity_ok"])
            self.assertEqual(record["status"], "integrity_failed")
            self.assertEqual(len(record["mismatched"]), 1)
            self.assertEqual(record["mismatched"][0]["path"], MODE_REL)

    def test_chain_head_mismatch_fails_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feed = manifest_feed(root, chain_head="f" * 64)
            head = audit_state(root, AS_OF)["head_hash"]
            record = verify_manifest(normalise_manifest_candidate(feed, AS_OF), root, head)
            self.assertFalse(record["chain_head_ok"])
            self.assertFalse(record["integrity_ok"])

    def test_no_declared_chain_head_is_not_a_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            head = audit_state(root, AS_OF)["head_hash"]
            record = verify_manifest(normalise_manifest_candidate(manifest_feed(root), AS_OF), root, head)
            self.assertTrue(record["chain_head_ok"])
            self.assertEqual(record["chain_head"], head)
            self.assertIsNone(record["declared_chain_head"])


class RestoreTestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_apex(self.tmp.name)
        self.manifest = verify_manifest(
            normalise_manifest_candidate(manifest_feed(self.root), AS_OF), self.root, None
        )
        self.source = self.manifest["sources"][0]

    def tearDown(self):
        self.tmp.cleanup()

    def restore(self, **overrides):
        payload = {
            "backup_id": self.manifest["backup_id"],
            "tested_at": "2026-12-29T13:00:00Z",
            "performed_by": "human:abubakar",
            "restored": [{"path": self.source["path"], "sha256": self.source["sha256"]}],
        }
        payload.update(overrides)
        return normalise_restore_candidate(payload, AS_OF)

    def test_matching_restore_passes(self):
        record = build_restore_test(self.restore(), self.manifest)
        self.assertTrue(record["matched"])
        self.assertEqual(record["status"], "pass")
        self.assertEqual(record["mismatches"], [])
        self.assertEqual(record["schema"], BACKUP_RESTORE_TEST)

    def test_digest_mismatch_fails(self):
        record = build_restore_test(self.restore(restored=[{"path": self.source["path"], "sha256": "b" * 64}]), self.manifest)
        self.assertFalse(record["matched"])
        self.assertEqual(record["status"], "fail")
        self.assertEqual(record["mismatches"][0]["reason"], "digest_mismatch")

    def test_missing_path_fails(self):
        record = build_restore_test(self.restore(restored=[]), self.manifest)
        self.assertEqual(record["status"], "fail")
        self.assertEqual(record["mismatches"][0]["reason"], "missing")
        self.assertIsNone(record["mismatches"][0]["got"])

    def test_unexpected_path_fails(self):
        extra = {"path": "08_risk_execution/09_mode_gate/state/extra.json", "sha256": "c" * 64}
        record = build_restore_test(self.restore(restored=[self.restore()["restored"][0], extra]), self.manifest)
        self.assertEqual(record["status"], "fail")
        self.assertEqual(record["mismatches"][0]["reason"], "unexpected")
        self.assertIsNone(record["mismatches"][0]["expected"])

    def test_non_human_performer_rejected(self):
        for actor in ("agent:x", "service:backup", "llm:claude", None, ""):
            with self.assertRaises(BackupFeedError):
                self.restore(performed_by=actor)

    def test_bad_sha_and_duplicate_path_rejected(self):
        with self.assertRaises(BackupFeedError):
            self.restore(restored=[{"path": self.source["path"], "sha256": "short"}])
        good = {"path": self.source["path"], "sha256": self.source["sha256"]}
        with self.assertRaises(BackupFeedError):
            self.restore(restored=[good, dict(good)])

    def test_future_restore_skipped(self):
        self.assertIsNone(self.restore(tested_at="2026-12-31T00:00:00Z"))

    def test_unknown_backup_rejected_by_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            with self.assertRaises(BackupFeedError):
                run_backup_dr(
                    self.root,
                    AS_OF,
                    write=False,
                    out_root=out,
                    restore_feed_items=[
                        {
                            "backup_id": "bk-doesnotexist",
                            "tested_at": "2026-12-29T13:00:00Z",
                            "performed_by": "human:abubakar",
                            "restored": [],
                        }
                    ],
                )


class PlanTests(unittest.TestCase):
    def test_null_targets_stay_null(self):
        record = build_plan(normalise_plan_candidate({"owner": "human:abubakar"}, AS_OF))
        self.assertIsNone(record["rpo_target"])
        self.assertIsNone(record["rto_target"])
        self.assertFalse(record["targets_defined"])
        self.assertEqual(record["restart_preconditions"], list(PRECONDITIONS))
        self.assertEqual(record["updated_at"], f"{AS_OF}T00:00:00Z")

    def test_targets_kept_when_defined(self):
        record = build_plan(normalise_plan_candidate({"owner": "human:a", "rpo_target": 15, "rto_target": 60}, AS_OF))
        self.assertEqual(record["rpo_target"], 15)
        self.assertEqual(record["rto_target"], 60)
        self.assertTrue(record["targets_defined"])

    def test_invalid_targets_rejected(self):
        for key, value in (("rpo_target", 0), ("rto_target", -5), ("rpo_target", "fast"), ("rto_target", True)):
            with self.assertRaises(BackupFeedError):
                normalise_plan_candidate({"owner": "human:a", key: value}, AS_OF)

    def test_owner_required(self):
        with self.assertRaises(BackupFeedError):
            normalise_plan_candidate({"rpo_target": 15}, AS_OF)

    def test_future_plan_skipped(self):
        self.assertIsNone(
            normalise_plan_candidate({"owner": "human:a", "updated_at": "2026-12-31T00:00:00Z"}, AS_OF)
        )

    def test_plan_id_deterministic(self):
        first = normalise_plan_candidate({"owner": "human:a", "rpo_target": 15}, AS_OF)
        second = normalise_plan_candidate({"owner": "human:a", "rpo_target": 15}, AS_OF)
        self.assertEqual(first["plan_id"], second["plan_id"])


class ApprovalTests(unittest.TestCase):
    def base(self, **overrides):
        payload = {
            "approved_by": "human:abubakar",
            "approved_at": "2026-12-29T14:00:00Z",
            "backup_id": "bk-abc",
        }
        payload.update(overrides)
        return payload

    def test_none_returns_none(self):
        self.assertIsNone(normalise_approval(None, AS_OF))

    def test_human_approval_accepted(self):
        record = normalise_approval(self.base(), AS_OF)
        self.assertEqual(record["approved_by"], "human:abubakar")

    def test_non_human_rejected(self):
        for actor in ("agent:x", "llm:claude", "service:backup", "bot", "human:"):
            with self.assertRaises(BackupFeedError):
                normalise_approval(self.base(approved_by=actor), AS_OF)

    def test_future_approval_rejected(self):
        with self.assertRaises(BackupFeedError):
            normalise_approval(self.base(approved_at="2026-12-31T00:00:00Z"), AS_OF)

    def test_backup_id_required(self):
        with self.assertRaises(BackupFeedError):
            normalise_approval({k: v for k, v in self.base().items() if k != "backup_id"}, AS_OF)


class RestartAuthTests(unittest.TestCase):
    def test_full_scenario_authorized(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            result = run_backup_dr(
                root,
                AS_OF,
                write=True,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            auth = result["restart_auth"]
            self.assertEqual(auth["status"], "authorized")
            self.assertTrue(auth["passed"])
            self.assertEqual(auth["passed_count"], len(PRECONDITIONS))
            self.assertEqual(auth["blocked_by"], [])
            self.assertEqual(auth["authorized_by"], "human:abubakar")
            self.assertEqual([check["name"] for check in auth["checks"]], list(PRECONDITIONS))
            self.assertEqual(auth["backup_id"], feeds["backup_id"])
            self.assertEqual(result["summary"]["status"], "verified")
            self.assertEqual(result["summary"]["restore_test_pass_rate"], 1.0)

    def test_no_backup_blocks_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            result = run_backup_dr(root, AS_OF, write=False)
            auth = result["restart_auth"]
            self.assertEqual(auth["status"], "blocked")
            self.assertFalse(auth["passed"])
            self.assertEqual(check_by_name(auth, "backup_verified")["reason"], "no_backup")
            self.assertEqual(check_by_name(auth, "restore_test_pass")["reason"], "restore_not_tested")
            self.assertEqual(check_by_name(auth, "recovery_plan_present")["reason"], "recovery_plan_missing")
            self.assertEqual(check_by_name(auth, "human_restart_approval")["reason"], "human_approval_missing")
            self.assertIn("no_backup", auth["blocked_by"])
            self.assertIn("restore_not_tested", auth["blocked_by"])
            self.assertIn("recovery_plan_missing", auth["blocked_by"])
            self.assertIn("human_approval_missing", auth["blocked_by"])
            self.assertIsNone(auth["authorized_by"])

    def test_failed_restore_blocks_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            feeds["restore"][0]["restored"] = []
            result = run_backup_dr(
                root,
                AS_OF,
                write=False,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            auth = result["restart_auth"]
            self.assertEqual(auth["status"], "blocked")
            self.assertEqual(check_by_name(auth, "restore_test_pass")["reason"], "restore_test_failed")

    def test_missing_plan_blocks_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            result = run_backup_dr(
                root,
                AS_OF,
                write=False,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                approval=feeds["approval"],
            )
            auth = result["restart_auth"]
            self.assertEqual(check_by_name(auth, "recovery_plan_present")["reason"], "recovery_plan_missing")
            self.assertEqual(auth["status"], "blocked")

    def test_approval_for_other_backup_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            feeds["approval"]["backup_id"] = "bk-someother"
            result = run_backup_dr(
                root,
                AS_OF,
                write=False,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            auth = result["restart_auth"]
            self.assertEqual(check_by_name(auth, "human_restart_approval")["reason"], "approval_backup_mismatch")
            self.assertEqual(auth["status"], "blocked")

    def test_mode_live_blocks_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp, mode="live", live_allowed=True)
            feeds = full_feeds(root)
            result = run_backup_dr(
                root,
                AS_OF,
                write=False,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            auth = result["restart_auth"]
            self.assertEqual(check_by_name(auth, "mode_default_paper")["reason"], "mode_not_paper")
            self.assertEqual(auth["status"], "blocked")

    def test_missing_mode_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            (root / MODE_REL).unlink()
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "mode_default_paper")["reason"], "mode_unavailable")

    def test_unreadable_kill_switch_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            write_path(root, "08_risk_execution/08_kill_switch/state/kill_switch.json", "{broken")
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "kill_switch_readable")["reason"], "kill_switch_unreadable")

    def test_armed_kill_switch_is_still_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp, kill_status="armed")
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertTrue(check_by_name(auth, "kill_switch_readable")["passed"])

    def test_recon_mismatch_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp, recon_status="mismatch")
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "broker_reconciled")["reason"], "recon_mismatch")

    def test_recon_missing_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            (root / "08_risk_execution/07_position_reconciliation/recon/2026-12-29.json").unlink()
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "broker_reconciled")["reason"], "recon_missing")

    def test_recon_stale_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            recon = root / "08_risk_execution/07_position_reconciliation/recon/2026-12-29.json"
            recon.rename(recon.parent / "2026-12-01.json")
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "broker_reconciled")["reason"], "recon_stale")

    def test_open_orders_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            write_path(
                root,
                "08_risk_execution/07_position_reconciliation/recon/2026-12-29.json",
                {
                    "as_of": "2026-12-29",
                    "available": True,
                    "status": "clean",
                    "mismatch_count": 0,
                    "internal_open_orders": [{"order_id": "o-1"}],
                },
            )
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "broker_reconciled")["reason"], "open_orders_present")

    def test_unreadable_recon_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            write_path(root, "08_risk_execution/07_position_reconciliation/recon/2026-12-29.json", "{broken")
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "broker_reconciled")["reason"], "recon_unreadable")

    def test_audit_chain_break_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            ledger = root / "08_risk_execution/10_audit/audit/2026-12.jsonl"
            lines = ledger.read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[0])
            record["payload"]["tampered"] = True
            lines[0] = json.dumps(record)
            ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "audit_chain_ok")["reason"], "audit_chain_broken")
            self.assertEqual(auth["status"], "blocked")

    def test_missing_audit_ledger_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            ledger = root / "08_risk_execution/10_audit/audit/2026-12.jsonl"
            ledger.unlink()
            audit = audit_state(root, AS_OF)
            self.assertFalse(audit["ok"])
            self.assertEqual(audit["reason"], "audit_ledger_missing")
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(check_by_name(auth, "audit_chain_ok")["reason"], "audit_ledger_missing")

    def test_no_state_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "empty"
            root.mkdir()
            auth = run_backup_dr(root, AS_OF, write=False)["restart_auth"]
            self.assertEqual(auth["status"], "unavailable")
            self.assertFalse(auth["passed"])

    def test_audit_prefix_ignores_events_after_as_of(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            audit_ledger.append_event(
                root / "08_risk_execution/10_audit/audit",
                type="error",
                ts="2026-12-31T01:00:00Z",
                actor="service:thing",
                payload={"error": "later"},
            )
            audit = audit_state(root, AS_OF)
            self.assertTrue(audit["ok"])
            self.assertEqual(audit["events"], 1)
            self.assertEqual(audit["ledger_events"], 2)


class ImmutabilityTests(unittest.TestCase):
    def test_write_immutable_same_is_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = build_plan(normalise_plan_candidate({"owner": "human:a"}, AS_OF))
            path = Path(tmp) / "plan.json"
            self.assertEqual(write_immutable(path, record), "written")
            self.assertEqual(write_immutable(path, record), "duplicate")

    def test_write_immutable_different_is_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = build_plan(normalise_plan_candidate({"owner": "human:a"}, AS_OF))
            path = Path(tmp) / "plan.json"
            write_immutable(path, record)
            other = build_plan(normalise_plan_candidate({"owner": "human:b"}, AS_OF))
            with self.assertRaises(BackupConflict):
                write_immutable(path, other)

    def test_check_conflict_raises_on_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = build_plan(normalise_plan_candidate({"owner": "human:a"}, AS_OF))
            path = Path(tmp) / "plan.json"
            write_immutable(path, record)
            other = build_plan(normalise_plan_candidate({"owner": "human:b"}, AS_OF))
            with self.assertRaises(BackupConflict):
                check_conflict(path, other)
            check_conflict(path, record)

    def test_run_conflict_on_plan_id_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            first = {"owner": "human:a", "plan_id": "plan-fixed1", "updated_at": "2026-12-29T09:00:00Z"}
            run_backup_dr(root, AS_OF, write=True, plan_feed_items=[first])
            second = {"owner": "human:b", "plan_id": "plan-fixed1", "updated_at": "2026-12-29T09:00:00Z"}
            with self.assertRaises(BackupConflict):
                run_backup_dr(root, AS_OF, write=True, plan_feed_items=[second])


class RunTests(unittest.TestCase):
    def test_writes_records_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            out = Path(tmp) / "out"
            first = run_backup_dr(
                root,
                AS_OF,
                write=True,
                out_root=out,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            self.assertEqual(first["written"]["manifests"], 1)
            self.assertEqual(first["written"]["restore_tests"], 1)
            self.assertEqual(first["written"]["plans"], 1)
            self.assertTrue((out / "backup" / "manifests" / f"{feeds['backup_id']}.json").exists())
            self.assertTrue((out / "dr" / "restart_auth" / f"{AS_OF}.json").exists())
            auth_file = json.loads((out / "dr" / "restart_auth" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(auth_file["status"], "authorized")
            second = run_backup_dr(
                root,
                AS_OF,
                write=True,
                out_root=out,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            self.assertEqual(second["written"]["manifests"], 0)
            self.assertEqual(second["duplicates"]["manifests"], 1)
            self.assertEqual(second["duplicates"]["restore_tests"], 1)
            self.assertEqual(second["duplicates"]["plans"], 1)
            self.assertEqual(second["restart_auth"]["status"], "authorized")

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            out = Path(tmp) / "out"
            feeds = full_feeds(root)
            run_backup_dr(
                root,
                AS_OF,
                write=False,
                out_root=out,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            self.assertFalse(out.exists())

    def test_summary_without_data_invents_no_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            summary = run_backup_dr(root, AS_OF, write=False)["summary"]
            self.assertEqual(summary["status"], "no_backups")
            self.assertEqual(summary["backups"], 0)
            self.assertEqual(summary["restore_tests"], 0)
            self.assertIsNone(summary["last_restore_test"])
            self.assertIsNone(summary["restore_test_pass_rate"])
            self.assertIsNone(summary["plan"])
            self.assertIsNone(summary["rpo_target"])
            self.assertIsNone(summary["rto_target"])

    def test_empty_sources_does_not_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feed = manifest_feed(root, paths=[MODE_REL])
            feed["sources"][0]["sha256"] = "0" * 64
            result = run_backup_dr(root, AS_OF, write=False, backup_feed_items=[feed])
            self.assertEqual(result["summary"]["status"], "integrity_failed")
            self.assertEqual(result["restart_auth"]["blocked_by"][0], "backup_integrity_failed")


class LookAheadTests(unittest.TestCase):
    def test_future_manifest_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feed = manifest_feed(root, created_at="2026-12-31T00:00:00Z")
            result = run_backup_dr(root, AS_OF, write=False, backup_feed_items=[feed])
            self.assertEqual(result["summary"]["backups"], 0)
            self.assertEqual(result["restart_auth"]["status"], "blocked")

    def test_future_restore_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            feeds["restore"][0]["tested_at"] = "2026-12-31T00:00:00Z"
            result = run_backup_dr(
                root,
                AS_OF,
                write=False,
                backup_feed_items=feeds["backup"],
                restore_feed_items=feeds["restore"],
                plan_feed_items=feeds["plan"],
                approval=feeds["approval"],
            )
            self.assertEqual(result["summary"]["restore_tests"], 0)
            self.assertEqual(result["restart_auth"]["status"], "blocked")

    def test_default_as_of_reads_latest_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            self.assertEqual(default_as_of(root), "2026-12-29")
            self.assertIsNone(default_as_of(Path(tmp) / "nothing"))


class InventoryTests(unittest.TestCase):
    def test_inventory_on_temp_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            items = state_inventory(root)
            paths = [item["path"] for item in items]
            self.assertEqual(paths, sorted(paths))
            self.assertIn(MODE_REL, paths)
            self.assertIn("08_risk_execution/10_audit/audit/2026-12.jsonl", paths)
            for item in items:
                self.assertEqual(len(item["sha256"]), 64)
                self.assertGreaterEqual(item["bytes"], 0)
            self.assertFalse(any(path.startswith(COMPONENT_DIR + "/") for path in paths))


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "_tools/run_backup_dr.py", *args],
            cwd=APEX,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_cli_real_dry_run(self):
        proc = self.run_cli("--date", AS_OF, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("status no_backups", proc.stdout)
        self.assertIn("restart: status blocked", proc.stdout)
        self.assertIn("check audit_chain_ok: pass", proc.stdout)
        self.assertIn("dry-run: nothing written", proc.stdout)

    def test_cli_bad_feed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = write_path(tmp, "bad.json", json.dumps({"created_at": "2026-12-29T12:00:00Z", "sources": []}))
            proc = self.run_cli("--date", AS_OF, "--backup", str(bad), "--dry-run")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("feed unusable", proc.stdout)

    def test_cli_agent_approval_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            approval = write_path(
                tmp,
                "approval.json",
                json.dumps(
                    {
                        "approved_by": "agent:research",
                        "approved_at": "2026-12-29T14:00:00Z",
                        "backup_id": "bk-abc",
                    }
                ),
            )
            proc = self.run_cli("--date", AS_OF, "--approve", str(approval), "--dry-run")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("human actor", proc.stdout)

    def test_cli_conflict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            backup_feed = write_path(tmp, "backup.json", json.dumps(feeds["backup"]))
            restore_feed = write_path(tmp, "restore.json", json.dumps(feeds["restore"]))
            plan_feed = write_path(tmp, "plan.json", json.dumps(feeds["plan"]))
            approval_feed = write_path(tmp, "approval.json", json.dumps(feeds["approval"]))
            out = Path(tmp) / "out"
            # write a conflicting plan file for the same deterministic plan_id
            plan = build_plan(normalise_plan_candidate(feeds["plan"][0], AS_OF))
            conflict_plan = dict(plan, owner="human:someone_else")
            write_path(out, f"dr/plans/{plan['plan_id']}.json", conflict_plan)
            proc = self.run_cli("--date", AS_OF, "--plan", str(plan_feed), "--out", str(out))
            # apex root is the real workspace; the temp plan is still new content for the same id
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("conflict", proc.stdout)

    def test_cli_writes_in_temp_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_apex(tmp)
            feeds = full_feeds(root)
            backup_feed = write_path(tmp, "backup.json", json.dumps(feeds["backup"]))
            approval_feed = write_path(tmp, "approval.json", json.dumps(feeds["approval"]))
            out = Path(tmp) / "out"
            # feeds reference the temp root's state paths, which do not exist under the real workspace
            proc = self.run_cli("--date", AS_OF, "--backup", str(backup_feed), "--out", str(out), "--dry-run")
            self.assertIn(proc.returncode, (0,))
            self.assertIn("dry-run: nothing written", proc.stdout)
            self.assertIn("state inventory", proc.stdout)


class RealCaptureTests(unittest.TestCase):
    """Real workspace state on 2026-12-30: no backups, restart blocked."""

    def setUp(self):
        self.result = run_backup_dr(APEX, AS_OF, write=False)

    def test_no_backups_today(self):
        summary = self.result["summary"]
        self.assertEqual(summary["status"], "no_backups")
        self.assertEqual(summary["backups"], 0)
        self.assertEqual(summary["restore_tests"], 0)
        self.assertIsNone(summary["last_restore_test"])
        self.assertIsNone(summary["restore_test_pass_rate"])
        self.assertIsNone(summary["plan"])
        self.assertIsNone(summary["rpo_target"])
        self.assertIsNone(summary["rto_target"])

    def test_restart_blocked_by_missing_evidence(self):
        auth = self.result["restart_auth"]
        self.assertEqual(auth["status"], "blocked")
        self.assertFalse(auth["passed"])
        self.assertIsNone(auth["authorized_by"])
        self.assertEqual(
            auth["blocked_by"],
            ["no_backup", "restore_not_tested", "recovery_plan_missing", "human_approval_missing"],
        )
        self.assertTrue(check_by_name(auth, "backup_verified")["passed"] is False)

    def test_real_state_checks_pass(self):
        auth = self.result["restart_auth"]
        self.assertTrue(check_by_name(auth, "audit_chain_ok")["passed"])
        self.assertTrue(check_by_name(auth, "broker_reconciled")["passed"])
        self.assertTrue(check_by_name(auth, "kill_switch_readable")["passed"])
        self.assertTrue(check_by_name(auth, "mode_default_paper")["passed"])
        self.assertGreaterEqual(auth["sources_checked"]["audit_chain"]["events"], 1)

    def test_real_state_inventory_is_non_empty(self):
        inventory = self.result["inventory"]
        self.assertGreater(len(inventory), 50)
        self.assertGreater(sum(item["bytes"] for item in inventory), 10000)
        paths = [item["path"] for item in inventory]
        self.assertIn("08_risk_execution/10_audit/audit/2026-12.jsonl", paths)
        self.assertIn(MODE_REL, paths)
        self.assertFalse(any(path.startswith(COMPONENT_DIR + "/") for path in paths))

    def test_restart_auth_record_is_valid(self):
        auth = self.result["restart_auth"]
        validate(auth)
        self.assertEqual(auth["schema"], DR_RESTART_AUTH)
        self.assertIn(auth["status"], AUTH_STATUSES)
        self.assertEqual(len(auth["checks"]), len(PRECONDITIONS))


if __name__ == "__main__":
    unittest.main()
