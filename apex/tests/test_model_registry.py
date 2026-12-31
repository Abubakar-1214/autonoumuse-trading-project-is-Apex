"""Tests for 10_governance/01_model_registry.

Sab se ahem baatein:

    * default deny: allowlist sirf deployment approved + artifact hash + training window +
      eval ref + human approval + approve + approved_at <= as_of + promotion record par
    * LLM / agent / system approval reject — insaan hi sign karta hai
    * entry_id deterministic; same input -> duplicate skip, differing collision refused
    * entries immutable (create-only); purana record kabhi overwrite nahi hota
    * artifact hash file ke sha256 se match; missing file -> hash null + entry blocked
    * no look-ahead: sources / approvals / training window as_of <= --date
    * real capture: 0 entries -> status registry_empty, counts 0, champions {},
      allowlist [], version_hash_coverage null; 09.06 candidate entry nahi banta
"""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "01_model_registry"))

from records import (  # noqa: E402
    NULLABLE_BY_SCHEMA,
    REGISTRY_ENTRY,
    REGISTRY_INDEX,
    SCHEMAS,
    stamp,
    validate,
)
from model_registry import (  # noqa: E402
    ALLOWLIST_ORDER,
    KINDS,
    RegistryError,
    allowlist_check,
    build_champions,
    build_entry,
    build_index,
    check_conflicts,
    file_digest,
    is_human_actor,
    load_entries,
    load_sources,
    make_entry_id,
    record_entry,
    resolve_champion,
    resolve_rollback,
    write_immutable,
    write_index,
)

RUN_TOOL = APEX / "_tools" / "run_model_registry.py"
REAL_CANDIDATES = APEX / "09_learning_eval" / "06_retraining_queue" / "candidates"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def run_tool(args, cwd=None):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL)] + list(args),
        cwd=str(cwd or APEX),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def make_artifact(tmp, data=b"apex-model-artifact-v1"):
    path = Path(tmp) / "artifacts" / "model.bin"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path, sha256_bytes(data)


def promo_state():
    return {
        "candidates": {
            "rc-79607e0eafff81c8": {
                "candidate_id": "rc-79607e0eafff81c8",
                "created_as_of": "2026-12-30",
                "training_window": {
                    "start": "2022-02-22",
                    "end": "2026-12-30",
                    "data_hash": "6af3a46e461274a32ea1e28eec20db5c125b5a50ba8fa289e91d5603e3fa74fa",
                    "rows": 1500,
                },
            }
        },
        "promotions": {
            "promo-1": {
                "promotion_id": "promo-1",
                "candidate_id": "rc-79607e0eafff81c8",
                "status": "promoted",
                "created_as_of": "2026-12-29",
            }
        },
    }


def full_item(tmp, **overrides):
    artifact, _ = make_artifact(tmp)
    item = {
        "kind": "model",
        "name": "apex-xau-model",
        "version": "1.0.0",
        "owner": "research",
        "purpose": "XAUUSD direction",
        "artifact": str(artifact),
        "training_window": {
            "start": "2022-02-22",
            "end": "2026-12-29",
            "data_hash": "abc123",
            "rows": 1500,
        },
        "lineage": {
            "parent_version": None,
            "derived_from": None,
            "candidate_id": "rc-79607e0eafff81c8",
            "promotion_id": "promo-1",
            "experiment_refs": ["exp-1"],
            "eval_refs": ["eval-2026-12-29"],
        },
        "deployment": {"status": "active", "activated_at": "2026-12-29", "rollback_ref": None},
        "risk_rating": "medium",
        "dependencies": [],
        "approval": {"approved_by": "alice", "approved_at": "2026-12-29", "decision": "approve"},
        "instrument": "XAUUSD",
        "strategy_id": None,
        "created_as_of": "2026-12-30",
    }
    item.update(overrides)
    return item


