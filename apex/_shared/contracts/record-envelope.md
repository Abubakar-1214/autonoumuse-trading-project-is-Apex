---
title: Record Envelope
status: active
updated: 2026-12-18
---

# Record Envelope

## Kyun

Har layer apna output likhti hai. Layer 06 (Market State, Prediction aur Decision
Intelligence) woh layer hai jo sab ka output padh kar faisla deti hai — aur woh
numbers padhti hai, prose nahi. Agar har layer apni shakal banaye, to decision
layer ko har file ke liye alag parser likhna padega, aur koi bhi rename chup chaap
usko tod dega.

Isliye har record **apna schema khud batata hai**, aur woh schema write ke waqt
enforce hota hai — likhne ke baad nahi.

## Envelope

```json
{
  "schema": "apex.flow.window/v1",
  "schema_version": 1,
  "...": "payload ke apne fields"
}
```

| Field | Matlub |
|---|---|
| `schema` | Record ki identity. Bina iske record consume nahi hota |
| `schema_version` | `v1` se nikala gaya integer |

Envelope payload ko wrap nahi karta — woh uske saath rehta hai, taake ek record
ek hi cheez rahe aur padhne wale ko `record["payload"]["x"]` na likhna pade.

## Rules

1. Naya output = naya schema, `_shared/records.py` ke `SCHEMAS` mein registered.
2. Unregistered schema likhne ki koshish par `stamp()` exception deta hai.
3. Required field missing ya `null` (jahan `null` allowed na ho) → `validate()`
   exception deta hai, aur `publish()` likhne se pehle validate karta hai.
4. Schema badalna = version barhana, purani `v1` ko chhedna nahi.

## Registry

