---
title: 04.07 — Cross-Asset Dependency Intelligence
component: cross_asset
layer: 04
status: implemented
updated: 2026-12-19
---

# 04.07 — Cross-Asset Dependency Intelligence

## Kaam

Equities, credit, commodities, rates aur dollar ke darmiyan rishte — aur unka regime ke hisaab se badalna.

## Reads

| Input | Path |
|---|---|
| EURUSD daily bars (MT5 `EURUSDm`) | `../../tests/fixtures/mt5_eurusd_d1_long.json` |
| S&P 500 (FRED SP500) | `../../tests/fixtures/fred_sp500.json` |
| Credit spread (FRED BAMLC0A0CM) | `../../tests/fixtures/fred_credit.json` |
| Broad dollar (FRED DTWEXBGS) | `../../tests/fixtures/fred_dxy.json` |
| US 10y (FRED DGS10) | `../../tests/fixtures/fred_dgs10_monthly.json` |
| Gold daily bars (MT5 `XAUUSDm`) | `../../tests/fixtures/mt5_xauusd_d1.json` |
| VIX — risk-off mahine | `../../tests/fixtures/fred_vix.json` |

## Does

- Har driver ke saath correlation aur **beta** (beta slope hai, correlation nahi)
- Rolling windows (12 mahine) mein sign ki stability aur flips
- Risk-off vs risk-on regimes mein correlation ka sign
- Verdict: `stable` / `regime_dependent` / `unstable` — aur wajah

## Writes

| Output | Path |
|---|---|
| Dependency state | `dependency/<pair>/<date>.json` |

## Check

- Correlation stability
- Out-of-sample explanatory value

## Failure modes

| Kya | Rok |
|---|---|
| Correlation ko permanent samajhna | Rolling windows + sign flips + regime split |
| Kamzor r ko evidence samajhna | `strength_floor = 0.3` |
| Regime ka undha lagana | Risk-off/risk-on sign mukhtalif ho to `regime_dependent` |
| Different windows ko compare karna | Har driver apne overlap par align hota hai, global nahi |
| Beta ko wajah samajhna | `limits.not_causal` har record mein |

## Code

| File | Kaam |
|---|---|
| `cross_asset.py` | `CrossAssetSpec`, `returns`, `align`, `pearson`, `beta`, `rolling_correlations`, `stability`, `dependency` |
| `../../_tools/run_cross_asset.py` | Matched FRED/MT5 captures se dependency state (`dependency/<pair>/<date>.json`) |

## Evidence — 2026-12-19

```
EURUSD as of 2026-12-19 | 57 months ['2022-04', '2026-12']
  equity   r +0.376  beta +0.185  rolling +0.73/-0.27  flips 2 -> regime_dependent
  credit   r +0.088  beta +0.025  rolling +0.65/-0.35  flips 1 -> unstable
  dollar   r -0.919  beta -1.190  rolling +0.00/-1.00  flips 0 -> stable
  gold     r +0.541  beta +0.226  rolling +1.00/-0.00  flips 0 -> stable
  us_10y   r -0.534  beta -0.149  rolling +0.02/-0.98  flips 2 -> stable
usable drivers: dollar, gold, us_10y
```

Do nateeje is table mein ahem hain.

Pehla: **equity ka r +0.376 hai — magar woh `stable` nahi hai.** Poore capture par
relation mazboot dikhta hai, lekin rolling windows mein sign sirf **73%** dafa barqarar
raha (floor 75%), aur do dafa palta. Jo shakhs poore sample ka r dekh kar "EURUSD risk-on
asset hai" kehta, woh us 27% waqt par undha khara hota. Isi liye `strength_floor` akela
kaafi nahi — `stability_floor` bhi chahiye.

Doosra: **dollar r −0.919, beta −1.190, zero flips.** Beta 1 se bara hai kyunke broad
index mein EUR ka wazan ~57% hai magar EUR ki vol index se zyada — is liye EURUSD index
ke saath 1:1 se zyada hilta hai. Yeh woh number hai jo hedge ratio deta hai, aur woh
correlation se nahi, regression se aata hai.

Teesra: **US 10y r −0.534** — yani US long yields neeche aayen to EURUSD oopar. Yeh
"higher yields = stronger currency" ki folk kahawat ke khilaf hai, aur wajah wohi hai jo
`01_yield_curve` kehta hai: yield kis cheez se badh rahi hai, us par matlab depend karta
hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| EUR ka credit default swap | Capture nahi hua, is liye credit driver sirf US IG spread hai |
| JPY / CHF / EM crosses | Bars capture nahi; dependency sirf EURUSD par |
| Daily-level dependency | Monthly overlap liya gaya hai (57 mahine), daily noise ke bajaye |
| Granger / lead-lag | Sirf contemporaneous relation; lead-lag `02_microstructure/07_price_discovery` ka kaam hai |

## Status

`implemented` — 18 tests, jin mein 7 asli captures par (`TestRealCapture`). Ek test
pin karta hai ke equity ko **permanent relation accept na kiya jaye** — wohi cheez jo
yeh component rokne ke liye bana hai.
