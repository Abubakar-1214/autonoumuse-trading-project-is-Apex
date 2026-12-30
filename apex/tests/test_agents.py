"""Tests for the Agno agent layer (agents/).

Sab se ahem baatein:

    * workflow backbone chalta hai — observe -> review -> gate, aur gate stop kar de to
      decide nahi chalta
    * agent deterministic gate ka `no_trade` badal nahi sakta (guardrail)
    * AbstentionReview schema: `no_trade` par `no_trade_reason` lazmi
    * dry-run default hai — koi model / key na ho to network call nahi
    * brief `apex.agents.decision_brief/v1` envelope se validate hota hai
    * 07.10 record `propose` kahe to gate ke baad decision `propose` aata hai
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APEX = Path(__file__).resolve().parent.parent
for _rel in (
    "_shared",
    "agents",
    "06_forecasting/01_multi_timeframe",
    "06_forecasting/02_market_regime",
    "06_forecasting/04_trend_momentum",
    "06_forecasting/09_calibration",
    "06_forecasting/10_abstention",
):
    sys.path.insert(0, str(APEX / _rel))

import decision_cycle  # noqa: E402
import runtime  # noqa: E402
from decision_cycle import DecisionCycle  # noqa: E402
from guardrails import enforce_deterministic_gate, scored_claims  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from records import DECISION_BRIEF, SCHEMAS, validate  # noqa: E402
from reviewer import dry_run_review, review_abstention  # noqa: E402
from schemas import AbstentionReview, Claim  # noqa: E402

AS_OF = "2026-12-20"


def packet(decision="no_trade", horizons=None, reasons=None):
    if reasons is None:
        reasons = [
            {"scope": "model", "rule": "min_effective_n", "value": 16.9, "threshold": 30},
            {"scope": "model", "rule": "min_skill_vs_random_walk", "value": -0.1527, "threshold": -0.10},
        ] if decision == "no_trade" else []
    if horizons is None:
        horizons = {
            "1w": {"decision": "trade_allowed", "model_uncertainty": 0.37, "reasons": [], "skill_vs_random_walk": -0.0144},
            "1m": {"decision": "trade_allowed", "model_uncertainty": 0.63, "reasons": [], "skill_vs_random_walk": -0.0631},
            "3m": {"decision": decision, "model_uncertainty": 1.0, "reasons": ["model.min_effective_n"], "skill_vs_random_walk": -0.1527},
        }
    return {
        "pair": "EURUSD",
        "as_of": AS_OF,
        "available": True,
        "decision": decision,
        "decision_reasons": reasons,
        "uncertainty_scores": {"data": 0.4, "model": 1.0, "disagreement": 0.527, "missing": 0.24},
        "missing_core": [],
        "horizons": horizons,
    }


def fake_state(decision="no_trade", reasons=None):
    return {
        "pair": "EURUSD",
        "as_of": AS_OF,
        "available": True,
        "decision": decision,
        "decision_reasons": packet(decision, horizons={}, reasons=reasons)["decision_reasons"],
        "uncertainty": {
            "data": {"score": 0.4},
            "model": {"score": 1.0 if decision == "no_trade" else 0.3},
            "disagreement": {"score": 0.527},
            "missing": {"score": 0.24, "missing_core": []},
        },
        "horizons": {
            "1w": {
                "decision": "trade_allowed",
                "model_uncertainty": {"score": 0.37, "components": {"skill_vs_random_walk": {"value": -0.0144}}},
                "reasons": [],
            },
            "1m": {
                "decision": "trade_allowed",
                "model_uncertainty": {"score": 0.63, "components": {"skill_vs_random_walk": {"value": -0.0631}}},
                "reasons": [],
            },
            "3m": {
                "decision": decision,
                "model_uncertainty": {"score": 1.0, "components": {"skill_vs_random_walk": {"value": -0.1527}}},
                "reasons": [{"scope": "model", "rule": "min_effective_n", "value": 16.9, "threshold": 30}],
            },
        },
    }


class FakeAgent:
    def __init__(self, content):
        self.content = content
        self.calls = 0

    def run(self, prompt):
        self.calls += 1
        return type("Response", (), {"content": self.content})()


class TestReviewSchema(unittest.TestCase):
    def test_dry_run_echoes_deterministic_decision(self):
        for decision in ("no_trade", "trade_allowed"):
            review = dry_run_review(packet(decision))
            self.assertEqual(review.gate_decision, decision)
            self.assertEqual(review.pair, "EURUSD")
            if decision == "no_trade":
                self.assertTrue(review.no_trade_reason)
                self.assertTrue(review.blockers)
            else:
                self.assertIsNone(review.no_trade_reason)

    def test_no_trade_requires_reason(self):
        with self.assertRaises(ValidationError):
            AbstentionReview(
                pair="EURUSD",
                as_of=AS_OF,
                gate_decision="no_trade",
                explanation="gate shut",
                no_trade_reason="",
            )

    def test_claim_requires_evidence_tier(self):
        with self.assertRaises(ValidationError):
            Claim(statement="x", source_field="y")

    def test_narrative_only_claims_are_not_scored(self):
        review = dry_run_review(packet("trade_allowed"))
        review = review.model_copy(
            update={
                "counter_evidence": [
                    Claim(statement="macro parece hawkish", evidence_tier="narrative_only", source_field="x"),
                    Claim(statement="skill -0.014", evidence_tier="directly_observed", source_field="y"),
                ]
            }
        )
        scored = scored_claims(review)
        self.assertEqual(len(scored), 1)
        self.assertEqual(scored[0].evidence_tier, "directly_observed")


class TestGuardrails(unittest.TestCase):
    def test_agent_cannot_override_gate(self):
        review = dry_run_review(packet("trade_allowed"))
        pinned, violations = enforce_deterministic_gate(review, "no_trade")
        self.assertEqual(pinned.gate_decision, "no_trade")
        self.assertEqual(len(violations), 1)
        self.assertIn("gate_override_blocked", violations[0])
        self.assertTrue(pinned.no_trade_reason)

    def test_agreeing_agent_has_no_violation(self):
        review = dry_run_review(packet("no_trade"))
        pinned, violations = enforce_deterministic_gate(review, "no_trade")
        self.assertEqual(violations, [])
        self.assertEqual(pinned.gate_decision, "no_trade")


class TestRuntime(unittest.TestCase):
    def test_dry_run_is_default_without_model_env(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(runtime.live_model_id())
            review, meta = review_abstention(packet("no_trade"))
        self.assertEqual(meta["runtime"], "dry_run")
        self.assertIsNone(meta["model_id"])
        self.assertEqual(review.gate_decision, "no_trade")

    def test_dry_run_needs_provider_key_too(self):
        env = {runtime.MODEL_ENV: "gpt-5.4-mini"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertIsNone(runtime.live_model_id())

    def test_provider_failure_falls_back_to_dry_run(self):
        class Broken:
            def run(self, prompt):
                raise RuntimeError("provider down")

        review, meta = review_abstention(packet("no_trade"), agent=Broken())
        self.assertEqual(meta["runtime"], "dry_run")
        self.assertIn("provider down", meta["fallback_reason"])
        self.assertEqual(review.gate_decision, "no_trade")

    def test_agent_schema_failure_falls_back_to_dry_run(self):
        review, meta = review_abstention(packet("no_trade"), agent=FakeAgent({"nonsense": True}))
        self.assertEqual(meta["runtime"], "dry_run")
        self.assertTrue(meta["fallback_reason"])
        self.assertEqual(review.gate_decision, "no_trade")

    def test_injected_agent_output_is_used_and_guardrailed(self):
        override = AbstentionReview(
            pair="EURUSD",
            as_of=AS_OF,
            gate_decision="trade_allowed",
            explanation="looks fine",
            blockers=[],
            counter_evidence=[],
            no_trade_reason=None,
        )
        agent = FakeAgent(override)
        cycle = DecisionCycle("EURUSD", AS_OF, bars=[], selective_risk=False, agent=agent)
        with mock.patch.object(decision_cycle, "abstention_state", return_value=fake_state("no_trade")):
            record = cycle.run(write=False)
        self.assertEqual(agent.calls, 1)
        self.assertEqual(record["workflow"]["review_meta"]["runtime"], "agno")
        self.assertEqual(len(record["workflow"]["review_meta"]["guardrail_violations"]), 1)
        self.assertEqual(record["review"]["gate_decision"], "no_trade")
        self.assertEqual(record["decision"], "no_trade")
        self.assertEqual(record["reason"], "abstention_gate")


class TestDecisionCycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cycle = DecisionCycle("EURUSD", AS_OF, apex_root=Path(cls.tmp.name))
        cls.record = cls.cycle.run(write=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_real_capture_gate_stops_before_decide(self):
        self.assertEqual(self.record["decision"], "no_trade")
        self.assertEqual(self.record["reason"], "abstention_gate")
        self.assertFalse(self.record["gate"]["approved"])
        self.assertTrue(self.record["gate"]["breaches"])
        steps = [step["step"] for step in self.record["workflow"]["steps"]]
        self.assertEqual(steps, ["observe", "review", "gate"])
        self.assertNotIn("decide", steps)
        self.assertEqual(self.record["intent"]["decision"], "not_evaluated")

    def test_review_is_typed_and_dry_run(self):
        meta = self.record["workflow"]["review_meta"]
        self.assertEqual(meta["runtime"], "dry_run")
        self.assertIsNone(meta["model_id"])
        self.assertEqual(meta["guardrail_violations"], [])
        review = AbstentionReview.model_validate(self.record["review"])
        self.assertEqual(review.gate_decision, "no_trade")
        self.assertTrue(review.no_trade_reason)
        self.assertEqual(self.record["evidence"]["decision"], "no_trade")

    def test_brief_is_valid_record_on_disk(self):
        self.assertIn(DECISION_BRIEF, SCHEMAS)
        validate(self.record)
        self.assertEqual(self.record["schema"], DECISION_BRIEF)
        path = Path(self.tmp.name) / "agents" / "records" / "decision_brief" / "EURUSD" / f"{AS_OF}.json"
        self.assertTrue(path.exists())
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["schema"], DECISION_BRIEF)
        self.assertEqual(on_disk["decision"], "no_trade")

    @unittest.skipUnless(runtime.agno_available(), "agno not installed")
    def test_workflow_ran_on_agno(self):
        self.assertEqual(self.record["workflow"]["runtime"], "agno")
        from agno.workflow import Workflow

        self.assertIsInstance(self.cycle._agno_workflow(), Workflow)


class TestAllowedPath(unittest.TestCase):
    def test_decision_gate_propose_flows_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            record_path = root / "07_strategy" / "10_decision_gate" / "decision" / "EURUSD" / f"{AS_OF}.json"
            record_path.parent.mkdir(parents=True)
            record_path.write_text(
                json.dumps({"decision": "propose", "reason": "all_hard_rules_passed", "intents": [{"horizon": "1w"}]}),
                encoding="utf-8",
            )
            cycle = DecisionCycle("EURUSD", AS_OF, bars=[], apex_root=root)
            with mock.patch.object(decision_cycle, "abstention_state", return_value=fake_state("trade_allowed")):
                brief = cycle.run(write=False)
        steps = [step["step"] for step in brief["workflow"]["steps"]]
        self.assertEqual(steps, ["observe", "review", "gate", "decide"])
        self.assertTrue(brief["gate"]["approved"])
        self.assertEqual(brief["decision"], "propose")
        self.assertEqual(brief["intent"]["intents"], [{"horizon": "1w"}])

    def test_missing_decision_gate_record_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cycle = DecisionCycle("EURUSD", AS_OF, bars=[], apex_root=Path(tmp))
            with mock.patch.object(decision_cycle, "abstention_state", return_value=fake_state("trade_allowed")):
                brief = cycle.run(write=False)
        self.assertEqual(brief["decision"], "no_trade")
        self.assertEqual(brief["reason"], "decision_gate_record_absent")

    def test_unavailable_abstention_state_is_no_trade(self):
        state = {
            "pair": "EURUSD",
            "as_of": AS_OF,
            "available": False,
            "decision": "no_trade",
            "decision_reasons": [],
            "uncertainty": {},
            "horizons": {},
        }
        cycle = DecisionCycle("EURUSD", AS_OF, bars=[], apex_root=Path("/nonexistent/apex"))
        with mock.patch.object(decision_cycle, "abstention_state", return_value=state):
            brief = cycle.run(write=False)
        self.assertFalse(brief["available"])
        self.assertEqual(brief["decision"], "no_trade")
        self.assertEqual(brief["reason"], "abstention_gate")


if __name__ == "__main__":
    unittest.main()
