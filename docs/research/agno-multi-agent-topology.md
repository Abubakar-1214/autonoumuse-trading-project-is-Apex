# Agno Multi-Agent Topology — Full Research

**Project:** Autonomous Forex / Metals / Futures Trading AI (APEX)
**Scope:** Layer 00 → Layer 10, har layer ka Agno implementation
**Version:** 1.0
**Date:** 2026-12-11

---

## 0. Executive summary

Aapka 10-layer architecture Agno par **team-of-teams + workflow backbone** ke roop mein implement hoti hai. Har layer ek "capability group" hai, jiske andar:

- **Deterministic work** → Python functions / Workflow `Step` (no LLM)
- **Interpretation work** → `Agent` with `output_schema`
- **Multi-perspective work** → `Team` (broadcast / route / coordinate / tasks)
- **Fixed cadence work** → `Workflow` + AgentOS `scheduler`

**Golden rule:** LLM ko sirf wahan rakho jahan *judgment* chahiye. Risk math, fill logic, PIT storage, aur cost accounting — sab plain Python.

---

## 1. Architecture decisions (final)

### D1 — Backbone Workflow hai, Team nahi

```
Decision Cycle (Workflow)
├── Step 1: observe      (Workflow, pure Python)   L00/L01
├── Step 2: understand   (Team, broadcast)         L02–L05
├── Step 3: reason       (Team, tasks)             L06
├── Step 4: decide       (Team, coordinate)        L07
├── Step 5: authorize    (Workflow, pure Python)   L08
└── Step 6: act          (Team + HITL tools)       L08
```

**Kyun:** Team-first design mein leader decide karta hai ke kaunse members chalenge. Iska matlab risk gate kabhi skip ho sakti hai. Workflow us gate ko **code** bana deta hai.

### D2 — Har layer ka output typed hai

Har agent `output_schema=<PydanticModel>` use karega. Free text sirf Layer 10 ke incident reports mein.

**Kyun:** typed output = validators chal sakte hain, evals compare kar sakte hain, aur downstream layer ko guess nahi karna padta.

### D3 — Evidence tier har claim par lazmi

```python
class Claim(BaseModel):
    statement: str
    evidence_tier: Literal["directly_observed", "inferred_from_proxy", "narrative_only"]
    source_timestamp: datetime
    source_id: str
```

`post_hooks` mein: `narrative_only` claims score se nikal do.

### D4 — Abstention first-class citizen hai

`StepOutput(stop=True)` = "aaj trade nahi". Yeh normal outcome hai, error nahi.

### D5 — Risk plane LLM-free hai

`l08_risk_exec/` mein **zero** LLM imports. Yeh ek alag Python package hai jo sirf function calls expose karta hai.

---

## 2. Agno primitives — reference

| Primitive | Import | Kab |
|---|---|---|
| `Agent` | `from agno.agent import Agent` | Single-purpose reasoning |
| `Team` | `from agno.team import Team, TeamMode` | Multi-perspective |
| `Workflow` | `from agno.workflow import Workflow, Step, StepInput, StepOutput` | Fixed process |
| `AgentOS` | `from agno.os import AgentOS` | Serving + tracing + scheduling |
| `Knowledge` | `from agno.knowledge.knowledge import Knowledge` | RAG |
| `PgVector` | `from agno.vectordb.pgvector import PgVector` | Vector store |
| `PostgresDb` | `from agno.db.postgres import PostgresDb` | Sessions/traces |
| `tool` | `from agno.tools import tool` | HITL tools |

**TeamMode values:** `coordinate` (default) · `route` · `broadcast` · `tasks`

**Workflow containers:** `Step`, `Steps`, `Parallel`, `Loop`, `Condition`, `Router`

---

## 3. Layer-by-layer specification

### Layer 00 — Data Acquisition & Connectivity

| Item | Value |
|---|---|
| Agno construct | `Workflow` (0 agents) |
| Runtime | AgentOS scheduler, cron `*/1 * * * *` |
| DB | DuckDB (raw_ticks), Postgres (run log) |

