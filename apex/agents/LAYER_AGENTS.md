---
title: Per-layer Agno agents — design aur pilot
layer: agents
status: pilot
updated: 2026-12-30
---

# Per-layer Agno agents — design aur pilot

Owner ki direction: **APEX tab complete hai jab Agno use karke har layer (00–10) ka apna AI
agent ho** — jo us layer ke inputs le, us layer ki instructions follow kare, us layer ke
deterministic components ko tools ki tarah call kare, aur us layer ke write path mein ek
structured record de.

Yeh document woh design hai, aur uske saath **do layers ka working end-to-end pilot**
(`06_forecasting`, `09_learning_eval`) jo real records par verified hai. Baqi 9 layers ke
specs registered hain; unka verdict builder + verified run baad ka kaam hai (neeche list).

## Ek line ka jawab

> **Har layer ek `LayerSpec` hai; ek generic engine use chalata hai.**
> `CONTEXT.md` → instructions; layer ke Reads → inputs; layer ke `_tools/run_*.py` →
> deterministic tools; records.validate → validation; deterministic verdict rule →
> pinned verdict; guardrails → no fabricated numbers, unavailable stays unavailable.
> AI agent decide/explain karta hai, numbers deterministic tools se aate hain.

## Architecture

```mermaid
flowchart TD
    CTX["layer CONTEXT.md<br/>kaam, non-negotiables, failure modes"] --> SPEC["LayerSpec<br/>instructions · reads · tools · verdict rule"]
    READS["layer Reads<br/>records by path/schema, as-of date"] --> AGENT
    SPEC --> AGENT["LayerAgent<br/>(generic engine)"]
    AGENT -->|"dry-run: resolve all tools<br/>live: AI decides which to call"| TOOLS["deterministic component tools<br/>_tools/run_*.py --date"]
    TOOLS --> RECS["layer component records<br/>(records.validate)"]
    RECS --> RULE["deterministic verdict rule<br/>pinned verdict + status"]
    AGENT --> OUT["typed output<br/>LayerAgentOutput"]
    RULE --> GUARD["guardrails<br/>pin · no fabrication · unavailable · invariants"]
    OUT --> GUARD
    GUARD --> REPORT["layer report record<br/>apex.layer.agent_report/v1"]
```

Files:

| File | Kaam |
|---|---|
| `agents/layer_specs.py` | 11 layer specs (00–10): instructions, reads, component tools, summaries, deterministic verdict rules (06, 09). |
| `agents/layer_agent.py` | Generic engine: `LayerToolbox` (runs tools, validates records), `LayerAgentOutput` (Pydantic), dry-run builder, live Agno agent, guardrails, `LayerAgent`. |
| `agents/run_layer_agent.py` | CLI: `--layer 06 --date 2026-12-20`, `--list`, dry-run default. |
| `_shared/records.py` | New schema `LAYER_AGENT_REPORT = "apex.layer.agent_report/v1"`. |
| `tests/test_layer_agents.py` | 25 tests: specs, builder, guardrails, pilot records, CLI. |
| `06_forecasting/agent/report/2026-12-24.json` | Layer 06 pilot report (real records). |
| `09_learning_eval/agent/report/2026-12-30.json` | Layer 09 pilot report (real records). |

## Layer agent ka anatomy

Har agent ke paanch hisse hain — aur har hissa spec-driven hai:

1. **Instructions** — layer ke `CONTEXT.md` se banayi gayi Roman Urdu list: layer kya
   answer karti hai, uske non-negotiables, aur uske failure modes. Live Agno agent ko yahi
   `instructions` milti hain.
2. **Inputs (Reads)** — layer ke reads as-of date par resolve hote hain; report mein
   `inputs` list batati hai kaunsi file maujood hai (`present`, `count`, `paths`).
   Absent input `unavailable` hai — guess nahi.
3. **Tools** — layer ke deterministic component tools (`_tools/run_*.py --date <date>`).
   Har tool apna record likhta hai, `_shared/records.py` se validate hota hai, aur uska
   compact numeric summary agent ko diya jata hai. Agent **numbers khud nahi banata** —
   tool ka record uska evidence hai.
4. **Output** — typed `LayerAgentOutput` (status, headline, verdict, findings, blockers).
   Findings mein `claim`, `evidence_tier` (`directly_observed` / `inferred_from_proxy` /
   `narrative_only`), `source` (record path), `field`, `value` hota hai.
