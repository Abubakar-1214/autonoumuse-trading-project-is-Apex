---
title: APEX workspace contract
updated: 2026-12-30
---

# APEX workspace contract

## Yeh workspace kya hai

Autonomous Forex / metals / futures trading AI. 10 layers. Har layer ek numbered folder hai.

Abhi **Layers 00–10** bane hue hain. `08_risk_execution` 10/10 implemented hai; `09_learning_eval` aur `10_governance` scaffolded hain (contracts likhe hue, code/records nahi).

## Layers ka farq

| Layer | Kaam | Sawal jiska jawab deta hai |
|---|---|---|
| `00_acquisition/` | Data lana — sources, connectors, raw landing | "Data aaya?" |
| `01_integrity/` | Data par bharosa karna — quality, time, provenance, as-of | "Is data par bharosa kar sakte hain?" |
| `02_microstructure/` | Market structure aur participant behaviour | "Is data ka market mein matlab kya hai?" |
| `03_macro/` | Macro, policy aur fundamental economics | "Economy ke andar kya ho raha hai?" |
| `04_rates/` | Rates, curve aur market pricing | "Market ne us raaste ki kya qeemat lagayi hai?" |
| `05_positioning/` | Positioning, flows, calendar aur narrative | "Log kya hold kar rahe hain?" |
| `06_forecasting/` | Market state, regime aur forecasting | "Aage kya ho sakta hai, kis probability se?" |
| `07_strategy/` | Strategy research aur portfolio construction | "Kya karna chahiye, kitna, aur kya nahi karna?" |
| `08_risk_execution/` | Risk, execution aur trade lifecycle | "Is trade ko bhejna safe hai, bheja gaya, aur kya hua?" |
| `09_learning_eval/` | Learning, research, simulation aur evaluation | "Hum behtar kaise hote hain — aur kya hum sach mein behtar ho rahe hain?" |
| `10_governance/` | Reliability, security aur governance | "Kaun authorize karta hai, kis permission se, aur kis record par?" |

Layer 00 ka output raw bytes hain. Layer 01 ka output **trusted, time-aligned, traceable market context** hai.
Layer 06 ka output calibrated probability hai; Layer 07 uska **strategy research aur trade intent** hai — evidence, cost aur risk limits ke andar.
Layer 08 us intent ko **pre-trade checked, authorised, bheja hua aur tracked order** mein badalti hai — pure Python, zero LLM.
Layer 09 system ke tajrube yaad rakhti hai aur sach par naapti hai — experiment registry, eval suite,
backtest replay, drift, decay, retraining proposal, track record, cost/mistake ledger, knowledge base,
research queue. Yeh live behaviour kabhi silently nahi badalti: promotion sirf shadow evidence aur
insaan ke approve par.
Layer 10 un sab ko govern karti hai — model/strategy registry aur lineage, access control aur
roles, secrets governance, policy aur compliance checks, incident aur postmortem log,
observability/tracing, backup aur disaster recovery, change management, security monitoring
aur governance board sign-offs. Yeh execute nahi karti: default-deny authorization evidence
deti hai, insaan hi sign karta hai, aur live trading aaj `not_ready_for_live` hai
(`registry_empty`, `paper_only`, `no_backups`).

Layer-to-layer I/O contract (har layer kya leti hai, kise deti hai, aur gaps): [INTERFACES.md](INTERFACES.md)

## Data ka raasta

```
source
  ↓
01_source_registry     (yeh source allowed hai? kis licence par?)
  ↓
02_connector_framework (kis protocol se baat karein)
  ↓
03_api_polling  07_streaming_ingestion  08_batch_backfill  09_webhook_gateway
  ↓                (chaaron raw event banate hain)
04_raw_landing         (as-received payload, immutable)   ← Layer 00 khatam
  ↓
02_quality_validation  (pass / warn / quarantine)
  ↓
03_time_alignment      (event time, receive time, clock drift — alag alag)
  ↓
04_provenance_lineage  (kahan se aya, kis licence se, kis transform se)
  ↓
05_point_in_time       (us waqt kya pata tha)
  ↓
06_cross_feed_recon   07_instrument_intel   08_trading_calendar   09_event_news
  ↓
context/<instrument>/<date>.json                                ← Layer 01 khatam
  ↓
downstream layers (02_microstructure, 03_...)
```

