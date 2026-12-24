---
title: 06.01 — Multi-Timeframe Market-State Intelligence
component: multi_timeframe
layer: 06
status: implemented
updated: 2026-12-20
---

# 06.01 — Multi-Timeframe Market-State Intelligence

## Kaam

Scalping, intraday, swing aur long-horizon states ko alag estimate karna, taake ek timeframe ka signal doosre par ghalat apply na ho.

## Reads

| Input | Path |
|---|---|
| EURUSD / gold daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` |
| EURUSD M1 bars (MT5) | `../../tests/fixtures/mt5_eurusd_m1_long.json` |
| Realized vol | `../../04_rates/06_volatility/` |

## Does

- Har horizon (1w, 1m, 3m, 12m) ka apna state: return, annualised vol, risk-adjusted **z**, label
- `conflicts` list: kaunse horizons ek doosre ke khilaf hain (chhote se bade tarteeb mein)
- `z = window return / (annualised vol × √(window/252))` — absolute return ke bajaye vol-adjusted
- Intraday state alag, apne `period` aur `thin_evidence` flag ke saath
- Koi merged "overall trend" field **nahi**

## Writes

| Output | Path |
|---|---|
| Horizon states | `state/<pair>/<date>.json` |

## Check

- Horizon-specific state stability

## Failure modes

| Kya | Rok |
|---|---|
| Timeframe leakage | Window ka end `as_of` bar par; future bars nahi |
| Conflicting horizons ko merge karna | `conflicts` list, koi overall trend field nahi |
| Scalping state D1 se banana | Intraday sirf apni capture se, aur thin hone par flag |
| Absolute return ko signal samajhna | Label z par hai, return par nahi |

## Code

| File | Kaam |
|---|---|
| `multi_timeframe.py` | `MTFSpec`, `closes`, `log_returns`, `horizon_days`, `window_state`, `conflicts`, `intraday_state`, `multi_timeframe_state` |
| `../../_tools/run_timeframe.py` | Daily + M1 captures se horizon states (`state/<pair>/<date>.json`) |

## Evidence — 2026-12-20

```
EURUSD: 1500 daily bars ['2022-03-02', '2026-12-18']
    1w   flat  ret   -1.10% vol   8.89% z  -0.88
    1m   down  ret   -2.70% vol   6.51% z  -1.44
    3m   down  ret   -5.21% vol   5.46% z  -1.91
    12m  down  ret   -9.72% vol   5.29% z  -1.84
    intraday -1.251% over 15000 bars

XAUUSD: 1500 daily bars ['2022-02-22', '2026-12-18']
    1w   flat  ret   -2.16% vol  19.49% z  -0.79
    1m   flat  ret   +2.98% vol  26.18% z  +0.39
    3m   down  ret  -12.22% vol  24.54% z  -1.00
    12m  down  ret  -29.46% vol  24.43% z  -1.21
```

Yeh table do cheezein dikhata hai jo single-horizon nazariye mein chhup jati hain.

Pehli: **EURUSD har horizon par neeche hai, magar kamzor** — 1w ka z −0.88, 1m −1.44,
3m −1.91, 12m −1.84. Yani rukh ek jaisa hai (koi conflict nahi), magar 1-week par woh
`flat` hai: −1.10% ka move us hafte ki 8.89% vol ke saamne shor hai. Isi liye label z par
hai, return par nahi.

Doosri: **gold ka 1m upar hai jabke 3m aur 12m neeche.** 1m return **+2.98%** (z +0.39,
is liye `flat`), 3m **−12.22%** aur 12m **−29.46%**. `conflicts` list khali hai kyunke
`flat` ko directional nahi gina jata — magar numbers khud ikhtilaf dikha rahe hain. Yeh
farq hi is component ka maqsad hai: "gold down hai" kehna 1 mahine par ghalat hai, aur
"gold up hai" kehna 12 mahine par ghalat hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| True scalping/intraday state | Capture 13 din ka hai; `intraday.state` usi window ka change hai |
| Session-based state (Asia/London/NY) | Session definitions calendar connector se aani chahiye |
| Multi-pair cross-section | Sirf EURUSD aur gold |
| Forecast | Yeh **state** hai; forecast `09_calibration` mein hai |

## Status

`implemented` — 17 tests, jin mein 5 asli captures par (`TestRealCapture`). Ek test pin karta
hai ke record mein **koi overall trend field na ho** — merge karna hi woh ghalti hai jise yeh
component rokta hai. Ek chhota bug bhi theek kiya: conflicts ka order lexicographic tha
(`12m` pehle `1m` se) — ab horizon ki lambai se sort hota hai.