```python
from agno.workflow import Workflow, Step, StepInput, StepOutput
import duckdb

def fetch_ticks(step_input: StepInput) -> StepOutput:
    since = step_input.additional_data["since"]
    rows = []
    for sym in SOURCE_REGISTRY.symbols():
        rows += connector(sym).get_ticks(since)
    duckdb.sql("INSERT INTO raw_ticks SELECT * FROM rows")
    return StepOutput(content={"count": len(rows), "since": since})

dac = Workflow(name="DAC", steps=[Step(name="fetch", executor=fetch_ticks)])
```

**Kya LLM nahi karta:** connector selection, retry policy, schema mapping.

---

### Layer 01 — Data, Sensing & Evidence Integrity

| Item | Value |
|---|---|
| Agno construct | `Workflow` + 1 triage `Agent` |
| Model | `gpt-5.4-mini` (cheap) |
| Output | `QuarantineDecision` |

```python
class QuarantineDecision(BaseModel):
    action: Literal["proceed", "quarantine", "halt"]
    reason: str
    severity: Literal["low", "medium", "critical"]

triage_agent = Agent(
    name="Data Triage",
    model=OpenAIResponses(id="gpt-5.4-mini"),
    instructions=[
        "Sirf validation report ke numbers dekho. Andaza mat lagao.",
        "stale / gap / timestamp inversion → quarantine ya halt.",
        "Critical flag par kabhi 'proceed' nahi.",
    ],
    output_schema=QuarantineDecision,
    tool_call_limit=3,
)

def validate(step_input: StepInput) -> StepOutput:
    report = run_checks(step_input.previous_step_content)
    if report["severity"] == "critical":
        return StepOutput(content=report, stop=True)
    verdict = triage_agent.run(str(report)).content
    return StepOutput(content={"report": report, **verdict.model_dump()})
```

**PIT storage schema:**

| Column | Type | Matlab |
|---|---|---|
| `valid_from` | timestamptz | Kab se sach |
| `valid_to` | timestamptz | Kab tak sach (NULL = current) |
| `ingested_at` | timestamptz | Humne kab dekha |
| `revision` | int | Vendor ne kitni baar badla |

Backtest query: `WHERE valid_from <= :as_of AND (valid_to IS NULL OR valid_to > :as_of) AND ingested_at <= :as_of`

---

### Layer 02 — Market Structure & Participant Behaviour

| Item | Value |
|---|---|
| Agno construct | `Team(mode=TeamMode.broadcast)` |
| Members | 6 specialist agents |
| Model | `gpt-5.4-mini` |

```python
microstructure_team = Team(
    name="Microstructure Desk",
    mode=TeamMode.broadcast,
    model=OpenAIResponses(id="gpt-5.4-mini"),
    members=[
        Agent(name="Order Flow", role="Signed volume, aggressor imbalance",
              tools=[signed_flow, trade_intensity], output_schema=OrderFlowReport),
        Agent(name="Liquidity", role="Depth, spread state, replenishment",
              tools=[depth, spread_state, replenish], output_schema=LiquidityReport),
        Agent(name="Dealer Inventory", role="Inventory stress proxies",
              tools=[inventory_proxy], output_schema=InventoryReport),
        Agent(name="Spread Dynamics", role="Widening/normalisation",
              tools=[spread_state], output_schema=SpreadReport),
        Agent(name="Depth Resilience", role="Refill speed, quote fade",
              tools=[replenish], output_schema=DepthReport),
        Agent(name="Venue Quality", role="Which venue best represents price",
              tools=[venue_quality], output_schema=VenueReport),
    ],
    instructions=[
        "Har claim par evidence_tier lazmi.",
        "OHLC-only feed → aggressor flow = inferred_from_proxy.",
        "Conflicting reports ko chhupao nahi — dono do.",
    ],
)
```

**Kyun broadcast:** yeh 6 analyses ek doosre se independent hain. Sequential chalane ka koi faida nahi. Broadcast = parallel + leader synthesize.

---

### Layer 03 — Macro, Policy & Fundamental Economics

| Item | Value |
|---|---|
| Agno construct | `Team(mode=TeamMode.coordinate)` |
| Members | 6 agents |
| Knowledge | CB statements (RAG) |

```python
macro_team = Team(
    name="Macro Desk",
    mode=TeamMode.coordinate,
    model=OpenAIResponses(id="gpt-5.4-mini"),
    members=[
        macro_state_agent, cb_reaction_agent, policy_path_agent,
        surprise_agent, comms_agent, shock_decomp_agent,
    ],
    knowledge=cb_statements_knowledge,
    instructions=[
        "Policy surprise vs information shock alag rakho.",
        "Har number ke saath series_id + timestamp.",
        "Expectation data na ho → 'unknown'. Guess nahi.",
    ],
)
```

