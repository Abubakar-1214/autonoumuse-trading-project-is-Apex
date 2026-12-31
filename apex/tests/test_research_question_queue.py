"""Tests for 09_learning_eval/10_research_question_queue.

Sab se ahem baatein:

    * question_id deterministic — same source + same question -> same id; whitespace/case ignored
    * priority deterministic — pure formula over stored components; recent experiment penalty
    * immutable questions — existing file never overwritten; differing collision refused
    * answer needs a resolution record with a ref; dropped questions stay on record
    * real capture: 31 questions today (10 thin, 10 unavailable, 5 blocked, 4 calibration gap, 2 uncertainty),
      0 answered, queue status `queued`
    * no look-ahead: as_of 2026-12-19 -> queue_empty (sources and questions dated after are ignored)
    * no gate authority: the module only writes its own questions/queue records
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "10_research_question_queue"))

from records import (  # noqa: E402
    NULLABLE_BY_SCHEMA,
    RESEARCH_QUESTION,
    RESEARCH_QUEUE,
    RESEARCH_RESOLUTION,
    SCHEMAS,
    stamp,
    validate,
)
from research_question_queue import (  # noqa: E402
    DEFAULT_WEIGHTS,
    LIMITS,
    OPEN_STATUSES,
    QUESTION_SOURCES,
    QueueError,
    QueueSpec,
    build_blocked_question,
    build_calibration_question,
    build_manual_question,
    build_question,
    build_queue,
    build_resolution,
    build_uncertainty_question,
    calibration_skill,
    canonical_json,
    check_conflicts,
    effective_status,
    load_questions,
    load_resolutions,
    load_state,
    make_question_id,
    normalize_question,
    questions_from_state,
    reconcile_answers,
    write_question,
    write_queue,
    write_resolution,
)

COMPONENT = APEX / "09_learning_eval" / "10_research_question_queue"
RUN_TOOL = APEX / "_tools" / "run_research_queue.py"


def run_tool(args, cwd=None):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL)] + list(args),
        cwd=str(cwd or APEX),
        capture_output=True,
        text=True,
    )


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(RESEARCH_QUESTION, SCHEMAS)
        self.assertIn(RESEARCH_QUEUE, SCHEMAS)
        self.assertIn(RESEARCH_RESOLUTION, SCHEMAS)
        self.assertIn("question_id", SCHEMAS[RESEARCH_QUESTION])
        self.assertIn("priority", SCHEMAS[RESEARCH_QUESTION])
        self.assertIn("queue_hash", SCHEMAS[RESEARCH_QUEUE])
        self.assertIn("answered_by", SCHEMAS[RESEARCH_QUESTION])

    def test_nullable_fields(self):
        self.assertTrue({"instrument", "horizon", "answered_by"} <= NULLABLE_BY_SCHEMA[RESEARCH_QUESTION])
        self.assertIn("ref", NULLABLE_BY_SCHEMA[RESEARCH_RESOLUTION])

    def test_validate_rejects_missing_field(self):
        payload = build_question(
            source="manual",
            question="Is the carry edge real?",
            source_ref="test",
            created_as_of="2026-12-29",
        )
        stripped = dict(payload)
        stripped.pop("question_id")
        with self.assertRaises(ValueError):
            validate(stripped)

    def test_stamp_unknown_schema_raises(self):
        with self.assertRaises(ValueError):
            stamp({"a": 1}, "apex.research.unknown/v1")


class QuestionIdTests(unittest.TestCase):
    def test_id_deterministic_and_normalized(self):
        a = make_question_id("manual", "feed", "EURUSD", "1m", "Is the carry edge real?")
        b = make_question_id("manual", "feed", "EURUSD", "1m", "  is the carry   edge real?! ")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("q-"))
        self.assertEqual(len(a), 18)

    def test_id_changes_with_source(self):
        a = make_question_id("manual", "feed", "EURUSD", "1m", "Is the carry edge real?")
        b = make_question_id("validation_thin", "feed", "EURUSD", "1m", "Is the carry edge real?")
        self.assertNotEqual(a, b)

    def test_id_changes_with_source_ref(self):
        a = make_question_id("manual", "feed-a", "EURUSD", "1m", "Same text?")
        b = make_question_id("manual", "feed-b", "EURUSD", "1m", "Same text?")
        self.assertNotEqual(a, b)

    def test_normalize_question(self):
        self.assertEqual(normalize_question("  Hello   World?! "), "hello world")


class PriorityTests(unittest.TestCase):
    def test_manual_priority_formula(self):
        record = build_question(
            source="manual",
            question="Does carry survive costs?",
            source_ref="test",
            created_as_of="2026-12-29",
            data_required=[{"name": "daily_bars", "available": True}],
            evidence_gap=0.5,
        )
        expected = (
            DEFAULT_WEIGHTS["evidence_gap"] * 0.5
            + DEFAULT_WEIGHTS["data_ready"] * 1.0
            + DEFAULT_WEIGHTS["cost_ease"] * 0.5
            + DEFAULT_WEIGHTS["novelty"] * 1.0
        )
        self.assertEqual(record["priority"]["score"], round(expected, 4))
        self.assertEqual(record["priority"]["components"]["novelty"], 1.0)
        self.assertEqual(record["priority"]["duplicate_penalty"], 0.0)

    def test_recent_experiment_penalty(self):
        base = dict(
            source="manual",
            question="Recently tested?",
            source_ref="test",
            created_as_of="2026-12-29",
            data_required=[],
            evidence_gap=0.5,
        )
        fresh = build_question(**base)
        recent = build_question(**base, recent_experiment=True)
        self.assertEqual(round(fresh["priority"]["score"] - recent["priority"]["score"], 4), 0.10)
        self.assertEqual(recent["priority"]["duplicate_penalty"], 0.10)

    def test_previously_tested_zero_novelty(self):
        record = build_question(
            source="validation_thin",
            question="Tested before?",
            source_ref="test",
            created_as_of="2026-12-29",
            previously_tested=True,
        )
        self.assertEqual(record["priority"]["components"]["novelty"], 0.0)

    def test_data_ready_ratio(self):
        record = build_question(
            source="blocked_hypothesis",
            question="Needs two inputs?",
            source_ref="test",
            created_as_of="2026-12-29",
            data_required=[
                {"name": "a", "available": True},
                {"name": "b", "available": False},
            ],
        )
        self.assertEqual(record["priority"]["components"]["data_ready"], 0.5)
        self.assertEqual(record["data_required"][0]["name"], "a")
        self.assertEqual(record["data_required"][1]["name"], "b")

    def test_evidence_gap_clamped(self):
        record = build_question(
            source="manual",
            question="Over the top?",
            source_ref="test",
            created_as_of="2026-12-29",
            evidence_gap=5.0,
        )
        self.assertEqual(record["priority"]["components"]["evidence_gap"], 1.0)

    def test_build_question_rejects_empty_text(self):
        with self.assertRaises(QueueError):
            build_question(source="manual", question="   ", source_ref="t", created_as_of="2026-12-29")

    def test_build_question_rejects_unknown_source(self):
        with self.assertRaises(QueueError):
            build_question(source="rumour", question="x", source_ref="t", created_as_of="2026-12-29")

    def test_spec_weights_are_config(self):
        spec = QueueSpec(weights={"evidence_gap": 1.0, "data_ready": 0.0, "cost_ease": 0.0, "novelty": 0.0})
        record = build_question(
            source="manual",
            question="Weighted?",
            source_ref="t",
            created_as_of="2026-12-29",
            evidence_gap=0.3,
            spec=spec,
        )
        self.assertEqual(record["priority"]["score"], 0.3)
        self.assertEqual(record["priority"]["weights"], spec.weights)

    def test_question_sources_cover_contract(self):
        for source in (
            "validation_thin",
            "validation_unavailable",
            "blocked_hypothesis",
            "calibration_gap",
            "uncertainty",
            "drift",
            "decay",
            "mistake",
            "knowledge_gap",
            "manual",
        ):
            self.assertIn(source, QUESTION_SOURCES)


class RealCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = load_state(APEX, "2026-12-29")
        cls.spec = QueueSpec()
        cls.questions, cls.skipped = questions_from_state(cls.state, "2026-12-29", APEX, cls.spec)

    def by_source(self, source):
        return [q for q in self.questions if q["source"] == source]

    def test_state_loads_real_sources(self):
        self.assertEqual(len(self.state["validations"]), 33)
        self.assertEqual(len(self.state["hypotheses"]), 33)
        self.assertEqual(len(self.state["calibration"]), 6)
        self.assertEqual(len(self.state["abstention"]), 2)
        self.assertEqual(len(self.state["experiments"]), 33)
        self.assertEqual(self.state["problems"], [])

    def test_source_counts(self):
        counts = {}
        for question in self.questions:
            counts[question["source"]] = counts.get(question["source"], 0) + 1
        self.assertEqual(
            counts,
            {
                "validation_thin": 10,
                "validation_unavailable": 10,
                "blocked_hypothesis": 5,
                "calibration_gap": 4,
                "uncertainty": 2,
            },
        )
        self.assertEqual(len(self.questions), 31)
        self.assertEqual(len({q["question_id"] for q in self.questions}), 31)

    def test_blocked_validation_unavailable_skipped(self):
        self.assertEqual(len(self.skipped), 5)
        skipped_ids = {item["hypothesis_id"] for item in self.skipped}
        self.assertIn("eurusd_1m_implied_vol_surface_two_sided", skipped_ids)
        unavailable_ids = {q["links"]["hypothesis_id"] for q in self.by_source("validation_unavailable")}
        self.assertFalse(skipped_ids & unavailable_ids)

    def test_thin_question_evidence_gap(self):
        thin = {q["links"]["hypothesis_id"]: q for q in self.by_source("validation_thin")}
        question = thin["eurusd_1m_reversal_two_sided"]
        self.assertEqual(question["priority"]["components"]["evidence_gap"], 0.32)
        self.assertEqual(question["priority"]["components"]["novelty"], 0.0)
        self.assertEqual(question["priority"]["duplicate_penalty"], 0.1)
        expected = 0.4 * 0.32 + 0.25 * 1.0 + 0.15 * 0.7 + 0.0 - 0.1
        self.assertEqual(question["priority"]["score"], round(expected, 4))
        self.assertIn("effective_n 6.8", question["question"])
        self.assertEqual(question["status"], "open")
        self.assertIsNone(question["answered_by"])
        self.assertIn("validation", question["links"])
        self.assertTrue(question["data_required"])

    def test_unavailable_question_is_data_gap(self):
        questions = self.by_source("validation_unavailable")
        question = questions[0]
        self.assertIn("unavailable", question["question"])
        self.assertTrue(question["data_required"])
        self.assertFalse(question["data_required"][0]["available"])
        self.assertEqual(question["priority"]["components"]["evidence_gap"], 1.0)
        self.assertEqual(question["priority"]["components"]["data_ready"], 0.0)

    def test_blocked_question_lists_missing_inputs(self):
        questions = {q["links"]["hypothesis_id"]: q for q in self.by_source("blocked_hypothesis")}
        self.assertEqual(len(questions), 5)
        question = questions["eurusd_1m_implied_vol_surface_two_sided"]
        self.assertIn("fx_options_surface", question["question"])
        self.assertEqual(question["data_required"][0]["name"], "fx_options_surface")
        self.assertFalse(question["data_required"][0]["available"])
        self.assertIn("hypothesis", question["links"])

    def test_calibration_gap_only_for_non_positive_skill(self):
        questions = self.by_source("calibration_gap")
        keys = {(q["instrument"], q["horizon"]) for q in questions}
        self.assertEqual(
            keys,
            {("EURUSD", "1w"), ("EURUSD", "1m"), ("EURUSD", "3m"), ("XAUUSD", "1m")},
        )
        top = max(questions, key=lambda q: q["priority"]["score"])
        self.assertEqual((top["instrument"], top["horizon"]), ("EURUSD", "3m"))
        self.assertEqual(top["priority"]["components"]["evidence_gap"], 1.0)
        self.assertIn("skill_vs_random_walk=-0.1527", top["reason"])

    def test_uncertainty_question_lists_failed_rules(self):
        questions = {q["instrument"]: q for q in self.by_source("uncertainty")}
        self.assertEqual(set(questions), {"EURUSD", "XAUUSD"})
        self.assertIn("min_skill_vs_random_walk", questions["EURUSD"]["question"])
        self.assertIn("max_calibration_error", questions["XAUUSD"]["question"])
        self.assertEqual(questions["EURUSD"]["priority"]["components"]["evidence_gap"], 1.0)

    def test_questions_deterministic_across_runs(self):
        again, skipped_again = questions_from_state(self.state, "2026-12-29", APEX, self.spec)
        self.assertEqual(
            canonical_json([q["question_id"] for q in self.questions]),
            canonical_json([q["question_id"] for q in again]),
        )
        self.assertEqual(
            canonical_json([(q["question_id"], q["priority"]["score"]) for q in self.questions]),
            canonical_json([(q["question_id"], q["priority"]["score"]) for q in again]),
        )
        self.assertEqual(len(self.skipped), len(skipped_again))

    def test_every_question_validates(self):
        for question in self.questions:
            validate(question)

    def test_real_queue_orders_by_score_then_id(self):
        queue = build_queue(self.questions, [], "2026-12-29", self.spec)
        self.assertEqual(queue["status"], "queued")
        self.assertEqual(queue["open_count"], 31)
        self.assertEqual(queue["by_source"]["calibration_gap"], 4)
        scores = [entry["score"] for entry in queue["top"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(queue["top"][0]["rank"], 1)
        self.assertEqual(queue["top"][0]["source"], "calibration_gap")
        self.assertLessEqual(len(queue["top"]), self.spec.top_n)

    def test_calibration_skill_helper(self):
        calibration, _, _ = self.state["calibration"][("EURUSD", "3m")]
        self.assertEqual(calibration_skill(calibration), -0.1527)
        self.assertIsNone(calibration_skill({"available": True}))

    def test_real_builders_from_real_records(self):
        record, path = self.state["validations"]["eurusd_1m_reversal_two_sided"]
        hypothesis, _ = self.state["hypotheses"]["eurusd_1m_reversal_two_sided"]
        experiment = self.state["experiments"]["eurusd_1m_reversal_two_sided"]
        thin = build_thin_question_public(record, path, hypothesis, experiment, self.spec)
        self.assertEqual(thin["source"], "validation_thin")
        calibration, cal_record, cal_path = self.state["calibration"][("XAUUSD", "1m")]
        gap = build_calibration_question("XAUUSD", "1m", calibration, cal_record, cal_path, APEX, "2026-12-29", self.spec)
        self.assertEqual(gap["priority"]["components"]["evidence_gap"], 0.017)
        abstention, abst_path = self.state["abstention"]["EURUSD"]
        uncertainty = build_uncertainty_question("EURUSD", abstention, abst_path, APEX, self.spec)
        self.assertIn("no_trade", uncertainty["question"])
        blocked_record, blocked_path = self.state["hypotheses"]["xauusd_1m_carry_premium_down"]
        blocked = build_blocked_question(
            blocked_record, blocked_path, APEX, self.state["experiments"].get("xauusd_1m_carry_premium_down"), "2026-12-29", self.spec
        )
        self.assertEqual(blocked["source"], "blocked_hypothesis")
        self.assertEqual(blocked["links"]["hypothesis_id"], "xauusd_1m_carry_premium_down")


def build_thin_question_public(record, path, hypothesis, experiment, spec):
    from research_question_queue import build_thin_question

    return build_thin_question(record, path, APEX, hypothesis, experiment, "2026-12-29", spec)


class OptionalSourceTests(unittest.TestCase):
    def test_absent_sources_mean_empty_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = load_state(Path(tmp), "2026-12-29")
            questions, skipped = questions_from_state(state, "2026-12-29", Path(tmp), QueueSpec())
            self.assertEqual(questions, [])
            self.assertEqual(skipped, [])
            queue = build_queue(questions, [], "2026-12-29")
            self.assertEqual(queue["status"], "empty")
            self.assertEqual(queue["open_count"], 0)
            self.assertEqual(queue["top"], [])

    def test_optional_sources_build_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            alerts = root / "09_learning_eval" / "04_drift_detection" / "alerts"
            alerts.mkdir(parents=True)
            (alerts / "2026-12-28.jsonl").write_text(
                json.dumps({"alert_id": "a1", "detector": "feature_psi", "instrument": "EURUSD", "severity": "high", "detail": "shift"})
                + "\n",
                encoding="utf-8",
            )
            (alerts / "2027-01-02.jsonl").write_text(
                json.dumps({"alert_id": "future", "detector": "feature_psi", "instrument": "EURUSD"}) + "\n",
                encoding="utf-8",
            )
            decay = root / "09_learning_eval" / "05_decay_monitor" / "decay"
            decay.mkdir(parents=True)
            (decay / "2026-12-28.json").write_text(
                json.dumps(
                    {
                        "as_of": "2026-12-28",
                        "status": "decaying",
                        "signals": [
                            {
                                "signal_id": "d1",
                                "instrument": "EURUSD",
                                "horizon": "1m",
                                "detail": "rolling skill below baseline",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            mistakes = root / "09_learning_eval" / "08_cost_mistake_ledger" / "mistakes"
            mistakes.mkdir(parents=True)
            (mistakes / "2026-12.jsonl").write_text(
                json.dumps({"mistake_id": "m1", "instrument": "XAUUSD", "detail": "late entry"}) + "\n",
                encoding="utf-8",
            )
            claims = root / "09_learning_eval" / "09_knowledge_base" / "claims"
            claims.mkdir(parents=True)
            (claims / "c1.json").write_text(
                json.dumps(
                    {
                        "claim_id": "c1",
                        "statement": "carry pays",
                        "evidence_grade": "ungraded",
                        "status": "hypothesis",
                        "valid_as_of": "2026-12-28",
                    }
                ),
                encoding="utf-8",
            )
            (claims / "c3.json").write_text(
                json.dumps(
                    {
                        "claim_id": "c3",
                        "statement": "graded observation",
                        "evidence_grade": "observed",
                        "status": "fact",
                        "valid_as_of": "2026-12-28",
                    }
                ),
                encoding="utf-8",
            )
            state = load_state(root, "2026-12-29")
            self.assertEqual(len(state["drift"]), 1)
            self.assertEqual(len(state["decay"]), 1)
            self.assertEqual(len(state["mistakes"]), 1)
            self.assertEqual(len(state["claims"]), 1)
            questions, _ = questions_from_state(state, "2026-12-29", root, QueueSpec())
            sources = sorted(q["source"] for q in questions)
            self.assertEqual(sources, ["decay", "drift", "knowledge_gap", "mistake"])
            drift = next(q for q in questions if q["source"] == "drift")
            self.assertIn("a1", drift["question"])
            self.assertEqual(drift["priority"]["components"]["evidence_gap"], 1.0)

    def test_graded_claim_is_not_a_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claims = root / "09_learning_eval" / "09_knowledge_base" / "claims"
            claims.mkdir(parents=True)
            (claims / "c2.json").write_text(
                json.dumps(
                    {
                        "claim_id": "c2",
                        "statement": "graded",
                        "evidence_grade": "observed",
                        "status": "fact",
                        "valid_as_of": "2026-12-28",
                    }
                ),
                encoding="utf-8",
            )
            state = load_state(root, "2026-12-29")
            self.assertEqual(state["claims"], [])

    def test_future_claim_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claims = root / "09_learning_eval" / "09_knowledge_base" / "claims"
            claims.mkdir(parents=True)
            (claims / "c3.json").write_text(
                json.dumps(
                    {
                        "claim_id": "c3",
                        "statement": "not yet valid",
                        "evidence_grade": "ungraded",
                        "valid_as_of": "2027-01-05",
                    }
                ),
                encoding="utf-8",
            )
            state = load_state(root, "2026-12-29")
            self.assertEqual(state["claims"], [])

    def test_no_strategies_and_stable_decay_reports_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "09_learning_eval" / "05_decay_monitor" / "decay"
            folder.mkdir(parents=True)
            (folder / "2026-12-28.json").write_text(
                json.dumps({"as_of": "2026-12-28", "available": False, "status": "no_strategies", "signals": []}),
                encoding="utf-8",
            )
            (folder / "2026-12-27.json").write_text(
                json.dumps({"as_of": "2026-12-27", "available": False, "status": "no_strategies"}),
                encoding="utf-8",
            )
            (folder / "2026-12-26.json").write_text(
                json.dumps(
                    {
                        "as_of": "2026-12-26",
                        "status": "stable",
                        "signals": [{"signal_id": "s1", "status": "stable", "instrument": "EURUSD"}],
                    }
                ),
                encoding="utf-8",
            )
            state = load_state(root, "2026-12-29")
            self.assertEqual(state["decay"], [])
            questions, _ = questions_from_state(state, "2026-12-29", root, QueueSpec())
            self.assertEqual(questions, [])

    def test_real_decay_day_report_makes_no_question(self):
        decay_path = APEX / "09_learning_eval" / "05_decay_monitor" / "decay" / "2026-12-29.json"
        if not decay_path.exists():
            self.skipTest("09.05 decay report not on disk yet")
        state = load_state(APEX, "2026-12-29")
        self.assertEqual(state["decay"], [])
        questions, _ = questions_from_state(state, "2026-12-29", APEX, QueueSpec())
        self.assertEqual([q for q in questions if q["source"] == "decay"], [])


class ResolutionTests(unittest.TestCase):
    def sample_question(self, source, links=None, instrument="EURUSD", horizon="1m"):
        return build_question(
            source=source,
            question=f"Sample {source} question?",
            source_ref="sample",
            created_as_of="2026-12-20",
            instrument=instrument,
            horizon=horizon,
            links=links or {"hypothesis_id": "h1"},
        )

    def base_state(self):
        return {
            "validations": {},
            "hypotheses": {},
            "calibration": {},
            "abstention": {},
            "experiments": {},
            "drift": [],
            "decay": [],
            "mistakes": [],
            "claims": [],
            "problems": [],
        }

    def test_answered_requires_ref(self):
        with self.assertRaises(QueueError):
            build_resolution("q-1", "answered", "2026-12-29", None, "no ref")
        dropped = build_resolution("q-1", "dropped", "2026-12-29", None, "out of scope")
        self.assertEqual(dropped["kind"], "dropped")
        self.assertIsNone(dropped["ref"])

    def test_unknown_kind_rejected(self):
        with self.assertRaises(QueueError):
            build_resolution("q-1", "closed", "2026-12-29", "x", "bad kind")

    def test_validation_rejected_answers_thin_question(self):
        state = self.base_state()
        path = APEX / "07_strategy" / "02_research_protocol" / "validation" / "h1" / "2026-12-25.json"
        state["validations"]["h1"] = (
            {"hypothesis_id": "h1", "verdict": "rejected", "as_of": "2026-12-25"},
            path,
        )
        state["experiments"]["h1"] = {"experiment_id": "exp-abc", "created_as_of": "2026-12-25"}
        question = self.sample_question("validation_thin")
        resolutions = reconcile_answers([question], state, "2026-12-29", APEX)
        self.assertEqual(len(resolutions), 1)
        self.assertEqual(resolutions[0]["kind"], "answered")
        self.assertEqual(resolutions[0]["ref"], "exp-abc")
        self.assertEqual(resolutions[0]["resolved_as_of"], "2026-12-25")

    def test_still_thin_does_not_answer(self):
        state = self.base_state()
        path = APEX / "07_strategy" / "02_research_protocol" / "validation" / "h1" / "2026-12-25.json"
        state["validations"]["h1"] = ({"hypothesis_id": "h1", "verdict": "thin", "as_of": "2026-12-25"}, path)
        resolutions = reconcile_answers([self.sample_question("validation_thin")], state, "2026-12-29", APEX)
        self.assertEqual(resolutions, [])

    def test_blocked_hypothesis_unblocked_answers(self):
        state = self.base_state()
        path = APEX / "07_strategy" / "01_hypothesis_registry" / "registry" / "h1.json"
        state["hypotheses"]["h1"] = ({"id": "h1", "status": "proposed", "created_as_of": "2026-12-26"}, path)
        question = self.sample_question("blocked_hypothesis")
        resolutions = reconcile_answers([question], state, "2026-12-29", APEX)
        self.assertEqual(len(resolutions), 1)
        self.assertEqual(resolutions[0]["kind"], "answered")
        self.assertIn("proposed", resolutions[0]["reason"])

    def test_still_blocked_does_not_answer(self):
        state = self.base_state()
        path = APEX / "07_strategy" / "01_hypothesis_registry" / "registry" / "h1.json"
        state["hypotheses"]["h1"] = ({"id": "h1", "status": "blocked", "created_as_of": "2026-12-26"}, path)
        question = self.sample_question("blocked_hypothesis")
        self.assertEqual(reconcile_answers([question], state, "2026-12-29", APEX), [])

    def test_calibration_positive_skill_answers(self):
        state = self.base_state()
        path = APEX / "06_forecasting" / "09_calibration" / "forecast" / "EURUSD" / "2026-12-25.json"
        state["calibration"][("EURUSD", "1m")] = (
            {"available": True, "brier": {"skill_vs_random_walk": 0.02}},
            {"as_of": "2026-12-25"},
            path,
        )
        question = self.sample_question("calibration_gap")
        resolutions = reconcile_answers([question], state, "2026-12-29", APEX)
        self.assertEqual(len(resolutions), 1)
        self.assertEqual(resolutions[0]["kind"], "answered")
        self.assertIn("0.02", resolutions[0]["reason"])

    def test_calibration_negative_skill_stays_open(self):
        state = self.base_state()
        path = APEX / "06_forecasting" / "09_calibration" / "forecast" / "EURUSD" / "2026-12-25.json"
        state["calibration"][("EURUSD", "1m")] = (
            {"available": True, "brier": {"skill_vs_random_walk": -0.02}},
            {"as_of": "2026-12-25"},
            path,
        )
        question = self.sample_question("calibration_gap")
        self.assertEqual(reconcile_answers([question], state, "2026-12-29", APEX), [])

    def test_uncertainty_decision_change_answers(self):
        state = self.base_state()
        path = APEX / "06_forecasting" / "10_abstention" / "uncertainty" / "EURUSD" / "2026-12-25.json"
        state["abstention"]["EURUSD"] = ({"decision": "trade", "as_of": "2026-12-25"}, path)
        question = self.sample_question("uncertainty", links={})
        resolutions = reconcile_answers([question], state, "2026-12-29", APEX)
        self.assertEqual(len(resolutions), 1)
        self.assertEqual(resolutions[0]["kind"], "answered")

    def test_manual_question_never_auto_answers(self):
        state = self.base_state()
        question = self.sample_question("manual", links={})
        self.assertEqual(reconcile_answers([question], state, "2026-12-29", APEX), [])


class QueueBuildTests(unittest.TestCase):
    def make(self, suffix, score_gap=0.5, source="manual"):
        return build_question(
            source=source,
            question=f"Question {suffix}?",
            source_ref="test",
            created_as_of="2026-12-29",
            instrument="EURUSD",
            horizon="1m",
            evidence_gap=score_gap,
        )

    def test_top_is_limited_and_ranked(self):
        questions = [self.make("a", 0.2), self.make("b", 0.9), self.make("c", 0.5)]
        queue = build_queue(questions, [], "2026-12-29", QueueSpec(top_n=2))
        self.assertEqual(len(queue["top"]), 2)
        self.assertEqual(queue["top"][0]["question_id"], questions[1]["question_id"])
        self.assertEqual(queue["top"][1]["question_id"], questions[2]["question_id"])
        self.assertEqual(queue["open_count"], 3)
        self.assertEqual(queue["total"], 3)

    def test_ties_break_on_question_id(self):
        questions = [self.make("a", 0.5), self.make("b", 0.5)]
        queue = build_queue(questions, [], "2026-12-29")
        ids = [entry["question_id"] for entry in queue["top"]]
        self.assertEqual(ids, sorted(ids))

    def test_dropped_question_retained_not_ranked(self):
        question = self.make("drop", 0.9)
        queue_after = build_queue(
            [question],
            [build_resolution(question["question_id"], "dropped", "2026-12-29", None, "out of scope")],
            "2026-12-29",
        )
        self.assertEqual(queue_after["by_status"], {"dropped": 1})
        self.assertEqual(queue_after["open_count"], 0)
        self.assertEqual(queue_after["top"], [])
        self.assertEqual(queue_after["total"], 1)
        self.assertEqual(queue_after["status"], "empty")
        status, answered_by = effective_status(
            question, {question["question_id"]: build_resolution(question["question_id"], "dropped", "2026-12-29", None, "x")}
        )
        self.assertEqual(status, "dropped")
        self.assertIsNone(answered_by)

    def test_answered_question_shows_ref(self):
        question = self.make("ans", 0.9)
        resolution = build_resolution(question["question_id"], "answered", "2026-12-29", "exp-1", "done")
        queue = build_queue([question], [resolution], "2026-12-29")
        self.assertEqual(queue["by_status"], {"answered": 1})
        self.assertEqual(queue["open_count"], 0)
        self.assertEqual(queue["by_source"], {"manual": 1})

    def test_queue_hash_is_deterministic(self):
        questions = [self.make("a", 0.5), self.make("b", 0.7)]
        first = build_queue(questions, [], "2026-12-29")
        second = build_queue(list(reversed(questions)), [], "2026-12-29")
        self.assertEqual(first["queue_hash"], second["queue_hash"])
        self.assertEqual(len(first["queue_hash"]), 16)

    def test_queue_filters_future_questions(self):
        today = self.make("today", 0.5)
        future = build_question(
            source="manual",
            question="Future question?",
            source_ref="test",
            created_as_of="2026-12-31",
            evidence_gap=0.5,
        )
        queue = build_queue([today, future], [], "2026-12-29")
        self.assertEqual(queue["total"], 1)
        self.assertEqual(queue["top"][0]["question_id"], today["question_id"])

    def test_queue_filters_future_resolutions(self):
        question = self.make("ans", 0.9)
        resolution = build_resolution(question["question_id"], "answered", "2026-12-31", "exp-1", "later")
        queue = build_queue([question], [resolution], "2026-12-29")
        self.assertEqual(queue["open_count"], 1)
        self.assertEqual(queue["by_status"], {"open": 1})


class PersistenceTests(unittest.TestCase):
    def sample(self):
        return build_question(
            source="manual",
            question="Persisted?",
            source_ref="test",
            created_as_of="2026-12-29",
            evidence_gap=0.4,
        )

    def test_write_question_immutable(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "questions"
            record = self.sample()
            self.assertEqual(write_question(folder, record), "written")
            self.assertEqual(write_question(folder, record), "duplicate")
            changed = dict(record)
            changed["question"] = "Changed?"
            with self.assertRaises(QueueError):
                write_question(folder, changed)
            on_disk = json.loads((folder / f"{record['question_id']}.json").read_text(encoding="utf-8"))
            self.assertEqual(on_disk["question"], record["question"])

    def test_conflict_check_reports_difference(self):
        record = self.sample()
        changed = dict(record)
        changed["priority"] = dict(record["priority"], score=9.9)
        problems = check_conflicts([record], [record], "question")
        self.assertEqual(problems, [])
        problems = check_conflicts([record], [changed], "question")
        self.assertEqual(len(problems), 1)
        self.assertIn("immutable", problems[0])

    def test_write_resolution_immutable(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "questions"
            record = self.sample()
            write_question(folder, record)
            resolution = build_resolution(record["question_id"], "answered", "2026-12-29", "exp-1", "done")
            self.assertEqual(write_resolution(folder, resolution), "written")
            self.assertEqual(write_resolution(folder, resolution), "duplicate")
            different = build_resolution(record["question_id"], "dropped", "2026-12-29", None, "changed mind")
            with self.assertRaises(QueueError):
                write_resolution(folder, different)
            loaded = load_resolutions(folder)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["kind"], "answered")

    def test_write_queue_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = build_queue([self.sample()], [], "2026-12-29")
            path = write_queue(Path(tmp) / "queue", queue)
            self.assertTrue(path.exists())
            loaded = json.loads(path.read_text(encoding="utf-8"))
            validate(loaded)
            self.assertEqual(loaded["schema"], RESEARCH_QUEUE)

    def test_limits_declare_no_gate_authority(self):
        self.assertIn("no_gate_authority", LIMITS)
        self.assertIn("no_look_ahead", LIMITS)
        self.assertIn("immutable_questions", LIMITS)


class RunToolTests(unittest.TestCase):
    def test_real_run_writes_31_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_tool(["--date", "2026-12-29", "--out-dir", tmp])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("open 31 | total 31", result.stdout)
            self.assertIn("blocked_hypothesis=5", result.stdout)
            self.assertIn("calibration_gap=4", result.stdout)
            questions = load_questions(Path(tmp) / "questions")
            self.assertEqual(len(questions), 31)
            queue = json.loads((Path(tmp) / "queue" / "2026-12-29.json").read_text(encoding="utf-8"))
            validate(queue)
            self.assertEqual(queue["schema"], RESEARCH_QUEUE)
            self.assertEqual(queue["status"], "queued")
            self.assertEqual(queue["by_source"]["validation_thin"], 10)

    def test_rerun_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = run_tool(["--date", "2026-12-29", "--out-dir", tmp])
            self.assertEqual(first.returncode, 0, first.stderr)
            second = run_tool(["--date", "2026-12-29", "--out-dir", tmp])
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("question(s) written +0 | 31 duplicate(s) skipped", second.stdout)
            first_queue = json.loads((Path(tmp) / "queue" / "2026-12-29.json").read_text(encoding="utf-8"))
            self.assertEqual(first_queue["top"][0]["source"], "calibration_gap")

    def test_no_write_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_tool(["--date", "2026-12-29", "--out-dir", tmp, "--no-write"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("dry run", result.stdout)
            listing = list(Path(tmp).iterdir())
            self.assertEqual(listing, [])

    def test_early_date_is_queue_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_tool(["--date", "2026-12-19", "--out-dir", tmp])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("status empty | open 0 | total 0", result.stdout)
            self.assertIn("queue_empty", result.stdout)
            queue = json.loads((Path(tmp) / "queue" / "2026-12-19.json").read_text(encoding="utf-8"))
            self.assertEqual(queue["status"], "empty")
            self.assertEqual(queue["open_count"], 0)
            self.assertEqual(load_questions(Path(tmp) / "questions"), [])

    def test_manual_feed_adds_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "manual.json"
            feed.write_text(
                json.dumps(
                    [
                        {
                            "question": "Does the 1w momentum edge survive a wider spread assumption?",
                            "instrument": "EURUSD",
                            "horizon": "1w",
                            "evidence_gap": 0.6,
                            "expected_value": {"note": "advisory only"},
                        }
                    ]
                ),
                encoding="utf-8",
            )
            out = Path(tmp) / "out"
            result = run_tool(["--date", "2026-12-29", "--out-dir", str(out), "--questions", str(feed)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("manual=1", result.stdout)
            self.assertIn("open 32 | total 32", result.stdout)
            questions = load_questions(out / "questions")
            manual = [q for q in questions if q["source"] == "manual"]
            self.assertEqual(len(manual), 1)
            self.assertEqual(manual[0]["expected_value"], {"note": "advisory only"})
            self.assertEqual(manual[0]["priority"]["components"]["evidence_gap"], 0.6)

    def test_bad_feed_exit_2_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "bad.json"
            feed.write_text(json.dumps([{"question": "  "}]), encoding="utf-8")
            out = Path(tmp) / "out"
            result = run_tool(["--date", "2026-12-29", "--out-dir", str(out), "--questions", str(feed)])
            self.assertEqual(result.returncode, 2)
            self.assertFalse(out.exists())

    def test_bad_feed_evidence_gap_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "bad.json"
            feed.write_text(
                json.dumps([{"question": "Reasonable question?", "evidence_gap": 1.5}]),
                encoding="utf-8",
            )
            result = run_tool(["--date", "2026-12-29", "--out-dir", str(Path(tmp) / "out"), "--questions", str(feed)])
            self.assertEqual(result.returncode, 2)

    def test_top_flag_limits_queue_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_tool(["--date", "2026-12-29", "--out-dir", tmp, "--top", "3"])
            self.assertEqual(result.returncode, 0, result.stderr)
            queue = json.loads((Path(tmp) / "queue" / "2026-12-29.json").read_text(encoding="utf-8"))
            self.assertEqual(len(queue["top"]), 3)
            self.assertEqual(queue["open_count"], 31)

    def test_conflict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_tool(["--date", "2026-12-29", "--out-dir", tmp])
            self.assertEqual(result.returncode, 0, result.stderr)
            question_file = sorted((Path(tmp) / "questions").glob("q-*.json"))[0]
            record = json.loads(question_file.read_text(encoding="utf-8"))
            record["question"] = "Tampered question text?"
            question_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
            rerun = run_tool(["--date", "2026-12-29", "--out-dir", tmp])
            self.assertEqual(rerun.returncode, 1)
            self.assertIn("immutable", rerun.stdout)


class RealRecordsOnDiskTests(unittest.TestCase):
    def test_written_questions_and_queue(self):
        questions = load_questions(COMPONENT / "questions")
        self.assertEqual(len(questions), 31)
        self.assertEqual({q["status"] for q in questions}, {"open"})
        self.assertEqual({q["answered_by"] for q in questions}, {None})
        resolutions = load_resolutions(COMPONENT / "questions")
        self.assertEqual(resolutions, [])
        queue_path = COMPONENT / "queue" / "2026-12-29.json"
        self.assertTrue(queue_path.exists())
        queue = json.loads(queue_path.read_text(encoding="utf-8"))
        validate(queue)
        self.assertEqual(queue["status"], "queued")
        self.assertEqual(queue["open_count"], 31)
        self.assertEqual(queue["by_source"]["blocked_hypothesis"], 5)
        self.assertEqual(queue["by_source"]["validation_unavailable"], 10)
        self.assertEqual(queue["by_source"]["validation_thin"], 10)
        self.assertEqual(queue["by_source"]["calibration_gap"], 4)
        self.assertEqual(queue["by_source"]["uncertainty"], 2)
        self.assertEqual(queue["top"][0]["source"], "calibration_gap")
        self.assertEqual(queue["top"][0]["instrument"], "EURUSD")
        self.assertEqual(queue["top"][0]["horizon"], "3m")
        self.assertTrue(all(entry["status"] in OPEN_STATUSES for entry in queue["top"]))

    def test_disk_question_matches_rebuild(self):
        state = load_state(APEX, "2026-12-29")
        fresh, _ = questions_from_state(state, "2026-12-29", APEX, QueueSpec())
        on_disk = {q["question_id"]: q for q in load_questions(COMPONENT / "questions")}
        self.assertEqual(set(on_disk), {q["question_id"] for q in fresh})
        for question in fresh:
            self.assertEqual(canonical_json(on_disk[question["question_id"]]), canonical_json(question))


if __name__ == "__main__":
    unittest.main()