class SchemaRegistrationTests(unittest.TestCase):
    def test_registry_schemas_registered(self):
        self.assertIn(REGISTRY_ENTRY, SCHEMAS)
        self.assertIn(REGISTRY_INDEX, SCHEMAS)
        for key in ("entry_id", "kind", "name", "version", "owner", "purpose", "artifact", "training_window",
                    "lineage", "deployment", "dependencies", "approval", "created_as_of", "status", "reason"):
            self.assertIn(key, SCHEMAS[REGISTRY_ENTRY])
        for key in ("as_of", "status", "counts", "champions", "allowlist", "traceability", "entries", "reason",
                    "spec", "limits"):
            self.assertIn(key, SCHEMAS[REGISTRY_INDEX])
        for key in ("training_window", "approval", "reason", "risk_rating", "instrument", "strategy_id"):
            self.assertIn(key, NULLABLE_BY_SCHEMA[REGISTRY_ENTRY])

    def test_stamp_sets_schema_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = build_entry(full_item(tmp), root=APEX, state=promo_state(), as_of="2026-12-30")
        self.assertEqual(entry["schema"], REGISTRY_ENTRY)
        self.assertEqual(entry["schema_version"], 1)
        validate(entry)

    def test_human_actor_guard(self):
        for human in ("alice", "ops:alice", "Abubakar", "trader_1"):
            self.assertTrue(is_human_actor(human), human)
        for non_human in ("llm", "agent", "system", "bot", "model", "capy", "particle",
                          "llm:planner", "agent:capy", "auto:promote", "model:judge", None, ""):
            self.assertFalse(is_human_actor(non_human), non_human)


class EntryIdentityTests(unittest.TestCase):
    def test_entry_id_deterministic_and_sensitive(self):
        first = make_entry_id("model", "m", "1.0", "abc")
        self.assertEqual(first, make_entry_id("model", "m", "1.0", "abc"))
        self.assertTrue(first.startswith("reg-"))
        self.assertEqual(len(first), 20)
        self.assertNotEqual(first, make_entry_id("strategy", "m", "1.0", "abc"))
        self.assertNotEqual(first, make_entry_id("model", "m2", "1.0", "abc"))
        self.assertNotEqual(first, make_entry_id("model", "m", "1.1", "abc"))
        self.assertNotEqual(first, make_entry_id("model", "m", "1.0", "abd"))

    def test_build_entry_deterministic_and_hashes_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = full_item(tmp)
            artifact = Path(item["artifact"])
            expected_hash = file_digest(artifact)
            first = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
            second = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
        self.assertEqual(first, second)
        self.assertEqual(first["artifact"]["hash"], expected_hash)
        self.assertEqual(first["artifact"]["size"], len(b"apex-model-artifact-v1"))
        self.assertEqual(first["entry_id"], make_entry_id("model", "apex-xau-model", "1.0.0", expected_hash))
        self.assertEqual(first["status"], "allowlisted")
        self.assertTrue(first["deployment"]["allowlisted"])
        self.assertIsNone(first["reason"])

    def test_missing_artifact_hash_null_and_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = full_item(tmp, artifact=str(Path(tmp) / "nope.bin"))
            entry = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
        self.assertIsNone(entry["artifact"]["hash"])
        self.assertIsNone(entry["artifact"]["size"])
        self.assertEqual(entry["status"], "blocked")
        self.assertEqual(entry["reason"], "artifact_missing")
        self.assertFalse(entry["deployment"]["allowlisted"])

    def test_declared_hash_mismatch_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifact, _ = make_artifact(tmp)
            item = full_item(tmp, artifact={"path": str(artifact), "hash": "0" * 64, "signed": True})
            entry = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
        self.assertEqual(entry["status"], "blocked")
        self.assertEqual(entry["reason"], "artifact_hash_mismatch")
        self.assertTrue(entry["artifact"]["signed"])
        self.assertFalse(entry["deployment"]["allowlisted"])

    def test_training_window_copied_from_candidate_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = full_item(tmp, training_window=None)
            entry = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
        window = entry["training_window"]
        self.assertEqual(window["start"], "2022-02-22")
        self.assertEqual(window["end"], "2026-12-30")
        self.assertEqual(window["rows"], 1500)
        self.assertEqual(window["data_hash"], promo_state()["candidates"]["rc-79607e0eafff81c8"]["training_window"]["data_hash"])

    def test_training_window_future_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = full_item(tmp, training_window={
                "start": "2024-01-01", "end": "2027-01-01", "data_hash": "abc", "rows": 10,
            })
            entry = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
        self.assertEqual(entry["status"], "blocked")
        self.assertEqual(entry["reason"], "training_window_future")
        self.assertFalse(entry["deployment"]["allowlisted"])

    def test_unknown_kind_and_missing_fields_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RegistryError):
                build_entry(full_item(tmp, kind="weights"), root=APEX, state=promo_state(), as_of="2026-12-30")
            for missing in ("name", "version", "owner", "purpose", "created_as_of"):
                item = full_item(tmp)
                item.pop(missing)
                with self.assertRaises(RegistryError, msg=missing):
                    build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
            with self.assertRaises(RegistryError):
                build_entry(full_item(tmp, created_as_of="2026-12-31"), root=APEX, state=promo_state(), as_of="2026-12-30")

    def test_candidate_without_promotion_is_not_allowlisted(self):
        state = promo_state()
        state["promotions"] = {}
        with tempfile.TemporaryDirectory() as tmp:
            entry = build_entry(full_item(tmp), root=APEX, state=state, as_of="2026-12-30")
        self.assertEqual(entry["status"], "registered")
        self.assertEqual(entry["reason"], "promotion_record_present")
        self.assertFalse(entry["deployment"]["allowlisted"])