**Kyun coordinate:** macro question aksar "kaunsa data point relevant hai" par depend karta hai — fixed routing possible nahi.

---

### Layer 04 — Rates, Derivatives, Funding & Cross-Asset

| Item | Value |
|---|---|
| Agno construct | `Workflow` (math) + 1 interpretation agent |
| Tools | scipy, numpy |

```python
rates_workflow = Workflow(
    name="Rates & Derivatives",
    steps=[
        Step(name="curve",     executor=build_curve),
        Step(name="basis",     executor=build_basis),
        Step(name="forwards",  executor=build_fwd_swap),
        Step(name="surface",   executor=build_vol_surface),
        Step(name="implied",   executor=build_implied_dist),
        Step(name="interpret", executor=surface_reader_agent),
    ],
)
```

**Surface reader output:**

```python
class OptionsRead(BaseModel):
    tail_priced: Literal["upside", "downside", "both", "none"]
    directional_signal: Literal["none", "weak", "moderate", "strong"]
    reasoning: str
    caveats: list[str]
```

Default `directional_signal = "none"`. Upar jaane ke liye explicit evidence chahiye — research kehti hai options directional forecast nahi hote.

---

### Layer 05 — Positioning, Flows, Calendar & Narrative

| Item | Value |
|---|---|
| Agno construct | `Team(mode=TeamMode.route)` |
| Members | 6 agents |
| Guardrail | COT lag tool ke andar |

```python
flow_team = Team(
    name="Flows Desk",
    mode=TeamMode.route,
    members=[cot_agent, flow_proxy_agent, hedging_agent,
             fixing_agent, month_end_agent, seasonality_agent],
    instructions=[
        "Jo aaj calendar par active hai usi ko route karo.",
        "Kuch active na ho → NO_ACTIVITY return karo.",
        "COT ka 3-din lag tool ke andar enforce hai.",
    ],
)
```

**Kyun route:** fixings, month-end, seasonality — yeh sab date-dependent hain. Roz sab chalana paisa aur waqt zaya karna hai.

---

### Layer 06 — Market State, Prediction & Decision Intelligence

**Yeh AI ka dimaag hai.**

| Item | Value |
|---|---|
| Agno construct | Nested `Team(mode=TeamMode.tasks)` |
| Model | `gpt-5.4` (strongest) |
| Iterations | `max_iterations=4` |

```python
state_team = Team(name="State", members=[mtf, regime, changepoint, trend, carry, rel_strength])
reasoning_team = Team(name="Reasoning", members=[causal, scenario])
calibration_team = Team(name="Calibration", members=[calibrator, evaluator])

forecast_team = Team(
    name="Forecast Desk",
    mode=TeamMode.tasks,
    max_iterations=4,
    model=OpenAIResponses(id="gpt-5.4"),
    members=[state_team, reasoning_team, forecast_agent, calibration_team],
    instructions=[
        "Tarteeb: state → mechanism → scenario → probability.",
        "Har forecast: horizon, distribution, invalidation.",
        "Evidence conflicting → 'no edge'. Zabardasti direction nahi.",
    ],
)
```

**Causal hypothesis schema:**

```python
class CausalHypothesis(BaseModel):
    mechanism: str
    channel: Literal["order_flow", "rates", "positioning", "macro", "liquidity", "other"]
    supporting_evidence: list[EvidenceItem]
    counter_evidence: list[EvidenceItem]
    falsifiable_implication: str
    confidence: float
    claim_tier: Literal["directly_observed", "inferred_from_proxy", "narrative_only"]
```

**Forecast schema:**

```python
class Forecast(BaseModel):
    horizon: Literal["1m", "5m", "15m", "1h", "1d"]
    direction_prob: dict[Literal["up", "flat", "down"], float]
    expected_move_pips: float
    expected_range_pips: float
    calibration_bucket: str
    invalidation: list[str]
    no_trade_reason: str | None

    @model_validator(mode="after")
    def probs_sum_to_one(self):
        if abs(sum(self.direction_prob.values()) - 1.0) > 0.001:
            raise ValueError("direction_prob must sum to 1.0")
        return self
```

