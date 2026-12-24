---
title: 06.09 — Probabilistic Forecasting and Calibration Intelligence
component: calibration
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.09 — Probabilistic Forecasting and Calibration Intelligence

## Kaam

Single point prediction ke bajaye **distribution** forecast karna — har horizon par
10/25/50/75/90 quantile band aur `P(up)` — aur phir apni hi calibration **walk-forward**
naapna: jo band "80%" kehta hai woh kitni dafa 80% hit hua, Brier score random-walk
baseline ke muqable kya hai, aur calibration regime ke andar badalti hai ya nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| FX rates ko out-of-sample kaun sa model beat karta hai — short horizon par koi nahi; random walk baseline lazmi | Meese & Rogoff (1983), *Empirical exchange rate models of the seventies* |
| Volatility predictable hai jab direction nahi — is liye band ka scale vol se aata hai, drift se nahi | Andersen & Bollerslev (1998), *Answering the skeptics* |
| Probability forecast ki do khasusiyat: calibration (reliability) aur sharpness; sirf calibration kaafi nahi | Gneiting, Balabdaoui & Raftery (2007), *Probabilistic forecasts, calibration and sharpness* |
| Probabilistic forecast ka proper score (Brier) aur baseline ke muqable skill score | Brier (1950); Murphy (1973) |
| Quantile forecast ka proper score pinball loss | Koenker & Bassett (1978), *Regression quantiles* |
| Interval coverage ka test — hits ki tadaad aur unki independence | Kupiec (1995); Christoffersen (1998) |
| Vol clustering — ek din ki vol agle din ki vol ka behtareen andaza hai; is liye sigma ka window max(21, h) | Andersen & Bollerslev (1998); `../../04_rates/06_volatility/CONTEXT.md` |

## Reads

