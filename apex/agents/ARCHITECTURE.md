---
title: APEX — Agent architecture (per-layer Agno agents)
layer: agents
status: design
updated: 2026-12-30
---

# APEX — Agent architecture: har layer ka apna Agno agent

Owner ki direction (2026-12-30): **"APEX complete tab hai jab har layer ka apna Agno AI agent ho
jo us layer ke inputs le aur us layer ki instructions follow karte hue us layer ke outputs
de."** Yeh document woh architecture hai: 11 layers (00–10), **11 Layer Agents (L-00 … L-10)**,
ek fixed **Workflow backbone**, aur woh rules jin se numbers deterministic rehte hain.

Yeh design **`agents/DESIGN.md` (24 Dec pilot) ka superset** hai, uski jagah nahi:
decision-cycle pilot, A-07 Abstention Reviewer, guardrails aur dry-run semantics wahi rehte hain;
har layer ab ek apna agent rakhta hai (neeche §7 reconciliation).

Ground truth (is doc ke paths `apex/` root se hain):

| Source | Kya deta hai |
|---|---|
| `CONTEXT.md` (root) | Layers ka maqsad, non-negotiables 1–10 |
| `INTERFACES.md` | Har layer kya leti hai, kise deti hai, gaps |
| `00_acquisition/CONTEXT.md` … `10_governance/CONTEXT.md` | Har layer ki **instructions** (Kaam, Does, Check, Failure modes, Status) |
| `_shared/records.py` + `_shared/contracts/record-envelope.md` | Record envelope, schema ids |
| `agents/DESIGN.md`, `agents/CONTEXT.md` | Existing Agno pilot contract |
| `../../docs/agno-layer-research.md` | Agno primitives + layer-wise research basis |

---

## 0. Ek line ka jawab

> **Har layer ka ek Agno Layer Agent hai. Woh layer ke records (inputs) read karta hai, layer ke
> deterministic `_tools/run_*.py` tools chalata hai, apni layer ki `CONTEXT.md` ki instructions
> follow karta hai, aur ek typed layer report (`apex.layer.agent_report/v1`, advisory output) likhta hai. Layer ke asli numbers
> hamesha us layer ke deterministic records rehte hain. Layer 08 ka agent deterministic hai
> (zero LLM), aur Layer 10 sirf evidence deta hai — sign insaan karta hai.**

---

## 1. System architecture

### 1.1 Diagram

```mermaid
flowchart TB
    subgraph AGNO["Agno layer — agents/ (orchestration + judgment, advisory)"]
        WF["Workflow backbone: decision_cycle / layer_cycle<br/>(fixed order, fixed gates)"]
        L00["L-00 Acquisition Steward"]
        L01["L-01 Integrity Steward"]
        L02["L-02 Microstructure Steward"]
        L03["L-03 Macro Steward"]
        L04["L-04 Pricing Steward"]
        L05["L-05 Positioning Steward"]
        L06["L-06 Forecast Steward"]
        L07["L-07 Strategy Steward"]
        L08["L-08 Risk & Execution Steward<br/>(deterministic, zero LLM)"]
        L09["L-09 Learning Steward"]
        L10["L-10 Governance Steward"]
        WF --> L00 --> L01
        L01 --> L02 & L03 & L04 & L05
        L02 & L03 & L04 & L05 --> L06 --> L07 --> L08 --> L09 --> L10
    end
    subgraph DET["Deterministic layers — Python + records (authoritative)"]
        D00["00 Acquisition<br/>raw objects · index · registry"]
        D01["01 Integrity<br/>verdicts · timeline · vintages · context"]
        D02["02 Microstructure<br/>spread · flow · impact · anomaly"]
        D03["03 Macro<br/>state · reaction · comms · valuation"]
        D04["04 Rates<br/>curve · carry · vol · funding · risk"]
        D05["05 Positioning<br/>positioning · crowding · narrative"]
        D06["06 Forecasting<br/>06.09 calibration · 06.10 abstention gate"]
        D07["07 Strategy<br/>07.02 validation · 07.10 decision gate"]
        D08["08 Risk & Execution<br/>08.01 risk governor · 08.04 HITL · 08.10 audit"]
        D09["09 Learning & Eval<br/>evals · drift · decay · retrain"]
        D10["10 Governance<br/>registry · policy · sign-off (default-deny)"]
        D00 --> D01 --> D02 & D03 & D04 & D05
        D03 --> D04
        D04 --> D05
        D02 & D04 & D05 --> D06 --> D07 --> D08
        D07 -.-> D09
        D08 -.-> D09
        D08 -.-> D10
        D09 -.-> D10
    end
    AGNO -. "read-only tools: records padho, run_*.py chalao" .-> DET
    DET -. "source of truth: authoritative numbers" .-> AGNO
    L08 == "authoritative path (no LLM)" ==> D08
    HUMAN(["Insaan"]) == "HITL confirm · sign-off · kill-switch disarm" ==> D08
    HUMAN ==> D10
```

Padhne ka tareeqa: neeche **DET** asli system hai — pure Python layers jo records likhti hain
(`_shared/records.py` envelope). Upar **AGNO** usi system ke upar orchestration + judgment hai:
har layer ka agent apne deterministic layer ke records padhta hai, us layer ke `run_*.py` tools
chalata hai, aur ek advisory layer report deta hai. **Koi bhi teer (arrow) jo DET se AGNO ki taraf
numbers bhejta hai woh source of truth hai; AGNO se DET ki taraf sirf "tool chalao" jata hai —
agent khud record nahi likhta** (exception: apna report).

### 1.2 Layers 00–10 ka record flow (INTERFACES.md se)

| Layer | Authoritative output (schema) | Downstream reader | Layer agent ka kaam |
|---|---|---|---|
| 00 Acquisition | raw objects, index (`event-envelope`), source registry | 01, 02–05 (raw), ops | connectors chalao, health/gaps/retry batao — data ka matlab nahi |
| 01 Integrity | verdicts, timeline, lineage, vintages, divergence, registry, calendar, events | 02–07, 08 | trust verdict + quarantine triage explain karo; context boundary |
| 02 Microstructure | `apex.spread.report/v1`, `apex.flow.window/v1`, `apex.impact.curve/v1`, `apex.anomaly.*` | 05, 07 (spread/impact) | flow/spread/impact/anomaly ko evidence-tier claims mein padho |
| 03 Macro | `apex.macro.state/v1`, `apex.reaction.estimate/v1`, `apex.comms.state/v1`, `apex.valuation.range/v1` | 04, 05, 06 | economy/policy ka state, pair-relative, `unavailable` saaf |
| 04 Rates | `apex.curve.state/v1`, `apex.carry.state/v1`, `apex.vol.state/v1`, `apex.crossasset.state/v1`, `apex.funding.state/v1`, `apex.risk.state/v1` | 05, 06, 07 | "market ne kya price kiya" interpret karo — forecast nahi |
| 05 Positioning | `apex.positioning.state/v1`, `apex.crowding.state/v1`, `apex.narrative.state/v1`, `apex.spillover.state/v1`, `apex.seasonal.state/v1` | 06, 07 | active flows/crowding/narrative — lag/proxy flag ke saath |
| 06 Forecasting | `apex.forecast.state/v1` (06.09), `apex.abstention.state/v1` (06.10), `apex.regime.state/v1`, `apex.mechanism.state/v1` | 07, 08, 09 | state → mechanism → forecast ki interpretation; gate Python ka |
| 07 Strategy | `apex.validation.report/v1`, `apex.strategy.library/v1`, `apex.cost.model/v1`, `apex.decision.intent/v1` (07.10) | 08, 09, 10 | eligibility + evidence; intent 07.10 deterministic gate ka |
| 08 Risk/Execution | `apex.risk.pretrade/v1`, `apex.order.plan/v1`, `apex.order.routing/v1`, `apex.fill.report/v1`, `apex.trade.lifecycle/v1`, `apex.position.recon/v1`, `apex.audit.event/v1` | 09, 10 | **zero LLM** — agent slot deterministic workflow hai |
| 09 Learning | `apex.experiment.record/v1`, `apex.eval.run/v1`, `apex.drift.report/v1`, `apex.retrain.*`, `apex.trackrecord.*`, `apex.knowledge.claim/v1`, `apex.research.question/v1` | 10 (aaj), 07/08 (advisory) | evals/drift/decay ki reading + research questions — authority nahi |
| 10 Governance | `apex.registry.entry/v1`, `apex.access.*`, `apex.compliance.*`, `apex.incident.*`, `apex.governance.signoff/v1` | 09.06 gate, 08.09 arm (future) | authorization evidence banao — default-deny — sign insaan karta hai |

