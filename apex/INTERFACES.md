---
title: APEX — Layer-to-layer I/O contract
updated: 2026-12-30
---

# APEX — Layer-to-layer I/O contract

Yeh file ek jagah batati hai ke har layer **kahan se kya leti hai** aur **kise kya deti hai**.
Ground truth: har layer/component ka `CONTEXT.md` (Reads/Writes), `_shared/records.py` ke schema ids,
aur disk par maujood actual records (2026-12-24 snapshot). Paths apex root se hain.

Status labels component `CONTEXT.md` se hain: `implemented` = code + record maujood,
`scaffolded` = contract hai magar code/record nahi, `planned` = folder hi nahi bana.
Jahan component ka Read `tests/fixtures/...` hai wahan woh **actual input** hai, declared
upstream record nahi — woh gaps section mein likha hai.

## Layer graph

```mermaid
flowchart TD
    L00["00 Acquisition<br/>raw objects · index · registry"]
    L01["01 Integrity<br/>verdicts · timeline · PIT · intel · calendar · events"]
    L02["02 Microstructure<br/>flow · spread · topology · impact · anomaly"]
    L03["03 Macro<br/>macro state · reaction · comms · fiscal · external · valuation"]
    L04["04 Rates<br/>curve · forward · vol · cross-asset · funding · risk"]
    L05["05 Positioning<br/>positioning · flows · crowding · spillover · narrative"]
    L06["06 Forecasting<br/>timeframe · regime · trend · carry · strength · forecast · abstention"]
    L07["07 Strategy<br/>registry · validation · fusion · library · routing · cost · sizing · portfolio · decision"]
    L08["08 Risk, Execution & Trade Lifecycle<br/>scaffolded · pretrade · stress/margin · orders · routing · fills · lifecycle · recon · kill switch · mode · audit"]
    L09["09 Learning, Research, Simulation & Evaluation<br/>scaffolded · experiment · eval · replay · drift · decay · retrain · track record · cost/mistake · knowledge · questions"]
    L10["10 Governance<br/>scaffolded · registry · access · secrets · compliance · incidents · tracing · backup DR · change · cyber · board"]

    L00 -->|"raw objects, index, source registry"| L01
    L00 -.->|"raw objects (direct: bars, FRED/ECB, COT)"| L02
    L00 -.->|"raw objects (direct)"| L03
    L00 -.->|"raw objects (direct) / fixtures"| L04
    L00 -.->|"raw objects (direct) / fixtures"| L05
    L01 -->|"verdicts, timeline, divergence, context, intel, calendar"| L02
    L01 -->|"verdicts, point-in-time vintages"| L03
    L01 -->|"instrument intel, calendar"| L04
    L01 -->|"calendar, events, intel"| L05
    L01 -->|"instrument intel, calendar"| L06
    L01 -->|"instrument intel, calendar, events"| L07
    L02 -->|"spread, impact"| L07
    L02 -->|"spread"| L05
    L03 -->|"macro state"| L04
    L03 -->|"comms, external balance"| L05
    L04 -->|"vol, carry, cross-asset, funding, risk"| L05
    L04 -->|"vol, carry, cross-asset, funding, risk"| L06
    L04 -->|"vol, forward, cross-asset, risk"| L07
    L05 -->|"crowding, spillover, narrative, positioning"| L06
    L05 -->|"seasonal, spillover"| L07
    L06 -->|"forecast, abstention, regime, routing inputs"| L07
    L07 -->|"trade intent (apex.decision.intent/v1), limits, cost"| L08
    L08 -.->|"equity, fills, stops (future)"| L07
    L01 -.->|"broker config, calendar, events"| L08
    L07 -.->|"validation, registry, library, cost, decisions"| L09
    L08 -.->|"fills, trades, account, mode, audit ledger"| L09
    L08 -.->|"audit ledger, mode, kill switch, recon, confirmations"| L10
    L07 -.->|"strategy library, trade decisions"| L10
    L09 -.->|"experiments, evals, drift, retraining candidates/promotions, episodes"| L10
    L10 -.->|"registry allowlist, permissions, sign-off (fail-closed refs)"| L09
    L10 -.->|"compliance / evidence refs (advisory)"| L08
    L09 -.->|"retraining / promotion proposals (future, advisory)"| L07
```

## Layer 00 — Data Acquisition & Connectivity (`00_acquisition/`)

**Status:** in-progress — sirf `03_api_polling` aur `04_raw_landing` ke runtime records disk par hain;
baqi 8 components scaffolded hain.

### Inputs

| Upstream | Kya | Path / contract |
|---|---|---|
| none (pehli layer) | Contracts, policies, source approvals | `_shared/contracts/event-envelope.md`, `_shared/contracts/connector-lifecycle.md`, `_shared/policies/data-rights.md`, `00_acquisition/01_source_registry/sources/` |

### Outputs

| # | Output | Schema | Path (actual on disk) | Downstream consumers |
|---|---|---|---|---|
| 00.01 | Source records, approvals | — (markdown) | `01_source_registry/sources/<source-id>.md` (e.g. `cftc-cot.md`, `mt5.md`) | 01.02, 01.03, 01.04, 01.09, 01.10, 02.01, 02.03, 03.02, 03.09, 05.01, 05.07 |
| 00.03 | Raw responses | event envelope (no `apex.*` schema) | `04_raw_landing/objects/<source-id>/<yyyy>/<mm>/<dd>/<event-id>.json` (actual: `objects/fred/2026/12/11/...json`) | 01.01, 01.02, 01.03, 01.05, 01.06, 02.02, 02.05, 02.06, 03.01–03.05, 03.07–03.10 |
| 00.04 | Object index | one line per object (no `apex.*` schema) | `04_raw_landing/index/<yyyy-mm-dd>.jsonl` (actual: `index/2026-12-12.jsonl`, `2026-12-18.jsonl`) | 01.02, 01.05, `_tools/run_pipeline.py` |
| 00.03 | Watermarks | — | `03_api_polling/state/<source-id>.json` (actual: `state/fred_DGS10.json`, `state/mt5_XAUUSD.json`) | 01.03 (`timezone` source record se, watermark nahi) |
| 00.10 | Entitlements | — | `10_ops_control_plane/entitlements.yaml` | 00.07, 01.10 |
| 00.05 | Topic registry | — | `05_event_bus/topics.yaml` | 00.06 (planned); koi downstream reader nahi |
| 00.10 | Health / audit / dead-letter | — | `10_ops_control_plane/health/<source-id>.json`, `audit/<yyyy-mm>.jsonl`, `dead_letter/` | Ops only — koi downstream reader nahi (health folder disk par nahi) |

### Gaps

- `02_connector_framework`, `05_event_bus`, `06_schema_registry`, `07_streaming_ingestion`,
  `08_batch_backfill`, `09_webhook_gateway`, `10_ops_control_plane` ke runtime outputs disk par nahi
  (sirf `entitlements.yaml` aur `topics.yaml` hain).
- Layers 04, 05, 06 ke zyada components `00_acquisition/04_raw_landing/objects/` ke bajaye
  `tests/fixtures/` padhte hain — Layer 00 ka actual data path downstream use nahi ho raha.

## Layer 01 — Data, Sensing & Evidence Integrity (`01_integrity/`)

**Status:** implemented — 10/10 components.

### Inputs

| Upstream | Kya | Schema / record | Path |
|---|---|---|---|
| 00.04 | Raw objects | event envelope | `00_acquisition/04_raw_landing/objects/<source-id>/...` |
| 00.04 | Object index | JSONL lines | `00_acquisition/04_raw_landing/index/<date>.jsonl` |
| 00.03 | Watermarks | — | `00_acquisition/03_api_polling/state/<source-id>.json` |
| 00.01 | Source records (licence, timezone) | — | `00_acquisition/01_source_registry/sources/<source-id>.md` |
| 00.02 | Connector framework (code) | — | `00_acquisition/02_connector_framework/base.py` (01.01, 01.09) |
| 00.10 | Entitlements | — | `00_acquisition/10_ops_control_plane/entitlements.yaml` (01.10) |
| contracts | Verdict, as-of, event envelope | markdown | `_shared/contracts/quality-verdict.md`, `asof-record.md`, `event-envelope.md` |
| internal | Lineage graph, calendar, verdicts | — | 01.03, 01.04, 01.06, 01.07, 01.08 ke outputs (neeche) |

### Outputs

