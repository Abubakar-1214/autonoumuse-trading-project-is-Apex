---
title: 05.04 — Fixing and Benchmark-Flow Intelligence
component: fixing_window
layer: 05
status: implemented
updated: 2026-12-20
---

# 05.04 — Fixing and Benchmark-Flow Intelligence

## Kaam

WM/Reuters jaise benchmark fix windows aur concentrated execution/hedging demand ka context model karna.

## Reads

| Input | Path |
|---|---|
| EURUSD M1 bars (MT5) | `../../tests/fixtures/mt5_eurusd_m1_long.json` |
| Trading calendar | `../../01_integrity/08_trading_calendar/` |
| Spread state | `../../02_microstructure/05_spread_state/` |

## Does

- Har ghante ka **variance share** aur 1-min returns se annualised vol
- Fix windows (WM London 16:00-17:59 UTC, ECB 12:00-13:59 UTC) ka variance share vs time share
- **Concentration** = variance share / time share; 1.5 se ooper `elevated`
- Window ke andar mean spread points aur basis points mein
- `direction` jaan bujh kar `null` — har fix par one-way flow assume nahi

## Writes

| Output | Path |
|---|---|
| Fixing window profile | `fixing/<pair>/<date>.json` |

## Check

- Spread/volatility forecast around fix windows

## Failure modes

| Kya | Rok |
|---|---|
| Har fix par predictable one-way flow assume karna | `direction.value = null` + `limits.not_a_signal` |
| Fix window ko edge samajhna | Yeh risk profile hai, signal nahi |
| Thin intraday capture se conclusion | `min_days = 10`, `min_bars = 500`; warna `thin_evidence` |
| DST ko ignore karna | `limits.dst`: window hours UTC hain, London fix shift hota hai |

## Code

| File | Kaam |
|---|---|
| `fixing_window.py` | `FixSpec`, `hour_of`, `day_of`, `minute_returns`, `hour_profile`, `window_profile`, `fixing_state` |
| `../../_tools/run_fixing.py` | M1 bars se fixing profile (`fixing/<pair>/<date>.json`) |
| `../../_tools/mt5_dump_fixture.py` | M1 capture (`--symbol EURUSDm --timeframe M1 --bars 15000`) |

## Evidence — 2026-12-20

```
EURUSD as of 2026-12-20 | 14999 minute bars over 13 days ['2026-12-04', '2026-12-18']
  wm_london  16:00-17:59 UTC | var share 0.083 vs time 0.083 -> concentration 1.0  | spread 6.0pt (0.556bp) | normal
  ecb        12:00-13:59 UTC | var share 0.189 vs time 0.083 -> concentration 2.26 | spread 6.0pt (0.556bp) | elevated
busiest hours: 13:00 (0.145), 19:00 (0.101), 14:00 (0.097)
```

Do nateeje, aur doosra woh hai jise chhupana asaan hota.

Pehla: **WM London 16:00 UTC window bilkul normal hai** — variance share 0.083, time share
0.083, concentration **1.0**. Yani is capture mein 4pm London fix ke ghante koi khaas
volatility nahi laata. Yeh us kahawat ke khilaf jata hai ke "fix ke waqt market hilti hai" —
kam az kam EURUSD par aur in 13 dinon mein.

Doosra: **12:00-13:59 UTC window elevated hai**, concentration **2.26** (variance share 0.189
vs time 0.083), aur sab se bhara hua single ghanta **13:00 UTC (0.145)** hai. Yahan honest
rehna zaroori hai ke is window ka label "ECB" hai, magar 13:00 UTC = 14:00 CET — jo ECB
decision ka waqt hai, **aur** 13:30 UTC US data release ka waqt bhi hai. 13 din ke capture
par hum "fix" ko "event" se alag nahi kar sakte. Isi liye record `elevated` kehta hai,
"fix ki wajah se" nahi.

Aur spread: dono windows mein mean spread **6 points = 0.556bp** — yani fix window par spread
nahi phailta, sirf volatility concentrate hoti hai. Yeh execution ke liye ahem farq hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Actual fix order flow | Nazar nahi aata; sirf vol aur spread profile |
| Direction (kaun khareedta hai) | Jaan bujh kar `null` |
| Interbank fix calculation | Ek broker ki feed; WM/Reuters calculation nahi |
| Intraday session split (Asia/London/NY) | Session definitions calendar connector se aayein to add ho sakta hai |

## Status

`implemented` — 18 tests, jin mein 5 asli M1 capture par (`TestRealCapture`). Capture ke liye
MT5 se 15,000 M1 bars (13 din) liye gaye, taake `min_days = 10` pura ho. Ek asli bug bhi
pakda: module-level helper `variance_share` aur local variable ka naam collision
(`UnboundLocalError`) — helper ab `sum_squares` hai.