Record boundary ki reality (INTERFACES.md gaps): `01_integrity/context/<instrument>/<date>.json`
abh bhi koi producer nahi rakhta aur 01.08 calendar files disk par nahi; 03.03/03.04/03.06,
04.02/04.04/04.05/04.10, 05.08 scaffolded hain; 07–08 ke kuch records `tests/fixtures/` se
aate hain. **Design in gaps ko chhupata nahi**: jahan input nahi wahan layer agent
`unavailable` / `blocked` likhta hai aur aage number nahi jata (jo layers aaj bhi aisa karti hain).

### 1.3 Deterministic Python vs Agno agent — kahan kaun

| Layer | Deterministic share (Python) | Agent share (advisory judgment) | Model tier |
|---|---|---|---|
| 00 | 90% — connectors, landing, index | health/gap/retry report, source approval request | small |
| 01 | 95% — checks, alignment, PIT, lineage | quarantine triage, trust narrative, human-review queue | small |
| 02 | 90% — spread/flow/impact/anomaly math | evidence-tier interpretation, coverage caveats | small–medium |
| 03 | 90% — series math, reaction, valuation | stance reading, pair-relative summary | small–medium |
| 04 | 95% — curve/carry/vol/beta/funding | surface/pricing interpretation, risk-premium caveats | small–medium |
| 05 | 95% — COT/seasonality/spillover/crowding | active-event routing, proxy/lag narrative | small |
| 06 | 95% — state, regime, calibration, **06.10 gate** | mechanism/scenario reading, counter-evidence | **strong** |
| 07 | 98% — validation, fusion, cost, sizing, **07.10 gate** | eligibility reading, rejected/thin summary | **strong** |
| 08 | **100% — zero LLM** | — (agent slot = deterministic workflow + report) | none |
| 09 | 90% — evals, replay, drift, decay, scoring | knowledge claims, research-question framing | medium |
| 10 | 95% — registry/access/compliance checks | readiness/incident synthesis | medium |

### 1.4 Agno primitives — kya kis kaam ke liye

| Primitive | Kahan use hota hai | Kyun |
|---|---|---|
| **Workflow** (`agno.workflow.Workflow`, `Step`, `StepOutput(stop=True)`) | Decision cycle backbone (`agents/decision_cycle.py`), daily layer cycle | Fixed order, fixed gates; model mood par koi step skip nahi |
| **Agent** (`agno.agent.Agent`, `output_schema=Pydantic`, `tool_call_limit`) | L-00 … L-07, L-09, L-10 — ek per layer | Layer ki instructions + typed report; tools us layer ke `run_*.py` |
| **Team** (`agno.team.Team`) | Optional, layer ke andar: L-02 broadcast, L-03 coordinate, L-05 route, L-07 coordinate — **sirf tab jab ek layer ke judgment ke andar 2+ independent roles ban jayein** | Bahar ka contract same rehta hai: ek layer → ek layer report |
| **Parallel** step (`agno.workflow.Parallel`) | L-02/L-03/L-04/L-05 ek saath (aapas mein independent) | Latency; order graph INTERFACES.md se locked |
| **Guardrails** (Pydantic validators + engine checks; pilot: `agents/layer_agent.py`, `agents/guardrails.py`) | Har report: `deterministic_outputs_valid`, `no_fabricated_values`, `verdict_pinned`, `unavailable_preserved`, `layer_invariants` | "No invented numbers"; deterministic verdict pin |
| **Dry-run fallback** (`runtime.py`) | Model/key na ho → deterministic report, wahi schema | Aaj ka default; provider down par bhi record banta hai |
| **AgentOS** (`agno.os.AgentOS`) | Phase 2 only: REST API, MCP, scheduler, approvals queue, roles/scopes | Abhi install mein `fastapi` nahi — §4.2 |
| **Storage** (`PostgresDb` / SQLite) | Sessions/traces/approvals, **layer records nahi** | Source of truth files hi rehte hain |
| **Memory / Knowledge** | L-09: `Knowledge` over `09_knowledge_base` claims + research docs (read-only); episodes 09.01 ki records hain | Claim evidence-graded rehta hai, memory shadow store nahi |
| **Approvals / HITL** (`@tool(requires_confirmation=True)`, approval record) | L-08 order send / kill-switch disarm, L-10 sign-off, 09.06 promotion | Insaan hi authorize karta hai |
| **Evals** (09.02 `EvalSuite`; Agno `AccuracyEval` / `AgentAsJudgeEval` advisory) | L-09 ki suite; LLM judge **advisory only**, deterministic evals authoritative | Scoring Python ka |
| **Tracing / scheduler** | `tracing=True`, cron triggers (phase 2); aaj CLI + run record | Audit trail |

### 1.5 `apex.layer.agent_report/v1` — har layer agent ka output record

Pilot schema (registered in `_shared/records.py` as `LAYER_AGENT_REPORT`):
**`apex.layer.agent_report/v1`**, path `<layer_slug>/agent/report/<as_of>.json`
(e.g. `06_forecasting/agent/report/2026-12-20.json`, `09_learning_eval/agent/report/2026-12-29.json`).
Detail: `agents/LAYER_AGENTS.md`.

| Key | Kya | Rule |
|---|---|---|
| `layer`, `layer_slug`, `as_of` | `"06"`, `"06_forecasting"`, date | fixed roster |
| `status` | `complete` / `partial` / `unavailable` / `blocked` | deterministic verdict rule se **pinned** |
| `verdict` | e.g. `abstain_no_trade`, `review_required` | **pinned** — agent override `verdict_override_blocked` violation |
| `headline` | ek line ka jawab, numbers deterministic records se | no invented numbers |
| `inputs` | layer ke Reads: name, patterns, present, count, paths | missing input = `unavailable`, guess nahi |
| `components` | har tool: status, exit_code, record paths, schema, summary, errors | record `records.validate` pass kare |
| `findings[]` | `{claim, evidence_tier, source, field, value}` | `source` = run tool ka record path; `field` us record mein resolve ho; `value` exact match kare; claim ke numbers bhi usi record mein hon |
| `blockers[]` | deterministic blockers + agent blockers (union) | copy, paraphrase nahi |
| `guardrails` | `checks`, `violations`, `all_passed` | 5 checks (upar §1.4) |
| `runtime` | `agent`, `mode` (`dry_run` / `agno`), `model_id`, `fallback_reason`, tool calls | dry-run default |
| `spec` | context path, verdict rule, tools, instructions | instructions ka source + audit |
| `limits` | llm role, no-fabrication, layer-specific limits | fixed per layer |

Design extensions (planned, pilot ke baad): `handoff[]` (`{to_layer, pointers[]}` — sirf
INTERFACES.md ke allowed edges), `requests[]` (`{to_layer, question, status}` — `ask_layer`, §3.5),
aur `context_digest` (layer `CONTEXT.md` ka sha256).

Layer report **advisory** hai: yeh kisi layer ka record overwrite nahi karta, aur 06.10 / 07.10 /
08.01 / 08.04 ka gate isse nahi badalta. Iski ek hi jagah padhi jati hai: workflow ka next step
(evidence ke liye) aur 09/10 ka audit.

---

## 2. Per-layer agent design