**Calibration:** LLM khud calibrate nahi karta. `isotonic_calibrate(prob, bucket)` plain Python (sklearn) hai.

---

### Layer 07 — Strategy Research & Portfolio Construction

| Item | Value |
|---|---|
| Agno construct | `Team` (research) + `Workflow` (optimization) |

```python
strategy_team = Team(
    name="Strategy Lab",
    mode=TeamMode.coordinate,
    members=[discovery, taxonomy, redundancy, fusion, routing],
    model=OpenAIResponses(id="gpt-5.4"),
)

portfolio_workflow = Workflow(steps=[
    Step(name="eligibility", executor=strategy_team),
    Step(name="optimize",    executor=optimize_weights),     # cvxpy
    Step(name="feasibility", executor=broker_constraints),   # python
])
```

**$100 account ka asli constraint — minimum lot:**

```python
def broker_constraints(step_input: StepInput) -> StepOutput:
    approved = []
    for t in step_input.previous_step_content["trades"]:
        if t["min_lot_loss"] > t["allowed_risk"]:
            t["status"] = "SKIPPED_MIN_LOT"
        elif t["spread_cost"] > t["expected_edge"] * 0.25:
            t["status"] = "SKIPPED_COST"
        else:
            t["status"] = "OK"
            approved.append(t)
    return StepOutput(content={"trades": approved})
```

Yeh **optimizer ke andar** hard filter hai, agent ka mashwara nahi.

---

### Layer 08 — Risk, Execution & Trade Lifecycle

**Zero LLM. Poora Python.**

```python
def pre_trade_risk(step_input: StepInput) -> StepOutput:
    intent = step_input.previous_step_content
    checks = [
        check_daily_loss_limit(),
        check_exposure_limit(),
        check_margin(intent),
        check_spread_ok(intent["symbol"]),
        check_news_freeze(intent["symbol"]),
        check_duplicate_order(intent),
        check_correlation_cap(intent),
        check_kill_switch(),
    ]
    failed = [c.name for c in checks if not c.passed]
    if failed:
        return StepOutput(content={"approved": False, "failed": failed}, stop=True)
    return StepOutput(content={"approved": True})

risk_gate = Workflow(name="Risk Gate", steps=[Step(name="pre_trade", executor=pre_trade_risk)])
```

**Order placement — HITL:**

```python
from agno.tools import tool

@tool(requires_confirmation=True)
def place_order(symbol: str, side: str, lots: float, sl_pips: float) -> str:
    """Broker par order bhejta hai. Insaan approve karega tabhi chalega."""
    return broker.send_order(symbol=symbol, side=side, lots=lots, sl_pips=sl_pips)
```

**Rollout ladder:**

| Stage | Autonomy | Approval |
|---|---|---|
| Paper | Full auto | None (simulated) |
| Micro-live ($100) | Full auto | Pehli 100 trades manual |
| Live | Full auto | Daily loss limit par stop |

---

### Layer 09 — Learning, Research, Simulation & Evaluation

| Item | Value |
|---|---|
| Agno construct | `Agent(learning=True)` + `Knowledge` + `EvalSuite` |

```python
research_agent = Agent(
    name="Research Memory",
    model=OpenAIResponses(id="gpt-5.4"),
    knowledge=Knowledge(vector_db=PgVector(table_name="apex_research", db_url=PG_URL)),
    learning=True,
    search_knowledge=True,
    db=PostgresDb(db_url=PG_URL),
)
```

**Learning stores:**

| Store | Kis kaam |
|---|---|
| Decision Log | Kaunsa faisla, kis wajah se, kya hua |
| Entity Memory | "EURUSD", "Fed", "carry trade" ke facts |
| Learned Knowledge | Cross-session insights |
| Session Context | Abhi research ka maqsad |

**Evals:**

| Eval | Kya naapta hai |
|---|---|
| `AccuracyEval` | Forecast calibration |
| `AgentAsJudgeEval` | Explanation fidelity |
| `ReliabilityEval` | Expected tools chale ya nahi |
| `PerformanceEval` | Latency / cost |
| `EvalSuite` | Sab CI mein |

**Promotion gate:** `Condition` step — `shadow.champion_delta > 0.02` **aur** human approve → promote.

---

### Layer 10 — Reliability, Security, Governance & Autonomous Control