| # | Output | Schema id | Path (actual on disk) | Downstream consumers |
|---|---|---|---|---|
| 01.02 | Quality verdict lines | quality-verdict contract (no `apex.*` schema) | `02_quality_validation/verdicts/<date>.jsonl` (actual: `2026-12-18.jsonl`); quarantine `quarantine/<source-id>/<event-id>.json` | 01.03, 01.04, 01.06, 02.10, 03.01 |
| 01.03 | Aligned timeline | timeline record (no `apex.*` schema) | `03_time_alignment/timeline/<date>.jsonl` (actual: `2026-12-18.jsonl`); clock `clock/<source-id>.json` | 01.05, 01.06, 02.02, 02.03, 02.04, 02.06, 02.07, 02.09, 02.10, 03.06 (scaffolded) |
| 01.04 | Lineage graph | lineage graph (no `apex.*` schema) | `04_provenance_lineage/graph/<date>.json` (actual; declared `graph/<source-id>.json`) | 01.05 |
| 01.05 | Point-in-time vintages / as-of datasets | vintage records (no `apex.*` schema) | `05_point_in_time/vintages/<dataset>.json` (actual: `fred.DGS10.json`, `mt5.XAUUSD.json`); declared `asof/<dataset>/<date>.json` disk par nahi | 03.01 |
| 01.06 | Divergence report | divergence record (no `apex.*` schema) | `06_cross_feed_recon/divergence/<date>.json` (actual; layer CONTEXT `.jsonl` kehta hai) | 02.07, 02.10 |
| 01.07 | Instrument registry | JSON registry | `07_instrument_intel/instruments/registry.json`, `07_instrument_intel/instruments/brokers/exness.json` (declared `<symbol>.yaml`) | 01.01, 01.02, 01.06, 02.05, 06.04, 07.04, 07.06, 07.07, 07.08 |
| 01.08 | Session calendar / windows / value dates | YAML/JSON | `08_trading_calendar/sessions/<year>.yaml`, `windows/<date>.json`, `valuedates/<date>.jsonl` — **koi file disk par nahi** | 01.01, 01.05, 02.01, 02.05, 02.10, 05.03, 05.04, 05.05, 05.06, 07.04, 07.09 |
| 01.09 | Event objects | event objects JSONL (no `apex.*` schema) | `09_event_news/events/<date>.jsonl` (actual: `2026-12-10.jsonl`); accuracy/dedup logs | 05.07, 05.08 (scaffolded), 05.10 |
| 01.10 | Entitlement ledger / spend | ledger JSONL (no `apex.*` schema) | `10_entitlement_cost/ledger/<yyyy-mm>.jsonl`; `cost/actuals/<yyyy-mm>.json`, `alerts/` | Koi downstream reader nahi — compliance/audit |
| — | **Trusted context (layer output)** | — | `01_integrity/context/<instrument-id>/<date>.json` — **disk par maujood nahi, koi tool/script ise likhta nahi** | 02.01, 02.04, 02.08, 02.09 ise Reads mein maangte hain |

### Gaps

- **Trusted context missing:** layer ka final output (`context/<instrument-id>/<date>.json`) kisi
  component/`_tools` script se generate nahi hota; 02.01/02.04/02.08/02.09 us path ko Reads mein
  declare karte hain magar actual code fixtures/records par chalta hai. Yeh layer boundary ka sab se bara gap hai.
- **Calendar not materialised:** `08_trading_calendar` code (`trading_calendar.py`) maujood hai magar
  `sessions/<year>.yaml` / `windows/` / `valuedates/` ki koi file disk par nahi — 11 consumers use folder ko
  Reads mein likhte hain.
- **Path drift:** lineage `graph/<date>.json` (declared `<source-id>.json`), PIT `vintages/<dataset>.json`
  (declared `asof/<dataset>/<date>.json`), divergence `.json` (declared `.jsonl`), instrument intel
  `registry.json` + `brokers/exness.json` (declared `<symbol>.yaml`).
- Layered records (`verdicts`, `timeline`, `vintages`, `events`, `ledger`) `_shared/records.py` envelope
  use nahi karte — unka koi `apex.*` schema id nahi.

## Layer 02 — Market Structure & Participant Behaviour (`02_microstructure/`)

**Status:** implemented — 10/10.

### Inputs

| Upstream | Kya | Record / schema | Path |
|---|---|---|---|
| 01.02 | Quality verdicts | verdict JSONL | `01_integrity/02_quality_validation/verdicts/<date>.jsonl` (02.10) |
| 01.03 | Aligned timeline / quote updates / fill prices | timeline JSONL | `01_integrity/03_time_alignment/timeline/<date>.jsonl` (02.02, 02.03, 02.04, 02.06, 02.07, 02.09, 02.10) |
| 01.06 | Cross-feed divergence | divergence JSON | `01_integrity/06_cross_feed_recon/divergence/<date>.json` (02.07, 02.10) |
| 01.07 | Instrument specs | registry JSON | `01_integrity/07_instrument_intel/instruments/brokers/exness.json` (02.05) |
| 01.08 | Calendar | YAML (missing on disk) | `01_integrity/08_trading_calendar/` (02.01, 02.05, 02.10) |
| 01 (output) | Trusted context | **missing** | `01_integrity/context/<instrument-id>/<date>.json` (02.01, 02.04, 02.08, 02.09) |
| 00 (raw) | Bars / ticks / order-book snapshots | event envelope | `00_acquisition/04_raw_landing/objects/<source-id>/...` (02.02, 02.05, 02.06 — actual MT5 objects) |
| 02 internal | Flow, spread, liquidity map | `apex.flow.window/v1`, `apex.spread.report/v1`, `apex.topology.map/v1` | 02.04, 02.08, 02.09, 02.10 |

### Outputs

| # | Output | Schema id | Path (actual) | Downstream consumers |
|---|---|---|---|---|
| 02.01 | Participant hypotheses | `apex.participant.hypothesis/v1` | `01_participant_intel/hypotheses/<date>.jsonl` | **Koi nahi** |
| 02.02 | Flow estimates | `apex.flow.window/v1` | `02_order_flow/flow/<instrument>/<date>.jsonl` | 02.01, 02.09 |
| 02.03 | Liquidity map | `apex.topology.map/v1` | `03_liquidity_topology/map/<date>.json` | 02.06 |
| 02.04 | Inventory pressure | `apex.inventory.pressure/v1` | `04_dealer_inventory/pressure/<date>.jsonl` | **Koi nahi** |
| 02.05 | Spread state | `apex.spread.report/v1` | `05_spread_state/spread/<instrument>/<date>.json` (actual; layer table `.jsonl`) | 02.02, 02.04, 02.08, 05.04, 07.06 |
| 02.06 | Depth resilience | `apex.resilience.report/v1` | `06_depth_resilience/resilience/<date>.jsonl` (actual; layer table `depth/<venue>/<date>.json`) | **Koi nahi** |
| 02.07 | Lead-lag map | `apex.discovery.leadlag/v1` | `07_price_discovery/leadlag/<date>.json` | **Koi nahi** |
| 02.08 | Impact curve | `apex.impact.curve/v1` | `08_market_impact/curves/<instrument>.json` | 07.06 |
| 02.09 | Adverse-selection scores | `apex.adverse.score/v1` | `09_adverse_selection/scores/<date>.jsonl` | **Koi nahi** |
| 02.10 | Anomaly alerts + evidence | `apex.anomaly.alert/v1`, `apex.anomaly.evidence/v1` | `10_integrity_anomaly/alerts/<date>.jsonl`, `evidence/<date>/<alert-id>.json` | **Koi nahi** (human review) |

### Gaps

- **6 outputs ka koi downstream consumer nahi:** 02.01, 02.04, 02.06, 02.07, 02.09, 02.10.
- Trusted context input missing (Layer 01 gap); `04_dealer_inventory`, `08_market_impact`, `09_adverse_selection`,
  `01_participant_intel` declared context par chalte hain.
- `07_price_discovery` "blocked" state ka natija hai (doosra intraday venue nahi), `06_depth_resilience`
  order-book depth ke baghair.
- 02.01 ka input `01_source_registry/sources/cftc-cot.md` hai (markdown), actual record nahi.

## Layer 03 — Macro, Policy & Fundamental Economics (`03_macro/`)

**Status:** 7 implemented, 3 scaffolded (`03`, `04`, `06`).

### Inputs

| Upstream | Kya | Record | Path |
|---|---|---|---|
| 00 (raw) | ECB SDMX / FRED raw objects | raw JSON/CSV | `00_acquisition/04_raw_landing/objects/ecb/`, `.../objects/fred/` (03.01, 03.05, 03.07–03.10) |
| 01.02 | Quality verdicts | verdict JSONL | `01_integrity/02_quality_validation/verdicts/<date>.jsonl` (03.01) |
| 01.05 | Point-in-time vintages | vintage JSON | `01_integrity/05_point_in_time/vintages/<dataset>.json` (03.01) |
| 03 internal | Macro state, policy path, comms | `apex.macro.state/v1`, `apex.comms.state/v1` | `03_macro/01_macro_state/state/<currency>/<date>.json` (03.02, 03.10); 03.05 (04.10, 05.07) |
| 03 internal (missing) | Policy path / policy surprise | — | 03.03, 03.04 planned — 03.06 inka intezaar kar raha hai |
| consensus | **Koi approved source nahi** | — | 03.04 blocked |

### Outputs