Runtime agent ids: `layer-00-agent` … `layer-10-agent` (`agents/layer_specs.py`); neeche design
codes `L-00` … `L-10` hain. Construct default **Agent** (dry-run capable). **Layer 08 ka risk
governor pure Python hai**: `layer-08-agent` spec-only **advisory orchestrator** hai aur
`layer_invariants` `order_sent` / `limit_raised` / `kill_switch_disarmed` block karta hai.
Har agent ki **instructions ka source uski layer ka `CONTEXT.md` hai** — runtime par usi file se
Kaam / Kya nahi karti / Does / Check / Failure modes / Status uthaye jate hain (report ke
`spec.context` + `spec.instructions` mein record).

| ID | Agent id | Layer | Naam | Construct | Model tier | Human gate |
|---|---|---|---|---|---|---|
| L-00 | `layer-00-agent` | 00 | Acquisition Steward | Agent (tools only) | small | source approval record |
| L-01 | `layer-01-agent` | 01 | Integrity Steward | Agent | small | ambiguous quarantine review |
| L-02 | `layer-02-agent` | 02 | Microstructure Steward | Agent (Team later, broadcast) | small–medium | — |
| L-03 | `layer-03-agent` | 03 | Macro Steward | Agent (Team later, coordinate) | small–medium | statement stance publish (optional) |
| L-04 | `layer-04-agent` | 04 | Pricing Steward | Agent | small–medium | — |
| L-05 | `layer-05-agent` | 05 | Positioning Steward | Agent (Team later, route) | small | — |
| L-06 | `layer-06-agent` | 06 | Forecast Steward | Agent — **pilot** (`06.10_abstention_policy_pinned`) | **strong** | — (06.10 gate Python) |
| L-07 | `layer-07-agent` | 07 | Strategy Steward | Agent (Team later, coordinate) | **strong** | new strategy sign-off (09.06 + 10.08) |
| L-08 | `layer-08-agent` | 08 | Risk & Execution Steward | **deterministic tools; advisory orchestrator only (spec-only)** | none (dry-run) | **HITL order confirmation, kill-switch disarm, mode arm** |
| L-09 | `layer-09-agent` | 09 | Learning Steward | Agent — **pilot** (`human_approval_gate_pinned`) | medium | promotion (shadow + human) |
| L-10 | `layer-10-agent` | 10 | Governance Steward | Agent (spec-only) | medium | **all sign-offs / autonomy transitions — human only** |

Har layer ka **output record** do hisson mein hai: (a) authoritative deterministic records jo
us layer ke `run_*.py` likhte hain (INTERFACES.md §Outputs), aur (b) agent ka layer report
`apex.layer.agent_report/v1` — `<layer_slug>/agent/report/<as_of>.json`. Neeche "(b)" tab likha hai.

### L-00 Acquisition Steward — Layer 00 Data Acquisition & Connectivity

| | |
|---|---|
| Role | Approved sources se fetch chalana, landed raw objects/index/watermarks verify karna, gap/staleness/rate-limit par retry/backfill/no-op batana. **Data ka matlab nahi batata.** |
| Inputs | `00_acquisition/01_source_registry/sources/*.md`; `00_acquisition/10_ops_control_plane/entitlements.yaml`, `topics.yaml`; `03_api_polling/state/<source>.json`; `04_raw_landing/index/<date>.jsonl`; `04_raw_landing/objects/` |
| Tools | `_tools/run_fred.py`, `_tools/run_fred_capture.py`, `_tools/capture_swaps.py`, `_tools/mt5_probe.py` (read-only), `_tools/mt5_dump_fixture.py`; plus source registry read tool |
| Output | report (b) — `apex.layer.agent_report/v1`, `00_acquisition/agent/report/<date>.json` — + deterministic raw objects/index |
| Instructions | `00_acquisition/CONTEXT.md` §Kaam, §Kya nahi karti, §Does, §Check, §Status; root `CONTEXT.md` non-negotiables 1–6 |
| Guardrails | Raw payload overwrite/delete forbidden; unregistered source par connector nahi (`status: blocked`); credentials sirf reference ke naam (`secrets:FRED_API_KEY`), value kabhi nahi; quality judgment nahi |
| Human approval | Naya source registry decision (`00_acquisition/01_source_registry/decisions/`) — insaan |

### L-01 Integrity Steward — Layer 01 Data, Sensing & Evidence Integrity

| | |
|---|---|
| Role | Quality verdict, alignment, provenance, PIT vintages, divergence par trust judgment; quarantine triage; batao kaunsa input bharose ke qabil hai aur kyun. Ghalat data chupke se theek nahi karta. |
| Inputs | raw objects + index; source records; `02_quality_validation/verdicts/<date>.jsonl`; `03_time_alignment/timeline/<date>.jsonl`; `04_provenance_lineage/graph/<date>.json`; `05_point_in_time/vintages/<dataset>.json`; `06_cross_feed_recon/divergence/<date>.json`; `07_instrument_intel/`; `08_trading_calendar/` (code); `09_event_news/events/<date>.jsonl` |
| Tools | `_tools/run_quality.py`, `run_align.py`, `run_asof.py`, `run_lineage.py`, `run_recon.py`, `run_calendar.py`, `run_events.py`, `run_entitlement.py`, `run_intel.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `01_integrity/agent/report/<date>.json` — + verdicts, timeline, vintages, `context/<instrument>/<date>.json` (jab producer bane) |
| Instructions | `01_integrity/CONTEXT.md` §Kaam, §Reads, §Check, §Failure modes; non-negotiable 7 (verdict do, correction naya record) aur 8 (event time ≠ receive time) |
| Guardrails | `severity == critical` → `halt` (`stop=True`); provider_event_time aur received_at kabhi merge nahi; future record par as-of claim reject; quarantine reversible + human review queue; numbers sirf verdict records se |
| Human approval | Ambiguous quarantine release/override — human review |

### L-02 Microstructure Steward — Layer 02 Market Structure & Participant Behaviour

| | |
|---|---|
| Role | Spread/flow/liquidity/inventory/impact/adverse/anomaly records ko evidence-tier claims mein padhna; observed vs inferred alag; coverage limitation (broker-only) likhna; anomaly ko ilzaam nahi banana. |
| Inputs | `02_microstructure/05_spread_state/spread/<instrument>/<date>.json`; `02_order_flow/flow/<instrument>/<date>.jsonl`; `03_liquidity_topology/map/<date>.json`; `04_dealer_inventory/pressure/<date>.jsonl`; `06_depth_resilience/`; `07_price_discovery/`; `08_market_impact/curves/<instrument>.json`; `09_adverse_selection/`; `10_integrity_anomaly/`; `01_integrity/context/` (jab bane) |
| Tools | `_tools/run_spread.py`, `run_flow.py`, `run_topology.py`, `run_inventory.py`, `run_resilience.py`, `run_discovery.py`, `run_impact.py`, `run_adverse.py`, `run_anomaly.py`, `run_positioning.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `02_microstructure/agent/report/<date>.json` — + `apex.spread.report/v1`, `apex.flow.window/v1`, `apex.impact.curve/v1` etc. |
| Instructions | `02_microstructure/CONTEXT.md` §Kaam, §Check, §Failure modes, §Layer 01 se farq |
| Guardrails | Har claim par `evidence_tier` lazmi; `scope: broker_only` label; "koi number bina evidence" reject; kisi participant par naam ka ilzaam nahi; blocked component (07 lead-lag, 06 depth) → `unavailable` |
| Human approval | — (anomaly alerts human review ke liye already 02.10 mein hain) |

### L-03 Macro Steward — Layer 03 Macro, Policy & Fundamental Economics

