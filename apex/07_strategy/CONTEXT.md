---
title: 07 — Strategy Research aur Portfolio Construction
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07 — Strategy Research aur Portfolio Construction

## Is layer ka kaam

Layers 02–06 batati hain ke market mein kya ho raha hai aur us par probability kya hai.
Yeh layer usay **faisla** mein badalti hai: kaunsi hypothesis test karne layak hai, kaunse
signals ek hi baat hain aur kaunse alag, kis regime aur horizon par edge tikta hai, cost
ke baad kitna bachta hai, aur portfolio par kitna size dena chahiye.

Teen cheezein is layer mein lazmi hain, warna baqi sab bekar hai:

1. **Evidence pehle, trade baad mein.** Forecast ek probability hai, strategy nahi. Koi
   bhi signal strategy sirf tab banta hai jab walk-forward test random-walk baseline ko
   maat de aur cost ke baad net edge bachay. Aaj `06.09` ka `skill_vs_random_walk` EURUSD
   par −0.014 / −0.063 / −0.153 aur gold par +0.004 / −0.002 / +0.069 hai — yani abhi koi
   validated directional edge maujood nahi, aur gate ka default jawab `no_trade` hai.
2. **Cost aur risk limit constraint hain, suggestion nahi.** Sizing forecast distribution
   se aata hai, "confidence" se nahi; portfolio construction exposure, correlation, VaR
   aur cost ko respect karti hai; limit toota to trade block.
3. **Routing alag hai fusion se.** Signal ko kis haalat mein chalna hai — regime, horizon,
   change-point — woh alag record hai, taake ek strategy ko universal na samjha jaye.

Layer 07 ka final output **trade intent** hai. Layer 08 (Risk, Execution & Trade
Lifecycle) usay pre-trade risk check aur order mein badalti hai. Yeh layer khud order
nahi bhejti, na account equity hold karti hai.

## Is group ki components

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_hypothesis_registry/` | Strategy hypothesis ka pre-registered record aur discovery | `implemented` |
| 02 | `02_research_protocol/` | Walk-forward validation, baseline, multiple-testing correction | `implemented` |
| 03 | `03_signal_fusion/` | Validated signals ka fusion aur redundancy filter | `implemented` |
| 04 | `04_strategy_library/` | Versioned strategy specifications | `implemented` |
| 05 | `05_regime_routing/` | Regime, horizon aur change-point routing | `implemented` |
| 06 | `06_cost_model/` | Spread, slippage, carry — cost aur breakeven edge | `implemented` |
| 07 | `07_position_sizing/` | Calibrated distribution se size, risk budget | `implemented` |
| 08 | `08_portfolio_construction/` | Exposure accounting aur portfolio target | `implemented` |
| 09 | `09_risk_limits/` | Exposure, correlation, VaR/CVaR limits aur verdict | `implemented` |
| 10 | `10_decision_gate/` | Forecast + abstention se final trade intent ya `no_trade` | `implemented` |

## Data reality — kya maujood hai, kya nahi

| Cheez | Halat |
|---|---|
| EURUSD aur gold daily bars | **Maujood**, 1500 bars (2022 se) |
| Layer 06 forecast (06.09) | **Maujood**, magar **skill vs random walk ≤ 0** — EURUSD −0.014 / −0.063 / −0.153, gold +0.004 / −0.002 / +0.069; koi validated directional edge nahi |
| 06.10 abstention | **Scaffolded** — contract maujood, implementation in flight |
| 06.08 scenarios | **Scaffolded** |
| Spread | Gold **maujood** (0.55 bps, 200 bars ek session); EURUSD record nahi → conservative 1 bp default (`06_cost_model` mein `estimated` flag ke saath) |
| Slippage / market impact | **Gold only** (`02_microstructure/08_market_impact/curves/XAUUSD.json`) |
| Carry / swap aur forward | EURUSD **maujood** (`04_rates/03_fx_forward/`, `06_forecasting/05_carry_premium/`); gold `no_rate_benchmark` |
| Cross-asset correlation | **Maujood** (`04_rates/07_cross_asset/`, monthly, 57 obs) |
| Seasonality tested patterns | **Maujood** — dono instruments par `edges_found: []` |
| Multi-pair cross-section | **Nahi** — sirf EURUSD aur gold (06.06 coverage 1/45) |
| Options / implied distribution | **Nahi** — `04.04`/`04.05` blocked |
| Live track record / fills / account equity | **Nahi** — execution Layer 08 ka kaam; sizing risk % par hogi, equity input |

Jahan data nahi hai, wahan verdict `unavailable` / `no_trade` hai — number nahi.

## Implementation order

`01` → `02` → `06` → `03` → `04` → `05` → `09` → `07` → `08` → `10`

Wajah: `01` registry sirf metadata hai. `02` validation protocol maujood daily bars par
khara ho jata hai (verdict aaj `rejected`/`thin` aayega — yahi sach hai). `06` cost model
ke liye gold ka spread aur EURUSD ka carry maujood hai; EURUSD spread default se. `03`
fusion aur `04` strategy library ki mechanics ban jati hain magar validated signal feed
khali hogi. `05` routing `06.02` regime, `06.03` change-point aur `06.09` ke `by_regime`
par khari hai. `09` risk limits policy definition hai — deterministic, kisi signal par
nahi. `07` sizing ko `06.10` abstention chahiye (in flight). `08` portfolio `07` aur `09`
ka consumer hai. `10` gate sab ka consumer hai — aakhir mein.

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Hypothesis records | `01_hypothesis_registry/registry/<hypothesis_id>.json` |
| Validation result | `02_research_protocol/validation/<hypothesis_id>/<date>.json` |
| Fused view | `03_signal_fusion/fusion/<instrument>/<date>.json` |
| Strategy specs | `04_strategy_library/library/<strategy_id>.json` |
| Regime routing | `05_regime_routing/routing/<instrument>/<date>.json` |
| Cost model | `06_cost_model/cost/<instrument>/<date>.json` |
| Position sizing | `07_position_sizing/sizing/<instrument>/<date>.json` |
| Portfolio target | `08_portfolio_construction/portfolio/<date>.json` |
| Risk limit verdict | `09_risk_limits/limits/<date>.json` |
| Trade intent (final) | `10_decision_gate/decision/<instrument>/<date>.json` |

Har record `_shared/records.py` ke envelope se guzarta hai —
[record-envelope](../_shared/contracts/record-envelope.md).

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| Forecast ko strategy samajh lena | Validation gate: random-walk baseline + net-of-cost edge |
| Data mining / multiple testing | Pre-registration (`01`), corrected threshold (`02`), rejected bhi yaad |
| Ek hi bet ko kai signals se count karna | `03` correlation-aware redundancy filter |
| Cost ko ignore karna | `06` har verdict se pehle; gross Sharpe verdict nahi deta |
| Over-sizing "high confidence" par | `07` fractional Kelly + vol target; skill ≤ 0 → size 0 |
| Har trade theek, portfolio limit toota | `08` exposure + `09` limits; limit verdict binding |
| Regime badalne par strategy andhi | `05` regime routing; thin cell → `off` |
| Abstention ko bypass karna | `10` deterministic gate: `no_trade` hard rule |
| Horizon merge | Har output horizon tag ke saath; horizons alag |

## Status

`scaffolded` — 10 contracts likhe hue hain, implementation order upar likhi hai.