| # | Output | Schema id | Path (actual) | Downstream consumers |
|---|---|---|---|---|
| 03.01 | Macro state | `apex.macro.state/v1` | `01_macro_state/state/<currency>/<date>.json` (actual EUR, USD) | 03.02, 03.10, 04.01, 06.10 |
| 03.02 | Reaction estimate | `apex.reaction.estimate/v1` | `02_reaction_function/reaction/<currency>/<date>.json` | **Koi nahi** |
| 03.03 | Expected policy path | **schema nahi** (scaffolded) | `03_policy_path/path/<currency>/<date>.json` | 03.06 (planned) |
| 03.04 | Macro surprise | **schema nahi** (scaffolded) | `04_macro_surprise/surprise/<date>.jsonl` | 03.06? (planned), koi implemented consumer nahi |
| 03.05 | Communication state | `apex.comms.state/v1` | `05_communication/comms/<date>.json` | 04.10 (scaffolded), 05.07 |
| 03.06 | Shock classification | **schema nahi** (scaffolded) | `06_shock_decomposition/shocks/<date>.jsonl` | **Koi nahi** |
| 03.07 | Sovereign profile | `apex.sovereign.profile/v1` | `07_fiscal_sovereign/sovereign/<country>/<date>.json` | **Koi nahi** |
| 03.08 | External vulnerability | `apex.external.balance/v1` | `08_external_balance/external/<country>/<date>.json` | 05.03, 05.08 (scaffolded) |
| 03.09 | Terms-of-trade exposure | `apex.tot.exposure/v1` | `09_terms_of_trade/tot/<pair>/<commodity>/<date>.json` (actual; layer table `<country>`) | **Koi nahi** |
| 03.10 | Valuation range | `apex.valuation.range/v1` | `10_valuation/valuation/<pair>/<date>.json` | **Koi nahi** |

### Gaps

- **Blocked/scaffolded:** 03.03 (no OIS / rate futures source), 03.04 (no consensus source),
  03.06 (03.03 par depend karta hai). Teenon ka koi schema id `_shared/records.py` mein nahi.
- **Unread outputs:** 03.02, 03.07, 03.09, 03.10 (aur 03.06) ka koi downstream consumer nahi.
- 03.01 `06.10` ke missing-evidence checklist mein hai; 03.10/03.09 valuation/TOT 06–07 tak
  pahunchte hi nahi (koi Reads path nahi).

## Layer 04 — Rates, Curve & Market Pricing (`04_rates/`)

**Status:** 6 implemented (`01`, `03`, `06`, `07`, `08`, `09`), 4 scaffolded (`02`, `04`, `05`, `10`).

### Inputs

| Upstream | Kya | Record | Path |
|---|---|---|---|
| 00 / fixtures | FRED yields, ECB `YC`, MT5 bars, swap/EST/SOFR/VIX fixtures | fixture JSON/CSV | `tests/fixtures/fred_dgs10_monthly.json`, `fred_dgs2_monthly.json`, `fred_dfii10_monthly.json`, `fred_t10yie_monthly.json`, `ecb_10y.csv`, `ecb_2y.csv`, `mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json`, `mt5_swaps.json`, `ecb_estr_daily.csv`, `fred_sofr.json`, `fred_fedfunds.json`, `fred_dxy.json`, `fred_vix.json`, `fred_credit.json`, `fred_sp500.json` |
| 03.01 | Macro state | `apex.macro.state/v1` | `03_macro/01_macro_state/state/<currency>/<date>.json` (04.01) |
| 03.05 | Communication state | `apex.comms.state/v1` | `03_macro/05_communication/comms/<date>.json` (04.10 scaffolded) |
| missing | FX swaps / OIS / FX options / reserve data | — | 04.02, 04.04, 04.05, 04.10 blocked |

### Outputs

| # | Output | Schema id | Path (actual) | Downstream consumers |
|---|---|---|---|---|
| 04.01 | Curve state | `apex.curve.state/v1` | `01_yield_curve/curve/<currency>/<date>.json` | 06.07 |
| 04.02 | Basis state | **schema nahi** (scaffolded) | `02_cross_currency_basis/basis/<pair>/<date>.json` | **Koi nahi** |
| 04.03 | Forward / carry state | `apex.carry.state/v1` | `03_fx_forward/forward/<pair>/<date>.json` | 06.05, 07.01, 07.06 |
| 04.04 | Options surface | **schema nahi** (scaffolded) | `04_options_surface/surface/<pair>/<date>.json` | 04.05 (planned), 05.10 (optional) |
| 04.05 | Implied distribution | **schema nahi** (scaffolded) | `05_implied_distribution/distribution/<pair>/<date>.json` | **Koi nahi** |
| 04.06 | Vol state | `apex.vol.state/v1` | `06_volatility/vol/<instrument>/<date>.json` | 05.10, 06.01, 06.02, 06.03 (context), 06.05, 06.08, 06.10, 07.01, 07.09 |
| 04.07 | Cross-asset dependency | `apex.crossasset.state/v1` | `07_cross_asset/dependency/<pair>/<date>.json` (actual; layer table `betas/<date>.json`) | 05.09, 06.03 (context), 06.07, 07.03 (context), 07.08, 07.09 |
| 04.08 | Dollar / funding state | `apex.funding.state/v1` | `08_dollar_funding/funding/<date>.json` | 06.07, 06.10 |
| 04.09 | Risk appetite | `apex.risk.state/v1` | `09_risk_appetite/risk/<date>.json` | 06.06 (context), 06.07, 06.10, 07.08, 07.09 |
| 04.10 | Intervention evidence | **schema nahi** (scaffolded) | `10_intervention/intervention/<currency>/<date>.json` (layer table `flows/...`) | **Koi nahi** |

### Gaps

- **Blocked:** 04.02 (no interbank FX swap / OIS), 04.04 (no FX options chain), 04.05 (04.04 par),
  04.10 (no COFER/reserve capture). Chaaron ka schema id registered nahi; 04.05/04.10 ka koi consumer bhi nahi.
- Sab implemented components `tests/fixtures/` padhte hain, `00_acquisition/04_raw_landing/objects/` nahi.
- 04.07 ka disk path `dependency/<pair>/<date>.json` hai jo 05/06/07 use karte hain; layer table ka
  `betas/<date>.json` purana hai. XAUUSD dependency record maujood nahi (sirf EURUSD).

## Layer 05 — Positioning, Flows, Calendar & Narrative (`05_positioning/`)

**Status:** 9 implemented, `08_geopolitical_risk` scaffolded/blocked.

### Inputs

| Upstream | Kya | Record | Path |
|---|---|---|---|
| 00.01 | Source records (COT licence, tiers) | markdown | `00_acquisition/01_source_registry/sources/cftc-cot.md` (05.01, 05.07) |
| fixtures | CFTC COT, MT5/FRED/ECB fixtures | fixture JSON/CSV | `tests/fixtures/cftc_cot_eurfx_history.json`, `cftc_cot_gold_history.json`, `mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json`, `mt5_eurusd_m1_long.json`, `fred_*.json`, `ecb_bop_gs.csv`, `events_sample.json` |
| 01.08 | Calendar | YAML (missing) | `01_integrity/08_trading_calendar/` (05.03–05.06) |
| 01.09 | Consolidated events | event JSONL | `01_integrity/09_event_news/events/<date>.jsonl` (05.07, 05.08, 05.10) |
| 02.05 | Spread state | `apex.spread.report/v1` | `02_microstructure/05_spread_state/spread/<instrument>/<date>.json` (05.04) |
| 03.05 | Communication state | `apex.comms.state/v1` | `03_macro/05_communication/comms/<date>.json` (05.07) |
| 03.08 | External balance | `apex.external.balance/v1` | `03_macro/08_external_balance/external/<country>/<date>.json` (05.03, 05.08) |
| 04.06 | Vol state | `apex.vol.state/v1` | `04_rates/06_volatility/vol/<instrument>/<date>.json` (05.10) |
| 04.07 | Cross-asset dependency | `apex.crossasset.state/v1` | `04_rates/07_cross_asset/dependency/<pair>/<date>.json` (05.09) |
| 04.04 | Options skew | **missing** | `04_rates/04_options_surface/` (05.10 optional) |
| 05 internal | Positioning state | `apex.positioning.state/v1` | `05_positioning/01_public_positioning/positioning/<contract>/<date>.json` (05.10) |

### Outputs

