"""Tests for 09_learning_eval/02_evaluation_harness.

Sab se ahem baatein:

    * deterministic scoring: same inputs -> same run record (stable id, order, scores)
    * LLM judge advisory only: advisory: false is refused; a judge block never
      changes status, score, passed or overall
    * missing data / ground truth -> unavailable (overall incomplete), never a guess
    * point-in-time: dated inputs with stem > as_of are ignored
    * real captures: 2 calibration records, 2 decision briefs, 2 decision-gate
      records, 33 validation verdicts, 5 audit events; 0 fills/trades/traces
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "02_evaluation_harness"))

from records import EVAL_JUDGE, EVAL_RUN, EVAL_SUITE, SCHEMAS, stamp, validate  # noqa: E402
from evaluation_harness import (  # noqa: E402
    build_suite,
    compare,
    dotted,
    eval_run_id,
    normalize_judge,
    numbers_in,
    run_suite,
    validate_suite,
    validation_verdict_consistent,
)

REAL_DATE = "2026-12-29"


def dump(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def mini_suite(*cases):
    return {
        "suite_id": "test_suite",
        "name": "test suite",
        "version": 1,
        "cases": list(cases),
        "spec": {},
        "limits": {},
    }


def calibration_case(**overrides):
    case = {
        "case_id": "accuracy_skill",
        "eval_kind": "accuracy",
        "check": "calibration_metric",
        "instrument": "EURUSD",
        "horizon": "1w",
        "metric": "calibration.brier.skill_vs_random_walk",
        "threshold": {"op": "gt", "value": 0.0},
        "min_effective_n": 30,
    }
    case.update(overrides)
    return case


def calibration_record(effective_n=244.0, skill=-0.01, cal_err=0.03, available=True):
    return {
        "pair": "EURUSD",
        "as_of": "2026-12-20",
        "available": available,
        "data_through": "2026-12-18",
        "horizons": {
            "1w": {
                "days": 5,
                "forecast": {"available": True},
                "calibration": {
                    "available": True,
                    "n": 1220,
                    "effective_n": effective_n,
                    "period": ["2023-01-17", "2026-12-13"],
                    "brier": {"skill_vs_random_walk": skill},
                    "calibration_error": cal_err,
                },
            }
        },
        "limits": {},
    }


def brief_record(statement="1w horizon policy ne allow kiya (model_uncertainty=0.37)", decision="no_trade"):
    return {
        "instrument": "EURUSD",
        "as_of": "2026-12-20",
        "available": True,
        "decision": decision,
        "gate": {
            "gate": "06.10_abstention_policy",
            "approved": False,
            "decision": decision,
            "breaches": [{"scope": "model", "rule": "min_skill_vs_random_walk", "value": -0.1527, "threshold": -0.1}],
        },
        "evidence": {
            "horizons": {
                "1w": {"decision": "trade_allowed", "model_uncertainty": 0.37, "skill_vs_random_walk": -0.0144}
            }
        },
        "review": {
            "gate_decision": decision,
            "explanation": "EURUSD @ 2026-12-20: deterministic policy ne no_trade kaha (1 breach).",
            "blockers": ["model.min_skill_vs_random_walk"],
            "counter_evidence": [
                {"statement": statement, "source_field": "horizons.1w.model_uncertainty"}
            ],
            "no_trade_reason": "model.min_skill_vs_random_walk",
        },
        "intent": {"decision": "not_evaluated", "intents": []},
    }


def decision_gate_record(decision="no_trade", intents=None):
    return {
        "instrument": "EURUSD",
        "as_of": "2026-12-24",
        "available": True,
        "decision": decision,
        "reason": "no_validated_strategy",
        "intents": [] if intents is None else intents,
        "reasons": [
            {"code": "no_validated_strategy", "scope": "strategy", "rule": "no_validated_strategy", "value": 0, "threshold": 1, "detail": "none"}
        ],
        "horizons": {"1w": {"horizon": "1w", "action": "no_trade"}},
    }


class SchemaTests(unittest.TestCase):
    def test_eval_schemas_are_registered(self):
        for schema in (EVAL_SUITE, EVAL_RUN, EVAL_JUDGE):
            self.assertIn(schema, SCHEMAS)
            self.assertEqual(schema.rsplit("/", 1)[1], "v1")

    def test_run_record_requires_its_fields(self):
        run = run_suite(mini_suite(calibration_case()), APEX, REAL_DATE)
        self.assertEqual(run["schema"], EVAL_RUN)
        self.assertEqual(run["schema_version"], 1)
        broken = {key: value for key, value in run.items() if key != "overall"}
        with self.assertRaises(ValueError):
            validate(broken)
        no_schema = {key: value for key, value in run.items() if key != "schema"}
        with self.assertRaises(ValueError):
            validate(no_schema)

    def test_suite_validation_is_fail_closed(self):
        good = build_suite()
        validate_suite(good)
        with self.assertRaises(ValueError):
            validate_suite({"suite_id": "x", "name": "x", "version": 1})
        with self.assertRaises(ValueError):
            validate_suite({"suite_id": "x", "name": "x", "version": 1, "cases": []})
        dup = dict(good)
        dup["cases"] = [good["cases"][0], dict(good["cases"][0])]
        with self.assertRaises(ValueError):
            validate_suite(dup)
        bad_kind = dict(good)
        bad_kind["cases"] = [dict(good["cases"][0], eval_kind="vibes")]
        with self.assertRaises(ValueError):
            validate_suite(bad_kind)
        bad_check = dict(good)
        bad_check["cases"] = [dict(good["cases"][0], check="magic")]
        with self.assertRaises(ValueError):
            validate_suite(bad_check)
        bad_threshold = dict(good)
        bad_threshold["cases"] = [dict(good["cases"][0], threshold={"op": "approx", "value": 1})]
        with self.assertRaises(ValueError):
            validate_suite(bad_threshold)


class HelperTests(unittest.TestCase):
    def test_compare_ops(self):
        self.assertTrue(compare(1.0, "gt", 0.0))
        self.assertFalse(compare(0.0, "gt", 0.0))
        self.assertTrue(compare(0.0, "gte", 0.0))
        self.assertTrue(compare(0.05, "lte", 0.10))
        self.assertFalse(compare(0.15, "lte", 0.10))
        self.assertTrue(compare(3, "eq", 3))
        with self.assertRaises(ValueError):
            compare(1, "near", 1)

    def test_numbers_in_strips_dates_and_horizons(self):
        text = "EURUSD @ 2026-12-20: 1w allow (model_uncertainty=0.37, skill=+0.0043, -0.0144); 3 breach"
        self.assertEqual(numbers_in(text), [0.37, 0.0043, -0.0144, 3.0])
        self.assertEqual(numbers_in(None), [])

    def test_dotted(self):
        self.assertEqual(dotted({"a": {"b": {"c": 2}}}, "a.b.c"), 2)
        self.assertIsNone(dotted({"a": 1}, "a.b"))
        self.assertIsNone(dotted({}, "a"))

    def test_run_id_is_deterministic(self):
        first = eval_run_id("apex_eval_v1", 1, "2026-12-29")
        second = eval_run_id("apex_eval_v1", 1, "2026-12-29")
        other = eval_run_id("apex_eval_v1", 1, "2026-12-30")
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertTrue(first.startswith("eval-"))
        self.assertEqual(len(first), 21)

    def test_judge_requires_advisory_true(self):
        record = {"case_id": "c1", "model_id": "llm/x", "rubric_version": "r1", "scores": {"a": 1}}
        with self.assertRaises(ValueError):
            normalize_judge(record)
        with self.assertRaises(ValueError):
            normalize_judge(dict(record, advisory=False))
        stamped = normalize_judge(dict(record, advisory=True))
        self.assertEqual(stamped["schema"], EVAL_JUDGE)
        self.assertTrue(stamped["advisory"])
        validate(stamped)
        with self.assertRaises(ValueError):
            normalize_judge(dict(record, advisory=True, scores=[1]))
        with self.assertRaises(ValueError):
            normalize_judge({"case_id": "c1", "advisory": True})

    def test_validation_verdict_consistency_rules(self):
        self.assertTrue(validation_verdict_consistent({"verdict": "unavailable", "available": False, "checks": {"available": False}}))
        self.assertFalse(validation_verdict_consistent({"verdict": "unavailable", "available": True, "checks": {}}))
        self.assertTrue(validation_verdict_consistent({"verdict": "validated", "available": True, "checks": {"sample": True, "net_edge": True}}))
        self.assertFalse(validation_verdict_consistent({"verdict": "validated", "available": True, "checks": {"sample": True, "net_edge": False}}))
        self.assertTrue(validation_verdict_consistent({"verdict": "thin", "available": True, "checks": {"sample": False}}))
        self.assertFalse(validation_verdict_consistent({"verdict": "thin", "available": True, "checks": {"sample": True}}))
        self.assertTrue(validation_verdict_consistent({"verdict": "rejected", "available": True, "checks": {"sample": True, "net_edge": False}}))
        self.assertFalse(validation_verdict_consistent({"verdict": "rejected", "available": True, "checks": {"sample": True, "net_edge": True}}))
        self.assertFalse(validation_verdict_consistent({"verdict": "mystery", "available": True, "checks": {}}))


class RealCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = build_suite()
        cls.run_record = run_suite(cls.suite, APEX, REAL_DATE)

    def by_id(self, case_id):
        for result in self.run_record["results"]:
            if result["case_id"] == case_id:
                return result
        raise AssertionError(f"missing case {case_id}")

    def test_suite_shape(self):
        self.assertEqual(self.suite["suite_id"], "apex_eval_v1")
        self.assertEqual(self.suite["version"], 1)
        ids = [case["case_id"] for case in self.suite["cases"]]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 22)
        self.assertEqual(set(case["eval_kind"] for case in self.suite["cases"]), {"accuracy", "reliability", "performance", "explanation_fidelity"})
        self.assertFalse(any(case.get("advisory") for case in self.suite["cases"]))

    def test_real_run_counts_and_overall(self):
        self.assertEqual(self.run_record["overall"], "fail")
        self.assertEqual(self.run_record["counts"], {"pass": 12, "fail": 3, "unavailable": 7})
        self.assertEqual(sum(self.run_record["counts"].values()), len(self.run_record["results"]))
        self.assertEqual(self.run_record["judge_mode"], "advisory_only")
        self.assertEqual(self.run_record["schema"], EVAL_RUN)
        self.assertEqual(self.run_record["run_id"], eval_run_id("apex_eval_v1", 1, REAL_DATE))
        result_ids = [result["case_id"] for result in self.run_record["results"]]
        self.assertEqual(result_ids, sorted(result_ids))
        for result in self.run_record["results"]:
            self.assertIn(result["status"], ("pass", "fail", "unavailable"))
            self.assertNotEqual(result["reason"], "case_error")
            if result["status"] == "unavailable":
                self.assertIsNone(result["score"])
                self.assertIsNone(result["passed"])
            else:
                self.assertIsInstance(result["passed"], bool)

    def test_calibration_skill_cases(self):
        eur_1w = self.by_id("accuracy_calibration_skill_EURUSD_1w")
        self.assertEqual(eur_1w["status"], "fail")
        self.assertEqual(eur_1w["score"], -0.0144)
        self.assertFalse(eur_1w["passed"])
        self.assertEqual(eur_1w["sample"]["effective_n"], 244.0)
        eur_1m = self.by_id("accuracy_calibration_skill_EURUSD_1m")
        self.assertEqual((eur_1m["status"], eur_1m["score"]), ("fail", -0.0631))
        xau_1w = self.by_id("accuracy_calibration_skill_XAUUSD_1w")
        self.assertEqual((xau_1w["status"], xau_1w["score"]), ("pass", 0.0043))
        xau_1m = self.by_id("accuracy_calibration_skill_XAUUSD_1m")
        self.assertEqual((xau_1m["status"], xau_1m["score"]), ("fail", -0.0017))
        for case_id in ("accuracy_calibration_skill_EURUSD_3m", "accuracy_calibration_skill_XAUUSD_3m"):
            result = self.by_id(case_id)
            self.assertEqual(result["status"], "unavailable")
            self.assertEqual(result["reason"], "insufficient_sample")
            self.assertEqual(result["observed"]["effective_n"], 16.9)
            self.assertIsNone(result["score"])

    def test_calibration_error_cases(self):
        eur_1w = self.by_id("accuracy_calibration_error_EURUSD_1w")
        self.assertEqual((eur_1w["status"], eur_1w["score"]), ("pass", 0.037))
        xau_1m = self.by_id("accuracy_calibration_error_XAUUSD_1m")
        self.assertEqual((xau_1m["status"], xau_1m["score"]), ("pass", 0.04))
        xau_3m = self.by_id("accuracy_calibration_error_XAUUSD_3m")
        self.assertEqual(xau_3m["status"], "unavailable")
        self.assertEqual(xau_3m["reason"], "insufficient_sample")

    def test_explanation_fidelity_cases(self):
        for instrument in ("EURUSD", "XAUUSD"):
            result = self.by_id(f"explanation_fidelity_{instrument}")
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["score"], 1.0)
            self.assertEqual(result["checks_failed"], 0)
            self.assertFalse(result["advisory"])
            self.assertNotIn("judge", result)

    def test_reliability_cases(self):
        for instrument in ("EURUSD", "XAUUSD"):
            brief = self.by_id(f"reliability_gate_consistency_{instrument}")
            self.assertEqual((brief["status"], brief["score"]), ("pass", 1.0))
            gate = self.by_id(f"reliability_decision_gate_{instrument}")
            self.assertEqual((gate["status"], gate["score"]), ("pass", 1.0))
        validation = self.by_id("reliability_validation_verdicts")
        self.assertEqual(validation["status"], "pass")
        self.assertEqual(validation["records"], 33)
        self.assertEqual(validation["verdicts"], {"unavailable": 15, "thin": 10, "rejected": 8})
        self.assertEqual(validation["inconsistent"], [])

    def test_unavailable_cases_are_honest(self):
        performance = self.by_id("performance_latency_cost")
        self.assertEqual((performance["status"], performance["reason"]), ("unavailable", "latency_cost_unavailable"))
        outcome = self.by_id("outcome_track_record")
        self.assertEqual((outcome["status"], outcome["reason"]), ("unavailable", "no_fills"))
        traces = self.by_id("reliability_tool_traces")
        self.assertEqual((traces["status"], traces["reason"]), ("unavailable", "trace_unavailable"))

    def test_deterministic_rerun_is_identical(self):
        again = run_suite(self.suite, APEX, REAL_DATE)
        self.assertEqual(again, self.run_record)

    def test_no_look_ahead_before_record_dates(self):
        earlier = run_suite(self.suite, APEX, "2026-12-19")
        self.assertEqual(earlier["overall"], "incomplete")
        self.assertEqual(earlier["counts"], {"pass": 0, "fail": 0, "unavailable": 22})
        reasons = {result["case_id"]: result["reason"] for result in earlier["results"]}
        self.assertEqual(reasons["accuracy_calibration_skill_EURUSD_1w"], "calibration_record_missing")
        self.assertEqual(reasons["explanation_fidelity_EURUSD"], "decision_brief_missing")
        self.assertEqual(reasons["reliability_decision_gate_EURUSD"], "decision_record_missing")
        self.assertEqual(reasons["reliability_validation_verdicts"], "no_validation_records")

    def test_judge_is_advisory_only(self):
        judge = {
            "case_id": "explanation_fidelity_EURUSD",
            "model_id": "llm/test-judge",
            "rubric_version": "explanation_fidelity.v1",
            "scores": {"fidelity": 0.0, "verdict": "fail"},
            "advisory": True,
        }
        judged = run_suite(self.suite, APEX, REAL_DATE, judges=[judge])
        self.assertEqual(judged["counts"], self.run_record["counts"])
        self.assertEqual(judged["overall"], self.run_record["overall"])
        target = next(result for result in judged["results"] if result["case_id"] == "explanation_fidelity_EURUSD")
        self.assertEqual(target["status"], "pass")
        self.assertEqual(target["score"], 1.0)
        self.assertTrue(target["judge"]["advisory"])
        self.assertEqual(target["judge"]["scores"]["verdict"], "fail")
        self.assertEqual(judged["judge_mode"], "advisory_only")
        with self.assertRaises(ValueError):
            run_suite(self.suite, APEX, REAL_DATE, judges=[dict(judge, case_id="nope")])
        with self.assertRaises(ValueError):
            run_suite(self.suite, APEX, REAL_DATE, judges=[dict(judge, advisory=False)])


class SyntheticTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_one(self, case, as_of="2026-12-29", judges=None):
        run = run_suite(mini_suite(case), self.root, as_of, judges=judges)
        return run["results"][0], run

    def test_empty_root_everything_unavailable(self):
        run = run_suite(build_suite(), self.root, REAL_DATE)
        self.assertEqual(run["overall"], "incomplete")
        self.assertEqual(run["counts"], {"pass": 0, "fail": 0, "unavailable": 22})
        self.assertTrue(all(result["reason"] != "case_error" for result in run["results"]))

    def test_calibration_metric_marks_sample_and_lookahead(self):
        dump(self.root / "06_forecasting/09_calibration/forecast/EURUSD/2026-12-20.json", calibration_record())
        result, _ = self.run_one(calibration_case())
        self.assertEqual((result["status"], result["score"]), ("fail", -0.01))
        before, _ = self.run_one(calibration_case(), as_of="2026-12-19")
        self.assertEqual((before["status"], before["reason"]), ("unavailable", "calibration_record_missing"))
        dump(
            self.root / "06_forecasting/09_calibration/forecast/EURUSD/2026-12-20.json",
            calibration_record(effective_n=12.5),
        )
        thin, _ = self.run_one(calibration_case())
        self.assertEqual((thin["status"], thin["reason"]), ("unavailable", "insufficient_sample"))
        self.assertIsNone(thin["score"])
        dump(
            self.root / "06_forecasting/09_calibration/forecast/EURUSD/2026-12-20.json",
            calibration_record(skill=0.02),
        )
        good, _ = self.run_one(calibration_case())
        self.assertEqual((good["status"], good["score"], good["passed"]), ("pass", 0.02, True))

    def test_explanation_fidelity_detects_ungrounded_number(self):
        case = {
            "case_id": "explanation_fidelity_EURUSD",
            "eval_kind": "explanation_fidelity",
            "check": "explanation_fidelity",
            "instrument": "EURUSD",
            "threshold": {"op": "gte", "value": 1.0},
        }
        dump(self.root / "agents/records/decision_brief/EURUSD/2026-12-20.json", brief_record())
        good, _ = self.run_one(case)
        self.assertEqual((good["status"], good["score"]), ("pass", 1.0))
        dump(
            self.root / "agents/records/decision_brief/EURUSD/2026-12-20.json",
            brief_record(statement="1w horizon policy ne allow kiya (model_uncertainty=0.99)"),
        )
        bad, _ = self.run_one(case)
        self.assertEqual(bad["status"], "fail")
        self.assertLess(bad["score"], 1.0)
        failed_names = {check["name"] for check in bad["failed_checks"]}
        self.assertIn("counter_number_grounded", failed_names)
        self.assertIn("source_value_cited", failed_names)

    def test_reliability_brief_and_decision_gate_detect_inconsistency(self):
        brief_case = {
            "case_id": "reliability_gate_consistency_EURUSD",
            "eval_kind": "reliability",
            "check": "reliability_brief",
            "instrument": "EURUSD",
            "threshold": {"op": "gte", "value": 1.0},
        }
        gate_case = {
            "case_id": "reliability_decision_gate_EURUSD",
            "eval_kind": "reliability",
            "check": "reliability_decision_gate",
            "instrument": "EURUSD",
            "threshold": {"op": "gte", "value": 1.0},
        }
        dump(self.root / "agents/records/decision_brief/EURUSD/2026-12-20.json", brief_record())
        good, _ = self.run_one(brief_case)
        self.assertEqual(good["status"], "pass")
        broken = brief_record()
        broken["decision"] = "trade"
        dump(self.root / "agents/records/decision_brief/EURUSD/2026-12-20.json", broken)
        bad, _ = self.run_one(brief_case)
        self.assertEqual(bad["status"], "fail")
        self.assertIn("decision_matches_gate", bad["failed_checks"])
        dump(self.root / "07_strategy/10_decision_gate/decision/EURUSD/2026-12-24.json", decision_gate_record())
        good_gate, _ = self.run_one(gate_case)
        self.assertEqual(good_gate["status"], "pass")
        dump(
            self.root / "07_strategy/10_decision_gate/decision/EURUSD/2026-12-24.json",
            decision_gate_record(intents=[{"intent_id": "int-1"}]),
        )
        bad_gate, _ = self.run_one(gate_case)
        self.assertEqual(bad_gate["status"], "fail")
        self.assertIn("no_intents_when_no_trade", bad_gate["failed_checks"])

    def test_validation_verdict_inconsistency_fails(self):
        case = {
            "case_id": "reliability_validation_verdicts",
            "eval_kind": "reliability",
            "check": "reliability_validation",
            "threshold": {"op": "gte", "value": 1.0},
        }
        base = self.root / "07_strategy/02_research_protocol/validation"
        dump(base / "h1/2026-12-20.json", {"verdict": "rejected", "available": True, "checks": {"sample": True, "net_edge": False}})
        dump(base / "h2/2026-12-20.json", {"verdict": "thin", "available": True, "checks": {"sample": False}})
        good, _ = self.run_one(case)
        self.assertEqual((good["status"], good["records"], good["score"]), ("pass", 2, 1.0))
        dump(base / "h3/2026-12-20.json", {"verdict": "validated", "available": True, "checks": {"sample": True, "net_edge": False}})
        bad, _ = self.run_one(case)
        self.assertEqual(bad["status"], "fail")
        self.assertEqual(bad["inconsistent"], ["07_strategy/02_research_protocol/validation/h3/2026-12-20.json"])

    def test_performance_eval_reads_latency_from_audit(self):
        case = {
            "case_id": "performance_latency_cost",
            "eval_kind": "performance",
            "check": "performance_latency_cost",
            "threshold": {"op": "lte", "value": 5000.0},
        }
        audit = self.root / "08_risk_execution/10_audit/audit/2026-12.jsonl"
        audit.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            {"ts": "2026-12-24T23:59:59Z", "payload": {"decision": "no_trade"}},
            {"ts": "2026-12-24T23:59:59Z", "payload": {"latency_ms": 1200.0, "cost_usd": 0.01}},
            {"ts": "2026-12-30T00:00:00Z", "payload": {"latency_ms": 12000.0}},
        ]
        audit.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
        result, _ = self.run_one(case)
        self.assertEqual((result["status"], result["score"]), ("pass", 1200.0))
        self.assertEqual(result["events_scanned"], 2)
        after, _ = self.run_one(case, as_of="2026-12-24")
        self.assertEqual(after["status"], "pass")
        none_case, _ = self.run_one(case, as_of="2026-12-23")
        self.assertEqual((none_case["status"], none_case["reason"]), ("unavailable", "latency_cost_unavailable"))

    def test_outcome_eval_requires_closed_trades(self):
        case = {
            "case_id": "outcome_track_record",
            "eval_kind": "accuracy",
            "check": "outcome_track_record",
            "threshold": {"op": "gt", "value": 0.0},
            "min_closed_trades": 2,
        }
        trades = self.root / "08_risk_execution/06_trade_lifecycle/trades"
        fills = self.root / "08_risk_execution/05_fill_tracking/fills"
        empty, _ = self.run_one(case)
        self.assertEqual((empty["status"], empty["reason"]), ("unavailable", "no_fills"))
        fills.mkdir(parents=True, exist_ok=True)
        (fills / "2026-12-28.jsonl").write_text('{"fill_id": "f1"}\n', encoding="utf-8")
        no_trades, _ = self.run_one(case)
        self.assertEqual((no_trades["status"], no_trades["reason"]), ("unavailable", "no_track_record"))
        dump(trades / "t1.json", {"trade_id": "t1", "closed_at": "2026-12-27T10:00:00Z", "pnl": 12.5})
        dump(trades / "t2.json", {"trade_id": "t2", "closed_at": "2026-12-28T10:00:00Z", "pnl": -2.5})
        dump(trades / "t3.json", {"trade_id": "t3", "closed_at": None, "pnl": None})
        result, _ = self.run_one(case)
        self.assertEqual((result["status"], result["score"]), ("pass", 5.0))
        self.assertEqual(result["closed_trades"], 2)
        future, _ = self.run_one(case, as_of="2026-12-27")
        self.assertEqual((future["status"], future["reason"]), ("unavailable", "insufficient_history"))

    def test_trace_eval_and_generic_metric(self):
        trace_case = {
            "case_id": "reliability_tool_traces",
            "eval_kind": "reliability",
            "check": "reliability_traces",
            "threshold": {"op": "gte", "value": 1.0},
        }
        traces = self.root / "agents/traces"
        traces.mkdir(parents=True, exist_ok=True)
        (traces / "2026-12-28.jsonl").write_text(
            json.dumps({"expected_tools": ["observe", "review"], "tools_called": ["observe", "review", "gate"]}) + "\n",
            encoding="utf-8",
        )
        passed, _ = self.run_one(trace_case)
        self.assertEqual((passed["status"], passed["score"]), ("pass", 1.0))
        (traces / "2026-12-28.jsonl").write_text(json.dumps({"tools_called": ["observe"]}) + "\n", encoding="utf-8")
        missing_gt, _ = self.run_one(trace_case)
        self.assertEqual((missing_gt["status"], missing_gt["reason"]), ("unavailable", "expected_tools_ground_truth_missing"))

        metric_case = {
            "case_id": "metric_task",
            "eval_kind": "accuracy",
            "check": "metric",
            "input": "records/metric.json",
            "metric": "metrics.sharpe",
            "threshold": {"op": "gt", "value": 0.0},
        }
        dump(self.root / "records/metric.json", {"metrics": {"sharpe": 0.5}, "n": 40})
        result, _ = self.run_one(metric_case)
        self.assertEqual((result["status"], result["score"]), ("pass", 0.5))
        dump(self.root / "records/metric.json", {"metrics": {"sharpe": -0.5}})
        failed, _ = self.run_one(metric_case)
        self.assertEqual((failed["status"], failed["score"]), ("fail", -0.5))
        dump(self.root / "records/metric.json", {"metrics": {}})
        gone, _ = self.run_one(metric_case)
        self.assertEqual((gone["status"], gone["reason"]), ("unavailable", "metric_missing"))
        with_n = dict(metric_case, min_n_path="n", min_n=30)
        dump(self.root / "records/metric.json", {"metrics": {"sharpe": 0.5}, "n": 12})
        thin, _ = self.run_one(with_n)
        self.assertEqual((thin["status"], thin["reason"]), ("unavailable", "insufficient_sample"))

    def test_case_exception_marks_run_incomplete(self):
        broken = {
            "case_id": "broken",
            "eval_kind": "accuracy",
            "check": "outcome_track_record",
            "threshold": {"op": "gt", "value": 0.0},
            "min_closed_trades": "many",
        }
        fills = self.root / "08_risk_execution/05_fill_tracking/fills"
        fills.mkdir(parents=True, exist_ok=True)
        (fills / "2026-12-28.jsonl").write_text('{"fill_id": "f1"}\n', encoding="utf-8")
        trades = self.root / "08_risk_execution/06_trade_lifecycle/trades"
        dump(trades / "t1.json", {"trade_id": "t1", "closed_at": "2026-12-27T10:00:00Z", "pnl": 12.5})
        result, run = self.run_one(broken)
        self.assertEqual((result["status"], result["reason"]), ("unavailable", "case_error"))
        self.assertIn("TypeError", result["error"])
        self.assertEqual(run["overall"], "incomplete")


class RunToolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, str(APEX / "_tools" / "run_eval.py"), *args],
            capture_output=True,
            text=True,
            cwd=str(APEX),
        )

    def test_run_tool_writes_suite_and_run_and_is_idempotent(self):
        first = self.run_tool("--date", REAL_DATE, "--out-dir", str(self.out))
        self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
        self.assertIn("overall: fail | pass 12 fail 3 unavailable 7", first.stdout)
        suite_path = self.out / "suites" / "apex_eval_v1.json"
        run_path = self.out / "evals" / f"{REAL_DATE}.json"
        self.assertTrue(suite_path.exists())
        self.assertTrue(run_path.exists())
        suite = json.loads(suite_path.read_text(encoding="utf-8"))
        run = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual((suite["schema"], suite["suite_id"], len(suite["cases"])), (EVAL_SUITE, "apex_eval_v1", 22))
        self.assertEqual((run["schema"], run["overall"]), (EVAL_RUN, "fail"))
        validate(run)
        before = run_path.read_text(encoding="utf-8")
        second = self.run_tool("--date", REAL_DATE, "--out-dir", str(self.out))
        self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
        self.assertEqual(run_path.read_text(encoding="utf-8"), before)
        third = self.run_tool("--date", REAL_DATE, "--out-dir", str(self.out), "--no-write")
        self.assertEqual(third.returncode, 0)
        self.assertEqual(run_path.read_text(encoding="utf-8"), before)

    def test_run_tool_judge_feed_is_advisory_and_written(self):
        judge_path = self.out / "judge_feed.json"
        judge_path.write_text(
            json.dumps(
                {
                    "case_id": "explanation_fidelity_EURUSD",
                    "model_id": "llm/test-judge",
                    "rubric_version": "explanation_fidelity.v1",
                    "scores": {"fidelity": 0.2},
                    "advisory": True,
                }
            ),
            encoding="utf-8",
        )
        result = self.run_tool("--date", REAL_DATE, "--out-dir", str(self.out), "--judge", str(judge_path))
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("overall: fail | pass 12 fail 3 unavailable 7", result.stdout)
        judge_file = self.out / "evals" / REAL_DATE / "judge" / "explanation_fidelity_EURUSD.json"
        self.assertTrue(judge_file.exists())
        judge = json.loads(judge_file.read_text(encoding="utf-8"))
        self.assertEqual(judge["schema"], EVAL_JUDGE)
        self.assertTrue(judge["advisory"])
        run = json.loads((self.out / "evals" / f"{REAL_DATE}.json").read_text(encoding="utf-8"))
        target = next(item for item in run["results"] if item["case_id"] == "explanation_fidelity_EURUSD")
        self.assertEqual(target["status"], "pass")
        self.assertTrue(target["judge"]["advisory"])
        bad_judge = self.out / "bad_judge.json"
        bad_judge.write_text(json.dumps(dict(json.loads(judge_path.read_text(encoding="utf-8")), advisory=False)), encoding="utf-8")
        out2 = self.out / "bad"
        rejected = self.run_tool("--date", REAL_DATE, "--out-dir", str(out2), "--judge", str(bad_judge))
        self.assertEqual(rejected.returncode, 2)
        self.assertFalse((out2 / "evals").exists())

    def test_run_tool_refuses_invalid_suite(self):
        bad_suite = self.out / "bad_suite.json"
        bad_suite.write_text(json.dumps({"suite_id": "x", "name": "x", "version": 1, "cases": [{"case_id": "c"}]}), encoding="utf-8")
        out2 = self.out / "invalid"
        result = self.run_tool("--date", REAL_DATE, "--out-dir", str(out2), "--suite", str(bad_suite))
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid suite", result.stdout)
        self.assertFalse((out2 / "evals").exists())

    def test_run_tool_extra_cases(self):
        cases_path = self.out / "extra_cases.json"
        record_path = self.out / "record.json"
        record_path.write_text(json.dumps({"metrics": {"win_share": 0.55}, "n": 100}), encoding="utf-8")
        cases_path.write_text(
            json.dumps(
                {
                    "case_id": "metric_extra_win_share",
                    "eval_kind": "accuracy",
                    "check": "metric",
                    "input": str(record_path),
                    "metric": "metrics.win_share",
                    "threshold": {"op": "gte", "value": 0.5},
                }
            ),
            encoding="utf-8",
        )
        result = self.run_tool("--date", REAL_DATE, "--out-dir", str(self.out), "--cases", str(cases_path), "--no-write")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("[pass] metric_extra_win_share score 0.55", result.stdout)


if __name__ == "__main__":
    unittest.main()