| | |
|---|---|
| Role | Macro state, reaction function, communication stance, fiscal/external/ToT/valuation ka pair-relative, horizon-tagged, `as_of` + `staleness_days` ke saath reading. "USD strong hai" jaisa shapeless jumla nahi. |
| Inputs | `03_macro/01_macro_state/state/<currency>/<date>.json`; `02_reaction_function/reaction/<currency>/<date>.json`; `05_communication/comms/<date>.json`; `07_fiscal_sovereign/`; `08_external_balance/`; `09_terms_of_trade/`; `10_valuation/`; `01_integrity/05_point_in_time/vintages/`; verdicts |
| Tools | `_tools/run_macro.py`, `run_reaction.py`, `run_comms.py`, `run_fiscal.py`, `run_external.py`, `run_tot.py`, `run_valuation.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `03_macro/agent/report/<date>.json` — + `apex.macro.state/v1`, `apex.comms.state/v1`, `apex.valuation.range/v1` etc. |
| Instructions | `03_macro/CONTEXT.md` §Is layer ka kaam, §Data reality, §Failure modes, §Status |
| Guardrails | Numeric claim ke saath series id + timestamp + `source_path`; consensus/OIS absent → `unknown`/`unavailable` (guess nahi); revised data = PIT vintage only; valuation gap entry signal nahi |
| Human approval | Ambiguous statement stance publish — optional (`requires_confirmation=True`) jab live ho |

### L-04 Pricing Steward — Layer 04 Rates, Curve & Market Pricing

| | |
|---|---|
| Role | Curve, forward/carry, vol, cross-asset, dollar funding, risk appetite ko interpret karna: "market ne kya price kiya" — aur risk premium / liquidity premium alag likhna. Pricing forecast nahi. |
| Inputs | `04_rates/01_yield_curve/curve/<currency>/<date>.json`; `03_fx_forward/forward/<pair>/<date>.json`; `06_volatility/vol/<instrument>/<date>.json`; `07_cross_asset/dependency/<pair>/<date>.json`; `08_dollar_funding/funding/<date>.json`; `09_risk_appetite/risk/<date>.json`; `03_macro/01_macro_state/` |
| Tools | `_tools/run_curve.py`, `run_carry.py`, `run_vol.py`, `run_cross_asset.py`, `run_funding.py`, `run_risk.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `04_rates/agent/report/<date>.json` — + `apex.curve.state/v1`, `apex.carry.state/v1`, `apex.vol.state/v1`, `apex.funding.state/v1`, `apex.risk.state/v1` |
| Instructions | `04_rates/CONTEXT.md` §Is layer ka kaam, §Data reality, §Failure modes |
| Guardrails | Pricing ko unbiased forecast nahi; nominal yield currency-positive nahi (real vs breakeven); skew direction signal nahi; correlation permanent nahi; blocked 04.02/04.04/04.05/04.10 → `unavailable`; har record ka `as_of` match ho |
| Human approval | — |

### L-05 Positioning Steward — Layer 05 Positioning, Flows, Calendar & Narrative

| | |
|---|---|
| Role | Positioning, flow proxy, hedging, fixing, rebalance, seasonality, narrative, spillover, crowding — sirf jo aaj active hai; COT lag, proxy flag, narrative novelty saaf. |
| Inputs | `05_positioning/01_public_positioning/positioning/<contract>/<date>.json`; `02_institutional_flow/`; `03_corporate_hedging/`; `04_fixing_window/`; `05_month_end_rebalance/`; `06_seasonality/seasonal/<instrument>/<date>.json`; `07_narrative_topics/`; `09_contagion_spillover/`; `10_crowding/crowding/<pair>/<date>.json`; `01_integrity/09_event_news/events/` |
| Tools | `_tools/run_positioning_state.py`, `run_flow_proxy.py`, `run_hedging.py`, `run_fixing.py`, `run_rebalance.py`, `run_seasonality.py`, `run_narrative.py`, `run_spillover.py`, `run_crowding.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `05_positioning/agent/report/<date>.json` — + `apex.positioning.state/v1`, `apex.crowding.state/v1`, `apex.narrative.state/v1`, `apex.spillover.state/v1`, `apex.seasonal.state/v1` |
| Instructions | `05_positioning/CONTEXT.md` §Is layer ka kaam, §Data reality, §Failure modes |
| Guardrails | COT lag (Tuesday snapshot, Friday release) tool ke andar enforce; `proxy: true` jab proxy ho; kuch active nahi → `NO_ACTIVITY`; data-mined pattern edge nahi; 05.08 blocked → `unavailable` |
| Human approval | — |

### L-06 Forecast Steward — Layer 06 Market State, Regime & Forecasting

| | |
|---|---|
| Role | State → regime → trend/carry/strength → mechanism → scenarios → calibrated forecast → uncertainty/abstention ki reading. Mechanism par counter-evidence aur falsifiable implication lazmi. **Sab se strong judgment yahan.** |
| Inputs | `06_forecasting/01_multi_timeframe/state/<pair>/<date>.json`; `02_market_regime/regime/<pair>/<date>.json`; `03_change_point/`; `04_trend_momentum/trend/<pair>/<date>.json`; `05_carry_premium/`; `06_currency_strength/`; `07_mechanism/`; `08_scenarios/`; `09_calibration/forecast/<pair>/<date>.json`; `10_abstention/uncertainty/<pair>/<date>.json`; `04_rates/06_volatility/vol/`, `04_rates/07_cross_asset/dependency/`, `05_positioning/10_crowding/crowding/` |
| Tools | `_tools/run_timeframe.py`, `run_regime.py`, `run_changepoint.py`, `run_trend.py`, `run_carry_premium.py`, `run_strength.py`, `run_mechanism.py`, `run_scenarios.py`, `run_calibration.py`, `run_abstention.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `06_forecasting/agent/report/<date>.json` — + `apex.forecast.state/v1` (06.09), `apex.abstention.state/v1` (06.10), `apex.regime.state/v1`, `apex.mechanism.state/v1` |
| Instructions | `06_forecasting/CONTEXT.md` §Is layer ka kaam, §Data reality, §Failure modes; pilot A-07 instructions (`agents/reviewer.py`) |
| Pilot | `layer-06-agent` — `06_forecasting/agent/report/2026-12-20.json` (`complete`, `abstain_no_trade`, 16 findings, 10/10 tools `ok`, guardrails 5/5) |
| Guardrails | Horizon merge nahi; 06.09/06.10 ke numbers Python ke (agent copy kare, banaye nahi); `skill_vs_random_walk ≤ 0` par trade claim nahi; `no_trade` gate agent ka nahi — `enforce_deterministic_gate` pin karta hai; calibration walk-forward se, "confidence" se nahi |
| Human approval | — (06.10 deterministic abstention policy) |

### L-07 Strategy Steward — Layer 07 Strategy Research & Portfolio Construction

