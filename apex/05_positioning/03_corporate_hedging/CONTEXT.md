---
title: 05.03 — Corporate Hedging Intelligence
component: corporate_hedging
layer: 05
status: implemented
updated: 2026-12-20
---

# 05.03 — Corporate Hedging Intelligence

## Kaam

Importers/exporters ki possible hedging needs, seasonal payments aur hedge timing assess karna.

## Reads

| Input | Path |
|---|---|
| Euro-area goods & services balance (ECB BoP) | `../../tests/fixtures/ecb_bop_gs.csv` |
| Payment seasons / calendar | `../../01_integrity/08_trading_calendar/` |
| External balance state | `../../03_macro/08_external_balance/` |

## Does

- Monthly seasonal profile: har calendar month ka mean aur stdev goods & services balance
- Hedging windows: sab se bade |mean| wale mahine (top third)
- Biggest/smallest month ka ratio — seasonality kitni mazboot hai
- `staleness_days` aur verdict `usable_profile` / `stale_input`
- Direction sirf **low confidence hypothesis** ke tor par — fact ke tor par nahi

## Writes

| Output | Path |
|---|---|
| Hedging hypothesis | `hedging/<currency>/<date>.json` |

## Check

- Event-window hypothesis calibration

## Failure modes

| Kya | Rok |
|---|---|
| Company-specific confidential flows invent karna | Sirf euro-area aggregate; `limits.aggregate_only` |
| Aggregate trade data se timing ka dawa | `direction.confidence: low` + `why_low` |
| Purani data par profile chalana | `staleness_days` + `stale_input` verdict |
| BoP revision ko real-time samajhna | `limits.revisions`: ek capture, vintage nahi |

## Code

| File | Kaam |
|---|---|
| `hedging.py` | `HedgingSpec`, `parse_bop`, `calendar_month`, `seasonal_profile`, `hedging_windows`, `staleness_days`, `hedging_state` |
| `../../_tools/run_hedging.py` | BoP capture se hedging profile (`hedging/<currency>/<date>.json`) |

## Evidence — 2026-12-20

```
EUR as of 2026-12-20 | 48 months ['2022-01', '2025-12'] | stale 384d -> stale_input
    month 06: mean  +41,896.6 EUR mn (n 4, sd 19817.5)
    month 03: mean  +41,422.5 EUR mn (n 4, sd 16937.3)
    month 07: mean  +38,617.2 EUR mn (n 4, sd 18741.9)
    month 09: mean  +36,092.0 EUR mn (n 4, sd 24365.4)
windows: [3, 6, 7] | biggest/smallest ratio: 2.79
```

Yeh component apna sab se ahem number pehli line mein likhta hai: **`stale 384d ->
stale_input`**. BoP capture 2025-12 par khatam hoti hai aur aaj 2026-12-20 hai — yani poora
seasonal profile ek saal purani data par khara hai. Profile phir bhi dikhta hai (June
+41.9bn, March +41.4bn, July +38.6bn, ratio 2.79), magar verdict `stale_input` hai taake koi
bhi isay aaj ka signal na samjhe.

Yeh farq ahem hai: profile ka *shape* (March/June/July mein bade numbers) structural lagta
hai — 4 saal ka data, har mahine ke 4 observations, aur biggest/smallest ratio 2.79. Magar
*level* purana hai. Isi liye record dono cheezein alag rakhta hai: `profile` (shape) aur
`verdict` (freshness).

Aur direction: `confidence: low` — `why_low` kehta hai ke aggregate balance se company-level
timing nahi nikalta aur flow ka rukh hedge ratios par depend karta hai. Jo cheez humein
nahi pata, usay fact nahi banaya.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Company earnings / disclosure calendars | Koi source nahi; public filings connector nahi |
| Actual hedge ratios | Public nahi |
| Currency-wise trade split | Sirf aggregate goods & services balance capture hua |
| Fresh BoP capture | 2025-12 ke baad ka data capture nahi hua — verdict wohi kehta hai |

## Status

`implemented` — 17 tests, jin mein 5 asli capture par (`TestRealCapture`). Ek test pin karta
hai ke purani capture par verdict **`stale_input`** ho magar profile phir bhi publish ho —
data chhupana bhi galat hai, use fresh batana bhi.
