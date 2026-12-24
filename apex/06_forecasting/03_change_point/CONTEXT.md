---
title: 06.03 — Structural-Break and Change-Point Intelligence
component: change_point
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.03 — Structural-Break and Change-Point Intelligence

## Kaam

Relationships ya data distributions mein abrupt **persistent** change detect karna — mean
aur variance dono mein — aur batana ke kaunse downstream models is break se invalid ho jate hain.

## Research basis

| Baat | Kahan se |
|---|---|
| CUSUM procedure: cumulative sums se shift ka pata lagta hai; standardized bridge Brownian bridge ki tarah behave karta hai | Page (1954), *Continuous Inspection Schemes*, Biometrika 41 |
| Mean-shift CUSUM ka normalized bridge (Brownian bridge) aur critical value **1.358** at 5% | Brown, Durbin & Evans (1975), *Techniques for Testing the Constancy of Regression Relationships over Time*, JRSS B 37 |
| Variance change ke liye squared deviations ka CUSUM (ICSS), kurtosis-adjustment ke saath | Inclán & Tiao (1994), *Use of Cumulative Sums of Squares for Retrospective Detection of Changes of Variance*, JASA 89 |
| Window ke andar argmax split in-sample hota hai; multiple/dated breaks ke liye proper estimation chahiye | Bai & Perron (1998), *Estimating and Testing Linear Models with Multiple Structural Changes*, Econometrica 66 |
| Online monitoring ki boundary in-sample test se mukhtalif hoti hai — rolling scanner boundary fix nahi karta | Chu, Stinchcombe & White (1996), *Monitoring Structural Change*, Econometrica 64 |
| Financial vol mein multiple breaks aam hain; ek window ka ek split poore process ki kahani nahi | Andreou & Ghysels (2002), *Detecting multiple breaks in financial market volatility dynamics*, J. Applied Econometrics 17 |
| Correlation ka "break" sirf volatility change ho sakta hai — heteroskedasticity ko break na samjho | Forbes & Rigobon (2002), *No Contagion, Only Interdependence*, Journal of Finance 57 |

Isi liye design: **do alag tests (mean, variance)**, ek **persistence test** (blocks + drop-one)
jo spike ko break se alag karta hai, aur **`affected_models`** jo sirf active break par bharta hai.

## Reads