| | |
|---|---|
| Role | Validation/fusion/library/routing/cost/sizing/portfolio/limits par eligibility reading; rejected/thin/unavailable ka summary; 07.10 gate ka intent saaf batana. Unvalidated strategy propose nahi kar sakta. |
| Inputs | `07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json`; `07_strategy/01_hypothesis_registry/registry/index.json`; `03_signal_fusion/fusion/<instrument>/<date>.json`; `07_strategy/04_strategy_library/library/index.json`; `05_regime_routing/routing/<instrument>/<date>.json`; `06_cost_model/cost/<instrument>/<date>.json`; `07_position_sizing/sizing/<instrument>/<date>.json`; `08_portfolio_construction/portfolio/<date>.json`; `09_risk_limits/limits/<date>.json`; `10_decision_gate/decision/<instrument>/<date>.json`; 06.09/06.10 |
| Tools | `_tools/run_hypothesis_registry.py`, `run_validation.py`, `run_fusion.py`, `run_strategy_library.py`, `run_routing.py`, `run_cost.py`, `run_sizing.py`, `run_portfolio.py`, `run_risk_limits.py`, `run_decision_gate.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `07_strategy/agent/report/<date>.json` — + `apex.validation.report/v1`, `apex.strategy.library/v1`, `apex.sizing.state/v1`, `apex.decision.intent/v1` |
| Instructions | `07_strategy/CONTEXT.md` §Is layer ka kaam, §Data reality, §Failure modes |
| Guardrails | 0 validated → 0 strategy specs, koi proposal nahi; weights/size sirf Python (`07.07`/`07.08`); cost ke baad net edge; `07.10` `no_trade` hard rule; unvalidated proposal `guardrails` se reject; `intents: []` par "trade" likhna reject |
| Human approval | Nayi validated strategy ko library mein lene ka sign-off (09.06 promotion + 10.08 change record) — insaan |

### L-08 Risk & Execution Steward — Layer 08 Risk, Execution & Trade Lifecycle

> **Pure Python authority; LLM ke paas koi authority nahi.** Risk governor (08.01), order
> construction (08.03), HITL routing (08.04), mode gate (08.09), kill switch (08.08) aur audit
> (08.10) sab deterministic Python hain. `layer-08-agent` (spec-only pilot) ek **advisory
> orchestrator** hai: layer ke tools chalata hai aur report deta hai, magar `layer_invariants`
> `order_sent` / `limit_raised` / `kill_switch_disarmed` block karta hai. Report ka verdict
> deterministic rule se pin hota hai — LLM gate nahi badal sakta.

| | |
|---|---|
| Role | 07.10 intent → pre-trade governor → order construction → HITL confirmation → routing (paper/live) → fill tracking → lifecycle → reconciliation; kill switch, mode gate, audit. |
| Inputs | `07_strategy/10_decision_gate/decision/<instrument>/<date>.json`; `07_strategy/09_risk_limits/limits/<date>.json`; `07_strategy/08_portfolio_construction/portfolio/<date>.json`; `07_strategy/06_cost_model/cost/`; `06_forecasting/10_abstention/uncertainty/`; `01_integrity/07_instrument_intel/instruments/brokers/exness.json`; `01_integrity/08_trading_calendar/`; `01_integrity/09_event_news/events/`; MT5 live bridge (read-only) |
| Tools | `_tools/run_pre_trade_risk.py`, `run_stress_margin.py`, `run_order_construction.py`, `run_order_routing.py`, `run_fill_tracking.py`, `run_trade_lifecycle.py`, `run_position_reconciliation.py`, `run_kill_switch.py`, `run_mode_gate.py`, `run_audit.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `08_risk_execution/agent/report/<date>.json` — + `apex.risk.pretrade/v1`, `apex.order.plan/v1`, `apex.order.routing/v1`, `apex.fill.report/v1`, `apex.trade.lifecycle/v1`, `apex.position.recon/v1`, `apex.killswitch.state/v1`, `apex.mode.gate/v1`, `apex.audit.event/v1` |
| Instructions | `08_risk_execution/CONTEXT.md` §Is layer ka kaam (4 non-negotiables), §Failure modes, §Status |
| Guardrails | Fail-closed: account/broker/config/intent stale ya koi check `unavailable` → reject; duplicate idempotency; one active order per intent; audit append-only hash-chain; `intents: []` → `no_intents` (aaj ka expected output); koi LLM tool is layer ko import nahi karta |
| Human approval | **HITL confirmation record** order send se pehle (`04_order_routing/confirmations/<order_id>.json`); live ke liye armed mode + confirmation + kill switch clear; kill-switch disarm aur mode arm **sirf insaan**; pehli 100 live trades manual approval; default mode `paper` |

### L-09 Learning Steward — Layer 09 Learning, Research, Simulation & Evaluation

| | |
|---|---|
| Role | Eval run, backtest replay, drift/decay, retraining proposals, track record, cost/mistake ledger, knowledge claims aur research queue ki reading; evidence-graded knowledge aur research questions dena. Koi authority nahi — live behaviour silently nahi badalti. |
| Inputs | `07_strategy/01_hypothesis_registry/registry/index.json`; `07_strategy/02_research_protocol/validation/`; `07_strategy/04_strategy_library/library/index.json`; `07_strategy/06_cost_model/cost/`; `07_strategy/10_decision_gate/decision/`; `06_forecasting/09_calibration/forecast/`; `06_forecasting/02_market_regime/`; `08_risk_execution/05_fill_tracking/fills/`; `08_risk_execution/06_trade_lifecycle/trades/`; `08_risk_execution/07_position_reconciliation/recon/`; `08_risk_execution/09_mode_gate/state/mode.json`; `08_risk_execution/10_audit/audit/`; `02_microstructure/05_spread_state/`, `02_microstructure/08_market_impact/curves/`; `01_integrity/05_point_in_time/vintages/`, `01_integrity/07_instrument_intel/instruments/registry.json`; `tests/fixtures/mt5_eurusd_d1_long.json`, `tests/fixtures/mt5_xauusd_d1.json`; `agents/records/decision_brief/` |
| Tools | `_tools/run_experiment_registry.py`, `run_backtest_replay.py`, `run_eval.py`, `run_knowledge_base.py`, `run_research_queue.py`, `run_track_record.py`, `run_cost_mistake_ledger.py`, `run_drift_detection.py`, `run_decay_monitor.py`, `run_retraining_queue.py` |
| Output | report (b) — `apex.layer.agent_report/v1`, `09_learning_eval/agent/report/<date>.json` — + `apex.experiment.record/v1`, `apex.eval.run/v1`, `apex.drift.report/v1`, `apex.decay.report/v1`, `apex.retrain.queue/v1`, `apex.trackrecord.day/v1`, `apex.knowledge.claim/v1`, `apex.research.question/v1` |
| Instructions | `09_learning_eval/CONTEXT.md` §Is layer ka kaam (5 non-negotiables), §Data reality, §Failure modes |
| Pilot | `layer-09-agent` — `09_learning_eval/agent/report/2026-12-29.json` (`complete`, `review_required`, 10 findings, 10/10 tools `ok`, guardrails 5/5) |
| Guardrails | Koi auto-promotion nahi (shadow delta + human); pre-trade snapshot immutable; as-of only, look-ahead audit; `unavailable`/`insufficient_history`/`no_track_record`/`no_fills`/`no_strategies` honest tokens; LLM judge advisory only; Layer 09 koi gate/limit/strategy nahi badalti; paper vs live mode alag |
| Human approval | Retraining/promotion candidate → 09.06 gate par shadow evidence **aur** insaan ka approve (10.08 change record) |

### L-10 Governance Steward — Layer 10 Reliability, Security & Governance

| | |
|---|---|
| Role | Authorization evidence banana: registry allowlist, roles/grants, secret references, compliance checks, incidents, traces/health, backups, change records, sign-off readiness. **Default-deny; authorize nahi karta; execute nahi karta.** |
| Inputs | `08_risk_execution/10_audit/audit/2026-12.jsonl`; `08_risk_execution/09_mode_gate/state/mode.json`; `08_risk_execution/08_kill_switch/state/kill_switch.json`; `08_risk_execution/07_position_reconciliation/recon/`; `08_risk_execution/04_order_routing/confirmations/`; `07_strategy/04_strategy_library/library/index.json`; `07_strategy/10_decision_gate/decision/`; `09_learning_eval/01_experiment_registry/experiments/`; `09_learning_eval/02_evaluation_harness/evals/`; `09_learning_eval/04_drift_detection/alerts/`; `09_learning_eval/06_retraining_queue/queue/`; `09_learning_eval/07_track_record/`; `09_learning_eval/08_cost_mistake_ledger/ledger/`; `09_learning_eval/09_knowledge_base/claims/`; `09_learning_eval/10_research_question_queue/queue/`; `01_integrity/07_instrument_intel/instruments/brokers/exness.json`; `00_acquisition/01_source_registry/sources/`; `01_integrity/10_entitlement_cost/`; `_shared/policies/security.md`, `_shared/policies/data-rights.md`; `agents/records/decision_brief/` |
| Tools | *(scaffolded — run tools implementation par banenge)* 10.01 registry, 10.02 access, 10.03 secrets, 10.04 compliance, 10.05 incident, 10.06 tracing, 10.07 backup/DR, 10.08 change, 10.09 security, 10.10 board; aaj read-only checks + audit chain verify |
| Output | report (b) — `apex.layer.agent_report/v1`, `10_governance/agent/report/<date>.json` — + `apex.registry.entry/v1`, `apex.access.*`, `apex.secret.ref/v1`, `apex.compliance.*`, `apex.incident.*`, `apex.trace.run/v1`, `apex.backup.manifest/v1`, `apex.change.record/v1`, `apex.security.alert/v1`, `apex.governance.signoff/v1` |
| Instructions | `10_governance/CONTEXT.md` §Is layer ka kaam (5 non-negotiables), §Data reality, §Failure modes |
| Guardrails | `NON_HUMAN_ACTORS` reject — LLM/agent kabhi approve/sign-off/autonomy increase nahi; secrets sirf reference (`vault://`, `env:NAME`), value log/record mein nahi; separation of duties (requester ≠ approver); default-deny tokens (`registry_empty`, `default_deny`, `paper_only`, `not_ready_for_live`); Layer 10 koi gate nahi chalati |
| Human approval | **Sab** sign-offs, autonomy transitions, live readiness, change approvals — sirf insaan (separation of duties ke saath) |