| # | Output | Schema id | Path (actual) | Downstream consumers |
|---|---|---|---|---|
| 05.01 | Positioning state | `apex.positioning.state/v1` | `01_public_positioning/positioning/<contract>/<date>.json` | 05.10 |
| 05.02 | Institutional flow proxy | `apex.flow.state/v1` | `02_institutional_flow/flows/<contract>/<date>.json` (actual; layer table `flows/<date>.json`) | **Koi nahi** |
| 05.03 | Corporate hedging hypothesis | `apex.hedging.state/v1` | `03_corporate_hedging/hedging/<currency>/<date>.json` | **Koi nahi** |
| 05.04 | Fixing window profile | `apex.fixing.state/v1` | `04_fixing_window/fixing/<pair>/<date>.json` | **Koi nahi** |
| 05.05 | Month-end rebalance pressure | `apex.rebalance.state/v1` | `05_month_end_rebalance/rebalance/<date>.json` | **Koi nahi** |
| 05.06 | Seasonality report | `apex.seasonal.state/v1` | `06_seasonality/seasonal/<instrument>/<date>.json` | 07.01 |
| 05.07 | Narrative state | `apex.narrative.state/v1` | `07_narrative_topics/narrative/<date>.json` | 06.10 |
| 05.08 | Geopolitical risk map | **schema nahi** (scaffolded/blocked) | `08_geopolitical_risk/riskmap/<date>.json` | **Koi nahi** |
| 05.09 | Contagion / spillover map | `apex.spillover.state/v1` | `09_contagion_spillover/spillover/<date>.json` | 07.03 (context), 07.08 |
| 05.10 | Crowding state | `apex.crowding.state/v1` | `10_crowding/crowding/<pair>/<date>.json` | 06.04 (optional context), 06.07, 06.08, 06.10 |

### Gaps

- **Blocked:** 05.08 ke liye official geopolitical notices ka connector nahi; Layer 01 events sample-level hain.
  `_shared/records.py` mein iska schema id nahi.
- **Unread outputs:** 05.02, 05.03, 05.04, 05.05 (aur 05.08) — koi downstream consumer nahi.
- 05.10 `04.04 options_surface` (blocked) par depend karta hai (optional skew input).
- Cross-layer: 05.09 `04.07` par hai magar `04.07` ka XAUUSD dependency record nahi.

## Layer 06 — Market State, Regime & Forecasting (`06_forecasting/`)

**Status:** 10/10 components implemented.

### Inputs

| Upstream | Kya | Record | Path |
|---|---|---|---|
| fixtures (00/01 declared) | MT5 daily/M1 bars, FRED/ECB series, COT fixtures | fixture JSON | `tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json`, `mt5_eurusd_m1_long.json`, `fred_vix.json`, `fred_credit.json`, `fred_sp500.json`, `fred_dxy.json`, `fred_dgs10_monthly.json`, `fred_dfii10_monthly.json`, `fred_sofr.json`, `fred_fedfunds.json`, `ecb_10y.csv`, `cftc_cot_*_history.json` |
| 01.07 | Point size / instrument intel | registry JSON | `01_integrity/07_instrument_intel/instruments/brokers/exness.json` (06.04) |
| 03.01 | Macro state (abstention checklist) | `apex.macro.state/v1` | `03_macro/01_macro_state/state/<currency>/<date>.json` (06.10) |
| 04.01 | Curve state | `apex.curve.state/v1` | `04_rates/01_yield_curve/curve/{USD,EUR}/` (06.07) |
| 04.03 | Forward / carry state | `apex.carry.state/v1` | `04_rates/03_fx_forward/forward/<pair>/<date>.json` (06.05) |
| 04.06 | Vol state | `apex.vol.state/v1` | `04_rates/06_volatility/vol/<instrument>/<date>.json` (06.01, 06.02, 06.03 context, 06.05, 06.08) |
| 04.07 | Cross-asset dependency | `apex.crossasset.state/v1` | `04_rates/07_cross_asset/dependency/<pair>/<date>.json` (06.03 context, 06.07) |
| 04.08 | Funding state | `apex.funding.state/v1` | `04_rates/08_dollar_funding/funding/<date>.json` (06.07, 06.10) |
| 04.09 | Risk state | `apex.risk.state/v1` | `04_rates/09_risk_appetite/risk/<date>.json` (06.06 context, 06.07, 06.10) |
| 05.10 | Crowding state | `apex.crowding.state/v1` | `05_positioning/10_crowding/crowding/<pair>/<date>.json` (06.04, 06.07, 06.08, 06.10) |
| 05.07 | Narrative state | `apex.narrative.state/v1` | `05_positioning/07_narrative_topics/narrative/<date>.json` (06.10) |
| 06 internal | timeframe, regime, trend, carry, mechanism + code imports | `apex.timeframe.state/v1`, `apex.regime.state/v1`, `apex.trend.state/v1`, `apex.carry_premium.state/v1` | 06.09, 06.10, 06.08 code modules (`multi_timeframe.py`, `market_regime.py`, `trend_momentum.py`) |
| missing | options surface / forward points (implied vol) | — | 04.04/04.05 blocked |

### Outputs

| # | Output | Schema id | Path (actual) | Downstream consumers |
|---|---|---|---|---|
| 06.01 | Horizon states | `apex.timeframe.state/v1` | `01_multi_timeframe/state/<pair>/<date>.json` | 06.08, 06.09, 06.10, 07.01 (context), 07.03 (context), 07.05 |
| 06.02 | Regime state | `apex.regime.state/v1` | `02_market_regime/regime/<pair>/<date>.json` | 06.04, 06.08, 06.09, 06.10, 07.03 (context), 07.05, 07.08 (context) |
| 06.03 | Change-point report | `apex.changepoint.report/v1` | `03_change_point/changepoint/<instrument>/<date>.json` | 06.10, 07.05 |
| 06.04 | Trend / momentum state | `apex.trend.state/v1` | `04_trend_momentum/trend/<pair>/<date>.json` | 06.09 (signal), 06.10, 07.01, 07.02 (rule engine) |
| 06.05 | Carry premium state | `apex.carry_premium.state/v1` | `05_carry_premium/carry/<pair>/<date>.json` | 06.10, 07.01, 07.07 |
| 06.06 | Currency strength vector | `apex.strength.state/v1` | `06_currency_strength/strength/<date>.json` | 06.10, 07.01, 07.08 (context) |
| 06.07 | Mechanism map | `apex.mechanism.state/v1` | `07_mechanism/mechanism/<pair>/<date>.json` | 06.10, 07.01 |
| 06.08 | Scenario tree | `apex.scenarios.state/v1` | `08_scenarios/scenarios/<pair>/<date>.json` | **Koi nahi** |
| 06.09 | Forecast + calibration | `apex.forecast.state/v1` | `09_calibration/forecast/<pair>/<date>.json` | 06.10, 07.02 (context), 07.05 (`by_regime`), 07.07, 07.10 |
| 06.10 | Uncertainty + abstention | `apex.abstention.state/v1` | `10_abstention/uncertainty/<pair>/<date>.json` | 07.07, 07.10 |

### Gaps

- 06.08 scenarios ka **koi consumer nahi** (06.09/06.10/07 koi Reads path ise nahi le raha).
- Sab inputs ke liye `tests/fixtures/` use ho rahe hain; Layer 00 ke landed objects / Layer 01 trusted
  context se seedha nahi padhte.
- 06.09 ka `by_regime` (06.02) aur forecast band hi 07.05/07.07/07.10 ka base hai; 06.10 ka
  `no_trade` policy 07.10 mein hard rule hai.
- 06.01 ka multi-pair cross-section absent hai (sirf EURUSD, XAUUSD, broad dollar; 06.06 coverage 1/45).

## Layer 07 — Strategy Research & Portfolio Construction (`07_strategy/`)

**Status (2026-12-24 snapshot):** `01`–`08` aur `10` implemented; `09_risk_limits` scaffolded.
Layer 07 threads active hain — status/records badal sakte hain (`07_strategy/CONTEXT.md` ko touch na karein).

### Inputs