```python
app = AgentOS(
    agents=[research_agent, triage_agent],
    teams=[microstructure_team, macro_team, flow_team, forecast_team, strategy_team],
    workflows=[dac, risk_gate, portfolio_workflow],
    db=PostgresDb(db_url=PG_URL),
    tracing=True,
    scheduler=True,
).get_app()
```

**Free:** traces, session replay, tool args, latency, cost, approvals, roles/scopes.
**Khud:** model registry (version + hash + training window), append-only decision audit, kill switch, incident runbook.

---

## 4. Cross-cutting

### 4.1 Storage

| Data | Store | Kyun |
|---|---|---|
| Ticks/bars | DuckDB / TimescaleDB | Volume + PIT |
| Sessions/traces | Postgres (`PostgresDb`) | AgentOS native |
| Research | `PgVector` | RAG |
| Decisions | Postgres append-only | Audit |
| Features | Parquet (versioned) | Reproducibility |

### 4.2 Model tiers

| Layer | Model | Kyun |
|---|---|---|
| 00, 08 | none | Pure Python |
| 01, 05 | mini | Classification |
| 02, 03, 04 | mini–medium | Bounded |
| 06, 07 | **strongest** | Asli judgment |
| 09, 10 | medium | Ops |

### 4.3 Latency

1-minute cycle → ~15–20s LLM budget:
- L02–L05 cached (har minute nahi)
- L06 + L08 har cycle
- `tool_call_limit=3–5` har agent

### 4.4 Fail-safes

- `output_schema` parse fail → `None` → `stop=True`
- Har step ke baad cost/time budget check
- Data quality < threshold → no trade
- Provider down → purani regime, koi naya position nahi

---

## 5. Build order

| Phase | Kaam | Agno |
|---|---|---|
| P0 | AgentOS + Postgres + tracing | `AgentOS.get_app()` |
| P1 | L00 + L01 + PIT storage | `Workflow` + scheduler |
| P2 | L08 risk gate (paper) | `Workflow`, Python |
| P3 | L02 + L06 minimum | `Team(broadcast)` |
| P4 | L09 backtest + evals | `EvalSuite` |
| P5 | L03/L04/L05 | Teams + Knowledge |
| P6 | L07 + L08 execution HITL | `@tool(requires_confirmation=True)` |
| P7 | L10 governance | AgentOS roles |

**Risk gate pehle.** Backtest tab tak nahi jab tak cost + risk accounting sach nahi.

---

## 6. Honest limits

1. **Agno backtester nahi hai.** Tick simulation, slippage, fills — khud likho ya vectorbt/nautilus.
2. **LLM slow hai.** 1-min se tez horizon par LLM har decision mein nahi aa sakta.
3. **Non-determinism.** Validators + traces lazmi. Critical path LLM se bahar.
4. **Cost.** 9 agents × har minute = mehnga. Caching + event triggers.
5. **10 layers vs 12 short-horizon layers.** Layers = services. Short-horizon = L02 ke sub-modules.
6. **Causal claims.** Agno mein causal validation nahi. `claim_tier` khud likho.

---

## 7. Repo layout

```
apex/
  app/
    main.py                 # AgentOS entrypoint
    settings.py
  layers/
    l00_acquisition/        # connectors (python)
    l01_integrity/          # validators, PIT (python + triage agent)
    l02_microstructure/     # features + desk team
    l03_macro/              # calc + team
    l04_rates/              # math + interpretation agent
    l05_flows/              # calendar + routed team
    l06_intelligence/       # state/reasoning/forecast teams
    l07_strategy/           # research team + optimizer
    l08_risk_exec/          # pure python, zero LLM
    l09_learning/           # evals, backtest, memory
    l10_governance/         # audit, registry, kill switch
  shared/
    schemas/                # Pydantic (single source of truth)
    storage/                # duckdb, postgres
    evidence.py             # claim tiers
  workflows/
    decision_cycle.py
  evals/
    suites.py
  tests/
```

---

## 8. Bottom line

- **Agno sahi hai:** L06 reasoning, L02–L05 interpretation, wiring/observability/governance.
- **Agno galat hai:** L00, L08, backtest engine — wahan plain Python.
- Backbone **Workflow**, agents steps.
- Pehle **risk gate + cost accounting + PIT storage**, phir intelligence.
