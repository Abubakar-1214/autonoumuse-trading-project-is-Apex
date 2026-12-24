# Agno Framework Se Har Layer Kaise Banegi — Research

**Project:** Autonomous Forex / Metals / Futures Trading AI
**Scope:** Layer 00 se Layer 10 tak (10 category pages, taqreeban 100 capabilities)
**Sawal:** Har layer Agno framework se kaise banegi?
**Tareekh:** 2026-12-11
**Haalat:** Research. Implementation guidance + build order + honest limits.

---

## 0. Ek line ka jawab

Agno aapko **agent orchestration** deta hai: teen primitives (Agent, Team, Workflow), ek runtime (AgentOS = FastAPI + MCP + scheduler + tracing + approvals), aur memory / knowledge / storage / guardrails / HITL / evals.

Yeh aapki **Layer 00 se 10 tak ki wiring aur reasoning** ke liye theek hai.

Lekin Agno **backtest engine nahi hai, tick data store nahi hai, aur risk math ka calculator nahi hai.** Agar har layer ko "agent" bana diya, to system slow, mehnga aur non-deterministic ho jayega — aur trading mein yeh sabse khatarnak cheez hai.

**Asal rule:**

> Agno agent tabhi use karo jab **judgment** chahiye.
> Saada Python tab use karo jab **hisaab, validation, ya rule** chahiye.
>
> Har layer ka taqreeban 80% hissa saada Python (polars / duckdb / numpy / scipy) hai. Agno ka kaam hai us Python ko reasoning ke saath chalwana, evidence ko tolna, aur audit trail banana.

---

## 1. Agno ka aaj ka model — kya kya milta hai

### 1.1 Teen primitives (poora framework yahi hai)

| Primitive | Kab use karein | Agno kya sambhalta hai |
|---|---|---|
| **Agent** | Jab ek model-driven program poora kaam le sakta ho | Context, tool calls, sessions, memory, knowledge, guardrails |
| **Team** | Jab specialist roles chahiye ya dynamic delegation | Coordination, routing, broadcast, task lists, nested teams |
| **Workflow** | Jab process fix ho — steps, branches, loops, parallel | Control flow across agents, teams, functions, nested workflows |

**Team ke modes** (`TeamMode`):
- `coordinate` — default. Leader kaam todta hai, members ko deta hai, phir sab ko jodta hai.
- `route` — ek specialist ko bhejta hai, uska jawab seedha wapas.
- `broadcast` — sab members ko ek hi kaam, leader sab ko jodta hai.
- `tasks` — task-list loop, `max_iterations` ke saath.

**Workflow ke building blocks:** `Step`, `Steps`, `Parallel`, `Loop`, `Condition`, `Router`, `StepInput`, `StepOutput`. Function steps ko `StepInput.previous_step_content` aur named step outputs milte hain. `StepOutput(stop=True)` se workflow wahin ruk jata hai.

### 1.2 Runtime — AgentOS

```python
from agno.os import AgentOS

app = AgentOS(
    agents=[...], teams=[...], workflows=[...],
    db=PostgresDb(db_url=...),
    tracing=True,
    scheduler=True,
).get_app()
```

Isse yeh milta hai:
- REST API + MCP server (Claude / ChatGPT connect kar sakte hain)
- **Tracing** — har run, model call, tool call, latency, cost
- **Scheduler** — cron (`POST /schedules` with `cron_expr` + `endpoint`)
- **Approvals** — pending tool calls jo insaan approve kare
- Session replay, cancel, roles/scopes (least privilege)

### 1.3 Kaun si capability kis layer mein kaam aayegi

