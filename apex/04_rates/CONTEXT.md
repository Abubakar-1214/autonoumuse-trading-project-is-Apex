---
title: 04 — Rates, Curve aur Market Pricing
layer: 04
status: in_progress
updated: 2026-12-19
---

# 04 — Rates, Curve aur Market Pricing

## Is layer ka kaam

Yeh layer **market ki pricing** padhti hai: curve, forward points, options, volatility,
cross-asset beta, dollar funding. Layer 03 kehta hai economy aur policy ka raasta kya
hai; yeh layer kehti hai market ne us raaste ke liye **kya qeemat lagayi hai** — aur
dono ke darmiyan jo farq hai wahi asli signal hai.

Is layer ka sab se bara khatra yeh hai ke market pricing ko **forecast** samajh liya
jaye. Pricing ek price hai, opinion nahi: usme risk premium, liquidity premium aur
positioning ghusi hui hoti hai. Isliye har output mein woh cheezein alag likhi jayengi.

## Is group ki components

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_yield_curve/` | Curve level, slope aur real vs breakeven split | `implemented` |
| 02 | `02_cross_currency_basis/` | Funding stress aur cross-currency basis | `scaffolded` |
| 03 | `03_fx_forward/` | Forward points, carry aur CIP deviation | `implemented` |
| 04 | `04_options_surface/` | Strike-wise implied vol, skew, butterfly | `scaffolded` |
| 05 | `05_implied_distribution/` | Options se implied distribution | `scaffolded` |
| 06 | `06_volatility/` | Realized vol, jumps aur vol regime | `implemented` |
| 07 | `07_cross_asset/` | Equity, credit, commodity ke saath beta | `implemented` |
| 08 | `08_dollar_funding/` | Global dollar funding cycle | `implemented` |
| 09 | `09_risk_appetite/` | Safe-haven flows aur risk on/off | `implemented` |
| 10 | `10_intervention/` | Central bank intervention aur reserve flows | `scaffolded` |

## Data reality — kya maujood hai, kya nahi

Layer 04 sab se zyada "market ka andar ka nazara" hone ka dawa karta hai, is liye yeh
table pehle.

| Cheez | Halat |
|---|---|
| Government yields (FRED: DGS10, DGS2, DFII10, T10YIE) | **Maujood**, monthly end-of-period, live capture (71 obs, 2021-01 se) |
| Euro-area AAA spot rates (ECB `YC`) | **Maujood**, keyless; 10y aur 2y |
| OIS / rate futures / SONIA-ESTR curves | **Maujood nahi** — is liye curve government yields par hai, OIS par nahi |
| FX forward points / swap points | **Koi approved source nahi** — broker se aaye to CIP test ho sakta hai |
| FX options / implied vol surface | **Koi approved source nahi** — skew aur butterfly abhi nahi |
| Cross-currency basis | **Maujood nahi** — basis ke bina funding stress sirf proxy se |
| Intervention / reserve flows | **Maujood nahi** — IMF/central bank reserve data capture nahi hui |

Jahan data nahi hai, wahan verdict `unavailable` hai — number nahi. Aur jahan sirf
proxy hai, wahan record kehta hai ke proxy hai.

## Implementation order

`01` → `09` → `07` → `06` → `08` → `03` → `02` → `04` → `05` → `10`

Wajah: `01` aaj maujood data par pura ban jata hai. `09` aur `07` FRED ke VIX, S&P,
credit spread, gold aur DXY se ban sakte hain. `06` ka implied hissa nahi hai, magar
mt5 ticks se realized vol aur jumps nikal sakte hain. `08` SOFR/DFF se aada banega,
basis ke bagair adhoora. `03`/`02` ko forward points aur basis chahiye — dono nahi.
`04`/`05` ko options chain chahiye, `10` ko intervention data — teeno blocked.

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Curve state | `01_yield_curve/curve/<currency>/<date>.json` |
| Basis state | `02_cross_currency_basis/basis/<pair>/<date>.json` |
| Forward/carry state | `03_fx_forward/forward/<pair>/<date>.json` |
| Vol surface | `04_options_surface/surface/<pair>/<date>.json` |
| Implied distribution | `05_implied_distribution/distribution/<pair>/<date>.json` |
| Realized vol / jumps | `06_volatility/vol/<instrument>/<date>.json` |
| Cross-asset betas | `07_cross_asset/betas/<date>.json` |
| Funding state | `08_dollar_funding/funding/<date>.json` |
| Risk appetite | `09_risk_appetite/risk/<date>.json` |
| Intervention evidence | `10_intervention/flows/<currency>/<date>.json` |

Har record `_shared/records.py` ke envelope se guzarta hai —
[record-envelope](../_shared/contracts/record-envelope.md) — taake Layer 06 inhein
numbers ki tarah padh sake, prose ki tarah nahi.

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| Market pricing ko unbiased forecast samajhna | Risk premium aur liquidity annotate karna |
| Nominal yield ko seedha currency-positive samajhna | Real vs breakeven decomposition |
| Skew ko direction ka signal banana | Skew vol ka price hai, spot ka nahi |
| Correlation ko permanent samajhna | Rolling windows aur regime split |
| Basis ya forward ko arbitrage samajh kar trade karna | Counterparty, funding aur settlement risk |

## Layer 03 se farq

Layer 03 kehta hai *"economy aur policy ka raasta yeh hai"*, Layer 04 kehta hai
*"market ne us raaste ke liye yeh qeemat lagayi hai"*. Dono ka farq hi woh cheez hai
jo Layer 06 use karegi — magar farq sirf tab matlab rakhta hai jab dono ek hi
`as_of` par hon. Isliye is layer ka har record apna `as_of` aur data ki age saath
rakhta hai.

## Status

`in_progress` — **6 of 10 implemented**: `01_yield_curve`, `03_fx_forward` (swap leg),
`06_volatility`, `07_cross_asset`, `08_dollar_funding`, `09_risk_appetite`.

Baqi 4 source ke intezaar mein hain, aur har ek ka blocker uske CONTEXT.md mein verified
reason ke saath likha hai — guess nahi:

| Component | Kya chahiye |
|---|---|
| `02_cross_currency_basis` | Interbank FX swap quotes + dono taraf OIS (broker swap se basis aur markup alag nahi hote) |
| `04_options_surface` | FX options chain (strikes, expiries) — paid; CME settlement ka licence verify nahi hua |
| `05_implied_distribution` | `04` par depend karta hai |
| `10_intervention` | COFER + central bank reserve statements (disclosure lag, valuation-adjusted method chahiye) |