| Input | Path |
|---|---|
| EURUSD daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json` |
| Gold daily bars (MT5) | `../../tests/fixtures/mt5_xauusd_d1.json` |
| Horizon states (01) | `../../06_forecasting/01_multi_timeframe/multi_timeframe.py` — `state_labels` |
| Regime (02) | `../../06_forecasting/02_market_regime/market_regime.py` — `regime_series`, wahi `RegimeSpec` |
| Trend signal (04) | `../../06_forecasting/04_trend_momentum/trend_momentum.py` — `signal_at` (momentum direction) |

## Does

Har horizon (`1w` = 5, `1m` = 21, `3m` = 63 trading bars) ke liye:

- **Forecast** (aaj ka bar):
  - `sigma` = us waqt ki realized daily vol (log returns, window `max(21, h)` bars),
    `scale = sigma * sqrt(h)`
  - `eps` table = `r_{j,j+h} / (sigma_j * sqrt(h))` — **sirf resolved outcomes** (j + h <= i)
  - quantiles = `scale * quantile(eps table, p)` for p in 10/25/50/75/90 — empirical
    table, is liye fat tails normal assumption se nahi aate
  - table **conditional** on 04 ke momentum direction (long/short) jab us cell mein
    `>= 60` outcomes hain; warna poore pool se — `conditioning.basis` aur
    `fallback_reason` record mein
  - `p_up` = table mein `eps > 0` ka hissa; `bands_pct.50 = [q25, q75]`,
    `bands_pct.80 = [q10, q90]`
- **Calibration** (walk-forward): har bar i par forecast sirf us waqt tak ke outcomes se,
  phir `r_{i,i+h}` se muqabla:
  - `coverage`: 50 / 80 band ke liye nominal, realized, `below`, `above`
  - `brier`: model, unconditional (wahi table bina momentum), random_walk (0.25);
    `skill_vs_random_walk = 1 - B_model / B_rw`, `skill_vs_unconditional`
  - `pinball`: model vs random-walk quantile loss
  - `calibration_error` = max |realized - nominal| across the two bands
  - `effective_n = n / h` (overlapping outcomes), `conditional_share`
  - `by_regime`: wahi coverage/Brier 02 ke regime ke andar; `< 30` samples → `thin`, guess nahi
- **Baseline random walk**: `P(up) = 0.5`, quantiles `scale * z_p` (normal). Iske bina
  skill ka koi dawa nahi.
- **Context** top-level: regime (02), `state_labels` (01 ka `1w/1m/3m/12m` label) — merge kiye
  baghair, sirf padhne ke liye.

## Logic design (step-by-step)

1. `rows = rows_from_bars(bars, as_of)` — `as_of` ke baad ke bars drop (04 ka helper).
   `len < 320` → `available: false`.
2. Har horizon h:
   - `sigma_i = stdev(log returns i-w+1..i)`, `w = max(21, h)`; `i < w` → None.
   - `eps_j = log(C_{j+h}/C_j) / (sigma_j * sqrt(h))` for `j <= n-1-h` — outcome resolve ho chuka.
   - `direction_j` = `signal_at(rows, j)[momentum_persistence].direction` — online.
   - `regime_j` = `regime_series(rows_as_pairs)[j]` — online (02 ka).
3. Walk-forward: `i` from `min_samples + h + 21 - 1` tak `n-1-h`
   (pool = `j` from `w` to `i-h`, size `>= min_samples = 250`).
   Forecast: `scale_i * quantile(table, p)`; score `r_{i,i+h}`; accumulate overall + by regime.
4. Aakhri bar ka live forecast wahi pool (outcomes `j <= n-1-h`) se.
5. `_summarise`: coverage, Brier/skill/pinball, `effective_n`; `n < 30` → calibration `unavailable`.

**Look-ahead kyun nahi hai:** bar `i` par pool mein sirf `j <= i-h` hain, yani woh outcomes
jinka aakhri bar `j+h <= i` hai — jo bar `i` tak maloom the. `sigma_j`, `direction_j`,
`regime_j` sab `j` tak ka data. Test pin karte hain ke `as_of` ke baad ke bars badalne
par record nahi badalta, aur `forecast_at_index` ko `index` se aage ke bars badalne se farq
nahi parta.

## Record schema — `apex.forecast.state/v1`

| Key | Kya |
|---|---|
| `pair`, `as_of`, `available`, `data_through`, `observations`, `period` | header |
| `regime`, `state_labels` | 02 ka regime + 01 ke horizon labels (context) |
| `horizons.<name>` | `{days, forecast, calibration}` |
| `forecast` | `available`, `as_of_bar`, `vol_daily_pct`, `scale_pct`, `conditioning` (`signal`, `direction`, `basis`, `table_n`, `fallback_reason`), `quantiles_pct` (10/25/50/75/90), `bands_pct`, `p_up`, `pool` |
| `calibration` | `available`, `n`, `effective_n`, `period`, `coverage`, `random_walk_coverage`, `brier`, `pinball`, `calibration_error`, `conditional_share`, `by_regime` (`min_samples`, `cells`, `thin`) |
| `spec`, `limits` | configuration + caveats |

Unavailable paths: `available: false` + `reason` (short history, vol zero, pool < 250,
walk-forward n < 30). Koi guess jaga nahi.

## Writes

| Output | Path |
|---|---|
| Forecast + calibration | `forecast/<pair>/<date>.json` |

## Check

- Brier / pinball score, baseline ke saath; skill_vs_random_walk
- walk-forward coverage 50 / 80, calibration error; regime ke andar
- forecast skill

## Failure modes

| Kya | Rok |
|---|---|
| 70% confidence ka hit rate 70% na hona | coverage table out-of-sample; `calibration_error` |
| In-sample calibration dikhana | pool sirf resolved outcomes (`j+h <= i`); 3 tests pin karte hain |
| Baseline ke bagair skill ka dawa | `brier.random_walk` = 0.25 aur `skill_vs_random_walk` lazmi field |
| Long horizon par √h scaling dhokha de | `max(21, h)` vol window; `effective_n = n/h`; gold 3m under-coverage record mein hi dikhti hai |
| Momentum ka cell thin ho | cell `< 60` → unconditional pool + `fallback_reason` |
| Regime badalne par calibration toote | `by_regime.cells` / `thin` |
| Horizon merge karna | koi top-level `p_up` / `quantiles_pct` nahi (test pin karta hai) |

## Code

| File | Kaam |
|---|---|
| `calibration.py` | `CalibrationSpec`, `daily_sigmas`, `standardised_outcomes`, `momentum_directions`, `regime_by_index`, `forecast_at_index`, `horizon_state`, `forecast_state` |
| `../../_tools/run_calibration.py` | Daily bars se `forecast/<pair>/<date>.json` |
| `../../tests/test_calibration.py` | 28 tests (mechanics, online/as-of, coverage, schema, real captures) |

```
python _tools/run_calibration.py --date 2026-12-20
```

## Evidence — 2026-12-24

```
EURUSD: 1500 bars (2022-03-02 -> 2026-12-18) | regime trend_stressed | state 1w flat, 1m down, 3m down, 12m down
  h    p_up   q10    q25    q50    q75    q90  | table       cov50 cov80 (rw50 rw80) | brier  uncond rw    | skill_rw skill_unc
  1w  0.459  -1.28  -0.80  -0.09  +0.44  +0.96 | cond n=412  0.477 0.763 (0.520 0.802)| 0.2536 0.2511 0.2500| -0.014   -0.010
  1m  0.467  -2.83  -1.65  -0.21  +1.30  +2.28 | cond n=396  0.485 0.754 (0.450 0.779)| 0.2658 0.2568 0.2500| -0.063   -0.035
  3m  0.538  -3.24  -1.89  +0.60  +3.17  +4.30 | cond n=355  0.465 0.743 (0.562 0.778)| 0.2882 0.2641 0.2500| -0.153   -0.091