| Upstream | Kya | Record / schema | Path |
|---|---|---|---|
| 01.07 | Instrument intel / registry | registry JSON | `01_integrity/07_instrument_intel/instruments/registry.json`, `brokers/exness.json` (07.04, 07.06, 07.07, 07.08) |
| 01.08 | Trading calendar | YAML (missing on disk) | `01_integrity/08_trading_calendar/CONTEXT.md` read; 07.04, 07.09 |
| 02.05 | Spread state (gold) | `apex.spread.report/v1` | `02_microstructure/05_spread_state/spread/XAUUSD/<date>.json` (07.06) |
| 02.08 | Impact curve (gold) | `apex.impact.curve/v1` | `02_microstructure/08_market_impact/curves/XAUUSD.json` (07.06) |
| 04.03 | Forward / swap carry | `apex.carry.state/v1` | `04_rates/03_fx_forward/forward/<pair>/<date>.json` (07.01, 07.06) |
| 04.06 | Vol state | `apex.vol.state/v1` | `04_rates/06_volatility/vol/<instrument>/<date>.json` (07.01, 07.09) |
| 04.07 | Cross-asset dependency | `apex.crossasset.state/v1` | `04_rates/07_cross_asset/dependency/<pair>/<date>.json` (07.03 context, 07.08 context, 07.09) |
| 04.09 | Risk appetite | `apex.risk.state/v1` | `04_rates/09_risk_appetite/risk/<date>.json` (07.08 context, 07.09) |
| 05.06 | Seasonality report | `apex.seasonal.state/v1` | `05_positioning/06_seasonality/seasonal/<instrument>/<date>.json` (07.01) |
| 05.09 | Spillover map | `apex.spillover.state/v1` | `05_positioning/09_contagion_spillover/spillover/<date>.json` (07.03 context, 07.08) |
| 06.01 | Horizon states | `apex.timeframe.state/v1` | `06_forecasting/01_multi_timeframe/state/<pair>/<date>.json` (07.01, 07.03, 07.05) |
| 06.02 | Regime state | `apex.regime.state/v1` | `06_forecasting/02_market_regime/regime/<pair>/<date>.json` (07.03, 07.05, 07.08) |
| 06.03 | Change-point report | `apex.changepoint.report/v1` | `06_forecasting/03_change_point/changepoint/<instrument>/<date>.json` (07.05) |
| 06.04 | Trend state / rule engine | `apex.trend.state/v1` + code | `06_forecasting/04_trend_momentum/trend/<pair>/<date>.json`, `trend_momentum.py` (07.01, 07.02, 07.03) |
| 06.05 | Carry premium | `apex.carry_premium.state/v1` | `06_forecasting/05_carry_premium/carry/<pair>/<date>.json` (07.01, 07.07) |
| 06.06 | Currency strength | `apex.strength.state/v1` | `06_forecasting/06_currency_strength/strength/<date>.json` (07.01, 07.08 context) |
| 06.07 | Mechanism map | `apex.mechanism.state/v1` | `06_forecasting/07_mechanism/mechanism/<pair>/<date>.json` (07.01) |
| 06.09 | Forecast + calibration | `apex.forecast.state/v1` | `06_forecasting/09_calibration/forecast/<pair>/<date>.json` (07.02 context, 07.05, 07.07, 07.10) |
| 06.10 | Uncertainty + abstention | `apex.abstention.state/v1` | `06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` (07.07, 07.10) |
| fixtures | MT5 daily bars | fixture JSON | `tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` (07.01, 07.02, 07.03, 07.06, 07.09) |
| 07.09 | Risk limits record + policy | `apex.risk.limits/v1` | `07_strategy/09_risk_limits/limits/<date>.json` (`2026-12-24.json`; `verdicts: []`, `account.available: false`) |
| 07 internal | Validation, cost, library, routing, sizing, portfolio | `apex.validation.report/v1`, `apex.cost.model/v1`, `apex.strategy.library/v1`, `apex.routing.record/v1`, `apex.sizing.state/v1`, `apex.portfolio.target/v1` | 07.02–07.10 ke neeche outputs |

### Outputs

| # | Output | Schema id | Path (actual) | Downstream consumers |
|---|---|---|---|---|
| 07.01 | Hypothesis records + index | `apex.hypothesis.record/v1`, `apex.hypothesis.index/v1` | `01_hypothesis_registry/registry/<id>.json` (33 records) + `index.json` | 07.02, 07.04, 07.05 |
| 07.02 | Validation results | `apex.validation.report/v1` | `02_research_protocol/validation/<hypothesis_id>/<date>.json` (33 records; 0 validated) | 07.03, 07.04, 07.05 |
| 07.03 | Fused view | `apex.fusion.view/v1` | `03_signal_fusion/fusion/<instrument>/<date>.json` | 07.04 (declared "future composite", aaj use nahi hota) |
| 07.04 | Strategy specs + index | `apex.strategy.spec/v1`, `apex.strategy.library/v1` | `04_strategy_library/library/<strategy_id>.json` (0 specs); `library/index.json` (`library_state: empty`) | 07.05, 07.07, 07.08, 07.10 |
| 07.05 | Regime routing | `apex.routing.record/v1` | `05_regime_routing/routing/<instrument>/<date>.json` | 07.07, 07.10 |
| 07.06 | Cost model | `apex.cost.model/v1` | `06_cost_model/cost/<instrument>/<date>.json` | 07.02, 07.04, 07.07, 07.08, 07.10 |
| 07.07 | Position sizing | `apex.sizing.state/v1` | `07_position_sizing/sizing/<instrument>/<date>.json` | 07.08, 07.10 |
| 07.08 | Portfolio target | `apex.portfolio.target/v1` | `08_portfolio_construction/portfolio/<date>.json` (`empty: true`) | 07.09, 07.10 |
| 07.09 | Risk limit verdict + policy snapshot | `apex.risk.limits/v1` | `09_risk_limits/limits/<date>.json` (`2026-12-24.json`; `status: no_proposals`, `verdicts: []`, `account.available: false`) | 07.07, 07.08, 07.10, 08.01, 08.02 |
| 07.10 | Trade intent (layer final output) | `apex.decision.intent/v1` | `10_decision_gate/decision/<instrument>/<date>.json` (`EURUSD`, `XAUUSD`, `2026-12-24.json`; `decision: no_trade`, `intents: []`) | Layer 08 (scaffolded — 08.01, 08.03 read karte hain) |

### Gaps

- **07.09 ab implemented:** `limits/2026-12-24.json` maujood hai magar portfolio khali hone se
  `verdicts: []` aur `account.available: false` (account state Layer 08 ka kaam — abhi scaffolded).
  07.07 `equity.available: false`, `lots.available: false`, 07.08 `turnover.available: false` ab bhi
  fail-closed hain kyunke Layer 08 ke records nahi bane.
- **Trade intent unread in code:** 07.10 ke records maujood hain (`no_trade`, `intents: []`) magar
  Layer 08 sirf scaffolded hai — koi implemented consumer nahi.
- **Strategy library khali:** 33 registered hypotheses, 0 validated → 0 strategy specs; `index.json`
  `library_state: empty`.
- 07.03 fusion aaj `no_validated_signals` hai (validation 0 validated); 07.05 routing ke sab
  strategies `sizing_factor: 0.0`.
- Layer 07 ke `09` aur `10` (aur kuch components) apni Reads mein `tests/fixtures/` aur code modules
  (`trend_momentum.py`, `calibration.py`, `multi_timeframe.py`) par bhi hain — record-based boundary nahi.
- Live track record, fills, account equity sab planned Layer 08 par depend karte hain.

## Layer 08 — Risk, Execution & Trade Lifecycle (`08_risk_execution/`)

**Status (2026-12-25 snapshot):** `scaffolded` — 10 contracts likhe hue (`08_risk_execution/CONTEXT.md`),
koi code, test ya record nahi. Layer **pure Python, zero LLM**: risk governor plain service hai jo LLM
bypass nahi kar sakta; HITL confirmation order bhejne se pehle.

### Inputs

| Upstream | Kya | Record / schema | Path |
|---|---|---|---|
| 07.10 | Trade intent | `apex.decision.intent/v1` | `07_strategy/10_decision_gate/decision/<instrument>/<date>.json` (`no_trade`, `intents: []`) — 08.01, 08.03 |
| 07.09 | Risk limits + policy | `apex.risk.limits/v1` | `07_strategy/09_risk_limits/limits/<date>.json` — 08.01, 08.02 |
| 07.08 | Portfolio target | `apex.portfolio.target/v1` | `07_strategy/08_portfolio_construction/portfolio/<date>.json` — 08.01 context |
| 07.06 | Cost model | `apex.cost.model/v1` | `07_strategy/06_cost_model/cost/<instrument>/<date>.json` — 08.01, 08.02, 08.03, 08.05 |
| 06.10 | Uncertainty / abstention | `apex.abstention.state/v1` | `06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` — context gate |
| 01.07 | Broker config + instrument registry | registry JSON | `01_integrity/07_instrument_intel/instruments/brokers/exness.json`, `instruments/registry.json` — 08.02, 08.03, 08.04, 08.05, 08.07, 08.09 |
| 01.08 | Trading calendar | code | `01_integrity/08_trading_calendar/trading_calendar.py` — 08.01, 08.03 |
| 01.09 | Events | event JSONL | `01_integrity/09_event_news/events/<date>.jsonl` — 08.01 blackout |
| broker | Account, positions, orders, deals, ticks | MT5 live bridge (no record) | live terminal — 08.01, 08.02, 08.04, 08.05, 08.07, 08.08 |
| internal | Pre-trade, order plan, routing, fills, lifecycle | proposed schemas (register nahi) | 08 ke neeche outputs |

### Outputs