| Schema | Kahan likha jata hai | Kya hai |
|---|---|---|
| `apex.flow.window/v1` | `02_microstructure/02_order_flow/flow/<instrument>/<date>.jsonl` | Ek window ka signed-flow estimate |
| `apex.spread.report/v1` | `02_microstructure/05_spread_state/spread/<instrument>/<date>.json` | Spread, cost aur session baselines |
| `apex.anomaly.alert/v1` | `02_microstructure/10_integrity_anomaly/alerts/<date>.jsonl` | Ek neutral-label alert |
| `apex.anomaly.evidence/v1` | `02_microstructure/10_integrity_anomaly/evidence/<date>/<id>.json` | Us alert ka poora packet |
| `apex.adverse.score/v1` | `02_microstructure/09_adverse_selection/scores/<date>.jsonl` | Ek horizon ka markout + toxicity verdict |
| `apex.impact.curve/v1` | `02_microstructure/08_market_impact/curves/<instrument>.json` | Impact curve, crossover aur haddein |
| `apex.inventory.pressure/v1` | `02_microstructure/04_dealer_inventory/pressure/<date>.jsonl` | Ek window ka inferred inventory pressure |
| `apex.topology.map/v1` | `02_microstructure/03_liquidity_topology/map/<date>.json` | Venue coverage map, observed/assumed edges ke saath |
| `apex.discovery.leadlag/v1` | `02_microstructure/07_price_discovery/leadlag/<date>.json` | Lead-lag ya uska blocker |
| `apex.participant.hypothesis/v1` | `02_microstructure/01_participant_intel/hypotheses/<date>.jsonl` | Ek positioning hypothesis, observed + inferred |
| `apex.resilience.report/v1` | `02_microstructure/06_depth_resilience/resilience/<date>.jsonl` | Per-symbol quote resilience, ya `untested` |
| `apex.macro.state/v1` | `03_macro/01_macro_state/state/<currency>/<date>.json` | Per-dimension macro state, har dimension apne `as_of` ke saath |
| `apex.external.balance/v1` | `03_macro/08_external_balance/external/<country>/<date>.json` | Current account, structure aur jo cheez maujood nahi |
| `apex.valuation.range/v1` | `03_macro/10_valuation/valuation/<pair>/<date>.json` | Do valuation models, range aur horizon |
| `apex.sovereign.profile/v1` | `03_macro/07_fiscal_sovereign/sovereign/<country>/<date>.json` | Fiscal pressure flags, currency forecast nahi |
| `apex.tot.exposure/v1` | `03_macro/09_terms_of_trade/tot/<pair>/<commodity>/<date>.json` | Measured beta, uski instability, aur jo exposure naapi nahi gayi |
| `apex.reaction.estimate/v1` | `03_macro/02_reaction_function/reaction/<currency>/<date>.json` | Teen rule variants, band aur stance |
| `apex.comms.state/v1` | `03_macro/05_communication/comms/<date>.json` | Statement diff, themes aur rate cross-check |
| `apex.curve.state/v1` | `04_rates/01_yield_curve/curve/<currency>/<date>.json` | Curve level, slope, shape aur real-vs-breakeven split |
| `apex.risk.state/v1` | `04_rates/09_risk_appetite/risk/<date>.json` | Risk appetite vote aur episode-based haven ranking |
| `apex.crossasset.state/v1` | `04_rates/07_cross_asset/dependency/<pair>/<date>.json` | Per-driver correlation, beta aur stability verdict |
| `apex.vol.state/v1` | `04_rates/06_volatility/vol/<instrument>/<date>.json` | Realized vol, regime aur jump risk ka variance share |
| `apex.funding.state/v1` | `04_rates/08_dollar_funding/funding/<date>.json` | Funding spread percentile aur dollar cycle verdict |
| `apex.carry.state/v1` | `04_rates/03_fx_forward/forward/<pair>/<date>.json` | Broker swap carry, expected differential aur deviation |
| `apex.positioning.state/v1` | `05_positioning/01_public_positioning/positioning/<contract>/<date>.json` | COT net positioning, percentile, crowding aur lag |
| `apex.seasonal.state/v1` | `05_positioning/06_seasonality/seasonal/<instrument>/<date>.json` | 24 pattern tests, Bonferroni threshold aur verdicts |
| `apex.spillover.state/v1` | `05_positioning/09_contagion_spillover/spillover/<date>.json` | Shock beta, amplification aur numeraire flags |
| `apex.crowding.state/v1` | `05_positioning/10_crowding/crowding/<pair>/<date>.json` | Crowding score, trap flag aur withheld timing |
| `apex.rebalance.state/v1` | `05_positioning/05_month_end_rebalance/rebalance/<date>.json` | Equity-conditioned month-end beta aur halves |
| `apex.narrative.state/v1` | `05_positioning/07_narrative_topics/narrative/<date>.json` | Topic map, surprise aur source credibility |
| `apex.flow.state/v1` | `05_positioning/02_institutional_flow/flows/<contract>/<date>.json` | COT change ka USD notional proxy aur alternatives |
| `apex.fixing.state/v1` | `05_positioning/04_fixing_window/fixing/<pair>/<date>.json` | Hourly variance share, fix concentration aur spread |
| `apex.hedging.state/v1` | `05_positioning/03_corporate_hedging/hedging/<currency>/<date>.json` | BoP seasonal profile, windows aur staleness verdict |
| `apex.timeframe.state/v1` | `06_forecasting/01_multi_timeframe/state/<pair>/<date>.json` | Horizon-wise return, vol, z aur conflicts |
| `apex.regime.state/v1` | `06_forecasting/02_market_regime/regime/<pair>/<date>.json` | Online regime label, bands aur flip rate |

Layer 00 aur Layer 01 ke apne contracts hain: [event-envelope](event-envelope.md),
[quality-verdict](quality-verdict.md), [as-of-record](asof-record.md), aur
[connector-lifecycle](connector-lifecycle.md).

## Code

`_shared/records.py` — `stamp`, `validate`, `publish`, `publish_one`, `manifest`.

```python
from records import FLOW_WINDOW, publish, stamp

publish([stamp(record, FLOW_WINDOW) for record in records], target)
```

## Failure modes

| Kya | Rok |
|---|---|
| Layer apni marzi ka output likh de | Unregistered schema par exception |
| Field rename ho jaye aur consumer chup chaap toot jaye | Required keys `validate()` mein |
| `null` ko "value" samajh liya jaye | `NULLABLE` whitelist ke bahar `null` reject |
| Purana record naye code se galat parse ho | `schema_version` har record par |