| Capability | Kis layer mein |
|---|---|
| `output_schema=PydanticModel` | **Sabse zaroori.** Har layer ka output typed ho, khula text nahi |
| `tools=[fn, Toolkit(), MCPTools()]` | Data fetch, DB query, market API, broker API |
| `Knowledge(vector_db=...)` + `search_knowledge=True` | Research notes, indicator catalogue, playbooks (L09) |
| `db=PostgresDb(...)` + `session_id` / `user_id` | Session history, state, audit (L10) |
| `update_memory_on_run=True` / `enable_agentic_memory=True` | Yaad rakhi hui baatein: regime preferences, pichli galtiyan |
| `session_state={...}` + `RunContext` | Counters, open positions, workflow progress |
| `learning=True` | User profile, entity memory, **decision log** stores |
| `@tool(requires_confirmation=True)` | **L08** — order bhejne se pehle insaan approve kare |
| `@approval` | Audit-grade approval record |
| Guardrails / `pre_hooks` / `post_hooks` | Input/output validation, mana karda claims block karna |
| `AccuracyEval`, `AgentAsJudgeEval`, `ReliabilityEval`, `PerformanceEval`, `EvalSuite` | L09 evaluation harness |
| `tool_call_limit` | Cost / latency control, har agent par |

---

## 2. Sabse bara architectural faisla

### 2.1 Backbone Workflow hoga, Team nahi

Aapki research do tarah ka kaam karti hai:

**(a) Scheduled / deterministic pipeline** — "har 5 minute: data aao → validate → features → regime → forecast → risk check." Yeh **Workflow** hai. Fix order, fix gates, dobara chalane par same nateeja.

**(b) On-demand reasoning** — "is setup mein kaunsa mechanism kaam kar raha hai, ulti daleel kya hai, scenario tree banao." Yeh **Team / Agent** hai.

Inko milane ka sahi tareeqa: **Workflow backbone, jismein har step ek Team ya Agent ho.**

```python
from agno.workflow import Workflow, Step

decision_workflow = Workflow(
    name="Decision Cycle",
    steps=[
        Step(name="observe",    executor=ingest_workflow),      # L00 / L01
        Step(name="understand", executor=context_team),         # L02 - L05
        Step(name="reason",     executor=forecast_team),        # L06
        Step(name="decide",     executor=strategy_team),        # L07
        Step(name="authorize",  executor=risk_gate_workflow),   # L08
        Step(name="act",        executor=execution_team),       # L08
    ],
)
```

**Kyun:** agar poora control ek Team leader ke haath mein ho, to kabhi data validation skip hogi, kabhi risk gate. Workflow uss cheez ko **code** bana deta hai, model ke mood par nahi chorta.

### 2.2 "Agent" ya "Function" — 4 sawal

Har sub-layer ke liye yeh 4 sawal poocho:

1. **Jawab mein judgment / interpretation hai?** Haan → agent. Nahi → function.
2. **Galti ka andaza "galat raay" hai?** Haan → agent + guardrail. Nahi → function + test.
3. **Output ka shape fix hai?** Haan → `output_schema`.
4. **Dobara same nateeja chahiye?** Haan → function (LLM har baar same jawab nahi deta).

Iske hisaab se:

| Layer | Agent? | Function? | Kyun |
|---|---|---|---|
| 00 DAC | Nahi | Haan | Sirf plumbing — API call, retry, land |
| 01 Integrity | Thora | Zyada | Checks deterministic; "quarantine ya proceed" = agent |
| 02 Microstructure | Haan | Haan | Order flow metrics = function; "asli liquidity withdrawal hai?" = agent |
| 03 Macro / CB | Haan | Haan | Surprise z-score = function; "hawkish hai ya nahi" = agent |
| 04 Rates / derivs | Thora | Zyada | Curve ka hisaab = function; surface ka *matlab* = agent |
| 05 Positioning | Haan | Haan | COT numbers = function; crowding ki kahani = agent |
| 06 Forecast / decision | **Haan** | Haan | Is layer ka maqsad hi reasoning hai |
| 07 Strategy / portfolio | Haan | Haan | Optimizer = function (cvxpy); eligibility = agent |
| 08 Risk / execution | **Nahi** | **Haan** | Yahan LLM ka koi kaam nahi. Hard limits pure code |
| 09 Learning / eval | Haan | Haan | Evals = framework; "kya seekha" = agent |
| 10 Governance | Thora | Zyada | Registry / audit = function; incident diagnosis = agent |