---

## 3. Orchestration

### 3.1 Decision-cycle workflow — order

Backbone wahi `agents/decision_cycle.py` hai (observe → review → gate → decide → audit), ab
har step apne layer agent ko call karta hai. Ek cycle = **per instrument, per trading day**
(aaj default: EURUSD, XAUUSD; inputs default `tests/fixtures/` bars + layer records).

| # | Step | Executor | Kya hota hai | Stop rule |
|---|---|---|---|---|
| 1 | `acquire` | L-00 (Python tools) | due connectors chalao; landed objects/index check | connector failure → `partial` + health note (cycle nahi rukta jab tak data na ho) |
| 2 | `verify` | L-01 (Agent + Python) | quality/alignment/PIT; verdicts read | `critical` → **stop** (`halt` report, aage koi step nahi) |
| 3 | `understand` | L-02, L-03, L-04, L-05 (`Parallel`, aapas mein independent) | har layer apna report + records deta hai | koi layer `unavailable` → report mein likhta hai; cycle chalta hai par 06 us gap ko `missing` ginnta hai |
| 4 | `forecast` | L-06 (Agent) + Python `06.09` / `06.10` | state/regime/forecast; **06.10 deterministic abstention policy** | `06.10` breach → **stop** → `no_trade` report (`abstention_gate`) |
| 5 | `review` | L-06/L-07 A-07 Abstention Reviewer (advisory) | typed `AbstentionReview`; `enforce_deterministic_gate` pin | override attempt record mein, gate pinned |
| 6 | `decide` | L-07 (Agent) + Python `07.10` | validation/cost/sizing/limits read; `07.10` record → intent ya `no_trade` | record absent/stale → `no_trade` (`decision_gate_record_absent`) |
| 7 | `authorize` | **L-08 deterministic** | `08.01` pre-trade governor; 08.02 stress/margin; 08.03 order plan | koi check fail/`unavailable` → **stop** (`rejected`, audit) |
| 8 | `act` | **L-08 deterministic** | `08.04` HITL confirmation → routing (paper default) → `08.05` fills → `08.06` lifecycle | confirmation absent/insaan ne mana → **stop**, koi send nahi |
| 9 | `audit` | Python | `apex.agents.decision_brief/v1` → `agents/records/decision_brief/<pair>/<date>.json` + L-08 `08.10` audit event | hamesha likha jata hai (stop hone par bhi) |
| 10 | `learn` (baad mein, cycle ke bahar) | L-09 + L-10 | eval/drift/track record/queue; governance readiness | advisory; live behaviour nahi badalta |

Yeh `decision_cycle.py` ki existing `observe → review → gate → decide` semantics ko todta nahi:
`observe` = step 3/4 ka deterministic packet, `review` = step 5 (A-07), `gate` = 06.10 (step 4 ka
stop), `decide` = 07.10 (step 6), aur brief step 9. Naye steps (1–3, 7–8, 10) tab tak dry-run
rehte hain jab tak un layer ke records na hon.

### 3.2 Triggers — kaun chalata hai

| Trigger | Type | Cadence | Workflow |
|---|---|---|---|
| Connector poll | schedule | per source (MT5 tick/daily, FRED daily, COT weekly) | L-00 acquire |
| Daily decision cycle | schedule / CLI | session close ke baad, per instrument per day | steps 1–9 |
| Forecast refresh | schedule | daily / weekly | L-06 (06.09 walk-forward) |
| Eval / drift / decay | schedule | daily / weekly | L-09 |
| Drift alert (`09.04`), kill-switch trip, recon mismatch, quality `critical` | event | on occurrence | targeted workflow: L-09 / L-08 / L-01 → brief |
| Cross-layer ask | agent request | on demand | `ask_layer` (§3.5) |
| HITL confirmation / sign-off | human | jab 08.04 / 10.10 demand kare | approval record → resume step 8 |
| Manual | owner / CLI | jab chahe | `_tools/run_decision_cycle.py` (aaj), `agents/run_layer_agent.py --layer NN --date <date>` (aaj, dry-run) |

Aaj trigger = owner ka CLI command. Phase 2 mein AgentOS scheduler (`/schedules`, cron)
wahi steps chalayega — **workflow same rehta hai**.

### 3.3 Errors aur abstention ka propagation

- **Fail-closed har jagah:** missing record, stale record, `unavailable` check, schema fail,
  provider down → us layer ka report `unavailable`/`fallback_reason` ke saath, aur jo gate
  rukna chahiye woh rukta hai. "Pata nahi" = "theek hai" nahi.
- **Abstention first-class hai:** `06.10` ka `no_trade`, `07.10` ka `no_trade`/absent record,
  `08.01` ka reject — sab `StepOutput(stop=True)` se workflow rok dete hain; decision brief mein
  `decision: no_trade`, `reason` deterministic record se copy hota hai. Agent isse badal nahi sakta.
- **Agent failure deterministic path ko nahi todta:** agar L-06 ka LLM call fail ho (parse fail,
  timeout, key nahi), runtime dry-run reviewer / deterministic report deta hai aur
  `runtime: {mode: dry_run, fallback_reason}` record karta hai. Deterministic numbers pehle se
  maujood hain.
- **Layer error ka scope:** ek layer ka `unavailable` uske downstream ko `missing` dikhta hai
  (jaise 06.10 ka checklist 03.01 ko `missing` ginnta hai); cycle sirf tab rukta hai jab koi
  **gate** stop kahe — warna gap chain mein saaf likha jata hai.
- **Har rukawat ka record:** stop hone par bhi decision brief + L-08 audit ledger likha jata hai.

### 3.4 Coordination — workflow backbone vs teams

- **Bahar (layers ke darmiyan): sirf Workflow.** Fixed order, fixed gates — Team leader kabhi
  step skip nahi kar sakta. Har layer ek step hai.
- **Andar (ek layer ke judgment ke andar): Team optional hai.** DESIGN.md ki roster ke mutabiq
  L-02 broadcast, L-03 coordinate, L-05 route, L-07 coordinate ho sakte hain — magar unka
  bahar ka contract **ek hi layer report** rehta hai. Pehle version mein sab single Agent hain;
  Team tab banta hai jab us layer ke judgment mein 2+ independent roles asal mein alag ho jayein.
- **Layer 08 Team nahi:** deterministic steps; `layer-08-agent` spec-only advisory orchestrator hai jiske paas order/limit/kill-switch authority nahi.

### 3.5 Cross-layer ask (`ask_layer`) — agent doosre layer agent se kab pooch sakta hai

Ek layer agent doosre layer se **sirf interpretation/context** pooch sakta hai — number nahi:

- **Tool:** `ask_layer(to_layer, question)` → typed `LayerAnswer` (`answer`, `cited_paths[]`,
  `answered: bool`, `reason`). Read-only; deterministic records hi evidence.