| # | Output | Schema (proposed, `records.py` mein register nahi) | Path | Downstream consumers |
|---|---|---|---|---|
| 08.01 | Pre-trade risk verdict | `apex.risk.pretrade/v1` | `01_pre_trade_risk/pretrade/<date>/<order_id>.json` | 08.04, 08.06, 08.08, 08.10 |
| 08.02 | Margin snapshot + stress report | `apex.risk.margin/v1` | `02_stress_margin/margin/<date>.json`, `02_stress_margin/stress/<date>.json` | 08.01, 08.08, 08.10 |
| 08.03 | Order plan | `apex.order.plan/v1` | `03_order_construction/orders/<date>/<order_id>.json` | 08.01, 08.04, 08.06, 08.10 |
| 08.04 | HITL confirmation + routing/send | `apex.order.routing/v1` | `04_order_routing/confirmations/<order_id>.json`, `04_order_routing/routing/<date>/<order_id>.json` | 08.05, 08.06, 08.07, 08.10 |
| 08.05 | Fill report | `apex.fill.report/v1` | `05_fill_tracking/fills/<date>.jsonl`, `05_fill_tracking/fills/<order_id>.json` | 08.06, 08.07, 08.09, 08.10 |
| 08.06 | Trade lifecycle + trade record | `apex.trade.lifecycle/v1` | `06_trade_lifecycle/state/<order_id>.json`, `06_trade_lifecycle/trades/<trade_id>.json` | 08.07, 08.09, 08.10 |
| 08.07 | Reconciliation + account snapshot | `apex.position.recon/v1` | `07_position_reconciliation/recon/<date>.json`, `07_position_reconciliation/recon/account/<date>.json` | 08.08, 08.10; future 07.07/07.08/07.09 account equity |
| 08.08 | Kill switch state | `apex.killswitch.state/v1` | `08_kill_switch/state/kill_switch.json` | 08.01, 08.04, 08.09, 08.10 |
| 08.09 | Mode state | `apex.mode.gate/v1` | `09_mode_gate/state/mode.json` | 08.01, 08.04, 08.10 |
| 08.10 | Audit ledger | `apex.audit.event/v1` | `10_audit/audit/<yyyy-mm>.jsonl` | 10_governance (scaffolded) governance; sab components |

### Gaps

- Saare 10 components `scaffolded` — koi `_tools/run_*.py`, test, record ya `_shared/records.py`
  schema registration nahi.
- **Account / positions / fills records nahi:** sirf live MT5 bridge (`account_info`, `positions_get`,
  `history_deals_get`) — Windows-only terminal, koi capture record disk par nahi. Isi liye 07.09
  ka `account.available: false` ab bhi hai aur 08 ke account-dependent checks fail-closed hain.
- **Broker config adhoora:** `exness.json` mein leverage 500, contract size, volume min/step/max,
  swap points, observed spread hain; **margin rate, margin call level, stop-out level, commission
  schedule nahi**. Terminal probe (2026-12-13): `trade_allowed: false`, build 6230, server
  `Exness-MT5Trial15`.
- **HITL confirmation mechanism nahi:** confirmation record file plan; live ke liye mode armed +
  confirmation + kill switch clear + `trade_allowed` zaroori; default mode `paper`.
- 07.10 `intents: []` → aaj ka expected output koi order nahi (`no_intents`).
- Proposed schema ids `_shared/records.py` mein register nahi (scaffold ke baad).

## Layer 09 — Learning, Research, Simulation & Evaluation (`09_learning_eval/`)

**Status (2026-12-29 snapshot):** `scaffolded` — 10 contracts likhe hue (`09_learning_eval/CONTEXT.md`),
koi code, test ya record nahi. Layer live behaviour nahi badalti: promotion sirf shadow evidence
(`shadow.champion_delta > threshold`) **aur** insaan ke approve par; score/priority deterministic
Python se, LLM judge sirf advisory.

### Inputs

| Upstream | Kya | Record / schema | Path |
|---|---|---|---|
| 07.01 | Hypothesis registry | registry JSON | `07_strategy/01_hypothesis_registry/registry/index.json` (33; 0 validated) — 09.01, 09.09, 09.10 |
| 07.02 | Validation results + walk-forward protocol | validation JSON | `07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json` (33; 0 validated, 8 rejected, 10 thin, 15 unavailable) — 09.01, 09.02, 09.03, 09.05, 09.09, 09.10 |
| 07.04 | Strategy library + index | `apex.strategy.library/v1` | `07_strategy/04_strategy_library/library/index.json` (0 specs; `library_state: empty`) — 09.03, 09.05, 09.07 |
| 07.06 | Cost model | `apex.cost.model/v1` | `07_strategy/06_cost_model/cost/<instrument>/<date>.json` — 09.02, 09.03, 09.08 |
| 07.10 | Trade intent decision | `apex.decision.intent/v1` | `07_strategy/10_decision_gate/decision/<instrument>/<date>.json` (`no_trade`, `intents: []`) — 09.01, 09.02, 09.07, 09.10 |
| 06.09 | Forecast / calibration | calibration record | `06_forecasting/09_calibration/forecast/<pair>/<date>.json` (2026-12-20) — 09.02, 09.04, 09.05 |
| 06.02 / 06.03 | Regime / change-point | regime / changepoint JSON | `06_forecasting/02_market_regime/regime/<pair>/<date>.json`, `06_forecasting/03_change_point/changepoint/<pair>/<date>.json` — 09.04 |
| 06.10 | Uncertainty / abstention | `apex.abstention.state/v1` | `06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` — 09.10 |
| 08.05 | Fills + execution quality | `apex.fill.report/v1`, `apex.fill.quality/v1` | `08_risk_execution/05_fill_tracking/fills/<date>.jsonl`, `grades/<date>.json` — **0 fills** (`no_fills`) — 09.07, 09.08 |
| 08.06 | Trade lifecycle / trade records | `apex.trade.lifecycle/v1` | `08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json` — **0 trades** — 09.07, 09.08 |
| 08.07 | Reconciliation + account snapshot | `apex.position.recon/v1`, `apex.account.snapshot/v1` | `08_risk_execution/07_position_reconciliation/recon/2026-12-29.json` (`no_book`), `recon/account/2026-12-29.json` — 09.07 |
| 08.09 | Mode state | `apex.mode.gate/v1` | `08_risk_execution/09_mode_gate/state/mode.json` (`paper`) — 09.07 |
| 08.10 | Audit ledger | `apex.audit.event/v1` | `08_risk_execution/10_audit/audit/2026-12.jsonl` (3 events) — 09.01, 09.02, 09.07, 09.08 |
| 02.05 / 02.08 | Spread state / impact curve | `apex.spread.report/v1`, `apex.impact.curve/v1` | `02_microstructure/05_spread_state/spread/<instrument>/<date>.json`, `02_microstructure/08_market_impact/curves/<instrument>.json` — 09.03, 09.08 |
| 01.05 / 01.07 | PIT vintages / instrument intel | vintage / registry JSON | `01_integrity/05_point_in_time/vintages/<dataset>.json`, `01_integrity/07_instrument_intel/instruments/registry.json` — 09.03 |
| bars | Daily bars | fixtures | `tests/fixtures/mt5_eurusd_d1_long.json`, `tests/fixtures/mt5_xauusd_d1.json` (1500 + 1500) — 09.03, 09.04 |
| agents | Decision briefs | `apex.agents.decision_brief/v1` | `agents/records/decision_brief/<instrument>/2026-12-20.json` — 09.02 |
| internal | Experiments, evals, replays, drift, decay | proposed schemas | 09 ke neeche outputs |

### Outputs

| # | Output | Schema (proposed, `records.py` mein register nahi) | Path | Downstream consumers |
|---|---|---|---|---|
| 09.01 | Experiment record + episode memory | `apex.experiment.record/v1`, `apex.memory.episode/v1` | `01_experiment_registry/experiments/<experiment_id>.json`, `episodes/<episode_id>.json` | 09.02, 09.05, 09.10; 10_governance (scaffolded) |
| 09.02 | Eval suite + eval run | `apex.eval.suite/v1`, `apex.eval.run/v1` | `02_evaluation_harness/suites/<suite_id>.json`, `evals/<date>.json` | 09.06; 10_governance (scaffolded) |
| 09.03 | Backtest replay + event log | `apex.backtest.replay/v1` | `03_backtest_replay/replays/<replay_id>.json`, `replays/<replay_id>/events.jsonl` | 09.06, 09.07 |
| 09.04 | Drift report + alerts | `apex.drift.report/v1`, `apex.drift.alert/v1` | `04_drift_detection/drift/<date>.json`, `alerts/<date>.jsonl` | 09.06, 09.10 |
| 09.05 | Decay report | `apex.decay.report/v1` | `05_decay_monitor/decay/<date>.json` | 09.06, 09.10 |
| 09.06 | Retraining queue + candidate + promotion | `apex.retrain.queue/v1`, `apex.retrain.candidate/v1`, `apex.retrain.promotion/v1` | `06_retraining_queue/queue/<date>.json`, `candidates/<candidate_id>.json`, `promotions/<promotion_id>.json` | 10_governance (scaffolded — model registry / deployment) |
| 09.07 | Track record | `apex.trackrecord.day/v1`, `apex.trackrecord.strategy/v1` | `07_track_record/track_record/<date>.json`, `strategies/<strategy_id>.json` | 08.09 promotion evidence (read-only); 09.05 |
| 09.08 | Cost / mistake ledger + attribution | `apex.cost.ledger/v1`, `apex.mistake.log/v1`, `apex.attribution.report/v1` | `08_cost_mistake_ledger/ledger/<yyyy-mm>.jsonl`, `mistakes/<yyyy-mm>.jsonl`, `attribution/<date>.json` | 09.10; 10_governance (scaffolded) |
| 09.09 | Knowledge claims + entities | `apex.knowledge.claim/v1`, `apex.knowledge.entity/v1` | `09_knowledge_base/claims/<claim_id>.json`, `entities/<entity_id>.json` | 09.10; research retrieval |
| 09.10 | Research questions + queue | `apex.research.question/v1`, `apex.research.queue/v1` | `10_research_question_queue/questions/<question_id>.json`, `queue/<date>.json` | 09.06; 07.01 pre-registration (manual) |