**Layer 08 ka rule:** risk governor ek **saada Python service** hoga jo LLM ko bypass karta hai. Agar LLM risk limit badal sakta hai, to "independent risk governor" na hone ke barabar hai.

---

## 3. Layer ke hisaab se tafseel

Har layer ke liye: Agno ka construct, agent roster, tools, memory/knowledge, guardrails, evals, aur code ka dhancha.

---

### Layer 00 — Data Acquisition & Connectivity (DAC)

**Maqsad:** approved sources se raw data lana aur land karna. Koi matlab nahi dena.

**Agno construct:** `Workflow` + **koi agent nahi**. Saada Python step, `scheduler` se chalta hai.

```python
from agno.workflow import Workflow, Step, StepInput, StepOutput

def fetch_quotes(step_input: StepInput) -> StepOutput:
    symbols = ["EURUSD", "XAUUSD", "GBPUSD"]
    rows = []
    for s in symbols:
        rows += broker.get_ticks(s, since=step_input.additional_data["since"])
    duckdb_conn.execute("INSERT INTO raw_ticks SELECT * FROM rows")
    return StepOutput(content={"fetched": len(rows)})

dac = Workflow(name="DAC", steps=[Step(name="fetch", executor=fetch_quotes)])
```

Agno ka kaam yahan sirf itna:
- `scheduler=True` → cron par chalna (`*/1 * * * *`)
- `db=PostgresDb(...)` → har run save ho, dobara chala ke dekha ja sake
- `tracing=True` → kaunsa connector fail hua, kab hua

Agent yahan **nahi** chahiye: connector ka intikhab runtime par LLM se karwana galat hai. Source registry YAML se aayegi.

**Kya kharab ho sakta hai:** rate limit, adhoora response, timezone ka mel na khana — sab retry/backoff code mein sambhalo.

---

### Layer 01 — Data, Sensing & Evidence Integrity

**Maqsad:** validate karna, normalize karna, timestamp align karna, provenance, **point-in-time reconstruction**, aur do feeds ka reconcile.

**Agno construct:** `Workflow` jismein 1 deterministic step + 1 **chhota agent** triage ke liye.

```python
from pydantic import BaseModel
from agno.agent import Agent
from agno.workflow import Workflow, Step

class QuarantineDecision(BaseModel):
    action: str      # "quarantine" | "proceed" | "halt"
    reason: str
    severity: str    # "low" | "medium" | "critical"

data_triage_agent = Agent(
    name="Data Integrity Triage",
    model=OpenAIResponses(id="gpt-5.4-mini"),
    instructions=[
        "Tumhe validation report milti hai. Sirf report ke numbers par faisla karo.",
        "Stale feed, gap, ya timestamp ulta ho to halt ya quarantine.",
        "Critical flag ho to kabhi 'proceed' na karo.",
    ],
    output_schema=QuarantineDecision,
    tool_call_limit=3,
)

def validate(step_input: StepInput) -> StepOutput:
    report = run_deterministic_checks(step_input.previous_step_content)
    verdict = data_triage_agent.run(str(report)).content
    return StepOutput(content={"report": report, **verdict.model_dump()})
```

**Tools:** `check_gaps()`, `check_staleness()`, `check_duplicates()`, `reconcile_feeds()` — sab saada Python, test ho sakte hain.

**Point-in-time:** yeh workflow ka kaam nahi, yeh **storage ka design** hai. Har row mein `valid_from`, `valid_to`, `ingested_at`. Backtest ki query `as_of` se aati hai. Agno sirf `session_state` mein `as_of` uthata hai.

**Guardrail:** `severity == "critical"` → `StepOutput(stop=True)`. Yeh hamara "trade na karne" (abstention) ka technical base hai.

---

