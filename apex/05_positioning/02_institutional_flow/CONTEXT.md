---
title: 05.02 — Institutional Flow Proxy Intelligence
component: institutional_flow
layer: 05
status: implemented
updated: 2026-12-19
---

# 05.02 — Institutional Flow Proxy Intelligence

## Kaam

Fund flows, ETF flows, futures positions aur public portfolio data se institutional demand ke imperfect proxies banana.

## Reads

| Input | Path |
|---|---|
| Euro FX COT history (CFTC TFF) | `../../tests/fixtures/cftc_cot_eurfx_history.json` |
| Gold COT history (CFTC legacy) | `../../tests/fixtures/cftc_cot_gold_history.json` |
| EURUSD / gold daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` |
| Fund / ETF flow reports | abhi koi licensed source nahi |

## Does

- Weekly net position change (contracts) ko **USD notional** mein badalna: CME EURO FX €125,000/contract, COMEX gold 100 oz/contract
- Category-wise label: `adding` / `reducing` / `flat`
- Institutional net notional ka total
- Har record mein `proxy: true` aur teen `alternatives`

## Writes

| Output | Path |
|---|---|
| Flow proxy state | `flows/<contract>/<date>.json` |

## Check

- Proxy stability
- Out-of-sample usefulness

## Failure modes

| Kya | Rok |
|---|---|
| Proxy ko actual spot FX flow keh dena | `proxy: true` + `alternatives` har record mein |
| Net position change ko gross flow samajhna | `limits.gross_vs_net` |
| Notional ko execution price samajhna | `price_used` field + `alternatives` |
| ETF flows ko FX flows samajhna | ETF source hi nahi; coverage note |

## Code

| File | Kaam |
|---|---|
| `institutional_flow.py` | `FlowSpec`, `net_by_category`, `iso_week`, `weekly_positions`, `weekly_prices`, `notional_usd`, `category_flow`, `flow_state` |
| `../../_tools/run_flow_proxy.py` | COT + bars se flow proxy (`flows/<contract>/<date>.json`) |

## Evidence — 2026-12-19

```
EUR_FX: 102 weeks ['2025-W02', '2026-W51'] | spec CME EURO FX
  asset_manager    adding    +94585 contracts (4w) =  12,610,426,894 USD @ 1.06659
  dealer           reducing  -72063 contracts (4w) =  -9,607,709,396 USD @ 1.06659
  leveraged_money  reducing   -2637 contracts (4w) =    -351,574,729 USD @ 1.06659
  other_reportable reducing  -24299 contracts (4w) =  -3,239,633,801 USD @ 1.06659
  institutional net notional: 2,651,142,769 USD

GOLD: 129 weeks ['2024-W27', '2026-W51'] | spec COMEX gold
  commercial       adding    +3375 contracts (4w) =   1,234,226,362 USD @ 3656.967
  non_commercial   adding    +2425 contracts (4w) =     886,814,498 USD @ 3656.967
  institutional net notional: 2,121,040,860 USD
```

Yeh component position ko **paise** mein badalta hai, aur isi se pata chalta hai ke number
kitna bara hai. EUR futures par 4 hafton mein asset managers ne **94,585 contracts** jore —
CME ke €125,000 contract size aur EURUSD 1.06659 par yeh **$12.6bn** notional hai. Dealers
ne isi arse mein **−72,063 contracts (−$9.6bn)** kam kiye, aur leveraged money ne **−2,637
contracts (−$352m)**.

Notional is comparability ke liye zaroori hai: 2,637 contracts aur 94,585 contracts dono
"contracts" hain, magar paise mein farq $352m vs $12.6bn ka hai.

Aur wohi cheez jo record ke andar likhi hai: yeh **proxy** hai. Net position price move se
bhi badalti hai (mark-to-market), futures positioning spot FX ka chhota hissa hai, aur
notional maujooda price par hai — us waqt ke execution price par nahi. `alternatives` field
teeno likhta hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| ETF / mutual fund flows | Licensed data hai; koi approved source nahi |
| Gross flows (long aur short alag) | COT sirf net deta hai — `gross_vs_net` limit |
| Spot FX flow | Futures-only report |
| Actual execution prices | Notional `price_used` par mark hota hai |

## Status

`implemented` — 21 tests, jin mein 5 asli captures par (`TestRealCapture`). Ek test pin karta
hai ke notional ka sign contracts ke sign se match kare — `adding` par positive, `reducing`
par negative, kyunke yeh do numbers alag alag sources (COT vs price) se aate hain.