XAUUSD: 1500 bars (2022-02-22 -> 2026-12-18) | regime range_normal | state 1w flat, 1m flat, 3m down, 12m down
  1w  0.473  -5.05  -2.35  -0.21  +2.98  +5.99 | cond n=319  0.478 0.759 (0.498 0.767)| 0.2489 0.2502 0.2500| +0.004   +0.005
  1m  0.432 -11.82  -7.97  -1.39  +6.24 +12.74 | cond n=303  0.487 0.760 (0.507 0.724)| 0.2504 0.2512 0.2500| -0.002   +0.003
  3m  0.507 -12.33  -9.01  +0.30  +9.14 +22.37 | cond n=278  0.360 0.641 (0.409 0.665)| 0.2328 0.2282 0.2500| +0.069   -0.020

n = 1220 / 1188 / 1062 (1w / 1m / 3m) -> effective_n 244 / 57 / 17 (overlapping outcomes)
```

Chaar cheezein is table se seedha nikalti hain.

**Pehli: band 1w aur 1m par theek hai, gold 3m par toot jata hai.** 80% band ne
EURUSD 0.763 / gold 0.759 hit kiya (1w) aur 0.754 / 0.760 (1m) — nominal ke qareeb.
Gold 3m par **0.641**, 50% band **0.360** (nominal 0.50). Wajah scaling hai: random-walk
baseline bhi wahi 0.665 / 0.409 par hai — yani empirical table normal quantiles se behtar
nahi, asal masla `sigma_63 * sqrt(63)` ka kam padna hai (vol 63 din mein mean-revert / barhta
hai). Isi liye vol window `max(21, h)` kiya: pehle 21-din sigma se gold 3m 0.581 tha.
3m par **effective_n sirf 17** hai — 0.641 ka 95% interval ~ ±0.19, yani "toota hua" clear
signal hai magar number khud naapa nahi ja sakta.

**Doosri: direction ka koi edge nahi — Brier skill zero ke aas-paas ya negative.**
Skill vs random walk: EURUSD −0.014 / −0.063 / −0.153, gold +0.004 / −0.002 / +0.069.
Momentum-conditioned table (`conditional`, ~53–68% test dinon par) **unconditional table
se bhi kharaab** hai (EURUSD −0.010 / −0.035 / −0.091; gold +0.005 / +0.003 / −0.020).
Yani 04 ka momentum signal distribution ko behtar nahi banata — is record ka sab se
ahem jawab. Vol-scale + band qeemat ka kaam hai; direction ka nahi.

**Teesri: coverage regime ke andar badalti hai.** Gold 1m `trend_calm` mein 80% band
sirf **0.508** hit hua (trend ke waqt 21-din vol agla 21 din ka move cover nahi karta),
jabke `range_stressed` mein **0.917** (band zaroorat se zyada chaura). EURUSD 1w
`range_calm` 0.657 vs `transition_stressed` 0.932. Ek hi model — regime ke andar
calibration palat jati hai. 06.10 abstention ko yahi `by_regime` chahiye.

**Chauthi: aaj ke bands.** EURUSD: 1w −1.28/+0.96%, 1m −2.83/+2.28%, 3m −3.24/+4.30%
(median +0.60, p_up 0.538), momentum direction short. Gold: 1w −5.05/+5.99%, 1m
−11.82/+12.74%, 3m −12.33/+22.37% (median +0.30, p_up 0.507). In bands ke saath Brier ka
`−0.153` (EURUSD 3m) laazmi disclaimer hai: 3m band width qeemat ka scale hai,
direction ka forecast nahi.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Trade signal / direction call | `skill_vs_random_walk` ≤ 0 par bhi bands galat nahi — distribution hai, call nahi |
| Options-implied distribution | Koi options source nahi — empirical table hi hai |
| GARCH / HAR vol forecast | Vol sirf trailing stdev se; `04_rates/06_volatility` bhi forecast nahi karta |
| Spread cost ke saath net return | Quantiles gross log-returns; cost 04/02 ke records se alag |
| Live track record | Forecast history maujood nahi — calibration walk-forward hai |
| Intraday horizon | Daily bars; M1 capture 13 din ka hai |

## Status

`implemented` — 28 tests, jin mein 8 asli captures par (`TestRealCapture`). Tests pin karte
hain: forecast `index` se aage ke / unresolved bars par nahi badalta, `as_of` ke baad ke
bars state nahi badalte, calibration period `data_through` se pehle khatam hota hai,
Gaussian walk par coverage nominal ke qareeb aati hai, aur record mein koi top-level
merged `p_up`/`quantiles_pct` nahi.