5. **Guardrails** — neeche detail. Verdict aur status deterministic rule se pin hote hain;
   agent override nahi kar sakta.

## Output record — `apex.layer.agent_report/v1`

Write path:

```
<layer_slug>/agent/report/<as_of>.json
```

Required keys (`_shared/records.py`):

| Key | Matlab |
|---|---|
| `layer`, `layer_slug`, `as_of` | kaunsi layer, kis date par |
| `status` | `complete` / `partial` / `unavailable` / `blocked` — pinned |
| `verdict` | deterministic verdict rule ka jawab — pinned |
| `headline` | ek line ka jawab (numbers deterministic records se) |
| `inputs` | layer ke Reads: name, patterns, present, count, paths |
| `components` | har tool: status, exit_code, record paths, schema, summary, errors |
| `findings` | cited claims: claim, evidence_tier, source, field, value |
| `blockers` | deterministic blockers + agent blockers (union) |
| `guardrails` | checks list, violations, `all_passed` |
| `runtime` | `dry_run` / `agno`, model_id, fallback_reason, tool calls |
| `spec` | context path, verdict rule name, tools, instructions |
| `limits` | llm role, no-fabrication rule, layer-specific limits |

Pilot records:

- `06_forecasting/agent/report/2026-12-24.json` — `status: complete`,
  `verdict: abstain_no_trade`, 16 findings, 6 blockers, 10/10 components `ok`.
- `09_learning_eval/agent/report/2026-12-30.json` — `status: complete`,
  `verdict: review_required`, 10 findings, 3 blockers, 10/10 components `ok`.

## Layer roster — ek agent per layer (00–10)

| Layer | Agent | Layer ka jawab (instructions ka core) | Deterministic tools | Write path | Verdict rule / status |
|---|---|---|---|---|---|
| 00 | `layer-00-agent` | Approved sources se data lana, raw land karna, publish karna; meaning/quality judgement nahi | `run_fred.py`, `run_pipeline.py` | `00_acquisition/agent/report/<date>.json` | spec-only |
| 01 | `layer-01-agent` | Raw data par bharosa ya na bharosa — completeness, range, time, provenance, PIT | run_quality, run_align, run_lineage, run_asof, run_recon, run_intel, run_calendar, run_events, run_entitlement | `01_integrity/agent/report/<date>.json` | spec-only |
| 02 | `layer-02-agent` | Market structure aur participant behaviour — har output andaaza + confidence/evidence/scope | run_spread, run_flow, run_topology, run_inventory, run_resilience, run_impact, run_adverse, run_anomaly, run_discovery | `02_microstructure/agent/report/<date>.json` | spec-only |
| 03 | `layer-03-agent` | Currency ki economic foundations, doosri currency ke muqable, horizon + reason ke saath | run_macro, run_reaction, run_comms, run_fiscal, run_external, run_valuation, run_tot | `03_macro/agent/report/<date>.json` | spec-only |
| 04 | `layer-04-agent` | Market pricing padhna: curve, forward, vol, cross-asset, funding — pricing forecast nahi | run_curve, run_carry, run_vol, run_cross_asset, run_funding, run_risk | `04_rates/agent/report/<date>.json` | spec-only |
| 05 | `layer-05-agent` | Positioning, flows, calendar, narrative — inference observation nahi, lag/coverage lazmi | run_positioning_state, run_flow_proxy, run_hedging, run_fixing, run_rebalance, run_seasonality, run_narrative, run_spillover, run_crowding | `05_positioning/agent/report/<date>.json` | spec-only |
| **06** | **`layer-06-agent`** | Horizon-separated states, calibration vs random walk, abstention policy — horizon merge nahi | 10 tools (`06.01`–`06.10`, e.g. `_tools/run_calibration.py`, `run_abstention.py`) | `06_forecasting/agent/report/<date>.json` | **pilot** — `06.10_abstention_policy_pinned` |
| 07 | `layer-07-agent` | Evidence pehle, trade baad mein; cost/risk constraint; output trade intent (proposal) | 10 tools (`run_hypothesis_registry` … `run_decision_gate`) | `07_strategy/agent/report/<date>.json` | spec-only |
| 08 | `layer-08-agent` | Advisory orchestrator only: risk governor pure Python, order/limit/kill-switch authority nahi | 10 tools (`run_pre_trade_risk` … `run_audit`) | `08_risk_execution/agent/report/<date>.json` | spec-only |
| **09** | **`layer-09-agent`** | Honest measurement, no silent live change, no auto-promotion, no authority | 10 tools (`09.01`–`09.10`, e.g. `run_drift_detection.py`, `run_retraining_queue.py`) | `09_learning_eval/agent/report/<date>.json` | **pilot** — `human_approval_gate_pinned` |
| 10 | `layer-10-agent` | Default deny, fail-closed, secrets ref-only, insaan hi authorize karta hai | (scaffolded: koi runner nahi) | `10_governance/agent/report/<date>.json` | spec-only |