### Layer 02 — Market Structure & Participant Behaviour

**Maqsad:** participant/motive, order flow, liquidity topology, dealer inventory, spread ki haalat, depth/resilience.

**Agno construct:** `Team(mode=TeamMode.broadcast)` — 4 se 6 alag analyses parallel, phir sab ko jodna.

```python
from agno.team import Team
from agno.team.mode import TeamMode

microstructure_team = Team(
    name="Microstructure Desk",
    mode=TeamMode.broadcast,
    members=[
        Agent(name="Order Flow",
              role="Signed volume, aggressor imbalance, trade intensity",
              tools=[signed_flow_tool, trade_intensity_tool],
              output_schema=OrderFlowReport),
        Agent(name="Liquidity Topology",
              role="Depth, spread state, replenishment, quote fade",
              tools=[depth_tool, spread_tool, replenishment_tool],
              output_schema=LiquidityReport),
        Agent(name="Dealer Inventory",
              role="Inventory warehousing signals, balance-sheet stress proxies",
              tools=[inventory_proxy_tool],
              output_schema=InventoryReport),
    ],
    model=OpenAIResponses(id="gpt-5.4-mini"),
    instructions=[
        "Har member typed report dega.",
        "Evidence tier zaroor: directly_observed / inferred_from_proxy / narrative_only.",
        "OHLC-only feed ho to aggressor flow ko 'inferred_from_proxy' hi likho.",
    ],
)
```

**Sabse zaroori guardrail:** research note khud kehti hai ke OHLC se aggressor flow ko sabit ya rad nahi kiya ja sakta. Isliye har claim par `evidence_tier` **lazmi** rakho:

```python
class Claim(BaseModel):
    statement: str
    evidence_tier: Literal["directly_observed", "inferred_from_proxy", "narrative_only"]
    source_timestamp: datetime
```

`post_hooks` mein check karo: `narrative_only` claims score mein count na hon.

**Memory:** har run ki memory nahi, **chalta hua state** chahiye — `session_state={"spread_regime": ..., "depth_percentile": ...}`.

---

### Layer 03 — Macro, Policy & Fundamental Economics

**Maqsad:** macro ki haalat, central bank ka reaction function, policy path ki tawaqquat, surprises, communication, aur policy-vs-information shock.

**Agno construct:** `Team(mode=TeamMode.coordinate)` — leader khud kaam tode, kyunki "kaunsa data point relevant hai" yeh context par depend karta hai.

```python
macro_team = Team(
    name="Macro Desk",
    mode=TeamMode.coordinate,
    members=[macro_state_agent, cb_reaction_agent, surprise_agent, comms_agent],
    model=OpenAIResponses(id="gpt-5.4-mini"),
    instructions=[
        "Policy surprise aur information shock alag rakho — do alag transmission channels hain.",
        "Har numeric claim ke saath series id aur timestamp do.",
        "Expectation data (OIS/futures/survey) na ho to 'unknown' likho — andaza nahi.",
    ],
)
```

**Tools (deterministic):**
- `get_policy_rate_path(currency, as_of)` — OIS / futures se
- `compute_surprise(series_id, actual, consensus)` — z-score
- `get_macro_release_calendar(window)`

**Knowledge:** central bank ke statements `Knowledge` mein dalo taake comms agent unhe dhoond sake. Yeh classic RAG hai — `search_knowledge=True` agentic RAG karta hai.

**HITL:** statement ki tashreeh aksar do tarah ki ho sakti hai. `@tool(requires_confirmation=True)` "publish macro stance" par — pehle insaan dekhe.

---

### Layer 04 — Rates, Derivatives, Funding & Cross-Asset

**Maqsad:** yield curve, cross-currency basis, forwards/swaps, options surface, implied distribution, jump risk.

**Agno construct:** `Workflow` (hisaab zyada) + ek **interpretation agent** sabse aakhir mein.

