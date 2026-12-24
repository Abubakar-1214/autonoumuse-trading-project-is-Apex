---
title: 04.08 — Global Dollar and Funding-Cycle Intelligence
component: dollar_funding
layer: 04
status: implemented
updated: 2026-12-19
---

# 04.08 — Global Dollar and Funding-Cycle Intelligence

## Kaam

Dollar ka global level, funding spreads aur liquidity cycle — jo har pair ke background mein hota hai.

## Reads

| Input | Path |
|---|---|
| SOFR (FRED SOFR) | `../../tests/fixtures/fred_sofr.json` |
| Effective Fed funds rate (FRED FEDFUNDS) | `../../tests/fixtures/fred_fedfunds.json` |
| Broad dollar index (FRED DTWEXBGS) | `../../tests/fixtures/fred_dxy.json` |

## Does

- Funding spread: SOFR − EFFR, basis points mein, apne history ke percentile par
- Funding regime: `calm` / `tight` / `stressed`, aur top-decile episodes ke runs
- Dollar cycle: level, 3-mahine momentum aur regime (`weak` / `neutral` / `strong`)
- Cycle verdict: `dollar_squeeze` / `funding_only` / `dollar_only` / `benign` / `mixed`
- Reserve currency status ko **assume** nahi karta — dono dimensions ko alag rakhta hai

## Writes

| Output | Path |
|---|---|
| Dollar/funding state | `funding/<date>.json` |

## Check

- Cycle classification stability

## Failure modes

| Kya | Rok |
|---|---|
| Dollar ko default haven samajhna | `dollar.regime` apni history ke quantiles par, label permanent nahi |
| Positive spread ko khud stress samajhna | Regime percentile par hai, absolute bps par nahi |
| Funding tight ho to dollar strong maan lena | `cycle` dono dimensions alag rakhta hai; `funding_only` alag label hai |
| Monthly data se repo spike dawa karna | `limits.resolution` kehta hai intraday spike isme nahi dikhega |

## Code

| File | Kaam |
|---|---|
| `dollar_funding.py` | `FundingSpec`, `quantile`, `spread_series`, `change`, `funding_regime`, `episodes`, `dollar_regime`, `cycle`, `funding_state` |
| `../../_tools/run_funding.py` | FRED captures se funding state (`funding/<date>.json`) |

## Evidence — 2026-12-19

```
as of 2026-12-19 | policy 3.88% (+25.0bp 3m) | SOFR 4.03%
spread +15.00bp | p0.90 of 71 months | stressed (episodes 8, threshold +15.00bp)
dollar 124.3334 (strong, 3m +5.77%)
cycle: dollar_squeeze — broad dollar strong aur funding tight — squeeze setup
```

Yeh ek **boundary case** hai aur usay boundary case kehna zaroori hai: SOFR EFFR se
**+15bp** ooper hai, jo bilkul p90 threshold par baithta hai (percentile 0.90). Yani
"stressed" label ek decimal ke fishar par hai — 14bp par woh `tight` hota. Record
percentile aur threshold dono deta hai taake koi bhi label ko akela na padhe.

Jo cheez isme mazboot hai woh dollar ka hissa hai: broad dollar 124.33 par hai, 3
mahine mein **+5.77%**, apni history ke top tercile mein. Funding tight + dollar strong
= `dollar_squeeze`, aur yeh woh background hai jo har pair par asar dalta hai — magar
sirf background, kisi ek pair ka verdict nahi.

Policy rate 3 mahine mein **+25bp** hai, jo `05_communication` ke ECB cross-check ke
saath padha jata hai (wahan ECB statement +25bp kehta hai magar DFR series flat thi —
woh conflict wahan record hai, yahan Fed ki series consistent hai).

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Cross-currency basis (EUR/USD, JPY/USD) | Capture nahi hui — "global dollar shortage" ka dawa iske bagair nahi |
| Bank reserves (WRESBAL), reverse repo | Capture nahi hue |
| Commercial paper / CD rates | Capture nahi hue |
| IORB | Policy rate EFFR hai, IORB nahi |
| Intraday repo spike detection | Monthly end-of-period — Sep-2019 jaisa spike is resolution par nahi dikhega |

## Status

`implemented` — 21 tests, jin mein 5 asli FRED captures par (`TestRealCapture`). Ek test
asli bug pakadta hai: `cycle()` ke `mixed` branch mein `why` set hi nahi hota tha, is
liye dono dimensions neutral hone par `UnboundLocalError` aata — ab woh branch bhi wajah
deti hai.
