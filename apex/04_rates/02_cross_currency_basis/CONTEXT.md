---
title: 04.02 — Cross-Currency Basis Intelligence
component: cross_currency_basis
layer: 04
status: scaffolded
updated: 2026-12-19
---

# 04.02 — Cross-Currency Basis Intelligence

## Kaam

Covered interest parity se inheraaf aur funding pressure — basis level, uska badalna, aur stress indicators.

## Reads

| Input | Path |
|---|---|
| FX swaps / cross-currency swaps | abhi koi source nahi |
| OIS curves | abhi koi source nahi |

## Does

- Basis level aur uska 1-week/1-month change
- Funding stress: basis ka volatility aur uska regime
- Balance-sheet aur credit context ke bagair basis ko "free arbitrage" na samajhna

## Writes

| Output | Path |
|---|---|
| Basis state | `basis/<pair>/<date>.json` |

## Check

- Basis reconstruction accuracy
- Stress detection

## Failure modes

| Kya | Rok |
|---|---|
| Nominal move ko seedha currency-positive samajhna | Real yield / breakeven decomposition |
| Correlation ko permanent samajhna | Rolling windows aur regime segmentation |
| Implied/forward numbers ko forecast samajhna | Context aur risk evidence ke tor par label karna |

## Status

`scaffolded`


> **Note.** Blocked: FX swap ya cross-currency swap quotes ka koi approved source nahi.

## Blocker — 2026-12-19 par dobara check kiya

`03_fx_forward` ne broker swap naap kar dikhaya ke CIP deviation aur broker markup
**alag nahi kiye ja sakte**: EURUSD par swap long −1.95%/yr hai jabke rate differential
−1.59%/yr, yani −36bp farq — magar yeh basis hai ya markup, record nahi keh sakta. Usi
number ko basis kehna galat hoga, is liye yeh component **band** hai.

Unblock karne ke liye chahiye: interbank FX swap quotes (1W, 1M, 3M, 6M, 12M) EUR/USD ke
liye, dono taraf ke OIS (USD SOFR OIS, EUR €STR OIS) ke saath.