```python
rates_workflow = Workflow(
    name="Rates & Derivatives",
    steps=[
        Step(name="curve",     executor=build_curve_step),            # scipy / numpy
        Step(name="basis",     executor=build_basis_step),
        Step(name="surface",   executor=build_options_surface_step),  # IV, RR, butterflies
        Step(name="interpret", executor=surface_interpretation_agent),
    ],
)
```

Interpretation agent ka kaam sirf itna: "surface ke andar kaunsa tail priced hai, kya yeh directional info hai ya sirf hedging ki demand."

```python
class OptionsRead(BaseModel):
    tail_priced: Literal["upside", "downside", "both", "none"]
    directional_signal: Literal["none", "weak", "moderate", "strong"]
    reasoning: str
    caveats: list[str]
```

**Note:** research kehti hai options directional forecast nahi hote — isliye `directional_signal` ka default `"none"` ho, aur upar jaane ke liye saaf evidence chahiye.

---

### Layer 05 — Positioning, Flows, Calendar & Narrative

**Maqsad:** COT positioning, flow proxies, corporate hedging, fixing/benchmark flows, month-end rebalancing, seasonality.

**Agno construct:** `Team(mode=TeamMode.route)` — leader dekhta hai aaj kaunsa event relevant hai aur usi specialist ko bhejta hai. Fixings roz nahi hote.

```python
flow_team = Team(
    name="Flows Desk",
    mode=TeamMode.route,
    members=[cot_agent, fixing_agent, month_end_agent, seasonality_agent],
    model=OpenAIResponses(id="gpt-5.4-mini"),
    instructions=["Jo aaj calendar par active hai usi ko route karo. Kuch na ho to NO_ACTIVITY."],
)
```

**Tools:** `get_cot(symbol, as_of)`, `get_fixing_window(date)`, `is_month_end(date)`, `get_rebalance_estimate(index)`.

**Guardrail:** COT data 3 din purana hota hai (Tuesday ka snapshot, Friday ko release). Purana hone ki shart **tool ke andar** lagao — agent par na chhoro.

---

### Layer 06 — Market State, Prediction & Decision Intelligence

**Yeh AI ka dimaag hai.** 9 sub-layers: multi-timeframe state, regime/transition, change-point, trend/momentum, carry, relative strength, causal reasoning, scenario generation, probabilistic forecasting + calibration.

**Agno construct:** nested `Team` with `TeamMode.tasks`, jismein sub-teams hain.

```python
state_team = Team(name="State", members=[mtf_agent, regime_agent, changepoint_agent])
reasoning_team = Team(name="Reasoning", members=[causal_agent, scenario_agent])

forecast_team = Team(
    name="Forecast Desk",
    mode=TeamMode.tasks,
    max_iterations=4,
    members=[state_team, trend_agent, carry_agent, relative_strength_agent,
             reasoning_team, forecast_agent, calibration_agent],
    model=OpenAIResponses(id="gpt-5.4"),
    instructions=[
        "Pehle state, phir mechanism, phir scenario, phir probability.",
        "Har forecast ke saath horizon, distribution, aur invalidation condition do.",
        "Evidence conflicting ho to 'no edge' likho — zabardasti direction nahi.",
    ],
)
```

**Causal agent ka schema (research ke gaps ke hisaab se):**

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

**Forecast agent ka schema — tabhi "probabilistic" ka dawa sach hoga:**

```python
class Forecast(BaseModel):
    horizon: str                        # "1m" | "5m" | "1h" | "1d"
    direction_prob: dict[str, float]    # {"up": .41, "flat": .22, "down": .37}
    expected_move_pips: float
    expected_range_pips: float
    calibration_bucket: str
    invalidation: list[str]
    no_trade_reason: str | None
```

**Calibration:** LLM khud calibration nahi karta. `calibration_agent` ka tool `isotonic_calibrate(prob, bucket)` saada Python (sklearn) hoga. Agent sirf bucket chunta hai aur nateeja samjhata hai.

