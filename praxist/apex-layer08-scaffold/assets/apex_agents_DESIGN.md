---
title: Agno Agent Layer — design spec
layer: agents
status: pilot
updated: 2026-12-24
---

# Agno Agent Layer — design spec

Research basis: `../../docs/agno-layer-research.md` (2026-12-11). Yeh document us research ko
is repo ki asli shakal par utarta hai: **10 deterministic layers already maujood hain**,
Agno unke upar sirf **orchestration aur judgment** ka layer hai — koi layer Agno ke liye
dobara nahi likhi jati.

## Ek line ka jawab

> **Workflow backbone, agents uske andar steps.** Jahan jawab mein judgment hai wahan ek
> chhota typed Agent; jahan arithmetic / validation / rule hai wahan plain Python.
> **Layer 08 (risk / execution) mein zero LLM** — woh pure Python service rehti hai,
> workflow sirf usay call karta hai.

Chaar non-negotiables:

1. **Deterministic gate authoritative hai.** Agent ka output advisory hai; woh deterministic
   policy ka `no_trade` kabhi `trade` mein nahi badal sakta (`guardrails.py`).
2. **Har agent ka output typed hai** — Pydantic `output_schema`. Parse fail ya provider down
   → deterministic fallback, naya position nahi.
3. **Har claim par `evidence_tier`** — `directly_observed` / `inferred_from_proxy` /
   `narrative_only`. Narrative-only claims evidence mein count nahi hote.
4. **Dry-run default hai.** `APEX_AGENT_MODEL` + provider key set na ho to koi network call
   nahi hota; wahi schema, wahi workflow, deterministic reviewer bharta hai (audit mein
   `review.runtime = "dry_run"`).

## Agents / Teams / Workflows — roster

| ID | Naam | Construct | Layer | Reads (deterministic outputs) | Output shape | Model tier | Guardrail |
|---|---|---|---|---|---|---|---|
| A-01 | Data Integrity Triage | Agent | 01 | quality verdict records (`apex.quality.verdict/v1`) | `QuarantineDecision` (`proceed`/`quarantine`/`halt`, severity) | small | `critical` → workflow `stop=True` |
| A-02 | Microstructure Desk | Team (broadcast) | 02 | `02/05 spread_state`, `02/02 order_flow`, `02/03 liquidity_topology`, `02/04 dealer_inventory` | `MicrostructureRead` (typed claims) | small–medium | claim tier required |
| A-03 | Macro Desk | Team (coordinate) | 03 | `03/01 macro_state`, `03/02 reaction_function`, `03/05 communication` | `MacroRead` (typed claims) | small–medium | numeric claim + series id + timestamp; expectation absent → `unknown` |
| A-04 | Surface Interpreter | Agent | 04 | `04/01 yield_curve`, `04/06 volatility`, `04/07 cross_asset` | `OptionsRead` | small–medium | default `directional_signal = none` |
| A-05 | Flows Router | Team (route) | 05 | `05/*` calendar, COT, fixing, seasonality records | `FlowRead` | small | sirf active event; kuch na ho to `NO_ACTIVITY` |
| A-06 | Mechanism Reasoner | Agent / Team | 06 | `06/02 market_regime`, `06/03 change_point`, `06/07 mechanism`, `06/08 scenarios` | `CausalHypothesis` (mechanism, channel, supporting + counter evidence, falsifiable implication, claim tier) | **strong** | counter-evidence lazmi; falsifiable implication non-empty |
| **A-07** | **Abstention Reviewer** (pilot) | **Agent** | **06 / 07** | `06.09 calibration` numbers + `06.10 uncertainty` record, `07.10 decision intent` record | **`AbstentionReview`** | **small** | **gate override blocked; `no_trade` → `no_trade_reason` lazmi** |
| A-08 | Strategy Lab | Team (coordinate) | 07 | `07/02 validation`, `07/03 signal_fusion` | `StrategyEligibility` | strong | unvalidated strategy propose nahi kar sakta; weight/size Python se |
| A-09 | Execution Planner | Agent | 08 | cost model, `07.10` intents (advisory only) | `ExecutionPlan` (TWAP/limit vs market) | small | **risk gate pehle pure Python**; order placement `@tool(requires_confirmation=True)` |
| — | **Risk Governor** | **koi LLM nahi** | 08 | `07.10` intents, limits | `PreTradeVerdict` | — | pure Python, `StepOutput(stop=True)` on breach |
| A-10 | Research Memory | Agent (`learning=True`) | 09 | decision briefs, evals | `MemoryWrite` | medium | model/strategy promotion par human approval |
| A-11 | Incident Diagnoser | Agent | 10 | audit records, traces | `IncidentReport` | medium | limits change nahi kar sakta |

