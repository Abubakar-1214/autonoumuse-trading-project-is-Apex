---
title: 06 — Market State, Regime aur Forecasting
layer: 06
status: scaffolded
updated: 2026-12-20
---

# 06 — Market State, Regime aur Forecasting

## Is layer ka kaam

Layers 02-05 batati hain ke market mein kya ho raha hai. Yeh layer usay **market ki samajh**
mein badalti hai: kis horizon par kya state hai, kaunsa regime chal raha hai, kya badal raha
hai, aur us par **probability** kya hai.

Do cheezein is layer mein lazmi hain, warna baqi sab bekar hai:

1. **Horizon** — "EURUSD upar jayega" ek adhoora jumla hai. Kis horizon par? 1 hafte par
   momentum upar ho sakta hai jab 12 mahine par valuation neeche keh rahi ho. Har output
   horizon tag ke saath aata hai aur horizons ko merge nahi kiya jata.
2. **Calibration** — "70% confidence" ka matlab tab hai jab historically 70% dafa woh sach
   hua ho. Yeh layer apni calibration **khud** naapti hai aur baseline (random walk) ke
   saath compare karti hai.

Aur teesri cheez jo aksar chhoot jati hai: **abstention**. Jab data stale ho, models
disagree karein, ya calibration toot jaye to jawab `no_trade` hai — opinion nahi.

## Is group ki layers

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_multi_timeframe/` | Har horizon ka alag state | `implemented` |
| 02 | `02_market_regime/` | Trending/ranging × vol regime, transition alert | `implemented` |
| 03 | `03_change_point/` | Structural break detection | `implemented` |
| 04 | `04_trend_momentum/` | Trend, momentum aur reversal alag hypotheses | `implemented` |
| 05 | `05_carry_premium/` | Carry aur crash risk | `implemented` |
| 06 | `06_currency_strength/` | Currency strength vector | `implemented` |
| 07 | `07_mechanism/` | Causal channel checklist | `implemented` |
| 08 | `08_scenarios/` | Scenario tree, triggers ke saath | `implemented` |
| 09 | `09_calibration/` | Probabilistic forecast + calibration | `implemented` |
| 10 | `10_abstention/` | Uncertainty decomposition aur no-trade policy | `implemented` |

## Data reality — kya maujood hai, kya nahi

| Cheez | Halat |
|---|---|
| EURUSD aur gold daily bars | **Maujood**, 1500 bars (2022 se) |
| Intraday bars | **Thin** — M1 15,000 bars EURUSD (13 din), gold 200 bars |
| Vol, curve, carry, positioning | **Maujood** — Layers 04 aur 05 se |
| Multi-pair cross-section | **Nahi** — sirf EURUSD, broad dollar aur gold |
| Options / forward points | **Nahi** — Layers 04 ke blocked components |
| Forecast history (live) | **Nahi** — calibration walk-forward se hogi, live track record nahi |

## Implementation order

`01` → `02` → `04` → `09` → `10` → `08` → `03` → `05` → `07` → `06`

Wajah: pehle state aur regime (jo sirf bars maangte hain), phir trend/momentum, phir
calibration (jo pichhle teeno par khari hai), phir abstention (jo calibration par), phir
scenarios. `03`/`05`/`07`/`06` ke inputs adhoore hain — woh `unavailable` fields ke saath
aayenge.

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Horizon states | `01_multi_timeframe/state/<pair>/<date>.json` |
| Regime state | `02_market_regime/regime/<pair>/<date>.json` |
| Change-point report | `03_change_point/changepoint/<instrument>/<date>.json` |
| Trend/momentum state | `04_trend_momentum/trend/<pair>/<date>.json` |
| Carry state | `05_carry_premium/carry/<pair>/<date>.json` |
| Strength vector | `06_currency_strength/strength/<date>.json` |
| Mechanism map | `07_mechanism/mechanism/<pair>/<date>.json` |
| Scenario tree | `08_scenarios/scenarios/<pair>/<date>.json` |
| Forecast + calibration | `09_calibration/forecast/<pair>/<date>.json` |
| Uncertainty + abstention | `10_abstention/uncertainty/<pair>/<date>.json` |

Har record `_shared/records.py` ke envelope se guzarta hai —
[record-envelope](../_shared/contracts/record-envelope.md).

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| Horizon merge karna | Har output par horizon tag, alag evaluation |
| Regime ko baad mein label karna | Sirf point-in-time features |
| 70% confidence ka hit rate 70% na hona | Walk-forward coverage + Brier |
| Plausible kahani ko probability samajhna | Likelihood realized quantiles se |
| Stale data par forecast | Abstention policy deterministic |

## Status

`scaffolded` — 10 contracts likhe hue hain, implementation order upar likhi hai.