- **Allowlist (INTERFACES.md graph se):** sirf declared edges — e.g. L-06 → L-04 ("is curve
  move ka matlab pricing mein kya hai?"), L-07 → L-02 ("spread state normal hai?"),
  L-07 → L-06 ("is forecast ka calibration kya kehta hai?"), L-09 → L-07 ("ye rejected
  hypothesis kis wajah se rejected hui?"). **Reverse/undisclosed edges nahi** (L-04 → L-06
  nahi, kyunki 04, 06 par depend nahi karti).
- **Limit:** `tool_call_limit` (2–3), aur jawab ka har path `verify_sources` se guzarta hai.
  Ask ka record `requests[]` mein report ke andar jata hai.
- **Kya nahi:** do layer agents ek doosre ke records nahi likhte; ask se koi gate nahi badalta.

---

## 4. Runtime & topology

### 4.1 Kahan chalte hain

| Cheez | Kahan | Halat |
|---|---|---|
| Layers 00–10 ka Python + records | Device Abubakar, `E:\Desktop\autnoumuse trading\apex`; Windows Python 3.11.9 | chal raha hai (2769 tests) |
| Agno core (`Agent`, `Team`, `Workflow`, `Step/StepOutput`, `Parallel`) | Project `.venv` (agno 3.3.6) | import OK (verified) |
| Decision cycle | `agents/decision_cycle.py` in-process; `_tools/run_decision_cycle.py` | chal raha hai (dry-run agent) |
| Per-layer agent module + CLI | in-process Python: `agents/layer_agent.py`, `agents/layer_specs.py`, `agents/run_layer_agent.py` | landed (dry-run); pilot 06 + 09 |
| AgentOS (FastAPI + scheduler + approvals + MCP) | Phase 2: WSL Ubuntu ya Windows, `127.0.0.1` only | **abhi import nahi hota** — `fastapi` install nahi |
| Storage (sessions/traces/approvals) | Phase 2: SQLite dev → Postgres (`sqlalchemy` install nahi) | planned |
| Layer records (source of truth) | disk, same repo tree — koi DB nahi | yahi rehta hai |

### 4.2 Model / provider

- **Aaj:** koi model key wired nahi; `runtime.py` ko `APEX_AGENT_MODEL` + provider key chahiye.
  `.venv` mein provider SDK (jaise `openai`) install nahi; is liye **dry-run default** hai —
  wahi schema, wahi tools, deterministic report, koi network call nahi.
- **Model tiers (design):** small → 00/01/05; small–medium → 02/03/04; **strong** → 06/07;
  medium → 09/10; **none** → 08.
- **Provider options (owner decides; key kabhi commit na ho):**

| Option | Kya chahiye | Note |
|---|---|---|
| OpenAI-compatible (pilot ka live path) | `openai` package + `OPENAI_API_KEY` + `APEX_AGENT_MODEL` (+ optional `APEX_AGENT_BASE_URL`) | research doc default suggestion `gpt-5.4-mini`; strong tier alag model |
| Z.ai GLM flash (Anthropic-compatible endpoint) | provider package + key | crew ke paas Praxist ke liye already key hai (value kisi doc/log mein nahi) |
| Local Ollama (qwen3:4b) | local server, koi key nahi | unlimited par ~7.5 tok/s — 11 agents ke liye slow; small tier only |
| Kilo Gateway / OpenRouter free | gateway base URL | rate limits; sirf experiment ke liye |

- **Selection env:** `APEX_AGENT_PROVIDER` + `APEX_AGENT_MODEL` + key env ka naam
  (`PROVIDER_KEY_ENVS`); `runtime.live_model_id()` dry-run aur live mein switch karta hai.
  Provider down → dry-run fallback (naya position nahi).

### 4.3 Memory, knowledge, storage

- **Source of truth:** layer `CONTEXT.md` (instructions) + layer records (numbers). DB/session
  memory kabhi fact nahi banti.
- **Agno `db` (phase 2):** sessions, runs, traces, approvals — observability ke liye; layer
  records disk par hi rehte hain aur wohi downstream padhi jati hain.
- **Knowledge (L-09):** `Knowledge` over `09_learning_eval/09_knowledge_base/claims/*.json` +
  research docs (`../../docs/agno-layer-research.md`, `notion_research/`) — read-only retrieval;
  naya claim 09.09 record ke through hi aata hai (evidence-graded).
- **Episodes/memory (09.01):** `apex.memory.episode/v1` records; agent `learning=True` se
  shadow store nahi banata.
- **Sessions:** har cycle ka `(pair, as_of)` `session_state` mein — agent badal nahi sakta.

### 4.4 Observability / tracing

- Har agent run ka record: `runtime.mode`, `model_id`, tool calls, latency, tokens, cost,
  `fallback_reason` — layer report ke `runtime` mein; phase 2 mein `agents/records/layer_runs/<run_id>.json`.
- Phase 2: `AgentOS(tracing=True)` + Postgres traces; L-10 ka 10.06 trace/health record usi
  se banta hai (`apex.trace.run/v1`). Aaj trace = audit ledger + run records.
- Decision brief (`apex.agents.decision_brief/v1`) already steps + review meta + guardrail
  violations rakhta hai.

### 4.5 Cost

- Aaj: **zero** (dry-run; koi API call nahi).
- Live par: small/medium agents per cycle (L-02..L-05 parallel), strong sirf L-06/L-07;
  L-08 zero; `tool_call_limit` 2–5; L-00/L-05 event-driven. Daily per-instrument cycle
  realistic; 1-minute cycle ke liye LLM budget nahi (research doc §4.3 — L02–05 cached,
  sirf L06 + L08 har cycle).
- Har report mein `usage` (tokens/cost) — cost telemetry 10.06 mein `unavailable` se `partial`
  hoti hai jab live key lagti hai.

### 4.6 API / CLI surface

| Surface | Kya | Halat |
|---|---|---|
| `python _tools/run_decision_cycle.py --date <date> --pair EURUSD` | existing decision cycle (dry-run) | maujood |
| `python agents/run_layer_agent.py --layer 06 --date <date>` | ek layer ka agent + report (`--list`, `--no-write`); spec-only layers par exit 2 | maujood (dry-run) |
| `python _tools/run_daily_cycle.py --date <date>` | full steps 1–9 | planned |
| `_tools/run_pipeline.py` | deterministic daily pipeline | maujood |
| AgentOS REST/MCP (`/agents`, `/workflows`, `/schedules`, `/approvals`) | phase 2, `127.0.0.1` | `fastapi` install ke baad |

---

## 5. Principles & constraints

1. **Single source of truth:** har layer ka `CONTEXT.md` hi us layer ke agent ki instructions
   hai, aur us layer ke records hi facts. Layer report derived hai — koi upstream ise input ki
   tarah nahi padhta.
2. **Deterministic-first:** har number Python se aata hai (calibration, spread, cost, risk,
   sizing, gates). Agent interpret karta hai, compute nahi.
3. **Agents orchestrate, fabricate nahi karte:** `findings[]` ka `source` + `field` + `value`
   record se exact match kare; claim ke numbers bhi usi record mein hon; `narrative_only` claim
   evidence mein count nahi hota.
4. **"Unavailable" available nahi ho jata:** missing/stale/blocked item `unavailable[]` mein
   jata hai, `unknown`/`unavailable` token ke saath. Aaj ka sach (0 validated, 0 fills,
   0 track record) wahi likha jayega.
5. **Deterministic gate authoritative:** 06.10 abstention, 07.10 decision gate, 08.01 risk
   governor — agent ka output advisory hai, `guardrails.enforce_deterministic_gate` claim
   attempt ko pin karta hai aur violation record karta hai.
6. **Layer 08 pure Python authority:** risk governor plain service; `layer-08-agent` kl
   advisory orchestrator hai jiske paas order/limit/kill-switch authority nahi; order placement
   HITL ke peeche.
7. **Layer 10 governance insaan ke haath:** default-deny; LLM/agent kabhi approval, sign-off,
   live permission ya autonomy increase nahi kar sakta; secrets sirf reference.
8. **Dry-run default:** model/key na ho to wahi schema deterministic report; provider down par
   naya position nahi.
9. **Layer graph locked:** sirf INTERFACES.md ke edges — `ask_layer` allowlist, `handoff`
   pointers, aur workflow order usi graph se aate hain.
10. **Append-only + fail-closed:** correction naya record; audit ledger hash-chained; account/
    broker/config missing → order reject.
11. **Small blast radius:** ek layer ka fail us layer ke report mein dikhta hai; sirf gate wala
    stop cycle roktā hai. Phase order reversible hai (dry-run se shuru).

---

## 6. Build order / roadmap

### 6.1 Aaj ki reality (jo design ko meet karni hai)

- **Components:** 85/110 implemented (Captain's count; disk ke `status:` lines 82/110 dete
  hain — 00_acquisition 0/10 by status magar 03/04 runtime records hain, 10_governance 0/10
  scaffolded). 01, 02, 06, 07, 08, 09 implemented; 03 (7/10), 04 (6/10), 05 (9/10) partly.
- **Strategies:** 33 hypotheses → 0 validated, 8 rejected, 10 thin, 15 unavailable; library
  empty (`library_state: empty`); 07.10 `no_trade`, `intents: []` dono instruments; 0 fills,
  0 trades, 0 track record; mode `paper`, `live_allowed: false`.
- **Agents:** decision cycle pilot (`decision_cycle.py` + A-07, dry-run, 1 brief per pair
  `2026-12-20`) + layer-agent pilot (dry-run, real records): L-06 report
  `06_forecasting/agent/report/2026-12-20.json` (`abstain_no_trade`), L-09 report
  `09_learning_eval/agent/report/2026-12-29.json` (`review_required`); agno 3.3.6 installed,
  koi model key / `openai` package nahi.
- **Iska matlab:** aaj ka cycle ka honest jawab **`no_trade`** hai; layer reports usi sach ko
  explain karte hain (aur gaps — trusted context, calendar, 03.03/04/06, 04.02/04/05/10,
  05.08 — ko `unavailable`/`blocked` likhte hain). Agent architecture ka kaam "numbers badalna"
  nahi, "numbers samajhna aur audit karna" hai.

### 6.2 Phases

| Phase | Kya | Kyun pehle | Halat |
|---|---|---|---|
| **P0** | Existing pilot: `runtime`, `schemas`, `guardrails`, A-07, `decision_cycle`, tests | foundation | **done (dry-run)** |
| **P1 (pilot of 2 layers)** | **L-06 Forecast Steward + L-09 Learning Steward**: generic layer-agent module, `apex.layer.agent_report/v1`, dry-run reports, CLI, tests | 06 = judgment-heavy decision point (06.09/06.10 ready); 09 = learning loop (10/10 implemented, clear no-authority boundary); dono ke inputs records-ready | **done — AUTN-60: `agents/LAYER_AGENTS.md`, `layer_specs.py`, `layer_agent.py`, `run_layer_agent.py`, 2 pilot reports, 25 tests (dry-run)** |
| **P2** | L-07 Strategy + L-02 Microstructure | 07 gate already exists; 02 evidence-tier pattern | — |
| **P3** | L-01 Integrity + L-04 Pricing + L-05 Positioning | quality triage + pricing/positioning reading | — |
| **P4** | L-03 Macro | data-blocked components pehle se `unavailable` ke saath | — |
| **P5** | L-00 Acquisition + L-08 deterministic tools + report | L-08 10/10 implemented — pure Python tools + HITL confirmation record; `layer-08-agent` sirf advisory orchestrator | — |
| **P6** | L-10 Governance checks | scaffold pehle; default-deny evidence | — |
| **P7** | AgentOS + DB + tracing + scheduler; live provider key + tiered models; evals live | tab jab 11 layer agents dry-run mein chal rahe hon | — |

Roadmap ka rule: **dry-run pehle, live baad mein** — har phase ke reports tests se verify hote
hain, aur koi phase 06.10/07.10/08.01 ke gates ko nahi chhoota.

---

## 7. Reconciliation with `agents/DESIGN.md` (24 Dec pilot)

| DESIGN.md (pilot) | ARCHITECTURE.md (yeh doc) | Natija |
|---|---|---|
| A-01 Data Integrity Triage (01) | **L-01 Integrity Steward** | same role, ab layer roster ka hissa |
| A-02 Microstructure Desk — Team broadcast | **L-02** Agent (Team later) | pehle single agent; Team optional andar |
| A-03 Macro Desk — Team coordinate | **L-03** Agent (Team later) | wahi |
| A-04 Surface Interpreter | **L-04 Pricing Steward** | wahi |
| A-05 Flows Router — Team route | **L-05** Agent (Team later) | wahi |
| A-06 Mechanism Reasoner (06) | **L-06 Forecast Steward** | ek hi layer agent, mechanism uske andar |
| A-07 Abstention Reviewer (06/07) | **L-06 ki review step** | maujood `reviewer.py`, wired hi rehta hai |
| A-08 Strategy Lab — Team coordinate | **L-07 Strategy Steward** | wahi |
| A-09 Execution Planner (08) — Agent | **`layer-08-agent` advisory orchestrator only** | order/limit/kill-switch authority nahi; execution planning 08.03 pure Python |
| Risk Governor — no LLM (08) | **L-08 deterministic Python tools** | wahi; `layer-08-agent` sirf report orchestrate karta hai |
| A-10 Research Memory (`learning=True`) | **L-09 Learning Steward** | knowledge 09.09 records se, agentic memory shadow nahi |
| A-11 Incident Diagnoser (10) | **L-10 Governance Steward** | ab governance evidence bhi |
| 00 par "zero agents" | **L-00 Acquisition Steward** (health/gap only) | owner ki direction: har layer ka agent; L-00 judgment sirf ingestion health par |
| Teams for 02/03/05/07 | Agent first, Team optional | workflow backbone nahi badalta |
| dry-run default, typed output, guardrails, decision cycle | **unchanged** | pilot contract intact |
| — | **`apex.layer.agent_report/v1`** | naya (pilot mein landed): har layer ka typed advisory report, deterministic verdict pinned |
| — | **`agents/LAYER_AGENTS.md` + `layer_agent.py` + `layer_specs.py`** | AUTN-60 pilot: 11 specs, L-06 + L-09 real records par verified |

---

## Appendix — File map

| File | Role |
|---|---|
| `agents/ARCHITECTURE.md` | **yeh doc** — system architecture + 11 layer agents + orchestration + roadmap |
| `agents/LAYER_AGENTS.md` | per-layer agent design + pilot detail (AUTN-60) |
| `agents/layer_specs.py` | 11 layer specs: instructions, reads, tools, verdict rules (pilot: 06, 09) |
| `agents/layer_agent.py` | generic LayerAgent engine + 5 guardrails + dry-run/live |
| `agents/run_layer_agent.py` | layer-agent CLI (`--layer NN --date <date>`, `--list`, `--no-write`) |
| `06_forecasting/agent/report/2026-12-20.json` | L-06 pilot report (`complete`, `abstain_no_trade`, 16 findings) |
| `09_learning_eval/agent/report/2026-12-29.json` | L-09 pilot report (`complete`, `review_required`, 10 findings) |
| `agents/DESIGN.md` | earlier Agno pilot spec (A-07 + decision cycle) |
| `agents/CONTEXT.md` | agent layer ka contract |
| `agents/decision_cycle.py` | Workflow backbone (existing pilot) |
| `agents/reviewer.py`, `agents/guardrails.py`, `agents/schemas.py`, `agents/runtime.py` | A-07, guardrails, schemas, dry-run runtime |
| `INTERFACES.md` | record flow ground truth (layer graph + gaps) |
| `_shared/records.py`, `_shared/contracts/record-envelope.md` | record envelope, schema ids |
| `../../docs/agno-layer-research.md` | Agno research basis (Agent/Team/Workflow/AgentOS, model tiers) |