**Zaroori guardrail:** `direction_prob` ka total = 1.0 — Pydantic validator se lagao, LLM par na chhoro.

---

### Layer 07 — Strategy Research & Portfolio Construction

**Maqsad:** discovery, taxonomy/library, signal independence, fusion/arbitration, regime routing, portfolio construction.

**Agno construct:** do hisse — **research side Team**, **optimization side Workflow**.

```python
strategy_research_team = Team(
    name="Strategy Lab",
    mode=TeamMode.coordinate,
    members=[discovery_agent, redundancy_agent, fusion_agent, router_agent],
    model=OpenAIResponses(id="gpt-5.4"),
)

portfolio_workflow = Workflow(steps=[
    Step(name="eligibility", executor=strategy_research_team),   # agentic
    Step(name="optimize",    executor=optimize_weights_step),    # cvxpy
    Step(name="feasibility", executor=broker_constraints_step),  # plain python
])
```

**Sabse bara asli constraint ($100 account):** minimum lot size. Yeh **optimizer ke andar sakht shart** hai, agent ka mashwara nahi.

```python
def feasibility_step(step_input: StepInput) -> StepOutput:
    for trade in step_input.previous_step_content["trades"]:
        if trade["min_lot_loss"] > trade["allowed_risk"]:
            trade["status"] = "SKIPPED_MIN_LOT"
    return StepOutput(content=...)
```

**Signal independence:** `redundancy_agent` ka tool `correlation_matrix(signals)` deterministic; agent sirf tashreeh kare.

---

### Layer 08 — Risk, Execution & Trade Lifecycle

**Yahan LLM bilkul nahi.** Yeh **saada Python service** hai jo Agno ke andar sirf judi hoti hai.

```python
def pre_trade_risk(step_input: StepInput) -> StepOutput:
    intent = step_input.previous_step_content
    checks = [
        check_daily_loss_limit(), check_exposure_limit(), check_margin(),
        check_spread_ok(intent["symbol"]), check_news_freeze(intent["symbol"]),
        check_duplicate_order(intent),
    ]
    if not all(c.passed for c in checks):
        return StepOutput(
            content={"approved": False,
                     "failed": [c.name for c in checks if not c.passed]},
            stop=True,          # workflow yahin ruk jata hai
        )
    return StepOutput(content={"approved": True})

risk_gate = Workflow(name="Risk Gate", steps=[Step(name="pre_trade", executor=pre_trade_risk)])
```

**Order bhejna — HITL ka asli use case:**

```python
from agno.tools import tool

@tool(requires_confirmation=True)
def place_order(symbol: str, side: str, lots: float, sl_pips: float) -> str:
    """Broker par order bhejta hai. Insaan approve karega tabhi chalega."""
    return broker.send_order(symbol, side, lots, sl_pips)
```

Pehle 100 trades manual approval. Uske baad thora thora autonomy (paper → micro-live → live), aur kill switch har haal mein alag.

**Execution agent ka kaam sirf:** order *plan* karna (TWAP ya immediate, limit ya market) cost forecast ke hisaab se. Asli `place_order` approve hone ke baad chalta hai.

---

### Layer 09 — Learning, Research, Simulation & Evaluation

**Maqsad:** episodic memory, knowledge graph, drift, continual learning (shadow + approval gate), active learning, backtesting/eval.

**Agno construct:** `Agent(learning=True)` + `Knowledge` + `EvalSuite` + `Workflow` backtest ke liye.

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

**Agno ke learning stores jo seedha is kaam se jude hain:**
- **Decision Log** — kaunsa faisla, kis wajah se, kya hua (L10 audit ke liye bhi)
- **Entity Memory** — "EURUSD", "Fed", "carry trade" jaise cheezon ke facts
- **Learned Knowledge** — alag sessions ke beech seekhi hui baatein
- **Session Context** — abhi research ka kya maqsad hai / kahan tak pohncha

