"""Decision cycle — the Agno Workflow backbone over deterministic layer outputs.

Contract: apex/agents/CONTEXT.md
Design:   apex/agents/DESIGN.md

    observe  (Python)  06.09 + 06.10  -> evidence packet
    review   (Agent)   AbstentionReview (advisory; guardrail pins gate_decision)
    gate     (Python)  06.10 deterministic policy -> stop=True on any breach
    decide   (Python)  07.10 decision intent record -> fail-closed no_trade if absent
    audit    (Python)  apex.agents.decision_brief/v1 written by `run()` after the workflow

With agno installed the steps run inside an `agno.workflow.Workflow`; without it the
same step functions run sequentially (runtime recorded in the brief).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parent
APEX_ROOT = AGENTS_DIR.parent
for _rel in (
    "_shared",
    "agents",
    "06_forecasting/01_multi_timeframe",
    "06_forecasting/02_market_regime",
    "06_forecasting/04_trend_momentum",
    "06_forecasting/09_calibration",
    "06_forecasting/10_abstention",
):
    _path = str(APEX_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from abstention import AbstentionSpec, abstention_state  # noqa: E402
from guardrails import enforce_deterministic_gate, scored_claims  # noqa: E402
from records import DECISION_BRIEF, publish_one, stamp, validate  # noqa: E402
from reviewer import review_abstention  # noqa: E402
from runtime import agno_available  # noqa: E402
from schemas import NO_TRADE, TRADE_ALLOWED  # noqa: E402

FIXTURES = APEX_ROOT / "tests" / "fixtures"
PAIR_FIXTURES = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}

WORKFLOW_NAME = "decision_cycle"
GATE_NAME = "06.10_abstention_policy"
LIMITS = {
    "llm_role": "advisory_review_only",
    "deterministic_gate": "06.10 abstention policy — agent override blocked",
    "risk_execution": "Layer 08 nahi hai; yahan koi order nahi banta",
    "dry_run": "APEX_AGENT_MODEL aur provider key na ho to koi network call nahi",
    "selective_risk": "pilot mein skip (06.10 record alag se likhta hai)",
}


def load_bars(pair, fixtures=None):
    fixture = PAIR_FIXTURES.get(pair)
    if fixture is None:
        raise KeyError(f"no fixture for {pair}; known: {sorted(PAIR_FIXTURES)}")
    path = Path(fixtures or FIXTURES) / f"{fixture}.json"
    return json.loads(path.read_text(encoding="utf-8")).get("bars", [])


def _evidence_packet(state):
    """Numbers-only view of a 06.10 record — no prose, no agent output."""
    uncertainty = state.get("uncertainty") or {}
    horizons = {}
    for name, item in (state.get("horizons") or {}).items():
        model_uncertainty = item.get("model_uncertainty") or {}
        components = model_uncertainty.get("components") or {}

        def value(key):
            block = components.get(key) or {}
            return block.get("value") if isinstance(block, dict) else None

        horizons[name] = {
            "decision": item.get("decision"),
            "model_uncertainty": model_uncertainty.get("score"),
            "reasons": [f"{r.get('scope')}.{r.get('rule')}" for r in item.get("reasons", [])],
            "calibration_error": value("calibration_error"),
            "skill_vs_random_walk": value("skill_vs_random_walk"),
            "effective_n": value("effective_n"),
        }
    return {
        "pair": state.get("pair"),
        "as_of": state.get("as_of"),
        "available": bool(state.get("available")),
        "decision": state.get("decision", NO_TRADE),
        "decision_reasons": state.get("decision_reasons", []),
        "uncertainty_scores": {
            key: (uncertainty.get(key) or {}).get("score")
            for key in ("data", "model", "disagreement", "missing")
        },
        "missing_core": (uncertainty.get("missing") or {}).get("missing_core", []),
        "horizons": horizons,
    }


def decision_intent_path(apex_root, pair, as_of):
    return Path(apex_root) / "07_strategy" / "10_decision_gate" / "decision" / pair / f"{str(as_of)[:10]}.json"


def read_decision_intent(apex_root, pair, as_of):
    path = decision_intent_path(apex_root, pair, as_of)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class DecisionCycle:
    def __init__(
        self,
        pair,
        as_of,
        bars=None,
        apex_root=None,
        spec=None,
        selective_risk=False,
        model_id=None,
        agent=None,
        fixtures=None,
    ):
        self.pair = pair
        self.as_of = str(as_of)[:10]
        self.bars = bars if bars is not None else load_bars(pair, fixtures)
        self.apex_root = Path(apex_root) if apex_root else APEX_ROOT
        self.spec = spec or AbstentionSpec()
        self.selective_risk = selective_risk
        self.model_id = model_id
        self.agent = agent
        self.state = {}
        self.steps_run = []
        self.runtime = None
        self.written = None

    # ---- steps -----------------------------------------------------------

    def observe(self):
        record = abstention_state(
            self.pair,
            self.bars,
            self.as_of,
            self.spec,
            apex_root=self.apex_root,
            with_selective_risk=self.selective_risk,
        )
        packet = _evidence_packet(record)
        self.state["abstention"] = record
        self.state["packet"] = packet
        return {"content": packet}

    def review(self):
        review, meta = review_abstention(self.state["packet"], model_id=self.model_id, agent=self.agent)
        review, violations = enforce_deterministic_gate(review, self.state["packet"]["decision"])
        self.state["review"] = review
        self.state["review_meta"] = {
            **meta,
            "guardrail_violations": violations,
            "scored_counter_claims": len(scored_claims(review)),
        }
        return {"content": review.model_dump()}

    def gate(self):
        packet = self.state["packet"]
        approved = packet["decision"] == TRADE_ALLOWED
        gate = {
            "gate": GATE_NAME,
            "approved": approved,
            "decision": TRADE_ALLOWED if approved else NO_TRADE,
            "breaches": packet["decision_reasons"],
        }
        self.state["gate"] = gate
        return {"content": gate, "stop": not approved}

    def decide(self):
        record = read_decision_intent(self.apex_root, self.pair, self.as_of)
        path = decision_intent_path(self.apex_root, self.pair, self.as_of)
        if record is None:
            decision, reason = NO_TRADE, "decision_gate_record_absent"
        elif record.get("decision") == "propose":
            decision, reason = "propose", record.get("reason") or "decision_gate_propose"
        else:
            decision, reason = NO_TRADE, record.get("reason") or "decision_gate_no_trade"
        intent = {
            "decision": decision,
            "reason": reason,
            "record": str(path) if record is not None else None,
            "intents": record.get("intents", []) if record is not None else [],
        }
        self.state["intent"] = intent
        return {"content": intent}

    # ---- workflow --------------------------------------------------------

    def _python_workflow(self):
        for name, fn in (
            ("observe", self.observe),
            ("review", self.review),
            ("gate", self.gate),
            ("decide", self.decide),
        ):
            outcome = fn()
            self.steps_run.append({"step": name, "stopped": bool(outcome.get("stop"))})
            if outcome.get("stop"):
                break

    def _agno_workflow(self):
        from agno.workflow import Step, StepOutput, Workflow

        cycle = self

        def executor(name, fn):
            def run(step_input=None):
                outcome = fn()
                cycle.steps_run.append({"step": name, "stopped": bool(outcome.get("stop"))})
                return StepOutput(content=outcome.get("content"), stop=bool(outcome.get("stop")))

            return run

        return Workflow(
            name=WORKFLOW_NAME,
            steps=[
                Step(name=name, executor=executor(name, fn))
                for name, fn in (
                    ("observe", self.observe),
                    ("review", self.review),
                    ("gate", self.gate),
                    ("decide", self.decide),
                )
            ],
            telemetry=False,
        )

    def run(self, write=True):
        """Run the workflow, then write the decision brief. Returns the brief record."""
        if agno_available():
            workflow = self._agno_workflow()
            workflow.run(input=f"{self.pair} {self.as_of}")
            self.runtime = "agno"
        else:
            self._python_workflow()
            self.runtime = "python"

        brief = self.build_brief()
        record = validate(stamp(brief, DECISION_BRIEF))
        if write:
            self.written = publish_one(record, DECISION_BRIEF, self.brief_path())
        return record

    def brief_path(self):
        return self.apex_root / "agents" / "records" / "decision_brief" / self.pair / f"{self.as_of}.json"

    def build_brief(self):
        gate = self.state.get("gate")
        intent = self.state.get("intent")
        if gate is None:
            decision, reason = NO_TRADE, "workflow_stopped_before_gate"
        elif not gate["approved"]:
            decision, reason = NO_TRADE, "abstention_gate"
        elif intent is None:
            decision, reason = NO_TRADE, "workflow_stopped_before_decide"
        else:
            decision, reason = intent["decision"], intent["reason"]
        review = self.state.get("review")
        if intent is None:
            intent = {"decision": "not_evaluated", "reason": "gate_stopped_before_decide", "record": None, "intents": []}
        return {
            "instrument": self.pair,
            "as_of": self.as_of,
            "available": bool(self.state.get("packet", {}).get("available")),
            "decision": decision,
            "reason": reason,
            "gate": gate,
            "evidence": self.state.get("packet"),
            "review": review.model_dump() if review is not None else {},
            "intent": intent,
            "workflow": {
                "name": WORKFLOW_NAME,
                "runtime": self.runtime,
                "steps": self.steps_run,
                "review_meta": self.state.get("review_meta"),
            },
            "spec": {"gate": GATE_NAME, "horizons": list(self.spec.horizons)},
            "limits": LIMITS,
        }


def run_cycle(pair, as_of, **kwargs):
    return DecisionCycle(pair, as_of, **kwargs).run()