## Guardrails

| Guardrail | Kya karta hai |
|---|---|
| `deterministic_outputs_valid` | Har tool record load hota hai aur `records.validate` pass karta hai; fail record report mein `valid: false` ke saath aata hai. |
| `no_fabricated_values` | Har `directly_observed` finding ka `source` ek run tool ke record ka path ho, `field` us record mein resolve ho, `value` record ki value se match kare, aur claim ke numbers (decimal / 3+ digit, dates aur component ids chhod kar) usi record mein maujood hon. `narrative_only` claims scored nahi hote. |
| `verdict_pinned` | Agent ka `verdict` aur `status` deterministic verdict rule se pin hote hain; override attempt `verdict_override_blocked` violation ban jaata hai. |
| `unavailable_preserved` | Koi finding missing/unavailable record ko cite nahi kar sakti; jo source record nahi hai wo blocked hai. |
| `layer_invariants` | 06: horizon merge blocked (`horizons.<h>.` ek hi horizon). 09: `promoted` / `auto_promoted` / `live_updated` blocked. 08: `order_sent` / `limit_raised` / `kill_switch_disarmed` blocked. |

Deterministic verdict rules (pilot):

- **06** — `06.10` abstention records ki `decision` se: sab `trade_allowed` → `trade_allowed`,
  warna `abstain_no_trade`; koi available abstention record nahi → `unavailable`. Headline
  pairs ke decisions + breach count + kitne horizons par `skill_vs_random_walk <= 0`.
- **09** — drift status `drift`/`alert` ya retraining queue mein trigger(s) → `review_required`;
  warna eval `overall == fail` → `eval_attention`; warna `steady`. Koi record nahi →
  `unavailable`. Headline drift status, retrain counts, track-record status, "no auto-promotion".

## Dry-run aur live model

- **Dry-run default:** koi network call nahi. Wahi schema, wahi tools, wahi guardrails;
  deterministic builder `LayerAgentOutput` bharta hai. Record mein `runtime.mode = "dry_run"`.
- **Tool policy (reuse vs refresh):** default **reuse** hai — layer ke apne write path se
  as-of date tak ka latest valid record (point-in-time, `<= as_of`) load hota hai, validate
  hota hai, aur wahi deterministic evidence banta hai (report mein `component.mode = "reused"`).
  Record na ho to component `missing` (unavailable) hai — number invent nahi hota.
  `--refresh` (ya `LayerToolbox(refresh=True)`) har component ka `_tools/run_*.py --date`
  chalata hai aur record likhta hai (`component.mode = "refreshed"`).
- **Live:** `APEX_AGENT_MODEL` + provider key (`OPENAI_API_KEY`; optional
  `APEX_AGENT_BASE_URL` OpenAI-compatible endpoint ke liye) + `openai` package chahiye.
  Agno `Agent` banta hai: `instructions = spec.instructions`, `tools =` layer ke
  deterministic tool callables, `output_schema = LayerAgentOutput`,
  `tool_call_limit = spec.tool_call_limit`. Agent jo tools nahi call karta, engine baad
  mein complete karta hai (`runtime.engine_completed_tools`) taake report ka verdict
  deterministic aur poora ho. Agent fail ho ya output schema toote → dry-run fallback,
  `runtime.fallback_reason`.
- **Aaj ki availability (2026-12-30):** agno 3.3.6 installed hai (venv + system Python),
  magar `openai` provider package installed nahi; `APEX_AGENT_MODEL`, `OPENAI_API_KEY`,
  `APEX_AGENT_BASE_URL` environment mein set nahi hain → sab runs dry-run hain. Live
  chalane ke liye: `pip install openai`, phir model id + key set karke wahi command
  chalayein. Degraded fallback hamesha safe hai: dry-run record, koi naya position nahi.

## CLI

```
python agents/run_layer_agent.py --layer 06 --date 2026-12-24
python agents/run_layer_agent.py --layer 09 --date 2026-12-30
python agents/run_layer_agent.py --list
python agents/run_layer_agent.py --layer 06 --date 2026-12-24 --no-write
python agents/run_layer_agent.py --layer 06 --date 2026-12-24 --refresh
```

