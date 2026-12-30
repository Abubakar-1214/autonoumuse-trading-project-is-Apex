"""Tests for 09_learning_eval/01_experiment_registry.

Sab se ahem baatein:

    * experiment_id / episode_id deterministic — same input -> same id, duplicate skip
    * immutable: existing record kabhi overwrite nahi hoti; differing id collision refuse
    * pre_snapshot digest frozen; outcome aur post_review alag records — snapshot badal nahi sakta
    * result_summary upstream validation record se copy — number recompute/invent nahi
    * data_snapshot.hash bars file ke sha256 se match; missing data -> unavailable
    * no look-ahead: --date se future-dated sources ignore; created_as_of source se
    * real capture: 33 validation experiment records (0 validated, 8 rejected, 10 thin, 15 unavailable)
      + 2 no_trade episodes (outcome null, open)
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
sys.path.insert(0, str(APEX / "09_learning_eval" / "01_experiment_registry"))

from records import (  # noqa: E402
    EXPERIMENT_INDEX,
    EXPERIMENT_RECORD,
    MEMORY_EPISODE,
    MEMORY_OUTCOME,
    MEMORY_POST_REVIEW,
    NULLABLE_BY_SCHEMA,
    SCHEMAS,
    stamp,
    validate,
)
from experiment_registry import (  # noqa: E402
    RegistryError,
    attach_outcome,
    attach_review,
    bars_snapshot,
    build_episode,
    build_feed_experiment,
    build_index,
    build_outcome,
    build_review,
    build_validation_experiment,
    canonical_json,
    check_conflicts,
    code_version,
    decision_refs,
    find_outcome,
    load_episodes,
    load_experiments,
    make_decision_id,
    make_episode_id,
    make_experiment_id,
    pre_snapshot_from_decision,
    record_episode,
    record_experiment,
    resolve_episode,
    same_experiment_content,
    write_immutable,
    write_index,
)

VALIDATION_DIR = APEX / "07_strategy" / "02_research_protocol" / "validation"
HYPOTHESIS_DIR = APEX / "07_strategy" / "01_hypothesis_registry" / "registry"
DECISION_DIR = APEX / "07_strategy" / "10_decision_gate" / "decision"
COST_DIR = APEX / "07_strategy" / "06_cost_model" / "cost"
RUN_TOOL = APEX / "_tools" / "run_experiment_registry.py"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def real_validation(prefix="eurusd_1m_carry_premium_down"):
    path = VALIDATION_DIR / prefix / "2026-12-20.json"
    return read_json(path), path


def real_decision(instrument="EURUSD"):
    path = DECISION_DIR / instrument / "2026-12-24.json"
    return read_json(path), path


def build_real_validation_experiment(hypothesis_id="eurusd_1m_carry_premium_down"):
    record, path = real_validation(hypothesis_id)
    hyp_path = HYPOTHESIS_DIR / f"{hypothesis_id}.json"
    hypothesis = read_json(hyp_path)
    cost_path = COST_DIR / record["instrument"] / "2026-12-20.json"
    return build_validation_experiment(
        record,
        root=APEX,
        source_path=path,
        hypothesis=hypothesis,
        hypothesis_path=hyp_path,
        cost_path=cost_path,
    )


def build_real_episode(instrument="EURUSD"):
    record, path = real_decision(instrument)
    return build_episode(record, root=APEX, source_path=path)


class SchemaTests(unittest.TestCase):
    def test_schemas_are_registered(self):
        for schema in (EXPERIMENT_RECORD, MEMORY_EPISODE, MEMORY_OUTCOME, MEMORY_POST_REVIEW, EXPERIMENT_INDEX):
            self.assertIn(schema, SCHEMAS)

    def test_experiment_required_keys_enforced(self):
        record = build_real_validation_experiment()
        self.assertEqual(record["schema"], EXPERIMENT_RECORD)
        self.assertEqual(record["schema_version"], 1)
        for key in ("experiment_id", "kind", "created_as_of", "data_snapshot", "code_version",
                    "config", "config_digest", "result_summary", "status"):
            self.assertIn(key, record)
        broken = dict(record)
        del broken["result_summary"]
        with self.assertRaises(ValueError):
            validate(broken)

    def test_episode_allows_null_outcome_and_post_review(self):
        self.assertTrue({"outcome", "post_review"} <= NULLABLE_BY_SCHEMA[MEMORY_EPISODE])
        episode = build_real_episode()
        self.assertIsNone(episode["outcome"])
        self.assertIsNone(episode["post_review"])
        self.assertEqual(episode["schema"], MEMORY_EPISODE)

    def test_outcome_allows_null_source_record(self):
        self.assertIn("source_record", NULLABLE_BY_SCHEMA[MEMORY_OUTCOME])
        episode = build_real_episode()
        outcome = build_outcome(episode, {"status": "filled"})
        self.assertIsNone(outcome["source_record"])

    def test_unstamped_payload_refused(self):
        with self.assertRaises(ValueError):
            validate({"episode_id": "ep-x"})


class IdentityTests(unittest.TestCase):
    def test_experiment_id_is_deterministic(self):
        first = make_experiment_id("h1", "EURUSD", "1m", "abc", "cfg")
        second = make_experiment_id("h1", "EURUSD", "1m", "abc", "cfg")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("exp-"))
        self.assertEqual(len(first), 20)

    def test_experiment_id_changes_with_any_input(self):
        base = make_experiment_id("h1", "EURUSD", "1m", "abc", "cfg")
        self.assertNotEqual(base, make_experiment_id("h2", "EURUSD", "1m", "abc", "cfg"))
        self.assertNotEqual(base, make_experiment_id("h1", "XAUUSD", "1m", "abc", "cfg"))
        self.assertNotEqual(base, make_experiment_id("h1", "EURUSD", "1w", "abc", "cfg"))
        self.assertNotEqual(base, make_experiment_id("h1", "EURUSD", "1m", "abd", "cfg"))
        self.assertNotEqual(base, make_experiment_id("h1", "EURUSD", "1m", "abc", "cgx"))

    def test_supersedes_makes_a_new_experiment_id(self):
        base = make_experiment_id("h1", "EURUSD", "1m", "abc", "cfg")
        fix = make_experiment_id("h1", "EURUSD", "1m", "abc", "cfg", supersedes=base)
        self.assertNotEqual(base, fix)
        self.assertEqual(fix, make_experiment_id("h1", "EURUSD", "1m", "abc", "cfg", supersedes=base))

    def test_decision_and_episode_ids_deterministic(self):
        did = make_decision_id("EURUSD", "2026-12-24")
        self.assertEqual(did, make_decision_id("EURUSD", "2026-12-24"))
        self.assertTrue(did.startswith("dec-"))
        eid = make_episode_id(did, "digest123")
        self.assertEqual(eid, make_episode_id(did, "digest123"))
        self.assertTrue(eid.startswith("ep-"))
        self.assertNotEqual(eid, make_episode_id(did, "digest124"))


class SnapshotTests(unittest.TestCase):
    def test_bars_snapshot_hash_matches_file_sha256(self):
        snap = bars_snapshot(APEX, "EURUSD")
        path = APEX / "tests" / "fixtures" / "mt5_eurusd_d1_long.json"
        self.assertEqual(snap["hash"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(snap["rows"], 1500)
        self.assertEqual(snap["first"], "2022-03-02")
        self.assertEqual(snap["last"], "2026-12-18")
        self.assertTrue(snap["available"])

        gold = bars_snapshot(APEX, "XAUUSD")
        gold_path = APEX / "tests" / "fixtures" / "mt5_xauusd_d1.json"
        self.assertEqual(gold["hash"], hashlib.sha256(gold_path.read_bytes()).hexdigest())
        self.assertEqual(gold["rows"], 1500)

    def test_unknown_instrument_is_unavailable_not_invented(self):
        snap = bars_snapshot(APEX, "GBPJPY")
        self.assertFalse(snap["available"])
        self.assertIsNone(snap["hash"])
        self.assertIsNone(snap["rows"])
        self.assertIn("no bar fixture", snap["reason"])

    def test_missing_bars_file_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = bars_snapshot(tmp, "EURUSD")
            self.assertFalse(snap["available"])
            self.assertIsNone(snap["hash"])
            self.assertIn("not found", snap["reason"])

    def test_code_version_covers_real_modules(self):
        version = code_version(APEX)
        self.assertTrue(version["available"])
        paths = [entry["path"] for entry in version["modules"]]
        self.assertIn("07_strategy/02_research_protocol/research_protocol.py", paths)
        self.assertIn("_shared/records.py", paths)
        for entry in version["modules"]:
            if entry["available"]:
                self.assertEqual(len(entry["sha256"]), 64)

    def test_code_version_unavailable_when_no_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            version = code_version(tmp, modules=["does/not/exist.py"])
            self.assertFalse(version["available"])
            self.assertIsNone(version["digest"])
            self.assertEqual(version["reason"], "no code module found")


class ValidationExperimentTests(unittest.TestCase):
    def test_real_record_copies_upstream_numbers(self):
        record = build_real_validation_experiment()
        upstream, source_path = real_validation()
        self.assertEqual(record["kind"], "validation")
        self.assertEqual(record["hypothesis_id"], upstream["hypothesis_id"])
        self.assertEqual(record["instrument"], upstream["instrument"])
        self.assertEqual(record["horizon"], upstream["horizon"])
        self.assertEqual(record["created_as_of"], upstream["as_of"])
        self.assertEqual(record["result_summary"]["verdict"], upstream["verdict"])
        self.assertEqual(record["result_summary"]["metrics"], upstream["metrics"])
        self.assertEqual(record["result_summary"]["checks"], upstream["checks"])
        self.assertEqual(record["result_summary"]["multiple_testing"], upstream["multiple_testing"])
        self.assertEqual(record["outcome"]["verdict"], upstream["verdict"])
        self.assertFalse(record["outcome"]["validated"])
        self.assertEqual(record["status"], "unavailable")
        self.assertEqual(record["evaluation_record"]["path"], source_path.relative_to(APEX).as_posix())
        self.assertEqual(record["variant"], "carry_premium:down")
        self.assertTrue(record["reproduce"].startswith("python _tools/run_validation.py"))

    def test_data_snapshot_and_evidence_links(self):
        record = build_real_validation_experiment()
        snap = record["data_snapshot"]
        bars = APEX / "tests" / "fixtures" / "mt5_eurusd_d1_long.json"
        self.assertEqual(snap["hash"], hashlib.sha256(bars.read_bytes()).hexdigest())
        self.assertEqual(snap["rows"], 1500)
        roles = {entry["role"]: entry for entry in record["evidence"]}
        self.assertIn("validation", roles)
        self.assertIn("hypothesis", roles)
        self.assertIn("data", roles)
        self.assertIn("cost", roles)
        self.assertEqual(roles["data"]["digest"], snap["hash"])
        self.assertEqual(
            record["hypothesis_ref"]["claim_digest"],
            read_json(HYPOTHESIS_DIR / "eurusd_1m_carry_premium_down.json")["claim_digest"],
        )

    def test_recorded_status_for_measured_verdict(self):
        record = build_real_validation_experiment("eurusd_1m_momentum_persistence_two_sided")
        upstream, _ = real_validation("eurusd_1m_momentum_persistence_two_sided")
        self.assertEqual(upstream["verdict"], "rejected")
        self.assertEqual(record["status"], "recorded")
        self.assertTrue(record["outcome"]["available"])
        self.assertEqual(record["result_summary"]["metrics"]["n"], upstream["metrics"]["n"])

    def test_config_digest_deterministic_and_changes_with_config(self):
        first = build_real_validation_experiment()
        second = build_real_validation_experiment()
        self.assertEqual(first["config_digest"], second["config_digest"])
        self.assertEqual(first["experiment_id"], second["experiment_id"])
        upstream, path = real_validation()
        upstream = dict(upstream)
        upstream["spec"] = dict(upstream["spec"], alpha=0.01)
        hyp_path = HYPOTHESIS_DIR / "eurusd_1m_carry_premium_down.json"
        other = build_validation_experiment(
            upstream, root=APEX, source_path=path, hypothesis=read_json(hyp_path), hypothesis_path=hyp_path
        )
        self.assertNotEqual(first["config_digest"], other["config_digest"])
        self.assertNotEqual(first["experiment_id"], other["experiment_id"])

    def test_invalid_validation_record_rejected(self):
        with self.assertRaises(RegistryError):
            build_validation_experiment({"hypothesis_id": "x"}, root=APEX, source_path=None)
        with self.assertRaises(RegistryError):
            build_validation_experiment("not-a-dict", root=APEX, source_path=None)

    def test_all_33_real_validation_records_are_distinct(self):
        ids = set()
        verdicts = {}
        built = 0
        for hyp_dir in sorted(path for path in VALIDATION_DIR.iterdir() if path.is_dir()):
            path = hyp_dir / "2026-12-20.json"
            if not path.exists():
                continue
            record = read_json(path)
            hyp_path = HYPOTHESIS_DIR / f"{record['hypothesis_id']}.json"
            experiment = build_validation_experiment(
                record,
                root=APEX,
                source_path=path,
                hypothesis=read_json(hyp_path) if hyp_path.exists() else None,
                hypothesis_path=hyp_path if hyp_path.exists() else None,
            )
            ids.add(experiment["experiment_id"])
            verdict = experiment["outcome"]["verdict"]
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
            built += 1
        self.assertEqual(built, 33)
        self.assertEqual(len(ids), 33)
        self.assertEqual(verdicts, {"rejected": 8, "thin": 10, "unavailable": 15})
        self.assertNotIn("validated", verdicts)


class EpisodeTests(unittest.TestCase):
    def test_real_decision_becomes_open_episode(self):
        episode = build_real_episode("EURUSD")
        decision, path = real_decision("EURUSD")
        self.assertEqual(episode["instrument"], "EURUSD")
        self.assertEqual(episode["as_of"], "2026-12-24")
        self.assertEqual(episode["pre_snapshot"]["decision"], "no_trade")
        self.assertEqual(episode["pre_snapshot"]["intents"], [])
        self.assertEqual(episode["decision_id"], make_decision_id("EURUSD", "2026-12-24"))
        self.assertEqual(
            episode["pre_snapshot_digest"],
            hashlib.sha256(canonical_json(episode["pre_snapshot"]).encode("utf-8")).hexdigest(),
        )
        self.assertEqual(episode["pre_snapshot_digest"], episode["pre_snapshot_digest"][:64])
        self.assertIsNone(episode["outcome"])
        self.assertIsNone(episode["post_review"])
        self.assertEqual(episode["status"], "open")
        self.assertEqual(episode["source_record"]["path"], path.relative_to(APEX).as_posix())
        self.assertNotIn("schema", episode["pre_snapshot"])
        self.assertEqual(pre_snapshot_from_decision(decision), episode["pre_snapshot"])

    def test_episode_id_changes_when_pre_snapshot_changes(self):
        decision, path = real_decision("EURUSD")
        first = build_episode(decision, root=APEX, source_path=path)
        changed = dict(decision, reason="different_reason")
        second = build_episode(changed, root=APEX, source_path=path)
        self.assertNotEqual(first["pre_snapshot_digest"], second["pre_snapshot_digest"])
        self.assertNotEqual(first["episode_id"], second["episode_id"])
        self.assertEqual(first["decision_id"], second["decision_id"])

    def test_invalid_decision_rejected(self):
        with self.assertRaises(RegistryError):
            build_episode({"instrument": "EURUSD"}, root=APEX, source_path=None)
        with self.assertRaises(RegistryError):
            build_episode([], root=APEX, source_path=None)

    def test_decision_refs_collect_intent_ids(self):
        record = {"instrument": "EURUSD", "as_of": "2026-12-24", "intents": [{"intent_id": "int-1"}, "int-2"]}
        refs = decision_refs(record)
        self.assertIn(make_decision_id("EURUSD", "2026-12-24"), refs)
        self.assertIn("int-1", refs)
        self.assertIn("int-2", refs)


class ImmutabilityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_write_immutable_writes_once_and_dedupes(self):
        record = build_real_validation_experiment()
        path = self.dir / "experiments" / f"{record['experiment_id']}.json"
        self.assertEqual(write_immutable(path, record), "written")
        before = path.read_bytes()
        self.assertEqual(write_immutable(path, record), "duplicate")
        self.assertEqual(path.read_bytes(), before)

    def test_conflicting_content_is_refused_and_file_kept(self):
        record = build_real_validation_experiment()
        path = self.dir / "experiments" / f"{record['experiment_id']}.json"
        write_immutable(path, record)
        before = path.read_bytes()
        tampered = dict(record, status="recorded")
        with self.assertRaises(RegistryError):
            write_immutable(path, tampered)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(json.loads(before.decode("utf-8"))["status"], "unavailable")

    def test_code_version_drift_is_still_a_duplicate(self):
        record = build_real_validation_experiment()
        path = self.dir / "experiments" / f"{record['experiment_id']}.json"
        write_immutable(path, record)
        drifted = dict(record, code_version=dict(record["code_version"], digest="0" * 64))
        self.assertTrue(same_experiment_content(record, drifted))
        self.assertEqual(write_immutable(path, drifted), "duplicate")
        self.assertEqual(read_json(path)["code_version"]["digest"], record["code_version"]["digest"])

    def test_correction_is_a_new_record_with_supersedes(self):
        record = build_real_validation_experiment()
        experiment_dir = self.dir / "experiments"
        self.assertEqual(record_experiment(experiment_dir, record), "written")
        corrected = dict(record, supersedes=record["experiment_id"], reason="corrected copy")
        corrected["experiment_id"] = make_experiment_id(
            corrected["hypothesis_id"], corrected["instrument"], corrected["horizon"],
            corrected["data_snapshot"]["hash"], corrected["config_digest"], supersedes=record["experiment_id"],
        )
        self.assertEqual(record_experiment(experiment_dir, corrected), "written")
        self.assertNotEqual(record["experiment_id"], corrected["experiment_id"])
        self.assertEqual(len(load_experiments(experiment_dir)), 2)

    def test_check_conflicts_reports_differing_record(self):
        record = build_real_validation_experiment()
        experiment_dir = self.dir / "experiments"
        record_experiment(experiment_dir, record)
        self.assertEqual(check_conflicts(experiment_dir, [record], "experiment_id"), [])
        altered = dict(record, result_summary=dict(record["result_summary"], verdict="validated"))
        conflicts = check_conflicts(experiment_dir, [altered], "experiment_id")
        self.assertEqual(len(conflicts), 1)
        self.assertIn("different content", conflicts[0])


class OutcomeAndReviewTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.episode = build_real_episode("EURUSD")
        record_episode(self.dir, self.episode)
        self.episode_path = self.dir / f"{self.episode['episode_id']}.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_attaching_outcome_never_touches_episode_or_snapshot(self):
        before = self.episode_path.read_bytes()
        outcome_record, status = attach_outcome(
            self.dir,
            self.episode,
            {"status": "filled", "fill_refs": ["fill-1"], "pnl": None, "slippage_bps": None},
            observed_at="2026-12-25",
            source_record={"path": "08_risk_execution/05_fill_tracking/fills/2026-12-25.jsonl"},
        )
        self.assertEqual(status, "written")
        self.assertEqual(self.episode_path.read_bytes(), before)
        self.assertEqual(outcome_record["schema"], MEMORY_OUTCOME)
        self.assertEqual(outcome_record["pre_snapshot_digest"], self.episode["pre_snapshot_digest"])

        view = resolve_episode(self.dir, self.episode["episode_id"])
        self.assertEqual(view["status"], "closed")
        self.assertEqual(view["outcome"]["status"], "filled")
        self.assertEqual(view["pre_snapshot_digest"], self.episode["pre_snapshot_digest"])
        self.assertEqual(view["pre_snapshot"], self.episode["pre_snapshot"])

    def test_attaching_review_sets_reviewed_and_keeps_snapshot(self):
        before = self.episode_path.read_bytes()
        review_record, status = attach_review(
            self.dir,
            self.episode,
            {"lesson": "abstention was correct — no validated strategy", "grade": "good"},
            reviewed_at="2026-12-26",
            reviewer="human:owner",
        )
        self.assertEqual(status, "written")
        self.assertEqual(review_record["schema"], MEMORY_POST_REVIEW)
        self.assertEqual(self.episode_path.read_bytes(), before)
        view = resolve_episode(self.dir, self.episode["episode_id"])
        self.assertEqual(view["status"], "reviewed")
        self.assertEqual(view["post_review"]["grade"], "good")
        self.assertEqual(view["review_record"]["reviewer"], "human:owner")
        self.assertEqual(view["pre_snapshot"], self.episode["pre_snapshot"])

    def test_review_with_mismatched_snapshot_digest_is_refused(self):
        review_path = self.dir / f"{self.episode['episode_id']}.review.json"
        review = build_review(
            self.episode, {"lesson": "x"}, reviewed_at="2026-12-26", reviewer="human:owner"
        )
        review["pre_snapshot_digest"] = "0" * 64
        review_path.write_text(json.dumps(review), encoding="utf-8")
        with self.assertRaises(RegistryError):
            resolve_episode(self.dir, self.episode["episode_id"])

    def test_empty_outcome_rejected(self):
        with self.assertRaises(RegistryError):
            build_outcome(self.episode, {})
        with self.assertRaises(RegistryError):
            build_review(self.episode, {"x": 1}, reviewed_at="", reviewer="human:owner")

    def test_attachment_duplicate_is_skipped(self):
        attach_outcome(self.dir, self.episode, {"status": "filled"}, observed_at="2026-12-25")
        _, status = attach_outcome(self.dir, self.episode, {"status": "filled"}, observed_at="2026-12-25")
        self.assertEqual(status, "duplicate")

    def test_index_reflects_attachments(self):
        attach_outcome(self.dir, self.episode, {"status": "filled"}, observed_at="2026-12-25")
        index = build_index(self.dir / "experiments", self.dir, "2026-12-29")
        self.assertEqual(index["counts"]["episodes_by_status"], {"closed": 1})
        self.assertEqual(index["missing_outcome"]["episodes"], 0)
        self.assertEqual(index["episodes"][0]["outcome_attached"], True)


class FeedTests(unittest.TestCase):
    def test_manual_feed_experiment(self):
        item = {
            "kind": "manual",
            "hypothesis_id": "manual_note_1",
            "variant": "note",
            "instrument": "EURUSD",
            "horizon": "1w",
            "created_as_of": "2026-12-29",
            "config": {"note": "manual research note"},
            "result_summary": {"available": False, "reason": "no measurement"},
        }
        record = build_feed_experiment(item, root=APEX)
        self.assertEqual(record["kind"], "manual")
        self.assertEqual(record["experiment_id"], make_experiment_id(
            "manual_note_1", "EURUSD", "1w", record["data_snapshot"]["hash"], record["config_digest"]))
        self.assertTrue(record["data_snapshot"]["available"])
        self.assertEqual(record["status"], "recorded")
        self.assertIsNone(record["outcome"])

    def test_feed_unknown_kind_and_missing_date_rejected(self):
        with self.assertRaises(RegistryError):
            build_feed_experiment({"kind": "mystery", "created_as_of": "2026-12-29"}, root=APEX)
        with self.assertRaises(RegistryError):
            build_feed_experiment({"kind": "manual"}, root=APEX)
        with self.assertRaises(RegistryError):
            build_feed_experiment("nope", root=APEX)

    def test_feed_custom_snapshot_and_evidence(self):
        item = {
            "kind": "eval",
            "created_as_of": "2026-12-29",
            "data_snapshot": {"path": "x.json", "hash": "h1", "rows": 3, "first": "2026-01-01", "last": "2026-01-03"},
            "config": {"suite": "s1"},
            "result_summary": {"available": True, "score": 0.5},
            "outcome": {"verdict": "recorded"},
            "evidence": [{"role": "eval", "path": "09_learning_eval/02_evaluation_harness/evals/2026-12-29.json", "digest": "d"}],
        }
        record = build_feed_experiment(item, root=APEX)
        self.assertEqual(record["data_snapshot"]["hash"], "h1")
        self.assertEqual(record["evidence"][0]["role"], "eval")
        self.assertEqual(record["outcome"]["verdict"], "recorded")


class OutcomeDiscoveryTests(unittest.TestCase):
    def test_no_fills_or_trades_today_means_no_outcome(self):
        decision, _ = real_decision("EURUSD")
        self.assertIsNone(find_outcome(APEX, decision))

    def test_linked_fill_produces_outcome(self):
        decision, _ = real_decision("EURUSD")
        decision = dict(decision, intents=[{"intent_id": "int-40"}])
        with tempfile.TemporaryDirectory() as tmp:
            fills_dir = Path(tmp) / "08_risk_execution" / "05_fill_tracking" / "fills"
            fills_dir.mkdir(parents=True)
            fill = {"fill_id": "fill-1", "intent_ref": "int-40", "lots": 0.01}
            (fills_dir / "2026-12-25.jsonl").write_text(json.dumps(fill) + "\n", encoding="utf-8")
            outcome = find_outcome(tmp, decision)
            self.assertIsNotNone(outcome)
            self.assertEqual(outcome["status"], "filled")
            self.assertEqual(outcome["fill_refs"], ["fill-1"])
            self.assertIsNone(outcome["pnl"])

    def test_unlinked_fill_is_not_inferred(self):
        decision, _ = real_decision("EURUSD")
        with tempfile.TemporaryDirectory() as tmp:
            fills_dir = Path(tmp) / "08_risk_execution" / "05_fill_tracking" / "fills"
            fills_dir.mkdir(parents=True)
            (fills_dir / "2026-12-25.jsonl").write_text(
                json.dumps({"fill_id": "fill-9", "intent_ref": "some-other-intent"}) + "\n", encoding="utf-8"
            )
            self.assertIsNone(find_outcome(tmp, decision))


class ReaderTests(unittest.TestCase):
    def test_load_records_skips_index_and_attachments(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "experiments"
            episodes = Path(tmp) / "episodes"
            record_experiment(folder, build_real_validation_experiment())
            write_index(folder, build_index(folder, episodes, "2026-12-29"))
            loads = load_experiments(folder)
            self.assertEqual(len(loads), 1)

    def test_load_records_rejects_bad_json_and_wrong_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "exp-bad.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(RegistryError):
                load_experiments(folder)
            (folder / "exp-bad.json").unlink()
            (folder / "exp-wrong.json").write_text(json.dumps({"schema": "apex.other/v1"}), encoding="utf-8")
            with self.assertRaises(RegistryError):
                load_experiments(folder)

    def test_episode_loads_skip_attachment_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            episode = build_real_episode("EURUSD")
            record_episode(folder, episode)
            attach_outcome(folder, episode, {"status": "filled"}, observed_at="2026-12-25")
            attach_review(folder, episode, {"lesson": "ok"}, reviewed_at="2026-12-26", reviewer="human:owner")
            self.assertEqual(len(load_episodes(folder)), 1)

    def test_resolve_missing_episode_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RegistryError):
                resolve_episode(tmp, "ep-missing")


class IndexTests(unittest.TestCase):
    def test_empty_registry_is_no_experiments(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = build_index(Path(tmp) / "experiments", Path(tmp) / "episodes", "2026-12-29")
            self.assertEqual(index["status"], "no_experiments")
            self.assertEqual(index["total_experiments"], 0)
            self.assertEqual(index["experiments"], [])
            self.assertEqual(index["episodes"], [])
            self.assertEqual(index["missing_outcome"]["total"], 0)

    def test_index_counts_and_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp_dir = Path(tmp) / "experiments"
            ep_dir = Path(tmp) / "episodes"
            record_experiment(exp_dir, build_real_validation_experiment())
            record_experiment(exp_dir, build_real_validation_experiment("eurusd_1m_momentum_persistence_two_sided"))
            record_episode(ep_dir, build_real_episode("EURUSD"))
            record_episode(ep_dir, build_real_episode("XAUUSD"))
            index = build_index(exp_dir, ep_dir, "2026-12-29")
            self.assertEqual(index["status"], "recorded")
            self.assertEqual(index["total_experiments"], 2)
            self.assertEqual(index["total_episodes"], 2)
            self.assertEqual(index["counts"]["by_kind"], {"validation": 2})
            self.assertEqual(index["counts"]["by_verdict"], {"unavailable": 1, "rejected": 1})
            self.assertEqual(index["counts"]["by_status"], {"unavailable": 1, "recorded": 1})
            self.assertEqual(index["counts"]["by_instrument"], {"EURUSD": 2})
            self.assertEqual(index["counts"]["episodes_by_decision"], {"no_trade": 2})
            self.assertEqual(index["counts"]["episodes_by_status"], {"open": 2})
            self.assertEqual(index["missing_outcome"], {"experiments": 1, "episodes": 2, "total": 3})
            self.assertEqual(index["latest"]["experiment"]["created_as_of"], "2026-12-20")
            self.assertEqual(index["latest"]["episode"]["as_of"], "2026-12-24")

    def test_index_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp_dir = Path(tmp) / "experiments"
            ep_dir = Path(tmp) / "episodes"
            record_experiment(exp_dir, build_real_validation_experiment())
            record_episode(ep_dir, build_real_episode("EURUSD"))
            first = build_index(exp_dir, ep_dir, "2026-12-29")
            second = build_index(exp_dir, ep_dir, "2026-12-29")
            self.assertEqual(canonical_json(first), canonical_json(second))


class RunToolTests(unittest.TestCase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(RUN_TOOL), *args],
            cwd=str(APEX),
            capture_output=True,
            text=True,
        )

    def test_real_capture_first_run_and_idempotent_second_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run("--date", "2026-12-29", "--out-dir", tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("+33 experiment(s) written", proc.stdout)
            self.assertIn("+2 episode(s) written", proc.stdout)
            self.assertIn("verdicts: rejected=8 thin=10 unavailable=15", proc.stdout)
            self.assertIn("statuses: recorded=18 unavailable=15", proc.stdout)
            index = read_json(Path(tmp) / "experiments" / "index.json")
            self.assertEqual(index["schema"], EXPERIMENT_INDEX)
            self.assertEqual(index["total_experiments"], 33)
            self.assertEqual(index["total_episodes"], 2)
            self.assertEqual(index["counts"]["by_verdict"]["unavailable"], 15)
            self.assertEqual(len(load_experiments(Path(tmp) / "experiments")), 33)
            self.assertEqual(len(load_episodes(Path(tmp) / "episodes")), 2)

            second = self._run("--date", "2026-12-29", "--out-dir", tmp)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("+0 experiment(s) written | 33 duplicate(s) skipped", second.stdout)
            self.assertIn("+0 episode(s) written | 2 duplicate(s) skipped", second.stdout)

    def test_date_before_sources_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run("--date", "2026-12-19", "--out-dir", tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("+0 experiment(s) written", proc.stdout)
            self.assertIn("+0 episode(s) written", proc.stdout)
            index = read_json(Path(tmp) / "experiments" / "index.json")
            self.assertEqual(index["status"], "no_experiments")
            self.assertEqual(index["total_experiments"], 0)
            self.assertEqual(index["total_episodes"], 0)

    def test_conflict_exits_1_and_keeps_existing_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self._run("--date", "2026-12-29", "--out-dir", tmp)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            exp_files = sorted((Path(tmp) / "experiments").glob("exp-*.json"))
            target = exp_files[0]
            record = read_json(target)
            record["status"] = "recorded"
            target.write_text(json.dumps(record, indent=2), encoding="utf-8")
            before = target.read_bytes()

            conflict = self._run("--date", "2026-12-29", "--out-dir", tmp)
            self.assertEqual(conflict.returncode, 1, conflict.stdout + conflict.stderr)
            self.assertIn("different content", conflict.stdout)
            self.assertIn("immutable", conflict.stdout)
            self.assertEqual(target.read_bytes(), before)

    def test_feed_experiment_written_by_run_tool(self):
        feed = [
            {
                "kind": "backtest",
                "hypothesis_id": "feed_bt_1",
                "variant": "wf_default",
                "instrument": "EURUSD",
                "horizon": "1m",
                "created_as_of": "2026-12-29",
                "config": {"folds": 5},
                "result_summary": {"available": True, "verdict": "thin"},
                "outcome": {"verdict": "thin", "available": True},
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.jsonl"
            feed_path.write_text("\n".join(json.dumps(row) for row in feed) + "\n", encoding="utf-8")
            out_dir = Path(tmp) / "registry"
            proc = self._run("--date", "2026-12-29", "--out-dir", str(out_dir), "--experiments", str(feed_path))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("+34 experiment(s) written", proc.stdout)
            index = read_json(out_dir / "experiments" / "index.json")
            self.assertEqual(index["counts"]["by_kind"], {"validation": 33, "backtest": 1})

    def test_bad_feed_exits_2_nothing_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            feed_path.write_text(json.dumps([{"kind": "mystery", "created_as_of": "2026-12-29"}]), encoding="utf-8")
            out_dir = Path(tmp) / "registry"
            proc = self._run("--date", "2026-12-29", "--out-dir", str(out_dir), "--experiments", str(feed_path))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("nothing written", proc.stdout)
            self.assertFalse((out_dir / "experiments").exists())

            missing = self._run("--date", "2026-12-29", "--out-dir", str(out_dir), "--experiments", str(Path(tmp) / "nope.json"))
            self.assertEqual(missing.returncode, 2)
            self.assertIn("nothing written", missing.stdout)


if __name__ == "__main__":
    unittest.main()
