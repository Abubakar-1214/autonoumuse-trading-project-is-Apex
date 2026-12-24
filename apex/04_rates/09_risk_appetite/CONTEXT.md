---
title: 04.09 — Safe-Haven and Risk-Appetite Intelligence
component: risk_appetite
layer: 04
status: implemented
updated: 2026-12-19
---

# 04.09 — Safe-Haven and Risk-Appetite Intelligence

## Kaam

Risk appetite ka level aur safe-haven behaviour — kaun kis regime mein bid leta hai.

## Reads

| Input | Path |
|---|---|
| VIX (FRED VIXCLS) | `../../tests/fixtures/fred_vix.json` |
| Credit spread (FRED BAMLC0A0CM) | `../../tests/fixtures/fred_credit.json` |
| S&P 500 (FRED SP500) | `../../tests/fixtures/fred_sp500.json` |
| Broad dollar (FRED DTWEXBGS) | `../../tests/fixtures/fred_dxy.json` |
| Gold daily bars (MT5 `XAUUSDm`) | `../../tests/fixtures/mt5_xauusd_d1.json` |

## Does

- Risk appetite state: vol, credit aur equity momentum ka **majority vote** (blend nahi)
- Safe-haven score: `mean return in stress months - mean return in calm months`
- Stress ko **episodes** mein ginna, mahinon mein nahi — aur episode hit rate
- Kam az kam 3 episodes na hon to ranking **withhold**

## Writes

| Output | Path |
|---|---|
| Risk state | `risk/<date>.json` |

## Check

- Regime classification
- Haven ranking stability

## Failure modes

| Kya | Rok |
|---|---|
| Aik stress episode se haven ka darja tay karna | `min_episodes = 3`, warna `ranked: false` |
| Correlation ko permanent samajhna | Per-episode hit rate score ke saath report hota hai |
| "Gold haven hai" jaise folk claims | Score bolta hai, claim nahi — aur window record mein hai |
| Vol level ko absolute samajhna | Regimes isi capture ke quantiles hain, `limits.bands` kehta hai |

## Code

| File | Kaam |
|---|---|
| `risk_appetite.py` | `RiskSpec`, `parse_fred`, `monthly_from_bars`, `quantile`, `regime`, `returns`, `appetite`, `stress_months`, `defensive_score`, `haven_ranking`, `risk_state` |
| `../../_tools/run_risk.py` | FRED + MT5 captures se risk state (`risk/<date>.json`) |

## Evidence — 2026-12-19

```
as of 2026-12-19 | VIX 21.85
appetite risk_off (agreement 0.67)
  volatility        21.85    normal -> neutral
  credit            0.96     wide   -> risk_off
  equity_momentum  -4.44     down   -> risk_off
haven ranking (6 episodes, 57 months compared)
  dollar   score +1.87 (stress +1.78 vs calm -0.09) hit 0.50 -> conditional_haven
  gold     score -5.57 (stress -3.64 vs calm +1.93) hit 0.00 -> risk_asset
  equity   score -6.51 (stress -3.98 vs calm +2.52) hit 0.00 -> risk_asset
```

Yeh woh nateeja hai jo folk wisdom ke **khilaf** jata hai, aur isi liye important hai.
2022-02 se 2026-12 tak ke capture mein gold ne **6 stress episodes mein se 0 mein**
positive return diya; stress mahinon mein uska ausat **−3.64%** tha jabke calm mahinon
mein **+1.93%**. Yani is window mein gold haven **nahi** tha — woh risk asset ki tarah
behave kiya. Haven dollar tha, magar woh bhi `conditional` hai (hit rate 0.50, yani
6 mein se 3 episodes), is liye usay permanent haven kehna ghalat hoga.

Appetite `risk_off` hai magar **agreement 0.67** ke saath — VIX apni history ke hisaab
se `normal` hai (21.85), credit `wide` hai aur equity momentum negative. Yeh farq
matters karta hai: "VIX dara hua hai" kehna galat hota, jabke credit aur equity dono
risk-off keh rahe hain. Isi liye appetite blend nahi, majority vote hai — aur majority
na banne par `mixed` aata hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| JPY / CHF haven behaviour | Capture nahi hui — ranking unke bagair hai, aur `limits.missing` yeh likhta hai |
| Gold as institutional bar | Sirf ek broker ka `XAUUSDm` D1 — spot proxy, ETF flows nahi |
| Implied vol surface | FX options source nahi; VIX equity vol ka proxy hai |
| Absolute regime thresholds | Bands isi capture ke quantiles hain (relative, absolute nahi) |

## Status

`implemented` — 23 tests, jin mein 8 asli captures par (`TestRealCapture`), aur ek
guard test jo pin karta hai ke **ek** stress episode se haven ka darja tay na ho.
