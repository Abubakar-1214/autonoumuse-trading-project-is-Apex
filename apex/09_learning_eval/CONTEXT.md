---
title: 09 — Learning, Research, Simulation aur Evaluation
layer: 09
status: scaffolded
updated: 2026-12-29
---

# 09 — Learning, Research, Simulation aur Evaluation

## Is layer ka kaam

Layers 00–08 system ko **chalate** hain — data se trade intent, risk check, order aur
trade lifecycle tak. Yeh layer poochhti hai: **"hum behtar kaise hote hain, aur kya hum
sach mein behtar ho rahe hain?"** — memory, experiments, evaluation, backtest replay,
drift, decay, retraining, track record, cost/mistake ledger, aur research queue.

Paanch cheezein is layer mein lazmi hain, warna baqi sab bekar hai:

1. **Live behaviour kabhi silently nahi badalta.** Koi model, strategy ya threshold khud
   se update nahi hota. Learning sirf **proposal + evidence** deti hai; promotion sirf
   shadow evidence (`shadow.champion_delta > threshold`) **aur** insaan ke approve par
   hoti hai. (research: `../../docs/agno-layer-research.md` §Layer 09 — "Continual
   learning gate: koi model swap silently nahi ... human approve → tabhi promote")
2. **Jo hua woh wahi yaad rehta hai.** Pre-trade snapshot immutable hai; outcome dekh kar
   rationale rewrite nahi hota. Post-trade review alag record hai. (research:
   `../../notion_research/layer09.md` §1)
3. **Honest measurement.** Jahan data nahi hai wahan jawab `unavailable` /
   `insufficient_history` hai, number invent nahi hota. Aaj 0 validated strategies,
   0 fills, 0 trades, 0 live track record, sirf 1500 daily bars — is layer ka aaj ka
   sach yahi likha jayega.
4. **Point-in-time aur no look-ahead.** Har backtest / evaluation as-of data par chalti
   hai; sealed holdout par tuning nahi hoti; look-ahead audit tests lazmi hain.
5. **Layer 09 ka koi authority nahi.** Yeh layer order nahi bhejti, risk limit nahi
   badalti, strategy library/validation ka verdict khud nahi likhti, kill switch ya mode
   gate touch nahi karti. Woh Layer 07 aur 08 ke gates hain — Layer 09 unhe evidence aur
   proposals deti hai. Scoring pure Python deterministic hai; LLM judge sirf advisory.

## Is group ki components

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_experiment_registry/` | Experiment registry aur research memory — immutable experiment + episode records, reproducibility | `implemented` |
| 02 | `02_evaluation_harness/` | EvalSuite — accuracy/calibration, explanation fidelity, reliability, performance evals | `implemented` — 22-case suite (12 pass, 3 fail, 7 unavailable today), judge advisory only, 32 tests |
| 03 | `03_backtest_replay/` | Walk-forward aur simulation backtest replay — as-of data, realistic fills/costs, event log | `implemented` — library replay `no_strategies` (0 specs), hypothesis replay 18/18 parity with 07.02, 42 tests |
| 04 | `04_drift_detection/` | Concept drift detection — feature distributions, residuals, calibration, regime, execution metrics | `implemented` — 6 detectors (PSI/KS bar-feature distribution, calibration, regime, cross-asset correlation, execution excess, residual); 2026-12-30: distribution_shift breach EURUSD 0.2836 → `watch` (`notify`), XAUUSD 0.9766 → `drift` (`alert`, `review_retraining`); calibration/regime/relationship/error `insufficient_history`, execution `unavailable`; 2 advisory alerts; 71 tests |
| 05 | `05_decay_monitor/` | Model / strategy decay monitoring — rolling skill, calibration aur drawdown vs baseline | `implemented` — 0 strategies → `no_strategies` (0 monitors, 0 handoff); 2 consecutive short windows (20 obs) below baseline or calibration error > 0.05 → `decaying` with advisory pointer to `06_retraining_queue`; sources: 33 validation records over 1 date, 2 calibration records over 1 date, 0 trades/fills, track record `no_track_record`; 36 tests |
| 06 | `06_retraining_queue/` | Retraining queue aur continual learning gate — candidate, shadow, human approval, rollback | `implemented` — 2026-12-29 → `queue_empty` (0 triggers, 0 candidates, 0 promotions); 2026-12-30: XAUUSD drift `alert` (`review_retraining`) → 1 trigger, 1 candidate `blocked` (`champion_unavailable`, delta null, shadow not ok), 0 promotions; human approval hard gate + Layer 10 registry boundary; 58 tests |
| 07 | `07_track_record/` | Paper / live track record — fills, trades, equity, per-strategy performance | `implemented` — 0 fills / 0 trades → `no_track_record`, `realized_pnl: null`; equity 1 point (5,826,362.00 USD, drawdown null); live 0; per-strategy metrics only at ≥ 30 closed trades; 50 tests |
| 08 | `08_cost_mistake_ledger/` | Cost aur mistake ledger — realized cost vs model, ghaltiyan, attribution | `implemented` — 0 fills / 0 trades → `no_fills`, 0 cost entries, 0 mistake entries, attribution `available: false` (`reconciliation_error_bps: null`); 34 tests |
| 09 | `09_knowledge_base/` | Knowledge base aur research graph — evidence-graded claims, contradictions, retrieval | `implemented` — 13 claims (8 observed facts, 5 literature hypotheses, 0 validated), 13 entities, 0 open contradictions, 45 tests |
| 10 | `10_research_question_queue/` | Research question queue aur active learning — value-of-information se next experiment | `implemented` — 31 open questions today (10 thin, 10 unavailable, 5 blocked, 4 calibration gap, 2 uncertainty), 0 answered, 0 dropped; 2026-12-19 → `queue_empty`; 66 tests |

## Data reality — kya maujood hai, kya nahi

| Cheez | Halat |
|---|---|
| Daily bars | **Maujood** — EURUSD 1500 bars (2022-03-02 → 2026-12-18), XAUUSD 1500 bars (2022-02-22 → 2026-12-18), `tests/fixtures/mt5_eurusd_d1_long.json`, `tests/fixtures/mt5_xauusd_d1.json` |
| Hypothesis registry (07.01) | **Maujood** — 33 hypotheses (26 proposed, 2 rejected, 5 blocked, 0 validated) |
| Validation results (07.02) | **Maujood** — 33 records: 0 validated, 8 rejected, 10 thin, 15 unavailable; corrected p 1.0 |
| Strategy library (07.04) | **Khali** — 0 specs, `library_state: empty` |
| Forecast calibration (06.09) | **Maujood** — EURUSD / XAUUSD, as_of 2026-12-20, 1500 obs; skill vs random walk ≤ 0 |
| Cost model (07.06) | **Maujood** — EURUSD / XAUUSD round-trip bps + min edge |
| Trade intent (07.10) | **Maujood** — EURUSD / XAUUSD 2026-12-24: `no_trade`, `intents: []` |
| Fills (08.05) / trades (08.06) | **Nahi** — 0 fills, 0 trades, 0 orders; pehla order hi nahi bana |
| Account snapshot (08.07) | **Maujood** — `recon/account/2026-12-29.json` (trial account, equity 5,826,362.00 USD); recon `no_book` |
| Mode gate (08.09) / kill switch (08.08) | **Maujood** — mode `paper`, `live_allowed: false`; kill switch `clear` |
| Audit ledger (08.10) | **Maujood** — `audit/2026-12.jsonl`, 3 events (2 `intent_seen` + 1 `mode_change`) |
| Live track record | **Nahi** — 0 live trades, 0 closed trades, 0 realized P&L |
| Model versions / model registry | **Nahi** — Layer 10 (planned) ka kaam; koi trained model artifact nahi |
| Research notes | **Maujood** — `../../notion_research/layer09.md` (aur layer00–layer10 notes, indicator catalogue, synthesis), `../../docs/agno-layer-research.md`, `../../docs/notion-research-map.md` |
| Intraday / tick data | **Nahi** — sirf daily bars; microstructure replay possible nahi |
| Events (01.09) | **Sparse** — ek file `2026-12-10.jsonl` (2 events) |

Jahan data nahi hai wahan verdict `unavailable` / `insufficient_history` /
`no_track_record` hai. Aaj is layer ka expected jawab: **koi validated strategy nahi,
koi live track record nahi** — aur wahi sach record hota hai.

## Implementation order

`01` → `03` → `02` → `09` → `10` → `07` → `08` → `04` → `05` → `06`

Wajah: `01` experiment registry sab se pehle — immutable memory jise baqi nau components
reference karte hain (aaj hi 07.02 ke 33 validation records yun hi record ho jate hain).
`03` backtest replay doosra kyunki 1500 daily bars aur 07.02 ka walk-forward protocol
maujood hain — reproducible replay aaj chal sakta hai. `02` eval harness teesra — existing
07.10 decisions, 07.02 verdicts aur 06.09 calibration par eval suite chal sakti hai.
`09` knowledge base phir (research notes + validation facts se evidence-graded claims),
`10` research question queue uska consumer (thin/unavailable verdicts se backlog).
`07` track record aur `08` cost/mistake ledger Layer 08 ke fills/trades par khare hain jo
aaj 0 hain — pipeline ban jati hai, output `no_track_record` / `no_fills` aata hai.
`04` drift aur `05` decay ko history chahiye jo abhi nahi (ek calibration snapshot, koi
live fills) — is liye baad mein. `06` retraining queue sab ka consumer — drift, decay,
evals, shadow comparison, aur Layer 10 ka model registry + insaan ka approval gate.

## Reads (poore layer ki taraf se)

| Upstream | Kya | Path |
|---|---|---|
| 07.01 | Hypothesis registry | `../07_strategy/01_hypothesis_registry/registry/index.json` |
| 07.02 | Validation results + walk-forward protocol | `../07_strategy/02_research_protocol/validation/` |
| 07.04 | Strategy library + index | `../07_strategy/04_strategy_library/library/index.json` |
| 07.06 | Cost model | `../07_strategy/06_cost_model/cost/<instrument>/<date>.json` |
| 07.10 | Trade intent decisions | `../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` |
| 06.09 | Forecast / calibration | `../06_forecasting/09_calibration/forecast/<pair>/<date>.json` |
| 06.02 | Market regime | `../06_forecasting/02_market_regime/regime/<pair>/<date>.json` |
| 08.05 | Fills + execution quality | `../08_risk_execution/05_fill_tracking/fills/<date>.jsonl` |
| 08.06 | Trade lifecycle / trade records | `../08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json` |
| 08.07 | Reconciliation + account snapshot | `../08_risk_execution/07_position_reconciliation/recon/<date>.json` |
| 08.09 | Mode state | `../08_risk_execution/09_mode_gate/state/mode.json` |
| 08.10 | Audit ledger | `../08_risk_execution/10_audit/audit/2026-12.jsonl` |
| 01.05 | Point-in-time vintages | `../01_integrity/05_point_in_time/vintages/<dataset>.json` |
| 01.07 | Instrument intel / broker config | `../01_integrity/07_instrument_intel/instruments/registry.json` |
| 02.05 | Spread state | `../02_microstructure/05_spread_state/spread/<instrument>/<date>.json` |
| 02.08 | Impact curve | `../02_microstructure/08_market_impact/curves/<instrument>.json` |
| bars | Daily bars (fixtures) | `../tests/fixtures/mt5_eurusd_d1_long.json`, `../tests/fixtures/mt5_xauusd_d1.json` |
| research | Research notes / docs | `../../docs/agno-layer-research.md`, `../../docs/notion-research-map.md`, `../../notion_research/` |

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Experiment record + episode memory | `01_experiment_registry/experiments/<experiment_id>.json`, `01_experiment_registry/episodes/<episode_id>.json` |
| Eval suite + eval run | `02_evaluation_harness/suites/<suite_id>.json`, `02_evaluation_harness/evals/<date>.json` |
| Backtest replay + event log | `03_backtest_replay/replays/<replay_id>.json`, `03_backtest_replay/replays/<replay_id>/events.jsonl` |
| Drift report + alerts | `04_drift_detection/drift/<date>.json`, `04_drift_detection/alerts/<date>.jsonl` |
| Decay report | `05_decay_monitor/decay/<date>.json` |
| Retraining queue + candidate + promotion | `06_retraining_queue/queue/<date>.json`, `06_retraining_queue/candidates/<candidate_id>.json`, `06_retraining_queue/promotions/<promotion_id>.json` |
| Track record | `07_track_record/track_record/<date>.json`, `07_track_record/strategies/<strategy_id>.<mode>.json`, `07_track_record/index.json` |
| Cost / mistake ledger + attribution | `08_cost_mistake_ledger/ledger/<yyyy-mm>.jsonl`, `08_cost_mistake_ledger/mistakes/<yyyy-mm>.jsonl`, `08_cost_mistake_ledger/attribution/<date>.json` |
| Knowledge claims + entities | `09_knowledge_base/claims/<claim_id>.json`, `09_knowledge_base/entities/<entity_id>.json` |
| Research questions + resolutions + queue | `10_research_question_queue/questions/<question_id>.json`, `10_research_question_queue/questions/resolutions/<question_id>.json`, `10_research_question_queue/queue/<date>.json` |

Har record `_shared/records.py` ke envelope se guzrega —
[record-envelope](../_shared/contracts/record-envelope.md).
Schema ids (proposed, implementation par `_shared/records.py` mein register honge):
`apex.experiment.record/v1`, `apex.memory.episode/v1`, `apex.eval.run/v1`,
`apex.backtest.replay/v1`, `apex.drift.report/v1`, `apex.decay.report/v1`,
`apex.retrain.candidate/v1`, `apex.trackrecord.day/v1`, `apex.trackrecord.strategy/v1`,
`apex.trackrecord.index/v1`, `apex.cost.ledger/v1`,
`apex.mistake.log/v1`, `apex.knowledge.claim/v1`, `apex.research.question/v1`
(har component apne CONTEXT mein poora set rakhta hai).

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| Live model silently mutate ho jaye | Koi auto-promote nahi; `06` ka promotion gate: shadow delta + insaan ka approve; rollback pointer |
| Outcome dekh kar purana rationale badla jaye | Pre-trade snapshot immutable; post-trade review alag record (`01`) |
| Look-ahead / leakage backtest mein | As-of data + `03` ke look-ahead audit tests + sealed holdout |
| Test set par baar baar tuning (overfitting) | Fold/holdout rules `07.02` se inherit; multiple-testing correction; experiment registry har try yaad rakhta hai |
| Missing data ko "stable" / "theek hai" samajhna | Fail-closed: `unavailable` / `insufficient_history` / `no_track_record`; number invent nahi |
| Paper aur live track record mix ho jaye | `mode` har record par; `07` mode ke hisab se alag counts |
| Cost chhupana ya model se compare na karna | `08` realized vs model cost variance; missing fee `null`, zero nahi |
| LLM judge ko authoritative gate bana dena | Judge sirf advisory, rubric versioned; deterministic evals authoritative (`02`) |
| Unsupported claim fact ban jaye | `09` evidence grade + source links + contradiction tracking |
| Learning layer khud strategy/limit badal de | Layer 09 koi gate/authority nahi rakhti; proposals Layer 07/08/10 ke owners ke paas jate hain |
| Drift par jaldi ya jhoothi alert | Multiple detectors + escalation thresholds (`04`); history na ho to alert nahi, `insufficient_history` |

## Check

```
python -I _tools/links.py
python -I _tools/paths.py
python -m unittest discover -s tests
```

Scaffold check: 10 contracts `scaffolded`, implementation order likhi hui, koi record ya
code abhi nahi. Implementation ke baad har component apna run command + unit tests rakhega.

## Status

`scaffolded` — 10 contracts likhe hue hain, implementation order upar likhi hai. Koi
code, test, record ya `_shared/records.py` schema registration abhi nahi.