| Input | Path |
|---|---|
| EURUSD / gold daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` |
| Realized vol snapshot (context) | `../../04_rates/06_volatility/` |
| Cross-asset dependency snapshot (context) | `../../04_rates/07_cross_asset/` |

Detector sirf daily bars ka daily log return use karta hai. Vol aur dependency states **context**
hain — detector ke inputs nahi (woh snapshots hain, series nahi).

## Spec

**Record schema:** `apex.changepoint.report/v1` (`_shared/records.py`), required keys:
`instrument`, `as_of`, `available`, `observations`, `period`, `tests`, `persistence`, `breaks`,
`break_state`, `affected_models`, `detections`, `calibration`, `context`, `spec`, `limits`.

**Writes:** `changepoint/<instrument>/<date>.json` — ek instrument, ek as-of date.

**Break states:** `persistent_break` (persistent aur recent — affected models bharta hai),
`historical_break` (persistent magar `recent_bars` se purana), `transient_spike` (threshold
cross hua magar persistence fail), `no_break`, `unavailable`.

**Unavailable path:** `min_bars` (300) se kam returns → `available: false`,
`break_state: "unavailable"`, `tests: {}`, `persistence: {}`, `affected_models: []`, aur
`limits.reason` mein asli count. Window mein dispersion zero ho to us test ka
`available: false` + reason, guess nahi.

**Failure modes:**

| Kya | Rok |
|---|---|
| Temporary vol spike ko permanent break kehna | persistence test: post-break non-overlapping blocks ek hi taraf + drop-one ke baad effect ≥ 50% bache |
| Ek hi test par bharosa | mean aur variance dono, alag statistics, alag effects |
| Break ke baad purana model chalate rehna | `affected_models` list, sirf active break par |
| In-sample split ko sach samajhna | `limits.single_window`; candidate split argmax hai, verdict persistence test se aata hai |
| Look-ahead | har index ka test sirf `returns[:i + 1]`; `as_of` ke baad ke bars drop |
| Simulation ko market evidence samajhna | `calibration.note`: Gaussian null simulation hai |
| Correlation ko break samajhna jab vol badla ho | relationship context ka note (Forbes-Rigobon) |

## Logic design

Inputs: daily closes → log returns `r_t = ln(P_t / P_{t-1})`, sirf `date ≤ as_of` bars.

Warmup: `min_bars = 300` returns record ke liye; `min_segment = 21` (candidate split ke dono
taraf kam se kam 21 bars); rolling `window = 252` returns (1 trading saal).

At bar `i`, window `W = returns[i-251 .. i]` (online; `i` se aage kuch nahi):

1. **Mean CUSUM** — `mean = mean(W)`, `sd = stdev(W)`. Har allowed split `k ∈ [21, n-21]`:
   `B_k = Σ_{j<k}(r_j − mean) / (sd · √n)`. `statistic = max_k |B_k|`, candidate split = argmax.
   Under null `B` Brownian bridge hai → critical `1.358` (5%).
2. **Variance CUSUM (ICSS)** — `d_j = (r_j − mean)²`, `C_k = Σ_{j≤k} d_j`, `D_k = C_k/C_n − k/n`.
   `statistic = max_k |D_k| · √n / √(max(kurt − 1, 0.5))`, jahan `kurt = mean(d²)/mean(d)²`.
   Gaussian returns par yeh bhi Brownian bridge → wahi critical `1.358`. Kurtosis adjustment
   heavy tails ko control karta hai (ek outlier khud se flag nahi karta).
3. **Effect** at split: mean test → pre/post annualized drift (`mean × 252 × 100`), shift in
   pre-window sd; variance test → pre/post annualized vol aur `ratio = var_post / var_pre`.
4. **Persistence** (sirf jab `statistic ≥ 1.358`): post segment ko `3` non-overlapping blocks
   mein baanto (har block ≥ `7` bars, total ≥ `21`).
   - Har block ka shift/ratio full shift ki taraf ka ho (`same_side`).
   - **Drop-one:** post ki sab se influential observation (shift ki taraf ya sab se bara squared
     deviation) hatao; shift ka sign/ratio side barqarar rahe aur effect ka ≥ `50%` bache.
   - Dono pass → `persistent`, warna `transient`; post bars < 21 → `insufficient`.
5. **Active** = `persistent` **aur** `bars_since_break ≤ recent_bars` (42). Active breaks hi
   `break_state = persistent_break` aur `affected_models` banate hain.
6. **`affected_models`** — catalogue se: mean → `trend_momentum`, `multi_timeframe`,
   `market_regime`, `calibration`; variance → `volatility`, `market_regime`, `calibration`,
   `trend_momentum`. Ek model par dono triggers aayen to ek entry mein merge.
7. **Detection history** — `detect_series` har bar par wahi tests chalata hai; jab flag
   false→true hota hai to event: `detected_at`, `break_date` (candidate split), `delay_bars`.
8. **Calibration** (`calibrate`) — seeded (`20261224`) Gaussian null simulation: 200 windows
   par false-alarm rate, aur injected mean shift (`0.25σ/day`) / variance shift (`×1.5`) par
   sequential detection delay (horizon 126 bars).

Edge cases: flat window → test `None` (dispersion zero); split boundary hamesha
`min_segment` bars dono taraf chhodta hai; `sd == 0` par mean test unavailable; variance
window mein `pre_var = 0` par persistence `insufficient`.

Look-ahead kyun nahi: `returns_from_bars` `as_of` ke baad ke bars drop karta hai; state ka
window `returns[-252:]`; `detect_series` index `i` par sirf `returns[start..i]` dekhta hai.
Ek test pin karta hai ke chhoti series ke events badi series ke prefix se bilkul match karte hain.

## Does

- Mean aur variance dono ka CUSUM change-point detection (5% Brownian-bridge critical)
- **Persistence test** — 3 post-break blocks + drop-one + ≥50% effect retention
- `affected_models` — sirf active (persistent + recent) breaks par populated
- Online detection history with `delay_bars`
- Simulated false-alarm rate aur detection delay
- Upstream vol aur cross-asset dependency snapshots **context** ke taur par, `available` flag ke saath

## Writes

| Output | Path |
|---|---|
| Change-point report | `changepoint/<instrument>/<date>.json` |

## Check

- False alarm rate: Gaussian null simulation par mean **0.015**, variance **0.050**, any **0.065**
  (200 trials, nominal 5% per test)
- Detection delay: `0.25σ/day` mean shift → **58.0** bars median, 49% trials mein 126 bars ke andar;
  variance `×1.5` → **46.5** bars median, 58% detected. Yani daily data par structural break
  confirm hone mein **mahine lagte hain** — yeh is component ka sab se bara disclaimer hai.
- Real captures par detections: EURUSD 22 events (mean 4, median delay 101.5; variance 18,
  median delay 125.0), XAUUSD 16 events (mean 3, median 120; variance 13, median 103).
- Record `_shared/records.py` se validate hota hai

## Code

| File | Kaam |
|---|---|
| `change_point.py` | `ChangePointSpec`, `closes`, `returns_from_bars`, `mean_cusum`, `variance_cusum`, `effect_at`, `persistence_test`, `detect_series`, `summarise_detections`, `calibrate`, `affected_models`, `load_context`, `change_point_state` |
| `../../_tools/run_changepoint.py` | Daily bars se `changepoint/<instrument>/<date>.json` |
| `../../tests/test_change_point.py` | 30 tests (CUSUM, persistence, online, state, calibration, 8 real captures) |

```
python _tools/run_changepoint.py --date 2026-12-20
```

## Evidence — 2026-12-24

```
calibration: null false alarm mean 0.015 variance 0.05 any 0.065 | delay mean 58.0 bars (0.49 detected) variance 46.5 bars (0.58 detected)
  EURUSD: historical_break | 1499 returns (2022-03-03 -> 2026-12-18)
    mean     stat 0.9823 <  1.358 | candidate 2026-09-10 (86 bars ago) | drift -2.33% -> -25.45% ann (shift -23.12%/yr, -0.275 sd) | persistence not_applicable
    variance stat 1.7473 >= 1.358 | candidate 2026-04-14 (214 bars ago) | vol 8.27% -> 4.59% ann (ratio 0.307, contraction) | persistence persistent
    affected_models: []
    detections: 22 total | mean 4 (median delay 101.5) | variance 18 (median delay 125.0)
    context: vol ok | relationship ok

  XAUUSD: no_break | 1499 returns (2022-02-23 -> 2026-12-18)
    mean     stat 0.5309 <  1.358 | candidate 2026-03-27 (228 bars ago) | drift -171.09% -> -20.57% ann | persistence not_applicable
    variance stat 1.0988 <  1.358 | candidate 2026-04-09 (218 bars ago) | vol 33.24% -> 22.84% ann (ratio 0.472) | persistence not_applicable
    affected_models: []
    detections: 16 total | mean 3 (median delay 120) | variance 13 (median delay 103)
    context: vol ok | relationship unavailable