Pilot mein sirf **A-07 Abstention Reviewer** + **decision cycle workflow** bane hain. Baqi
roster design hai — jab us layer ka consumer ban jayega tab usi pattern par banega.

## Decision cycle — workflow backbone

`agents/decision_cycle.py` — `DecisionCycle(pair, as_of, bars)`.

```
observe   (Python)   06.09 forecast_state + 06.10 abstention_state  → evidence packet (numbers only)
   ↓
review    (Agent)    AbstentionReview (typed, advisory only)        → guardrail pins gate_decision
   ↓
gate      (Python)   06.10 deterministic policy (any breach → no_trade) → breach? StepOutput(stop=True)
   ↓ (sirf trade_allowed par)
decide    (Python)   07.10 decision gate record (propose / no_trade) — absent → no_trade, fail-closed
   ↓
audit     (Python)   apex.agents.decision_brief/v1 → agents/records/decision_brief/<pair>/<date>.json
```

- **Stop semantics:** gate `stop=True` hone par `decide` nahi chalta; brief mein
  `decision: no_trade`, `reason: abstention_gate`. `audit` workflow ke bahar `run()` mein
  likha jata hai taake stop hone par bhi record bane.
- **Inputs:** `pair`, `as_of`, `bars` (default: `tests/fixtures` MT5 daily bars, wahi jo
  `06.09` / `06.10` runners use karte hain).
- **Output record:** `apex.agents.decision_brief/v1` — envelope `_shared/records.py` se.
- **Runner:** `python _tools/run_decision_cycle.py --date 2026-12-20 --pair EURUSD`.

Baad ke steps (abhi nahi): `gate` ke baad Layer 08 ka pure-Python pre-trade risk gate, phir
execution intent + HITL approval. Us waqt bhi LLM risk limit nahi badal sakta.

## LLM judgment vs plain Python

| Kaam | Kis mein | Kyun |
|---|---|---|
| Calibration, quantiles, Brier, effective_n | Python (`06.09`) | arithmetic, reproducible |
| Uncertainty decomposition + abstention policy | Python (`06.10`) | deterministic rule, thresholds a priori |
| Evidence explanation, blocker summary, counter-evidence | **Agent** (A-07) | interpretation, schema-bound |
| Mechanism / causal narrative | **Agent** (A-06, baad mein) | judgment |
| Sizing, cost, portfolio, limits, risk gate, order placement | **Python** | rule + arithmetic; LLM non-deterministic |
| Decision brief / audit record | Python | envelope + hash-able trail |

## Model tier & budget

| Kaam | Tier | Model env |
|---|---|---|
| Triage, abstention review, routing | small | `APEX_AGENT_MODEL` (default suggestion: `gpt-5.4-mini`, research doc §4.2) |
| Mechanism / forecast / strategy fusion | strongest | alag env jab A-06/A-08 bane |
| Risk / execution / arithmetic | none | — |

`tool_call_limit` har agent par; pilot agent ke paas koi tool nahi (packet hi uska evidence
hai), is liye latency ~1 call. Provider down → dry-run reviewer, naya position nahi.

## Writes

| Output | Path |
|---|---|
| Decision brief (`apex.agents.decision_brief/v1`) | `agents/records/decision_brief/<pair>/<date>.json` |

## Failure modes

| Kya | Rok |
|---|---|
| Agent deterministic `no_trade` ko trade bana de | `guardrails.enforce_deterministic_gate` — violation record mein, decision pinned |
| Agent ne bina evidence claim kiya | har claim par `evidence_tier`; `narrative_only` scored nahi |
| LLM output schema se bahar | Pydantic validation; fail → dry-run fallback + `fallback_reason` |
| 07.10 record missing / stale | `no_trade`, `reason: decision_gate_record_absent` (fail-closed) |
| Workflow step skip ho jaye | fixed `Workflow` steps; gate `stop=True` se `decide` bypass |
| Provider down / key nahi | dry-run reviewer, wahi schema |
| LLM risk limit badle | Layer 08 kabhi agent nahi; limits pure Python |

## Build order

| Phase | Kya | Status |
|---|---|---|
| P0 | `agents/` runtime, schemas, guardrails, A-07, decision cycle workflow (dry-run), tests | **pilot — is thread** |
| P1 | Layer 08 pure-Python pre-trade risk gate + kill switch | Layer 08 ka kaam |
| P2 | AgentOS entrypoint (`PostgresDb`, `tracing`, `scheduler`) | baad mein |
| P3 | A-06 Mechanism Reasoner (06.07 / 06.08 outputs par) | baad mein |
| P4 | A-08 Strategy Lab (07.02 / 07.03 par) | baad mein |
| P5 | HITL: `@tool(requires_confirmation=True)` on order placement | Layer 08 ke saath |
| P6 | Evals (`AccuracyEval`, `AgentAsJudgeEval`) + A-10 Research Memory | baad mein |
