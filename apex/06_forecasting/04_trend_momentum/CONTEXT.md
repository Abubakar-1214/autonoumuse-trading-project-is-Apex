---
title: 06.04 — Trend, Momentum and Reversal Intelligence
component: trend_momentum
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.04 — Trend, Momentum and Reversal Intelligence

## Kaam

Trend continuation, momentum persistence aur reversal likelihood ko **alag hypotheses** ke
taur par estimate karna — teen alag rules, teen alag histories, regime-conditioned evidence
aur har active hypothesis ke saath ek invalidation level.

## Research basis

| Baat | Kahan se |
|---|---|
| Time-series momentum 1–12 mahine tak persist karta hai, phir partially reverse | Moskowitz, Ooi & Pedersen (2012), *Time Series Momentum* |
| Trend-following ek sadi se kaam karta hai, aur crises mein phased (gradual) drawdowns mein behtar | Hurst, Ooi & Pedersen (2017), *A Century of Evidence on Trend-Following Investing* |
| Chhote horizon (1–4 hafte) par currencies mein momentum of reversal dominate karta hai | *Is there momentum or reversal in weekly currency returns?* (2014) |
| Short-term momentum (school-level reversal se ulat) asset classes mein aam hai, high-vol/return-dispersion states mein zyada | *Short-term momentum (almost) everywhere* (2019) |
| Vol regime momentum ki profitability badalti hai; high-vol top quartile mein kam/negative | NBIM discussion note on time-series momentum (2014) |
| Momentum aur reversal ki profitability regime (recession/expansion) se palat ti hai — gold par short-horizon reversal, long-horizon momentum | *Predictability of predictability: time-varying momentum and reversal* |

Isi liye design: **ek hi "trend" score nahi**, teen separate hypotheses jinhein regime ke
andar measured kiya jata hai, aur jo evidence absent ho woh `unavailable` hai.

## Reads

| Input | Path |
|---|---|
| EURUSD / gold daily bars (MT5, OHLC + spread) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` |
| Regime (point-in-time) | `../../06_forecasting/02_market_regime/market_regime.py` (`regime_series`, wahi `RegimeSpec`) |
| Crowding context (optional) | `../../05_positioning/10_crowding/crowding/` |
| Point size | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` |

## Does

Teen hypotheses, sab `rows[:index + 1]` se (online):

| Hypothesis | Rule | Invalidation |
|---|---|---|
| `trend_continuation` | close > prior 55-day high (long) / < prior 55-day low (short) — channel breakout | opposite channel extreme (price back inside the 55-day channel) |
| `momentum_persistence` | skip-week 63-day ROC ka z-score: window `t-68 → t-5`, `z = roc / (σ_daily × √63)`, active if `|z| ≥ 0.5` | momentum window ka start price (wahan sign palat jata hai) |
| `reversal` | `stretch = (close − SMA21) / ATR14`; active if `stretch ≥ +2.5` (short) ya `≤ −2.5` (long) | signal bar ka extreme ± 1 ATR (us se aage continuation confirm) |

Har hypothesis × horizon (`1w`=5, `1m`=21, `3m`=63 bars) ke liye evidence:

- **Overall**: `n`, `hit_rate_gross`, `hit_rate_net`, `mean_net_pct`, `median_net_pct`,
  `baseline_up_rate`, `edge_net = hit_rate_net − baseline_up_rate`
- **`by_regime`**: wahi table har regime par (regime us waqt ka — signal bar ka, outcome ke
  din ka nahi) — component 02 ke `regime_series` se
- **`this_regime`**: aaj ke regime wali cell; sample < 30 → `available: false` + reason
- **`stability`**: chronological first half vs second half ka `hit_rate_net` / `edge_net`;
  `same_side` batata hai ke edge dono halves mein ek hi taraf tha ya nahi
- **net = signed forward return − round-trip spread**, cost har bar ke apne `spread` points ×
  point size se (EURUSD 0.00001, XAUUSD 0.001); koi flat assumption nahi
- **invalidation** active hypotheses ke saath: `price`, `basis`, `distance_atr`; inactive par
  `available: false` + reason
- **`expires_days`**: har horizon par thesis ki umar
- **`context`**: crowding state (agar `as_of` se pehle ka ho) — label, score, squeeze side,
  "context not trigger"

Koi merged score field nahi: `hypotheses` mein teen entries alag rehti hain.

## Writes

| Output | Path |
|---|---|
| Trend/momentum state | `trend/<pair>/<date>.json` |

## Check

- Empirical hit rates **after spread cost**, baseline (`baseline_up_rate`) ke saath, aur
  first/second half stability — calibrated probability `09_calibration` mein
- Record `_shared/records.py` ke `apex.trend.state/v1` se validate hota hai

## Failure modes

| Kya | Rok |
|---|---|
| Har regime mein same pattern ka same matlab | `by_regime` tables; ek regime ka edge doosre par copy nahi hota |
| Invalidation level na dena | har active hypothesis ke saath `invalidation.price` + `basis` + `distance_atr` |
| Momentum ko reversal samajhna | alag rules, alag histories, **alag** `horizons` tables |
| Look-ahead | `signal_at` sirf `rows[:index+1]`; `rows_from_bars(as_of)` future bars drop karta hai; regime series online |
| Cost ignore karna | `hit_rate_net` / `mean_net_pct` spread cost ke baad; `hit_rate_gross` sirf comparison ke liye |
| Thin cell par guess | `n < min_samples` (30) → `available: false` + reason |
| In-sample ko forecast samajhna | `limits.not_a_forecast`, `limits.in_sample`, `stability.same_side` |