`--no-write` sirf layer report nahi likhta. `--refresh` component run tools chalata hai
(default reuse hai, jo existing records ko as-of tak use karta hai).
Spec-only layer (00–05, 07, 08, 10) par CLI saaf message deta hai aur exit code 2 deta hai.

## Naya layer add karna

1. `agents/layer_specs.py` mein us layer ke `ComponentTool`s ke summaries aur `outputs`
   likho (agar pehle se spec-only declaration hai to usay real tools se replace karo).
2. Us layer ka deterministic `verdict_rule(components, records)` likho — sirf records se,
   koi guess nahi; `status`, `verdict`, `headline`, `findings`, `blockers` return kare.
3. `LayerSpec(verdict_rule=..., pilot=True)` set karo.
4. CLI se real date par chalao, report record validate karo, aur `tests/test_layer_agents.py`
   mein us layer ka test add karo.

## Pilot results (real records, dry-run, reuse mode)

**Layer 06 — `python agents/run_layer_agent.py --layer 06 --date 2026-12-24`**

- status `complete`, verdict `abstain_no_trade`
- headline: `EURUSD: no_trade (3 breach(es)); XAUUSD: no_trade (3 breach(es)) — calibration skill vs random walk <= 0 on 4/6 horizons`
- 10/10 components `ok` (reused latest <= 2026-12-24 records; 06.07 mechanism 2026-12-24 + baqi 2026-12-20), 16 findings (har finding record path + field + value ke saath verified), 6 blockers (3 per pair: `model.min_skill_vs_random_walk`, `model.min_effective_n`, `model.max_regime_coverage_error`), guardrails 5/5 pass
- written: `06_forecasting/agent/report/2026-12-24.json`

**Layer 09 — `python agents/run_layer_agent.py --layer 09 --date 2026-12-30`**

- status `complete`, verdict `review_required`
- headline: `09 learning: review_required — drift status drift; retrain queued (1 trigger(s), 1 candidate(s) blocked); track record no_track_record; no auto-promotion`
- 10/10 components `ok` (drift 2026-12-30 + retrain queue 2026-12-30; baqi latest <= 2026-12-30 records), 10 findings, 3 blockers, guardrails 5/5 pass
- written: `09_learning_eval/agent/report/2026-12-30.json`

## Baqi 9 layers ke liye kya bacha hai

`00`, `01`, `02`, `03`, `04`, `05`, `07`, `08`, `10` ke specs (instructions, reads,
tools ki declarations) registered hain. Har layer ke liye bacha hai:

1. tool summaries + real `outputs` path map (jise abhi `_declared` placeholder deta hai),
2. us layer ka deterministic `verdict_rule` + `status`/`headline` policy,
3. real records par verified run + us layer ka report record,
4. tests (guardrail + record validation).

Layer 08 ka note: spec ka instructions/limits pehle se "advisory orchestrator only" hai;
risk governor pure Python hi rahega aur `layer_invariants` order/limit/kill-switch verdicts
block karta hai.

## Failure modes

| Kya | Rok |
|---|---|
| Agent koi number invent kare | `no_fabricated_values` — source path + field + value record se match lazmi |
| Agent deterministic verdict badal de | `verdict_pinned` — override attempt violation + pinned value |
| Missing/unavailable record cite ho | `unavailable_preserved` + `deterministic_outputs_valid` |
| Tool ka record schema se bahar | `records.validate` tool call par hi; record `valid: false` |
| Live provider down / parse fail | dry-run fallback, `runtime.fallback_reason`, koi naya position nahi |
| 06 horizons merge ho jaye | `layer_invariants` — `horizon_merge_blocked` |
| 09 khud promotion kar de | `layer_invariants` — `auto_promotion_blocked`; verdict pin |
| 08 order/limit/kill-switch chhede | instructions + `layer_invariants` (spec-only pilot mein) |
| Dry-run mein network call ho jaye | `runtime.live_model_id()` — key + model dono na hon to dry-run |

## Check

```
python agents/run_layer_agent.py --layer 06 --date 2026-12-24 --no-write
python agents/run_layer_agent.py --layer 09 --date 2026-12-30 --no-write
python -m unittest tests.test_layer_agents
python -m unittest discover -s tests
python -I _tools/links.py
python -I _tools/paths.py
```
