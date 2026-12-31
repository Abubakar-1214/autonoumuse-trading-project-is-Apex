# APEX — Autonomous Trading AI

Ek autonomous Forex / metals / futures trading system. 10 layers, har layer apna workspace.

## Kahan kya hai

| Folder | Kaam |
|---|---|
| `00_acquisition/` | **Layer 00** — Data Acquisition & Connectivity (DAC). Data lana. |
| `01_integrity/` | **Layer 01** — Data, Sensing & Evidence Integrity. Data par bharosa karna. |
| `02_microstructure/` | **Layer 02** — Market Structure & Participant Behaviour. Is data ka market mein matlab kya hai. |
| `03_macro/` | **Layer 03** — Macro, Policy aur Fundamental Economics. Economy ke andar kya ho raha hai. |
| `04_rates/` | **Layer 04** — Rates, Curve aur Market Pricing. Market ne us raaste ke liye kya qeemat lagayi hai. |
| `05_positioning/` | **Layer 05** — Positioning, Flows, Calendar aur Narrative. Log kya hold kar rahe hain. |
| `06_forecasting/` | **Layer 06** — Market State, Regime aur Forecasting. Samajh aur probability. |
| `07_strategy/` | **Layer 07** — Strategy Research aur Portfolio Construction. Kya karna hai, kitna — evidence, cost aur limits ke saath. |
| `08_risk_execution/` | **Layer 08** — Risk, Execution & Trade Lifecycle. Trade intent ko pre-trade risk check, order, HITL confirmation, fills, lifecycle aur reconciliation mein le jana. Pure Python, zero LLM. Abhi `implemented` (10/10). |
| `09_learning_eval/` | **Layer 09** — Learning, Research, Simulation & Evaluation. Tajrube yaad rakhna aur sach par naapna: experiment registry, eval suite, backtest replay, drift, decay, retraining proposal, track record, cost/mistake ledger, knowledge base, research queue. Live behaviour silently nahi badalti. Abhi `scaffolded`. |
| `10_governance/` | **Layer 10** — Reliability, Security & Governance. Kaun authorize karta hai, kis permission se, aur kis record par: model/strategy registry aur lineage, access control aur roles, secrets governance, policy/compliance checks, incident aur postmortem log, observability/tracing, backup aur disaster recovery, change management, security monitoring, governance board sign-offs. Default-deny, insaan hi sign karta hai. Abhi `scaffolded`. |
| `agents/` | **Agno agent layer** — orchestration aur judgment (Workflow backbone + typed Agents) layers ke upar; har layer (00–10) ka apna Layer Agent. Architecture: `agents/ARCHITECTURE.md`. Earlier pilot design: `agents/DESIGN.md`. Deterministic layers iske liye nahi badalti; Layer 08 mein zero LLM. |
| `_shared/contracts/` | Schemas jo sab layers use karti hain (event envelope, connector lifecycle, quality verdict, as-of record, record envelope) |
| `_shared/records.py` | Record envelope — har output apna schema batata hai, likhne se pehle validate hota hai |
| `_shared/policies/` | Rules: licensing, security, retention |
| `INTERFACES.md` | Layer-to-layer I/O contract — har layer kya leti hai, kise deti hai, aur blocked/unread gaps |
| `_templates/` | Blank CONTEXT.md — naya component copy se banta hai |
| `_tools/` | Scripts: `run_pipeline.py` (poora din, ek command), `mt5_probe.py`, `mt5_dump_fixture.py`, `links.py`, `paths.py`, `run_fred.py`, `run_quality.py`, `run_align.py`, `run_asof.py`, `run_lineage.py`, `run_intel.py`, `run_calendar.py`, `run_entitlement.py`, `run_events.py`, `run_recon.py`, `run_spread.py`, `run_anomaly.py`, `run_flow.py`, `run_adverse.py`, `run_impact.py`, `run_inventory.py`, `run_topology.py`, `run_discovery.py`, `run_positioning.py`, `run_resilience.py`, `run_macro.py`, `run_fred_capture.py`, `run_external.py`, `run_valuation.py`, `run_fiscal.py`, `run_tot.py`, `run_reaction.py`, `run_comms.py`, `run_curve.py`, `run_risk.py`, `run_cross_asset.py`, `run_vol.py`, `run_funding.py`, `run_carry.py`, `capture_swaps.py`, `run_positioning_state.py`, `run_seasonality.py`, `run_spillover.py`, `run_crowding.py`, `run_rebalance.py`, `run_narrative.py`, `run_flow_proxy.py`, `run_fixing.py`, `run_hedging.py`, `run_timeframe.py`, `run_regime.py`, `run_trend.py`, `run_changepoint.py`, `run_carry_premium.py`, `run_calibration.py`, `run_strength.py`, `run_mechanism.py`, `run_scenarios.py`, `run_abstention.py`, `run_hypothesis_registry.py`, `run_validation.py`, `run_cost.py`, `parsers.py`, `sources.py` |
| `tests/` | Stdlib unittest — `python -m unittest discover -s tests` (1659 tests) |
| `_archive/` | Purani cheezein. Delete nahi, yahan rakho. |