## Code

| File | Kaam |
|---|---|
| `trend_momentum.py` | `TrendSpec`, `rows_from_bars`, `round_trip_cost_pct`, `atr`, `sma`, `signal_at`, `hypothesis_outcomes`, `horizon_evidence`, `crowding_context`, `trend_momentum_state` |
| `../../_tools/run_trend.py` | Daily bars + crowding state se `trend/<pair>/<date>.json` |
| `../../tests/test_trend_momentum.py` | 30 tests (signals, invalidation, online/as-of, state, real captures) |

```
python _tools/run_trend.py --date 2026-12-20
```

## Evidence — 2026-12-24

```
EURUSD: 1500 bars (2022-03-02 -> 2026-12-18) | regime trend_stressed | cost 1.51 bps round trip
  hypothesis             signal      overall 1m (n, net hit, base, edge)   this regime 1m
  trend_continuation     inactive    95, 0.442, 0.481, -0.039                unavailable (n=16 < 30)
  momentum_persistence   short       839, 0.501, 0.481, +0.019               58, 0.500, 0.671, -0.171
  reversal               inactive    181, 0.569, 0.481, +0.088               37, 0.568, 0.671, -0.103

XAUUSD: 1500 bars (2022-02-22 -> 2026-12-18) | regime range_normal | cost 1.49 bps round trip
  trend_continuation     inactive    137, 0.584, 0.568, +0.016               unavailable (n=2 < 30)
  momentum_persistence   short       994, 0.618, 0.568, +0.050               146, 0.623, 0.498, +0.126
  reversal               inactive    262, 0.473, 0.568, -0.095               unavailable (n=1 < 30)
```

Paanch cheezein is table se seedha nikalti hain.

**Pehli: teen hypotheses ka jawab ek hi pair par teen tarah ka hai.** Gold par
`momentum_persistence` ka 1m edge **+0.050** (n=994) hai aur `reversal` ka **−0.095**
(n=262) — yani is window mein gold trend karta raha, palta nahi. EURUSD par
`trend_continuation` ka 1m edge **−0.039** (n=95) hai: 55-day breakout ke baad continuation
is window mein nahi bani. Agar in teeno ko ek "trend score" mein mila diya jata to yeh
farq chhup jata.

**Doosri: regime table ke bagair conclusion ulat sakta hai.** EURUSD `reversal` ka overall
1m edge **+0.088** hai, magar aaj ke regime (`trend_stressed`) mein **−0.103** (n=37,
net hit 0.568 vs baseline 0.671). Wahi rule wahi pair — regime badalne par jawab badal
jata hai. Isi liye `this_regime` ko `overall` ke saath publish kiya jata hai, uski jagah
nahi.

**Teesri: jahan evidence nahi, wahan `unavailable`.** Gold `trend_continuation` aur
`reversal` aaj `range_normal` mein hain jahan is window mein sirf **2** aur **1** samples
hain — record `available: false` deta hai, guess nahi. EURUSD ka current regime cell bhi
(n=16–37) trend_continuation ke liye thin hai.

**Chauthi: cost ke baad edge aur bhi chhota hai.** Round-trip spread EURUSD **1.51 bps** aur
gold **1.49 bps** (median, har bar ke apne spread se). `hit_rate_gross` vs `hit_rate_net`
ka farq 1m par chhota lagta hai (~0.00–0.01) kyunke 21-din return ka vol 2–5% hota hai —
magar 1w par woh farq hit rate ko 0.01–0.02 neeche le jata hai, aur `mean_net_pct` par
cost seedha minus hoti hai. 1 bp se chhota mean edge cost ke saath mar jata hai.

**Panchwi: stability sab se bari disclaimer hai.** EURUSD momentum 1m `same_side: true`
(0.482 → 0.519), magar EURUSD 3m momentum aur gold 1w momentum `same_side: false` hain.
Yani is 1500-bar window ka koi bhi edge (aaj) forward-tested nahi hai. Record `limits` mein
khud likha hai: yeh in-sample frequencies hain, calibrated forecast nahi.

**Signals aaj (2026-12-18 bar):** dono pairs par `momentum_persistence` **short** active hai
(EURUSD invalidation 1.13267, 10.2 ATR; gold 4155.833, 5.4 ATR) — momentum window ka start
price thesis-invalidation hai, trade stop nahi; `distance_atr` isi liye saath hai.
`trend_continuation` aur `reversal` dono pairs par inactive hain (channel ke andar;
stretch 2.5 ATR se kam).

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Calibrated probability / forecast | Yeh **empirical frequencies** hain; calibration `09_calibration` mein |
| Position size / trade | Invalidation level thesis batata hai, stop-loss order nahi |
| Cross-sectional momentum (relative strength) | Cross-section nahi — sirf EURUSD aur gold |
| Intraday momentum | Daily bars; M1 capture 13 din ka aur thin hai |
| Options-implied / carry signals | Alag components (`05_carry_premium`, blocked options) |

## Status

`implemented` — 30 tests, jin mein 7 asli captures par (`TestRealCapture`). Do tests pin
karte hain ke signal index ke baad ka data nahi dekhta aur `as_of` ke baad ke bars state
nahi badalte. Ek test pin karta hai ke record mein koi merged `score` field na ho. Thin
regime cells par `unavailable` (guess nahi) real captures par test hota hai.