**Backtest harness:** `Workflow` jismein `Loop` step purane windows par, aur `StepOutput(stop=True)` jab drawdown ki limit lag jaye. Agno scheduling + tracing deta hai; **backtest engine khud likhna hoga** (ya vectorbt / nautilus_trader ko wrap karna hoga).

**Evals — yahi aapka "samajhna" aur "kaam karna" alag karne ka tareeqa hai:**
- `AccuracyEval` — forecast calibration buckets
- `AgentAsJudgeEval` — explanation kitni sach hai (rubric ke saath)
- `ReliabilityEval` — jo tools chalne chahiye thay, woh chale ya nahi
- `PerformanceEval` — latency / cost per decision
- `EvalSuite` — sab CI mein

**Continual learning ki rok:** koi model chupke se swap nahi hoga. `Workflow` mein `Condition` step: `shadow.champion_delta > threshold` **aur** insaan ki manzoori → tabhi promote.

---

### Layer 10 — Reliability, Security, Governance & Autonomous Control

**Maqsad:** model registry/lineage, independent validation, explainability/audit, ops/incident, cyber/secrets, permissions.

**Agno construct:** `AgentOS` + `db` + `tracing` + `scheduler` + roles.

```python
app = AgentOS(
    agents=[research_agent, data_triage_agent],
    teams=[macro_team, forecast_team, strategy_research_team],
    workflows=[dac, risk_gate, portfolio_workflow],
    db=PostgresDb(db_url=PG_URL),
    tracing=True,
    scheduler=True,
).get_app()
```

**Muft milta hai:** har run ka trace, session replay, tool call args, latency, cost, approvals queue, roles/scopes (research vs paper vs live alag).
**Khud banana hoga:** model registry (version + hash + training window), badal na sake wala decision audit record, kill switch, incident runbook.

**Secrets:** `.env` + platform secret manager. API key kabhi prompt mein na jaye — tools env se padhein, model ko value na dikhe.

---

## 4. Sab layers par lagne wale design decisions

### 4.1 Data kahan rahega

| Data | Kahan | Kyun |
|---|---|---|
| Tick / bar data | DuckDB / TimescaleDB (Agno ke bahar) | Volume + PIT queries |
| Agno sessions / traces / memory | PostgreSQL via `PostgresDb` | AgentOS ka apna backend |
| Research docs | `Knowledge` + `PgVector` | RAG |
| Decisions / audit | Postgres append-only table + Agno Decision Log | Replay, compliance |
| Features | Parquet, versioned | Reproducibility |

### 4.2 Kis layer mein kaunsa model (cost control)

| Layer | Tier | Kyun |
|---|---|---|
| 00, 01 checks | koi nahi | Saada Python |
| 01 triage, 05 routing | chhota (`gpt-5.4-mini`) | Saada classification |
| 02, 03, 04 interpretation | chhota–darmiyana | Mehdood, schema ke saath |
| 06 reasoning, 07 fusion | **sabse strong** | Asli judgment yahan hai |
| 08 | koi nahi | Python |
| 09, 10 | darmiyana | Ops + research |

### 4.3 Waqt ka budget

Agar 1-minute ka cycle chahiye to LLM calls ke liye taqreeban 15–20 second hain. Matlab:
- L02 se L05 tak ke results **cache** honge (har minute dobara nahi)
- Sirf L06 forecast + L08 gate har cycle
- `tool_call_limit` har agent par (3–5)

### 4.4 Kharab ho to kya ho (fail-safe)

- Har agent ka `output_schema` Pydantic; parse fail → `None` → workflow `stop=True`
- Har step ke baad budget check (cost, time)
- `Condition`: data ki quality threshold se neeche → koi trade nahi
- Model provider down → purani maloom regime, koi naya position nahi

---

## 5. Kis tarteeb se banana hai