## Task ke hisaab se kahan jana hai

| Kaam | Jao |
|---|---|
| Naya data source add karna | `00_acquisition/01_source_registry/CONTEXT.md` |
| Gold / FX ka live price (MT5) | `00_acquisition/01_source_registry/sources/mt5.md` |
| Broker symbol ya contract size | `01_integrity/07_instrument_intel/instruments/brokers/<broker>.json` |
| Source approve karne ka record | `00_acquisition/01_source_registry/decisions/` |
| Naya connector likhna | `00_acquisition/02_connector_framework/CONTEXT.md` |
| Polling / backfill | `00_acquisition/03_api_polling/` ya `08_batch_backfill/` |
| Live stream | `00_acquisition/07_streaming_ingestion/` |
| Raw payload kahan girta hai | `00_acquisition/04_raw_landing/` |
| Event ka shape | `_shared/contracts/event-envelope.md` |
| Licence / permission ka sawal | `_shared/policies/data-rights.md` |
| Data sahi hai ya nahi — quality check | `01_integrity/02_quality_validation/CONTEXT.md` |
| Timestamp / timezone / clock drift | `01_integrity/03_time_alignment/CONTEXT.md` |
| "Us waqt kya pata tha" (backtest sahi ho) | `01_integrity/05_point_in_time/CONTEXT.md` |
| Pip value / contract size / pair reverse | `01_integrity/07_instrument_intel/CONTEXT.md` |
| Market khula hai ya chhutti hai | `01_integrity/08_trading_calendar/CONTEXT.md` |
| Trade ka asli cost (spread) | `02_microstructure/05_spread_state/CONTEXT.md` |
| Market structure / participant behaviour | `02_microstructure/CONTEXT.md` |
| Macro state (inflation / labour / growth) | `03_macro/01_macro_state/CONTEXT.md` |
| Macro layer ka poora scope | `03_macro/CONTEXT.md` |
| Curve slope aur real vs breakeven | `04_rates/01_yield_curve/CONTEXT.md` |
| Risk appetite aur safe-haven ranking | `04_rates/09_risk_appetite/CONTEXT.md` |
| Cross-asset beta aur correlation stability | `04_rates/07_cross_asset/CONTEXT.md` |
| Realized vol aur jump risk | `04_rates/06_volatility/CONTEXT.md` |
| Dollar cycle aur funding spread | `04_rates/08_dollar_funding/CONTEXT.md` |
| Swap carry aur roll cost | `04_rates/03_fx_forward/CONTEXT.md` |
| COT positioning aur crowding | `05_positioning/01_public_positioning/CONTEXT.md` |
| Seasonality (tested, not mined) | `05_positioning/06_seasonality/CONTEXT.md` |
| Contagion aur spillover table | `05_positioning/09_contagion_spillover/CONTEXT.md` |
| Crowding score aur vulnerability | `05_positioning/10_crowding/CONTEXT.md` |
| Month-end rebalancing pressure | `05_positioning/05_month_end_rebalance/CONTEXT.md` |
| Narrative topics aur novelty | `05_positioning/07_narrative_topics/CONTEXT.md` |
| Institutional flow proxy (USD notional) | `05_positioning/02_institutional_flow/CONTEXT.md` |
| Fix window risk profile | `05_positioning/04_fixing_window/CONTEXT.md` |
| Corporate hedging windows (stale BoP) | `05_positioning/03_corporate_hedging/CONTEXT.md` |
| Horizon-specific market state | `06_forecasting/01_multi_timeframe/CONTEXT.md` |
| Regime (trend/range × vol) aur transitions | `06_forecasting/02_market_regime/CONTEXT.md` |
| Layer 06 ka poora scope | `06_forecasting/CONTEXT.md` |
| Layer 07 ka poora scope | `07_strategy/CONTEXT.md` |
| Strategy hypothesis registry | `07_strategy/01_hypothesis_registry/CONTEXT.md` |
| Strategy validation (walk-forward, multiple testing) | `07_strategy/02_research_protocol/CONTEXT.md` |
| Signal fusion aur redundancy | `07_strategy/03_signal_fusion/CONTEXT.md` |
| Strategy library / specs | `07_strategy/04_strategy_library/CONTEXT.md` |
| Regime / horizon routing | `07_strategy/05_regime_routing/CONTEXT.md` |
| Transaction cost model | `07_strategy/06_cost_model/CONTEXT.md` |
| Position sizing | `07_strategy/07_position_sizing/CONTEXT.md` |
| Portfolio construction | `07_strategy/08_portfolio_construction/CONTEXT.md` |
| Risk limits aur constraint gate | `07_strategy/09_risk_limits/CONTEXT.md` |
| Trade intent / decision gate (forecast + abstention) | `07_strategy/10_decision_gate/CONTEXT.md` |
| Layer 08 ka poora scope | `08_risk_execution/CONTEXT.md` |
| Pre-trade risk check (risk governor) | `08_risk_execution/01_pre_trade_risk/CONTEXT.md` |
| Stress / margin / liquidation | `08_risk_execution/02_stress_margin/CONTEXT.md` |
| Order construction (lots, stop price, order_id) | `08_risk_execution/03_order_construction/CONTEXT.md` |
| Order routing / sending aur HITL confirmation | `08_risk_execution/04_order_routing/CONTEXT.md` |
| Fill tracking (deals, slippage) | `08_risk_execution/05_fill_tracking/CONTEXT.md` |
| Trade lifecycle state machine | `08_risk_execution/06_trade_lifecycle/CONTEXT.md` |
| Position reconciliation (broker vs internal) | `08_risk_execution/07_position_reconciliation/CONTEXT.md` |
| Kill switch (manual + automatic trip) | `08_risk_execution/08_kill_switch/CONTEXT.md` |
| Paper / live mode gate aur staged promotion | `08_risk_execution/09_mode_gate/CONTEXT.md` |
| Audit ledger (append-only hash chain) | `08_risk_execution/10_audit/CONTEXT.md` |
| Layer 09 ka poora scope | `09_learning_eval/CONTEXT.md` |
| Experiment registry aur research memory | `09_learning_eval/01_experiment_registry/CONTEXT.md` |
| Evaluation harness (EvalSuite) | `09_learning_eval/02_evaluation_harness/CONTEXT.md` |
| Walk-forward / simulation backtest replay | `09_learning_eval/03_backtest_replay/CONTEXT.md` |
| Concept drift detection | `09_learning_eval/04_drift_detection/CONTEXT.md` |
| Model / strategy decay monitoring | `09_learning_eval/05_decay_monitor/CONTEXT.md` |
| Retraining queue aur continual learning gate | `09_learning_eval/06_retraining_queue/CONTEXT.md` |
| Paper / live track record | `09_learning_eval/07_track_record/CONTEXT.md` |
| Cost aur mistake ledger | `09_learning_eval/08_cost_mistake_ledger/CONTEXT.md` |
| Knowledge base aur research graph | `09_learning_eval/09_knowledge_base/CONTEXT.md` |
| Research question queue aur active learning | `09_learning_eval/10_research_question_queue/CONTEXT.md` |
| Layer 10 ka poora scope | `10_governance/CONTEXT.md` |
| Model / strategy registry aur lineage | `10_governance/01_model_registry/CONTEXT.md` |
| Access control, roles aur permissions | `10_governance/02_access_control/CONTEXT.md` |
| Secrets aur credential governance | `10_governance/03_secrets_governance/CONTEXT.md` |
| Policy, compliance aur control checks | `10_governance/04_policy_compliance/CONTEXT.md` |
| Incident aur postmortem log | `10_governance/05_incident_log/CONTEXT.md` |
| Observability aur tracing | `10_governance/06_observability_tracing/CONTEXT.md` |
| Backup aur disaster recovery | `10_governance/07_backup_dr/CONTEXT.md` |
| Change management | `10_governance/08_change_management/CONTEXT.md` |
| Security monitoring (cyber) | `10_governance/09_security_monitoring/CONTEXT.md` |
| Governance board, sign-off aur autonomy level | `10_governance/10_governance_board/CONTEXT.md` |
| Agent layer / Agno (workflow, agents, guardrails) | `agents/CONTEXT.md` |
| Agent architecture (11 layer agents, orchestration, runtime, build order) | `agents/ARCHITECTURE.md` |
| Agent layer design spec (earlier pilot: roster, LLM vs Python boundary) | `agents/DESIGN.md` |
| Layer 05 ka poora scope | `05_positioning/CONTEXT.md` |
| Layer 04 ka poora scope | `04_rates/CONTEXT.md` |
| Quality verdict ka shape | `_shared/contracts/quality-verdict.md` |
| As-of / vintage ka shape | `_shared/contracts/asof-record.md` |
| Layer output ka shape (schema envelope) | `_shared/contracts/record-envelope.md` |