### Gaps

- Saare 10 components `scaffolded` — koi `_tools/run_*.py`, test, record ya `_shared/records.py`
  schema registration nahi.
- **Data reality:** 0 validated strategies, 0 fills, 0 trades, 0 live track record, ek calibration
  snapshot per instrument (`2026-12-20`), 1500 daily bars per instrument. Is liye 09.03 replay ka
  aaj ka jawab `no_strategies`, 09.04 drift `insufficient_history`, 09.05 decay `no_history`,
  09.07 track record `no_track_record`, 09.08 cost ledger `no_fills` hain — numbers invent nahi.
- **Model registry / trained model artifacts nahi** (10_governance scaffolded) — 09.06 promotion
  `unavailable`; koi human approval mechanism (HITL record) abhi nahi.
- **Intraday / tick data nahi** — backtest replay sirf daily bars par.
- Proposed schema ids `_shared/records.py` mein register nahi (scaffold ke baad).

## Layer 10 — Reliability, Security & Governance (`10_governance/`)

**Status (2026-12-30 snapshot):** `scaffolded` — 10 contracts likhe hue (`10_governance/CONTEXT.md`),
koi code, test, record ya `_shared/records.py` schema registration nahi. Layer 10 execute nahi
karti: default-deny authorization evidence deti hai, insaan hi sign karta hai, aur live trading
aaj `not_ready_for_live` hai (`registry_empty`, `default_deny`, `paper_only`, `no_incidents`,
`no_backups`).

### Inputs

| Upstream | Kya | Record / schema | Path |
|---|---|---|---|
| 08.10 | Audit ledger | `apex.audit.event/v1` | `08_risk_execution/10_audit/audit/2026-12.jsonl` (5 events) — 10.05, 10.06, 10.09, 10.10 |
| 08.09 | Mode state | `apex.mode.gate/v1` | `08_risk_execution/09_mode_gate/state/mode.json` (`paper`, `live_allowed: false`) — 10.02, 10.04, 10.05, 10.07, 10.10 |
| 08.08 | Kill switch state | `apex.killswitch.state/v1` | `08_risk_execution/08_kill_switch/state/kill_switch.json` (`clear`) — 10.05, 10.07, 10.10 |
| 08.07 | Reconciliation + account snapshot | `apex.position.recon/v1`, `apex.account.snapshot/v1` | `08_risk_execution/07_position_reconciliation/recon/<date>.json` (`no_book`), `recon/account/2026-12-29.json` — 10.06, 10.07, 10.09 |
| 08.04 | HITL confirmations | `apex.order.routing/v1` | `08_risk_execution/04_order_routing/confirmations/<order_id>.json` — 10.02 (0 records) |
| 07.04 | Strategy library | `apex.strategy.library/v1` | `07_strategy/04_strategy_library/library/index.json` (0 specs) — 10.01, 10.08 |
| 07.10 | Trade intent decisions | `apex.decision.intent/v1` | `07_strategy/10_decision_gate/decision/<instrument>/<date>.json` — 10.10 (reconstruction) |
| 09.01 | Experiment records + episodes | `apex.experiment.record/v1`, `apex.memory.episode/v1` | `09_learning_eval/01_experiment_registry/experiments/<experiment_id>.json`, `episodes/<episode_id>.json` (33 + 2) — 10.01, 10.06, 10.08, 10.10 |
| 09.02 | Eval runs | `apex.eval.run/v1` | `09_learning_eval/02_evaluation_harness/evals/2026-12-29.json` — 10.01, 10.06 |
| 09.04 | Drift alerts | `apex.drift.alert/v1` | `09_learning_eval/04_drift_detection/alerts/2026-12-30.jsonl` — 10.05 (advisory) |
| 09.06 | Retraining queue + candidates + promotions | `apex.retrain.queue/v1`, `apex.retrain.candidate/v1`, `apex.retrain.promotion/v1` | `09_learning_eval/06_retraining_queue/queue/<date>.json`, `candidates/rc-79607e0eafff81c8.json` (`blocked`), `promotions/` (0) — 10.01, 10.08, 10.10 |
| 09.07 | Track record | `apex.trackrecord.day/v1` | `09_learning_eval/07_track_record/track_record/2026-12-29.json` — 10.10 |
| 09.08 | Cost / mistake ledger | `apex.cost.ledger/v1` | `09_learning_eval/08_cost_mistake_ledger/ledger/` (empty) — 10.06 |
| 09.09 | Knowledge claims | `apex.knowledge.claim/v1` | `09_learning_eval/09_knowledge_base/claims/<claim_id>.json` (13) — 10.01 |
| 09.10 | Research question queue | `apex.research.queue/v1` | `09_learning_eval/10_research_question_queue/queue/<date>.json` — 10.05 |
| 01.07 | Broker config | — | `01_integrity/07_instrument_intel/instruments/brokers/exness.json` — 10.04 |
| 00.01 | Source approvals | — (markdown) | `00_acquisition/01_source_registry/sources/` (4: `cftc-cot.md`, `ecb.md`, `fred.md`, `mt5.md`) — 10.03, 10.04 |
| 01.10 | Entitlement ledger | — | `01_integrity/10_entitlement_cost/ledger/<yyyy-mm>.jsonl` — 10.04 |
| policies | Security + data rights | policy markdown | `_shared/policies/security.md`, `_shared/policies/data-rights.md` — 10.02, 10.03, 10.04 |
| agents | Decision briefs | `apex.agents.decision_brief/v1` | `agents/records/decision_brief/<pair>/2026-12-20.json` — 10.02, 10.06 |
| internal | Registry, access, secrets, compliance, incidents, traces, backup, changes, security alerts, sign-offs | proposed schemas | 10 ke neeche outputs |

### Outputs

| # | Output | Schema (proposed, `records.py` mein register nahi) | Path | Downstream consumers |
|---|---|---|---|---|
| 10.01 | Registry entry + index | `apex.registry.entry/v1`, `apex.registry.index/v1` | `01_model_registry/registry/entries/<entry_id>.json`, `registry/index.json` | 09.06 promotion gate (`layer10_registry_present`); 10.08, 10.10 |
| 10.02 | Roles, actors, grants, access log, report | `apex.access.role/v1`, `apex.access.actor/v1`, `apex.access.grant/v1`, `apex.access.log/v1`, `apex.access.report/v1` | `02_access_control/access/roles.json`, `access/actors/<actor_id>.json`, `access/grants/<grant_id>.json`, `access/log/<date>.jsonl`, `access/report/<date>.json` | 10.09, 10.10 |
| 10.03 | Secrets inventory + report | `apex.secret.ref/v1`, `apex.secret.report/v1` | `03_secrets_governance/secrets/inventory.json`, `secrets/report/<date>.json` | 10.09, 10.10 |
| 10.04 | Obligations, checks + compliance report | `apex.compliance.obligation/v1`, `apex.compliance.check/v1`, `apex.compliance.report/v1` | `04_policy_compliance/policy/obligations.json`, `policy/checks/<date>.json`, `policy/report/<date>.json` | 10.08, 10.10 |
| 10.05 | Incidents, postmortems + index | `apex.incident.record/v1`, `apex.incident.postmortem/v1`, `apex.incident.index/v1` | `05_incident_log/incidents/<incident_id>.json`, `incidents/<incident_id>.postmortem.json`, `incidents/index.json` | 10.10 |
| 10.06 | Traces, trace index + health | `apex.trace.run/v1`, `apex.trace.index/v1`, `apex.obs.health/v1` | `06_observability_tracing/tracing/runs/<run_id>.json`, `tracing/index.json`, `observability/health/<date>.json` | 10.05, 10.10 |
| 10.07 | Backup manifests, restore tests, DR plan, restart auth | `apex.backup.manifest/v1`, `apex.backup.restore_test/v1`, `apex.dr.plan/v1`, `apex.dr.restart_auth/v1` | `07_backup_dr/backup/manifests/<backup_id>.json`, `backup/restore_tests/<test_id>.json`, `dr/plans/<plan_id>.json`, `dr/restart_auth/<date>.json` | 10.10 |
| 10.08 | Change records, verifications + index | `apex.change.record/v1`, `apex.change.verification/v1`, `apex.change.index/v1` | `08_change_management/changes/<change_id>.json`, `changes/verifications/<change_id>.json`, `changes/index.json` | 10.09, 10.10 |
| 10.09 | Security alerts, report, tasks | `apex.security.alert/v1`, `apex.security.report/v1`, `apex.security.task/v1` | `09_security_monitoring/security/alerts/<date>.jsonl`, `security/report/<date>.json`, `security/tasks/<task_id>.json` | 10.05, 10.10 |
| 10.10 | Sign-offs, reviews, autonomy transitions, reconstructions | `apex.governance.signoff/v1`, `apex.governance.review/v1`, `apex.governance.autonomy/v1`, `apex.governance.reconstruction/v1` | `10_governance_board/board/signoffs/<signoff_id>.json`, `board/reviews/<date>.json`, `board/autonomy/<transition_id>.json`, `board/reconstructions/<decision_id>.json` | gate reference only — 08.09 mode arm / 09.06 promotion (future); aaj koi reader nahi |