| Phase | Kya | Agno construct |
|---|---|---|
| **P0** | Dhancha: `AgentOS` + `PostgresDb` + tracing + ek dummy workflow | `AgentOS.get_app()` |
| **P1** | L00 + L01 — data andar, validated, PIT storage | `Workflow` + scheduler, 1 triage agent |
| **P2** | L08 risk gate **sabse pehle** (paper mode) | `Workflow`, saada Python |
| **P3** | L02 + L06 ka minimum: spread/depth + regime + ek horizon ka forecast | `Workflow` + `Team(broadcast)` |
| **P4** | L09 backtest + eval suite | `EvalSuite`, `Loop` workflow |
| **P5** | L03 / L04 / L05 ki wusat | Teams + Knowledge |
| **P6** | L07 portfolio + L08 execution HITL ke saath | `@tool(requires_confirmation=True)` |
| **P7** | L10 poori governance | AgentOS roles + approvals |

**Note:** risk gate (L08) ko L02/L06 se **pehle** banao. Faida: aap backtest bhi tab tak nahi chalayenge jab tak cost + risk ka hisaab sach nahi hai — aur yehi research ka main point hai (cost ke baad ka net expectancy hi asli metric hai).

---

## 6. Sachchi baatein — Agno kahan fit nahi hai

1. **Agno backtester nahi hai.** `Loop` + `Condition` se tarteeb ban sakti hai, magar tick-level simulation, slippage model aur fill logic khud likhna hoga (ya vectorbt / nautilus_trader jodna hoga).
2. **LLM trading ke liye slow hai.** 1-minute se tez horizon par LLM har faisle mein nahi aa sakta. Asli baat: LLM **plan** banata hai (din mein ek baar / event par), execution engine milliseconds mein chalta hai.
3. **Har baar same jawab nahi.** Same input, alag output. Isliye `output_schema` + validators + saved traces. Critical raasta (risk/execution) LLM se bahar.
4. **Kharcha.** 9 agents × har minute × 24/7 = mehnga. Caching, chhote models, aur event-driven triggers (sirf jab spread/vol abnormal ho) zaroori.
5. **"10 layers" aur "12 short-horizon layers" ka overlap.** Agno isko hal nahi karta — yeh aapka architecture ka faisla hai. Mashwara: layers ko **services** samjho, short-horizon capabilities ko L02 ke andar sub-modules banao, naye top-level layers na banao.
6. **Causal claims.** Agno mein koi built-in causal validation nahi. `claim_tier` + guardrail khud likhna hoga — warna LLM ki kahani ko evidence samajh kar trade kar lega.

---

## 7. Repo ka dhancha

```
apex/
  app/
    main.py                 # AgentOS entrypoint
    settings.py
  layers/
    l00_acquisition/        # connectors, registry        (python)
    l01_integrity/          # validators, PIT             (python + triage agent)
    l02_microstructure/     # features (python) + desk team
    l03_macro/              # calc (python) + team
    l04_rates/              # math (python) + interpretation agent
    l05_flows/              # calendar/data (python) + routed team
    l06_intelligence/       # state / reasoning / forecast teams
    l07_strategy/           # research team + optimizer
    l08_risk_exec/          # pure python, zero LLM
    l09_learning/           # evals, backtest, memory
    l10_governance/         # audit, registry, kill switch
  shared/
    schemas/                # Pydantic models (single source of truth)
    storage/                # duckdb, postgres helpers
    evidence.py             # claim tiers, guardrails
  workflows/
    decision_cycle.py       # the backbone
  evals/
    suites.py
  tests/
```

---

## 8. Aakhri baat

- Agno aapki **L06 reasoning**, **L02 se L05 tak ki tashreeh**, aur **poori system ki wiring / observability / governance** ke liye sahi tool hai.
- Agno **L00, L08, aur backtest engine** ke liye galat tool hai — wahan saada Python likho.
- Backbone **Workflow** hoga, agents uske andar steps. Team-first design se risk gates skip ho jayenge.
- Sabse pehle **risk gate + cost accounting + PIT storage** banao, phir intelligence. Warna aap ek bahut acha reasoning system bana denge jo paisa kho dega.