class AllowlistTests(unittest.TestCase):
    def entry(self, tmp, **overrides):
        return build_entry(full_item(tmp, **overrides), root=APEX, state=promo_state(), as_of="2026-12-30")

    def assert_reason(self, entry, expected):
        result = allowlist_check(
            entry,
            promotions=promo_state()["promotions"],
            as_of=entry["created_as_of"],
        )
        self.assertFalse(result["allowlisted"])
        self.assertEqual(result["reason"], expected)
        self.assertEqual(result["failed"][0], expected)
        self.assertFalse(entry["deployment"]["allowlisted"])

    def test_allowlist_order_is_fixed(self):
        bare_entry = {
            "kind": "model", "deployment": {}, "artifact": {}, "training_window": None,
            "lineage": {}, "approval": None, "created_as_of": "2026-12-30",
        }
        result = allowlist_check(bare_entry)
        self.assertEqual([row["name"] for row in result["checks"]], list(ALLOWLIST_ORDER))
        self.assertEqual(result["failed"], list(ALLOWLIST_ORDER))
        self.assertEqual(result["reason"], "deployment_approved")

    def test_full_pass_allowlisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = self.entry(tmp)
        result = allowlist_check(entry, promotions=promo_state()["promotions"], as_of="2026-12-30")
        self.assertTrue(result["allowlisted"])
        self.assertEqual(result["failed"], [])
        self.assertIsNone(result["reason"])
        self.assertEqual(entry["status"], "allowlisted")

    def test_deployment_not_approved_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            for status in ("candidate", "shadow", "retired", "rolled_back"):
                entry = self.entry(tmp, deployment={"status": status, "activated_at": None, "rollback_ref": None})
                self.assert_reason(entry, "deployment_approved")

    def test_missing_training_window_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = promo_state()
            state["candidates"] = {}
            entry = build_entry(full_item(tmp, training_window=None), root=APEX, state=state, as_of="2026-12-30")
            self.assert_reason(entry, "training_window_present")

    def test_missing_eval_ref_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = self.entry(tmp, lineage={
                "candidate_id": "rc-79607e0eafff81c8", "promotion_id": "promo-1",
                "experiment_refs": ["exp-1"], "eval_refs": [],
            })
            self.assert_reason(entry, "eval_ref_present")

    def test_missing_approval_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = self.entry(tmp, approval=None)
            self.assert_reason(entry, "approval_human")

    def test_non_human_approval_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for actor in ("llm:planner", "agent:capy", "auto:promoter", "system", "bot", "model:judge"):
                entry = self.entry(tmp, approval={
                    "approved_by": actor, "approved_at": "2026-12-29", "decision": "approve",
                })
                self.assert_reason(entry, "approval_human")

    def test_reject_decision_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = self.entry(tmp, approval={
                "approved_by": "alice", "approved_at": "2026-12-29", "decision": "reject",
            })
            self.assert_reason(entry, "approval_approved")

    def test_future_approval_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = self.entry(tmp, approval={
                "approved_by": "alice", "approved_at": "2026-12-31", "decision": "approve",
            })
            self.assert_reason(entry, "approval_not_future")

    def test_missing_promotion_record_blocks(self):
        state = promo_state()
        state["promotions"] = {}
        with tempfile.TemporaryDirectory() as tmp:
            entry = build_entry(full_item(tmp), root=APEX, state=state, as_of="2026-12-30")
            result = allowlist_check(entry, promotions={}, as_of="2026-12-30")
        self.assertFalse(result["allowlisted"])
        self.assertEqual(result["reason"], "promotion_record_present")
        self.assertEqual(entry["status"], "registered")
        self.assertEqual(entry["reason"], "promotion_record_present")
        self.assertFalse(entry["deployment"]["allowlisted"])

    def test_config_needs_no_window_eval_or_promotion(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = full_item(
                tmp,
                kind="config",
                name="risk-config",
                training_window=None,
                lineage={"eval_refs": [], "promotion_id": None},
                instrument=None,
                strategy_id=None,
            )
            entry = build_entry(item, root=APEX, state={"promotions": {}}, as_of="2026-12-30")
        self.assertEqual(entry["status"], "allowlisted")
        self.assertIsNone(entry["reason"])


class ImmutableTests(unittest.TestCase):
    def test_write_immutable_duplicate_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = build_entry(full_item(tmp), root=APEX, state=promo_state(), as_of="2026-12-30")
            path = Path(tmp) / f"{record['entry_id']}.json"
            with self.assertRaises(ValueError):
                write_immutable(path, {"a": 1})  # unstamped record never written
            self.assertFalse(path.exists())
            changed = dict(record)
            changed["purpose"] = "changed"
            self.assertEqual(write_immutable(path, record), "written")
            self.assertEqual(write_immutable(path, record), "duplicate")
            with self.assertRaises(RegistryError):
                write_immutable(path, changed)
            self.assertEqual(read_json(path), record)

    def test_entry_records_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries_dir = Path(tmp) / "registry" / "entries"
            item = full_item(tmp)
            record = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-30")
            self.assertEqual(record_entry(entries_dir, record), "written")
            self.assertEqual(record_entry(entries_dir, record), "duplicate")
            loaded = load_entries(entries_dir)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0], record)

            conflicting = build_entry(
                full_item(tmp, purpose="different purpose"),
                root=APEX, state=promo_state(), as_of="2026-12-30",
            )
            self.assertEqual(conflicting["entry_id"], record["entry_id"])
            problems = check_conflicts(entries_dir, [conflicting])
            self.assertEqual(len(problems), 1)
            with self.assertRaises(RegistryError):
                record_entry(entries_dir, conflicting)
            self.assertEqual(read_json(entries_dir / f"{record['entry_id']}.json"), record)
            self.assertEqual(check_conflicts(entries_dir, [record]), [])

    def test_load_entries_rejects_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries_dir = Path(tmp) / "entries"
            entries_dir.mkdir(parents=True)
            (entries_dir / "reg-broken.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(RegistryError):
                load_entries(entries_dir)
            (entries_dir / "reg-broken.json").write_text(json.dumps({"schema": "other"}), encoding="utf-8")
            with self.assertRaises(RegistryError):
                load_entries(entries_dir)


class IndexAndChampionTests(unittest.TestCase):
    def _write(self, entries_dir, record):
        record_entry(entries_dir, record)
        return record

    def test_empty_index_is_registry_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries_dir = Path(tmp) / "registry" / "entries"
            index = build_index(entries_dir, "2026-12-30", promotions={})
            path = write_index(entries_dir.parent, index)
            self.assertEqual(index["status"], "registry_empty")
            self.assertEqual(index["counts"], {"models": 0, "strategies": 0, "configs": 0, "allowlisted": 0})
            self.assertEqual(index["champions"], {})
            self.assertEqual(index["allowlist"], [])
            self.assertEqual(index["entries"], [])
            self.assertEqual(index["reason"], "registry_empty")
            self.assertEqual(index["traceability"], {
                "total": 0, "with_hash": 0, "with_training_window": 0, "with_eval_ref": 0,
                "version_hash_coverage": None,
            })
            validate(read_json(path))

    def test_index_counts_traceability_and_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries_dir = Path(tmp) / "registry" / "entries"
            allowed = self._write(entries_dir, build_entry(
                full_item(tmp), root=APEX, state=promo_state(), as_of="2026-12-30",
            ))
            blocked_item = full_item(tmp, artifact=str(Path(tmp) / "missing.bin"))
            blocked = self._write(entries_dir, build_entry(
                blocked_item, root=APEX, state=promo_state(), as_of="2026-12-30",
            ))
            index = build_index(entries_dir, "2026-12-30", promotions=promo_state()["promotions"])
            self.assertEqual(index["status"], "available")
            self.assertEqual(index["counts"]["models"], 2)
            self.assertEqual(index["counts"]["allowlisted"], 1)
            self.assertEqual(index["reason"], "allowlist_available")
            self.assertEqual(len(index["allowlist"]), 1)
            self.assertEqual(index["allowlist"][0]["entry_id"], allowed["entry_id"])
            self.assertEqual(index["traceability"]["total"], 2)
            self.assertEqual(index["traceability"]["with_hash"], 1)
            self.assertEqual(index["traceability"]["version_hash_coverage"], 0.5)
            rows = {row["entry_id"]: row for row in index["entries"]}
            self.assertTrue(rows[allowed["entry_id"]]["allowlisted"])
            self.assertFalse(rows[blocked["entry_id"]]["allowlisted"])
            self.assertEqual(rows[blocked["entry_id"]]["reason"], "artifact_missing")
            self.assertIn("XAUUSD", index["champions"])
            self.assertEqual(index["champions"]["XAUUSD"]["entry_id"], allowed["entry_id"])

    def test_entries_after_as_of_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries_dir = Path(tmp) / "registry" / "entries"
            item = full_item(tmp, created_as_of="2026-12-31")
            record = build_entry(item, root=APEX, state=promo_state(), as_of="2026-12-31")
            self._write(entries_dir, record)
            early = build_index(entries_dir, "2026-12-30", promotions=promo_state()["promotions"])
            late = build_index(entries_dir, "2026-12-31", promotions=promo_state()["promotions"])
            self.assertEqual(early["status"], "registry_empty")
            self.assertEqual(late["status"], "available")
            self.assertEqual(late["traceability"]["total"], 1)

    def test_champion_is_latest_active_allowlisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = promo_state()
            v1 = build_entry(
                full_item(
                    tmp,
                    version="1.0.0",
                    deployment={"status": "active", "activated_at": "2026-12-28", "rollback_ref": None},
                    approval={"approved_by": "alice", "approved_at": "2026-12-28", "decision": "approve"},
                ),
                root=APEX, state=state, as_of="2026-12-30",
            )
            v2_artifact, _ = make_artifact(tmp, b"apex-model-artifact-v2")
            v2 = build_entry(
                full_item(
                    tmp,
                    version="2.0.0",
                    artifact=str(v2_artifact),
                    deployment={"status": "active", "activated_at": "2026-12-30", "rollback_ref": v1["entry_id"]},
                ),
                root=APEX, state=state, as_of="2026-12-30",
            )
            self.assertNotEqual(v1["entry_id"], v2["entry_id"])
            self.assertEqual(v2["lineage"]["parent_version"], None)
            entries = [v1, v2]
            champion = resolve_champion(entries, instrument="XAUUSD", promotions=state["promotions"], as_of="2026-12-30")
            self.assertEqual(champion["entry_id"], v2["entry_id"])
            self.assertEqual(resolve_rollback(v2, entries)["entry_id"], v1["entry_id"])
            self.assertIsNone(resolve_champion(entries, instrument="EURUSD", promotions=state["promotions"], as_of="2026-12-30"))
            champions = build_champions(entries, promotions=state["promotions"], as_of="2026-12-30")
            self.assertEqual(champions["XAUUSD"]["entry_id"], v2["entry_id"])
            self.assertEqual(champions["XAUUSD"]["rollback_ref"], v1["entry_id"])

    def test_retired_version_is_not_champion(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = promo_state()
            old = build_entry(
                full_item(tmp, version="1.0.0", deployment={"status": "retired", "activated_at": None, "rollback_ref": None}),
                root=APEX, state=state, as_of="2026-12-30",
            )
            self.assertIsNone(resolve_champion([old], instrument="XAUUSD", promotions=state["promotions"], as_of="2026-12-30"))
            self.assertEqual(build_champions([old], promotions=state["promotions"], as_of="2026-12-30"), {})


class SourceLoadTests(unittest.TestCase):
    def test_real_sources_load(self):
        state = load_sources(APEX, "2026-12-30")
        self.assertEqual(state["as_of"], "2026-12-30")
        self.assertGreaterEqual(len(state["candidates"]), 1)
        self.assertIn("rc-79607e0eafff81c8", state["candidates"])
        self.assertEqual(state["promotions"], {})
        self.assertIsInstance(state["library_index"], dict)
        self.assertGreaterEqual(len(state["experiments"]), 33)
        self.assertEqual(state["audit"]["events"], 5)
        self.assertEqual(state["audit"]["latest_seq"], 5)

    def test_as_of_slice_and_unreadable_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cand_dir = root / "09_learning_eval" / "06_retraining_queue" / "candidates"
            cand_dir.mkdir(parents=True)
            (cand_dir / "c-1.json").write_text(json.dumps({
                "candidate_id": "c-1", "created_as_of": "2026-12-29", "kind": "model",
            }), encoding="utf-8")
            (cand_dir / "c-2.json").write_text(json.dumps({
                "candidate_id": "c-2", "created_as_of": "2026-12-31", "kind": "model",
            }), encoding="utf-8")
            early = load_sources(root, "2026-12-30")
            self.assertEqual(sorted(early["candidates"]), ["c-1"])
            late = load_sources(root, "2026-12-31")
            self.assertEqual(sorted(late["candidates"]), ["c-1", "c-2"])
            (cand_dir / "c-3.json").write_text("{broken", encoding="utf-8")
            with self.assertRaises(RegistryError):
                load_sources(root, "2026-12-31")

    def test_invalid_date_raises(self):
        with self.assertRaises(RegistryError):
            load_sources(APEX, "not-a-date")


class RunToolTests(unittest.TestCase):
    def test_real_run_is_registry_empty_and_candidate_is_not_an_entry(self):
        self.assertTrue(REAL_CANDIDATES.exists())
        self.assertGreaterEqual(len(list(REAL_CANDIDATES.glob("*.json"))), 1)
        with tempfile.TemporaryDirectory() as tmp:
            res = run_tool(["--date", "2026-12-30", "--out-dir", tmp])
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("status registry_empty", res.stdout)
            self.assertIn("entries 0 | allowlisted 0", res.stdout)
            self.assertIn("champions: none", res.stdout)
            self.assertIn("reason: registry_empty", res.stdout)
            index = read_json(Path(tmp) / "registry" / "index.json")
            validate(index)
            self.assertEqual(index["status"], "registry_empty")
            self.assertEqual(index["entries"], [])
            self.assertEqual(index["counts"], {"models": 0, "strategies": 0, "configs": 0, "allowlisted": 0})
            self.assertEqual(index["champions"], {})
            self.assertEqual(index["allowlist"], [])
            self.assertIsNone(index["traceability"]["version_hash_coverage"])
            self.assertEqual(load_entries(Path(tmp) / "registry" / "entries"), [])

    def test_feed_writes_entry_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = full_item(tmp, approval=None)
            feed = Path(tmp) / "feed.json"
            feed.write_text(json.dumps([item]), encoding="utf-8")
            out = Path(tmp) / "out"
            first = run_tool(["--date", "2026-12-30", "--registry", str(feed), "--out-dir", str(out)])
            self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
            self.assertIn("+1 written", first.stdout)
            self.assertIn("status available", first.stdout)
            entry_files = sorted((out / "registry" / "entries").glob("*.json"))
            self.assertEqual(len(entry_files), 1)
            entry_path = entry_files[0]
            entry = read_json(entry_path)
            validate(entry)
            self.assertEqual(entry["status"], "registered")
            self.assertEqual(entry["reason"], "approval_human")
            self.assertFalse(entry["deployment"]["allowlisted"])
            before_bytes = entry_path.read_bytes()

            index = read_json(out / "registry" / "index.json")
            self.assertEqual(index["status"], "available")
            self.assertEqual(index["counts"]["models"], 1)
            self.assertEqual(index["counts"]["allowlisted"], 0)
            self.assertEqual(index["reason"], "allowlist_empty")
            self.assertEqual(index["traceability"]["version_hash_coverage"], 1.0)
            self.assertEqual(index["champions"], {})

            second = run_tool(["--date", "2026-12-30", "--registry", str(feed), "--out-dir", str(out)])
            self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
            self.assertIn("+0 written | 1 duplicate(s) skipped", second.stdout)
            self.assertEqual(entry_path.read_bytes(), before_bytes)

    def test_conflicting_feed_leaves_registry_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = full_item(tmp, approval=None)
            feed = Path(tmp) / "feed.json"
            feed.write_text(json.dumps([item]), encoding="utf-8")
            out = Path(tmp) / "out"
            self.assertEqual(run_tool(["--date", "2026-12-30", "--registry", str(feed), "--out-dir", str(out)]).returncode, 0)
            entry_files = sorted((out / "registry" / "entries").glob("*.json"))
            before_bytes = entry_files[0].read_bytes()

            conflicting = full_item(tmp, approval=None, purpose="changed purpose")
            feed.write_text(json.dumps([conflicting]), encoding="utf-8")
            res = run_tool(["--date", "2026-12-30", "--registry", str(feed), "--out-dir", str(out)])
            self.assertEqual(res.returncode, 1)
            self.assertIn("immutable entry exists with different content", res.stdout)
            self.assertEqual(entry_files[0].read_bytes(), before_bytes)

    def test_bad_feed_and_bad_date_exit_2_nothing_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(run_tool(["--date", "2026-12-30", "--registry", str(bad), "--out-dir", str(out)]).returncode, 2)
            self.assertFalse((out / "registry" / "index.json").exists())

            bad.write_text(json.dumps([full_item(tmp, kind="weights")]), encoding="utf-8")
            res = run_tool(["--date", "2026-12-30", "--registry", str(bad), "--out-dir", str(out)])
            self.assertEqual(res.returncode, 2)
            self.assertIn("unknown kind", res.stdout)
            self.assertFalse((out / "registry" / "index.json").exists())

            bad.write_text(json.dumps([full_item(tmp, created_as_of="2026-12-31")]), encoding="utf-8")
            self.assertEqual(run_tool(["--date", "2026-12-30", "--registry", str(bad), "--out-dir", str(out)]).returncode, 2)

            res = run_tool(["--date", "nope", "--out-dir", str(out)])
            self.assertEqual(res.returncode, 2)
            self.assertFalse((out / "registry" / "index.json").exists())


if __name__ == "__main__":
    unittest.main()