## Niqat jo kabhi nahi badalte

1. **DAC data ka matlab nahi batati.** Matlab Layer 01 aur aage ka kaam hai.
2. **Credentials kabhi code ya log mein nahi.** Secrets manager se reference hota hai.
3. **Raw payload immutable hai.** Correction = naya version, purana overwrite nahi.
4. **Har connector common lifecycle follow karta hai.** `_shared/contracts/connector-lifecycle.md`
5. **At-least-once delivery.** Idempotency consumer ki zimmedari hai.
6. **Licence pehle, connector baad mein.** Bina licensed source ke connector nahi banta.
7. **Ghalat data chupke se theek nahi hota.** Verdict do — pass, warn, ya quarantine. Correction naya record hai.
8. **Event time aur receive time kabhi merge nahi hote.** Look-ahead bias isi merge se paida hota hai.
9. **Agno agent layer (`agents/`) sirf orchestration aur judgment hai.** Deterministic gate authoritative hai — agent output use override nahi kar sakta; Layer 08 (risk / execution) mein zero LLM.

## Status kahan dikhta hai

Disk par — jo folder bana hua hai woh kaam shuru ho gaya hai. Har component ke `CONTEXT.md` mein `## Status` line hai.

## Baaki layers

Layer 09 (`09_learning_eval`) scaffolded hai — 10 contracts likhe hue, code/records baaki.
Layer 10 (`10_governance`) scaffolded hai — 10 contracts likhe hue, code/records baaki (registry, access, secrets, compliance, incidents, tracing, backup/DR, change, cyber, board).
