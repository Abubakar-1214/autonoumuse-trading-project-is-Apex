---
title: 05.09 — Event Contagion and Spillover Intelligence
component: contagion_spillover
layer: 05
status: implemented
updated: 2026-12-19
---

# 05.09 — Event Contagion and Spillover Intelligence

## Kaam

Ek mulk ya asset ka shock doosre currencies/regions tak kaise phail sakta hai, isko model karna.

## Reads

| Input | Path |
|---|---|
| EURUSD daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json` |
| Gold daily bars (MT5) | `../../tests/fixtures/mt5_xauusd_d1.json` |
| S&P 500, VIX, broad dollar, US 10y (FRED) | `../../tests/fixtures/fred_*.json` |
| Cross-asset dependency | `../../04_rates/07_cross_asset/` |

## Does

- Har directed pair par **calm beta**, **shock beta** aur **amplification** (shock / calm)
- Shock = source ka top 15% mahina (magnitude ke hisaab se)
- Half-sample stability: dono halves mein same sign, warna `unstable_sample`
- Numeraire aur definitional overlap flags — discovery aur mechanics alag
- Transmitters ka ranking (sum |shock beta|)

## Writes

| Output | Path |
|---|---|
| Spillover map | `spillover/<date>.json` |

## Check

- Spillover forecast calibration

## Failure modes

| Kya | Rok |
|---|---|
| Static network ko changing crisis dynamics par apply karna | Rolling halves; sign flip par `unstable_sample` |
| Correlation ko transmission samajhna | Shock beta vs calm beta, aur `limits.not_a_forecast` |
| Dollar ka asar discovery samajhna | `numeraire_shared` flag: DXY se USD-denominated assets tak |
| DXY↔EURUSD ko link samajhna | `definitional_overlap` flag |
| Ek crisis se network banana | Har link par shock months ka count |

## Code

| File | Kaam |
|---|---|
| `spillover.py` | `SpilloverSpec`, `pct_returns`, `align`, `beta`, `shock_months`, `link`, `spillover_state` |
| `../../_tools/run_spillover.py` | Monthly series se spillover map (`spillover/<date>.json`) |

## Evidence — 2026-12-19

```
as of 2026-12-19 | 56 months ['2022-04', '2026-11']
nodes: DXY, EURUSD, GOLD, SPX, UST10Y, VIX
  DXY     -> EURUSD  shock_beta -1.19 amp 0.96 -> transmits
  DXY     -> SPX     shock_beta -1.75 amp 1.79 -> amplifies
  DXY     -> UST10Y  shock_beta +3.48 amp 1.51 -> amplifies
  DXY     -> VIX     shock_beta +7.33 amp 1.59 -> amplifies
  EURUSD  -> UST10Y  shock_beta -1.85 amp 0.92 -> transmits
transmitters (sum |shock beta|): [('DXY', 13.75), ('EURUSD', 1.85)]
```

Yeh table ek **warning** ke saath padhni chahiye, aur warning record ke andar bhi likhi hai.
Jo bhi link mazboot hai woh dollar se shuru hota hai — magar gold, S&P, US 10y aur VIX
**USD-denominated** hain, is liye dollar ka move inke USD price ko banawat se hilata hai.
Yeh discovery nahi, numeraire ka asar hai, aur `numeraire_shared` flag har aise link par
laga hua hai.

Amplification ka farq phir bhi asli hai: dollar ke shocks S&P par **1.79×**, US 10y par
**1.51×** aur VIX par **1.59×** zyada transmit hote hain jabke calm mahino mein itna nahi
hota. Yani stress mein dollar move ka asar tighten hota hai — magar EURUSD par nahi
(0.96), jo dilchasp hai: dollar shock ka sab se seedha "victim" apni amplification nahi
badhata.

Sirf ek mazboot link aisa hai jo numeraire se nahi aata: **EURUSD → US 10y (−1.85)** —
yani euro oopar jaye (dollar neeche) to US long yields neeche. Yeh `04.07` ke cross-asset
finding ke saath consistent hai (EURUSD vs 10y r = −0.53).

Do bugs is round mein pakde: (1) `shock_beta` None par `round()` crash karta tha jab source
mein variation na ho; (2) pehle amplification **all-months beta** se compare hoti thi, jo
khud shocks se dominate ho jata hai — ab **calm beta** se compare hoti hai, jo sahi sawal
hai ("stress mein link badalta hai ya nahi").

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Daily contagion path | Equity/credit monthly hain; sirf FX aur gold daily |
| Country-level exposure links | Cross-country trade/financial flow data capture nahi hui |
| Causal transmission | Beta saath chalne ka naap hai; direction assumption hai, proof nahi |
| Tail dependence (copula) | Sirf conditional beta; tail dependence model nahi |

## Status

`implemented` — 19 tests, jin mein 6 asli captures par (`TestRealCapture`). Ek test pin
karta hai ke **har link par label ho magar har pair link na ho** — network graph bhar dena
analysis nahi hota.