Layer 00 ka `06_schema_registry` aur `10_ops_control_plane` upar ke saare steps par lagte hain. Layer 01 ka `10_entitlement_cost` consumption par lagta hai — yeh do alag gates hain.

## Factory vs product

| Factory (kabhi nahi badalta) | Product (har source ke liye naya) |
|---|---|
| `_shared/contracts/` | `00_acquisition/01_source_registry/sources/` |
| `_shared/policies/` | `00_acquisition/04_raw_landing/objects/` |
| `_templates/` | `01_integrity/02_quality_validation/rulesets/` |

## Numbering

Number tarteeb batata hai. `01_` pehle, `10_` aakhir mein.

**Layer 00 implementation order:**

1. Source registry — kaunsa source allowed hai
2. Connector framework — lifecycle aur envelope
3. API polling — pehla working connector (sab se aasan)
4. Raw landing — payload kahan girta hai
5. Event bus — decoupling
6. Schema registry — contract versioning
7. Streaming ingestion — live feeds
8. Batch backfill — historical
9. Webhook gateway — push sources
10. Ops control plane — monitoring, secrets, replay

**Layer 01 implementation order:**

1. Quality validation — verdict, kyunki baaki nau usi par faisla karte hain
2. Time alignment
3. Provenance lineage
4. Point-in-time
5. Cross-feed reconciliation
6. Instrument intelligence
7. Trading calendar
8. Event / news
9. Market data ingestion — aakhir mein, Layer 00 ka framework reuse karta hai
10. Entitlement and cost governance

## Non-negotiables

1. Layer 00 data ka matlab nahi batati — sirf laati aur deliver karti hai.
2. Raw payload immutable hai.
3. Credentials sirf secret reference ke taur par.
4. At-least-once delivery; consumer idempotent hoga.
5. Har connector common lifecycle follow karta hai.
6. Bina licence ke koi connector nahi.
7. Agno / LLM kisi bhi layer ka ingestion engine nahi hai — yeh deterministic infrastructure hai. Agno agent layer (`agents/`) sirf orchestration aur judgment hai: Workflow backbone + typed agents, deterministic gates ke upar; Layer 08 mein zero LLM.
8. Ghalat data chupke se theek nahi hota — verdict do, correction naya record hai.
9. Event time aur receive time kabhi merge nahi hote.
10. Layer 10 default-deny hai: registry record, role grant, compliance sign-off aur verified backup ke bagair deploy/restart/live allowed nahi — aur insaan hi authorize karta hai, LLM/agent kabhi nahi.

## Check

```
python -I _tools/links.py                              # sab links resolve hon
python -I _tools/paths.py                              # table paths resolve hon
python -m unittest discover -s tests                   # 1233 tests
python _tools/run_pipeline.py --date 2026-12-13 --fixture tests/fixtures/fred_dgs10.json
python _tools/mt5_probe.py                             # local MT5 terminal, read-only
python _tools/mt5_dump_fixture.py --symbol XAUUSDm --bars 120 --days 6
python _tools/run_fred.py --series DGS10 --fixture tests/fixtures/fred_dgs10.json
python _tools/run_quality.py --date 2026-12-12
python _tools/run_align.py --date 2026-12-12
python _tools/run_asof.py --date 2026-12-12 --as-of 2026-12-12T23:59:59Z --dataset fred.DGS10
python _tools/run_lineage.py --date 2026-12-12 --trace "point:fred.DGS10@2026-12-11"
python _tools/run_intel.py
python _tools/run_calendar.py --date 2026-03-10 --settle USD --trade-date 2026-12-10
python _tools/run_entitlement.py
python _tools/run_events.py --candidates tests/fixtures/events_sample.json
```