```

Chaar cheezein is output se seedha nikalti hain.

**Pehli: EURUSD par persistent variance contraction mila, magar woh historical hai.** 2026-04-14
se vol 8.27% se 4.59% (annualized) par gir gaya — ratio **0.307**, teeno post-break blocks mein
ratio 0.24–0.42, drop-one ke baad bhi effect 1.03× barqarar. Magar break **214 bars** purana
hai, `recent_bars` 42 se bahar — is liye `break_state: historical_break` aur
`affected_models: []`. Agar system is break ko "aaj ka break" samajh kar 4 mahine baad models
band kar deta to woh galat hota; record din ki tareekh ke saath `bars_since_break` deta hai.

**Doosri: persistence test asli spike ko pakadta hai.** 2026-05-29 tak ke data par probe
(historical as-of) variance CUSUM 1.4148 > 1.358 par candidate **2026-01-20** deta hai — jo
vol state ke mutabiq EURUSD ka jump day hai (+0.755%, z 4.41). Persistence test usay
`transient` kehta hai (ek din ka spike, 3 blocks mein barqarar nahi) aur `break_state:
transient_spike`, `affected_models: []`. Yeh woh failure mode hai jo contract mein likha hai.

**Teesri: detection day-frequency par sasta nahi.** Simulated detection delay: mean shift
0.25σ/day → median **58** bars aur sirf **49%** trials 126 bars ke andar detect hue; variance
×1.5 → median **46.5** bars, **58%** detected. Real series par events ka median delay
**101–125 bars** hai. Yani structural break ki khabar aksar **mahine** baad milti hai — is
liye yeh regression/risk-recheck ka trigger hai, intraday timing tool nahi.

**Chauthi: dono pairs par active break nahi hai, aur `affected_models` khali hai.** EURUSD
ka persistent break purana hai, gold par koi test threshold cross nahi karta. Yani 2026-12-20
par is component ki saaf jawab hai: "aaj koi active structural break nahi". `affected_models`
list synthetic active breaks par test hoti hai (mean active → `trend_momentum`, `calibration`,
`market_regime`, `multi_timeframe`; variance active → `volatility`, `calibration`,
`market_regime`, `trend_momentum`; dono → ek entry per model).

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Multiple-break model (Bai-Perron) | Ek window mein ek split; poora multiple-break estimation alag model hai |
| Formal monitoring boundary | Rolling window scanner; Chu-Stinchcombe-White boundary nahi |
| Trade direction / signal | Break process change batata hai, direction nahi; `limits.not_a_trade_signal` |
| Intraday change point | Daily bars; M1 capture 13 din ka aur thin hai |
| Cross-asset correlation break detector | Dependency snapshot sirf context hai; monthly series nahi |
| Forecaster | `z` / probabilities `09_calibration` mein |

## Status

`implemented` — 30 tests, jin mein 8 asli captures par (`TestRealCapture`). Teen tests pin
karte hain: (1) `detect_series` online hai — chhoti series ke events badi series ke prefix se
exact match karte hain; (2) as-of se aage ke bars state nahi badalti; (3) ek din ka vol spike
persistence test mein `transient` nikalta hai aur `affected_models` khali rehta hai.