### Gaps

- Saare 10 components `scaffolded` — koi `_tools/run_*.py`, test, record ya `_shared/records.py`
  schema registration nahi.
- **Data reality:** 0 registered model/strategy versions (`registry_empty`), 0 role grants
  (`default_deny`; audit ledger se 3 service actors), secret store `unavailable`, 0 compliance
  obligations/sign-offs (`paper_only`), 0 incidents, 0 backups (`no_backups`), 0 change records
  (`no_changes`), 0 security alerts, latency/cost telemetry `unavailable`, 0 governance sign-offs
  (`not_ready_for_live`). Sirf 5 audit events aur existing Layer 08/09 state se derived records
  bante hain — numbers invent nahi.
- **Model registry record nahi** — 09.06 promotion gate `layer10_registry_present` is liye
  `unavailable` rehta hai (aaj 0 promotion records).
- **Human identities / approval mechanism nahi** — koi human actor record disk par nahi; grant,
  approval aur sign-off records implementation par hi banenge.
- Proposed schema ids `_shared/records.py` mein register nahi (scaffold ke baad).

## Cross-layer gap summary

### A. Inputs jinka producer abhi nahi

| Input | Kaha chahiye | Producer ka haal |
|---|---|---|
| `01_integrity/context/<instrument-id>/<date>.json` (trusted context) | 02.01, 02.04, 02.08, 02.09 | Koi tool/code ise likhta nahi; disk par nahi |
| `01_integrity/08_trading_calendar/sessions/<year>.yaml` (+ windows, valuedates) | 01.01, 01.05, 02.01, 02.05, 02.10, 05.03–06, 07.04, 07.09 | Code hai, file disk par nahi |
| `03.03_policy_path/path/<currency>/<date>.json` | 03.06 | Component scaffolded; no OIS source |
| `03.04_macro_surprise` | 03.06 (planned) | Consensus source nahi |
| `04.02_cross_currency_basis`, `04.04_options_surface`, `04.05_implied_distribution`, `04.10_intervention` | 04.05, 05.10 (skew), 06 implied vol, 03/06 | Chaaron scaffolded/blocked; 04.05 ka koi schema nahi |
| `05.08_geopolitical_risk/riskmap/<date>.json` | koi nahi | Blocked; no connector |
| `07_strategy/09_risk_limits/limits/<date>.json` | 07.07, 07.08, 07.10 | Implemented — record maujood (`verdicts: []`, `account.available: false`) |
| `08_risk_execution` ka equity/fills/stop output | 07.02, 07.07, 07.08 | Layer 08 scaffolded — records nahi (MT5 live bridge only) |
| `07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | Layer 08 | 07.10 record maujood (`no_trade`, `intents: []`); Layer 08 implemented |
| `08_risk_execution` ka fills/trades output | 09.07, 09.08 | Layer 08 implemented magar 0 fills / 0 trades (koi order nahi) |
| `10_governance` registry record (`apex.registry.entry/v1`) | 09.06 promotion gate | 10_governance scaffolded — 0 entries (`registry_empty`) |

### B. Outputs jinko aaj koi nahi padhta

| Layer | Output | Schema |
|---|---|---|
| 00 | health / audit / dead-letter | — |
| 01 | entitlement ledger | — |
| 02 | participant hypotheses (02.01) | `apex.participant.hypothesis/v1` |
| 02 | dealer inventory (02.04) | `apex.inventory.pressure/v1` |
| 02 | depth resilience (02.06) | `apex.resilience.report/v1` |
| 02 | lead-lag map (02.07) | `apex.discovery.leadlag/v1` |
| 02 | adverse selection (02.09) | `apex.adverse.score/v1` |
| 02 | anomaly alerts + evidence (02.10) | `apex.anomaly.alert/v1`, `apex.anomaly.evidence/v1` |
| 03 | reaction estimate (03.02) | `apex.reaction.estimate/v1` |
| 03 | sovereign profile (03.07) | `apex.sovereign.profile/v1` |
| 03 | terms-of-trade exposure (03.09) | `apex.tot.exposure/v1` |
| 03 | valuation range (03.10) | `apex.valuation.range/v1` |
| 04 | basis (04.02), implied distribution (04.05), intervention (04.10) | schema nahi |
| 05 | institutional flow (05.02), hedging (05.03), fixing (05.04), rebalance (05.05), risk map (05.08) | 05.02–05.05 ke schema hain; 05.08 ka nahi |
| 06 | scenario tree (06.08) | `apex.scenarios.state/v1` |
| 07 | fusion (07.03) — sirf nominal 07.04 Reads, aaj use nahi | `apex.fusion.view/v1` |
| 07 | decision gate trade intent (07.10) — Layer 08 implemented (0 orders aaj) | `apex.decision.intent/v1` |
| 09 | saare outputs (09.01–09.10) — 10_governance (scaffolded) inputs; aaj koi record-level consumer nahi | proposed ids (Layer 09 CONTEXT) |
| 10 | saare outputs (10.01–10.10) — aaj koi consumer nahi (future: 09.06 registry gate, 08.09 mode arm) | proposed ids (Layer 10 CONTEXT) |

### C. Components bane hi nahi / schema registered nahi

| Layer | Component | Status | Schema in `_shared/records.py` |
|---|---|---|---|
| 03 | 03.03 policy_path | scaffolded | nahi |
| 03 | 03.04 macro_surprise | scaffolded | nahi |
| 03 | 03.06 shock_decomposition | scaffolded | nahi |
| 04 | 04.02 cross_currency_basis | scaffolded | nahi |
| 04 | 04.04 options_surface | scaffolded | nahi |
| 04 | 04.05 implied_distribution | scaffolded | nahi |
| 04 | 04.10 intervention | scaffolded | nahi |
| 05 | 05.08 geopolitical_risk | scaffolded (blocked) | nahi |
| 08 | 08.01–08.10 risk_execution | scaffolded | nahi (proposed ids CONTEXT mein) |
| 09 | 09.01–09.10 learning_eval | scaffolded | nahi (proposed ids CONTEXT mein) |
| 10 | 10.01–10.10 governance | scaffolded | nahi (proposed ids CONTEXT mein) |

### D. Declared path vs actual disk (contract drift)

| Item | CONTEXT/table kehta hai | Disk par actual |
|---|---|---|
| 01.04 lineage | `graph/<source-id>.json` | `graph/<date>.json` |
| 01.05 point-in-time | `asof/<dataset>/<date>.json`, `vintages/<source-id>/<series>/<vintage>.json` | `vintages/<dataset>.json` |
| 01.06 divergence | `divergence/<date>.jsonl` | `divergence/<date>.json` |
| 01.07 instrument intel | `<symbol>.yaml` | `07_instrument_intel/instruments/registry.json`, `07_instrument_intel/instruments/brokers/exness.json` |
| 02.05 spread | `spread/<instrument>/<date>.jsonl` | `spread/<instrument>/<date>.json` |
| 02.06 resilience | `depth/<venue>/<date>.json` | `resilience/<date>.jsonl` |
| 04.07 cross-asset | `betas/<date>.json` | `dependency/<pair>/<date>.json` |
| 05.02 flows | `flows/<date>.json` | `flows/<contract>/<date>.json` |
| 03.09 terms of trade | `tot/<country>/<date>.json` | `tot/<pair>/<commodity>/<date>.json` |
| many 03–07 components | `00_acquisition/04_raw_landing/objects/...` / upstream records | `tests/fixtures/...` (bars, FRED/ECB, COT) |

## Grounding

- Layer-level Reads/Writes: `00_acquisition/CONTEXT.md` … `10_governance/CONTEXT.md`
- Component Reads/Writes: har `<layer>/<component>/CONTEXT.md`
- Schema ids: [`_shared/records.py`](_shared/records.py) (plus `record-envelope` contract [`_shared/contracts/record-envelope.md`](_shared/contracts/record-envelope.md))
- Importable module paths: [`_tools/apexpath.py`](_tools/apexpath.py)
- Actual records: `00_acquisition/04_raw_landing/`, `01_integrity/…`, `02_microstructure/…`, …, `07_strategy/…` (2026-12-24 snapshot)
- Link check: `_tools/links.py` (run from `apex/`)
