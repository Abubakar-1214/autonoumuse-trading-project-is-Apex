---
title: 06.08 — Scenario Generation Intelligence
component: scenarios
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.08 — Scenario Generation Intelligence

## Kaam

Base, upside, downside aur tail scenarios ko triggers, assumptions aur invalidation ke saath
generate karna. Likelihood **range** realized distribution se aati hai — kahani, regime label
ya positioning se nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Scenario ek forecast nahi — kai competing tasveerein jinme se ek trigger decide karta hai | Wack (1985), *Scenarios: uncharted waters ahead* |
| FX rates ko short horizon par random walk beat nahi karta; baseline lazmi | Meese & Rogoff (1983), *Empirical exchange rate models of the seventies* |
| Vol predictable hai, direction nahi — is liye bands ka scale vol se, drift se nahi | Andersen & Bollerslev (1998), *Answering the skeptics* |
| Financial returns ki tails Gaussian se bhaari hoti hain — ±1σ/±2σ ke realized shares Gaussian reference se hat sakte hain | Fama (1965); Cont (2001), *Empirical properties of asset returns* |
| Jump detection local sigma par (Lee–Mykland) aur jumps ka variance share | Lee & Mykland (2008); `../../04_rates/06_volatility/CONTEXT.md` |
| Binomial share ke liye uncertainty interval — Wilson score interval | Wilson (1927), *Probable inference, the law of succession, and statistical inference* |
| Crowding vulnerability hai, trigger nahi; timing positioning se nahi aati | `../../05_positioning/10_crowding/CONTEXT.md` |
| Har scenario ka apna invalidation level, thesis ghalat hone ka observable point | `../04_trend_momentum/CONTEXT.md` |
| Calibration / coverage ka baseline ke bagair koi dawa nahi | `../09_calibration/CONTEXT.md` |

## Reads

| Input | Path | Kaam |
|---|---|---|
| EURUSD daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json` | realized distribution + reference close |
| Gold daily bars (MT5) | `../../tests/fixtures/mt5_xauusd_d1.json` | realized distribution + reference close |
| COT fixtures (EUR FX, gold) | `../../tests/fixtures/cftc_cot_eurfx_history.json`, `cftc_cot_gold_history.json` | crowding (05) ke liye |
| Vol aur jumps (04.06) | `../../04_rates/06_volatility/volatility.py` — `vol_state` | live scale, jump history |
| Horizon states (01) | `../../06_forecasting/01_multi_timeframe/multi_timeframe.py` — `multi_timeframe_state` | horizon label, conflicts |
| Regime (02) | `../../06_forecasting/02_market_regime/market_regime.py` — `market_regime_state`, `regime_series` | regime + conditional likelihood cell |
| Crowding (05) | `../../05_positioning/10_crowding/crowding.py` — `crowding_state` (run tool) | squeeze side, positioning link |

## Does

Har horizon (`1w` = 5, `1m` = 21, `3m` = 63 trading bars) ke liye ek scenario tree:

- **Thresholds**: current realized vol (04.06) se `scale_pct = annualised_vol * sqrt(h/252)` —
  `1w`/`1m` par 21-din vol, `3m` par 63-din vol. Price levels `close * exp(±1σ / ±2σ)`.
- **Chaar scenarios, mutually exclusive aur exhaustive**:
  - `base`: `|eps| < 1σ`
  - `upside`: `+1σ <= eps < +2σ`
  - `downside`: `-2σ < eps <= -1σ`
  - `tail`: `eps <= -2σ` ya `eps >= +2σ` (dono taraf; `tail_split` down/up alag)
  - `eps = r_{j,j+h} / (sigma_j * sqrt(h))`, `sigma_j` = us waqt ka trailing 21/63-din vol
- **Likelihood (realized distribution se)**:
  - pool = resolved outcomes `j` jinka `j + h <= i` (bar `i` tak maloom the)
  - `realized_share` = zone ke outcomes / pool, **Wilson 90% range** ke saath
  - `gaussian_reference` = 0.6827 / 0.1359 / 0.1359 / 0.0455 — sirf baseline, dawa nahi
  - `effective_n = pool_n / h` (overlapping forward windows)
  - `conditional_on_regime`: wahi share current 02-regime ke cell ke andar, sirf jab cell
    mein `>= 60` outcomes hon; warna `available: false` + wajah
- **Trigger** (observable price level / condition):
  - `base`: close `±1σ` band ke andar rahe
  - `upside`: close `+1σ` level ke ooper; invalidation: close wapas trigger level ke neeche
  - `downside`: close `-1σ` level ke neeche; invalidation: close wapas trigger level ke ooper
  - `tail`: close `±2σ` level ke bahar, ya 04.06 ka jump test (`|r| > jump_z * local sigma`)
- **Assumption**: regime (02), vol regime/expansion/jumps (04.06), horizon state (01) aur
  crowding (05) se bani condition — text inputs ki values se banta hai, guess nahi.
- **Invalidation**: har scenario ka apna observable level/condition (base: band break;
  upside/downside: failed breakout; tail: horizon tak move `±1σ` ke andar aur koi jump nahi).
- **Positioning link** (05.10): crowding label/score/net side/squeeze side ke saath relation
  `tailwind` / `headwind` / `amplifier` / `neutral`. Positioning sirf trigger/assumption ka
  context hai — **likelihood ko nahi badalta** (test pin karta hai).
- **Context** top-level: regime (02), horizon labels + conflicts (01), volatility + jumps
  (04.06), crowding (05). Koi merged horizon probability nahi.

## Logic design (step-by-step)

1. `bars` ko `as_of` tak filter karo; `rows = rows_from_bars(bars, as_of)`.
   `len(rows) < 320` → `available: false` + reason.
2. `vol = vol_state(pair, filtered_bars, as_of)` — realized short/long vol, regime,
   expansion, jumps. `regime = market_regime_state(...)`, `tf = multi_timeframe_state(...)`.
3. Har horizon h:
   - `sigmas = daily_sigmas(rows, max(21, h))` — bar `j` par trailing 21/63 returns ki stdev.
   - `eps = standardised_outcomes(rows, h, sigmas)` — sirf `j + h <= n - 1` ke liye.
   - `i = n - 1` (latest bar), pool = `eps[j]` for `j = w .. i - h`; `pool_n < 250` →
     horizon `available: false` + reason.
   - `sigma_live` = 04.06 `realized.short` (h <= 21) ya `realized.long` (h > 21);
     `scale_pct = sigma_live * sqrt(h/252)`.
   - Zones ±1σ/±2σ par pool ko count karo → shares + Wilson 90% range.
   - Regime cell: `regime_labels[j] == regime_labels[i]` wale outcomes; cell `< 60` →
     conditional unavailable.
   - Levels, trigger, assumption, invalidation, state_link, positioning_link banao.
4. `available = any horizon available`.

**Look-ahead kyun nahi hai:** pool mein sirf `j <= i - h` outcomes hain, yani jinka aakhri
bar `j + h <= i` hai. `sigma_j` aur `regime_j` dono `j` tak ka data. Pura record `as_of` ke
baad ke bars badalne par nahi badalta; ek test isay pin karta hai. Conditional cell bhi
usi resolved pool se banta hai.

## Record schema — `apex.scenarios.state/v1`

| Key | Kya |
|---|---|
| `pair`, `as_of`, `available`, `data_through`, `observations`, `period` | header |
| `reference` | `{date, close}` |
| `context` | `regime`, `volatility`, `timeframe`, `positioning` (sab `available`/reason ke saath) |
| `horizons.<name>` | `{days, available, scale, pool, scenarios}` |
| `scale` | `vol_basis`, `vol_window`, `annualised_vol_pct`, `scale_pct`, `band_sigma`, `tail_sigma` |
| `scenarios.<name>` | `base` / `upside` / `downside` / `tail`: `direction`, `return_band_pct`, `price_band`, `trigger`, `assumption`, `invalidation`, `likelihood`, `state_link`, `positioning_link` |
| `likelihood` | `available`, `basis`, `pool_n`, `effective_n`, `outcomes_through`, `realized_share`, `range`, `confidence`, `gaussian_reference`, `conditional_on_regime`; tail mein `tail_split` |
| `spec`, `limits` | configuration + caveats |

Unavailable paths: short history (`available: false` + reason), vol unavailable, pool `< 250`
(horizon `available: false`), conditional cell `< 60` (`conditional_on_regime.available: false`
+ reason), no crowding input (`positioning_link.available: false` + reason). Koi guess jaga nahi.

## Writes

| Output | Path |
|---|---|
| Scenario tree | `scenarios/<pair>/<date>.json` |

## Check

- Scenario coverage: chaar zones ke realized shares ka sum 1; Wilson range share ko cover kare
- Probability calibration: `realized_share` vs `gaussian_reference`, conditional share vs unconditional
- Trigger levels current vol se match karein; invalidation observable ho

## Failure modes

| Kya | Rok |
|---|---|
| Plausible story ko probability samajhna | Likelihood realized zone shares se; positioning/regime sirf links |
| Ek hi scenario dena | Chaar scenarios lazmi (`base`, `upside`, `downside`, `tail`) |
| Tail ko ignore karna | Tail lazmi; ±2σ zone + 04.06 jump history + `tail_split` |
| In-sample likelihood | Pool sirf resolved outcomes (`j + h <= i`); online test pin karta hai |
| Chhote regime cell se conditional share | `< 60` outcomes → `available: false`, guess nahi |
| 3m par chhoti vol ka kam padna | 3m par 63-din vol (`max(21, h)` rule, 09 ka finding) |
| Horizon merge karna | Har tree apne horizon ke andar; top-level merged share/probability nahi |
| Positioning ko timing samajhna | `positioning_link.timing`: positioning trigger nahi deti |

## Code

| File | Kaam |
|---|---|
| `scenarios.py` | `ScenarioSpec`, `daily_sigmas`, `standardised_outcomes`, `classify_eps`, `wilson_interval`, `regime_by_index`, `horizon_tree`, `scenario_state` |
| `../../_tools/run_scenarios.py` | Daily bars + COT se `scenarios/<pair>/<date>.json` |
| `../../tests/test_scenarios.py` | 33 tests (mechanics, online/as-of, likelihood, positioning non-effect, schema, 8 real-capture tests) |

```
python _tools/run_scenarios.py --date 2026-12-20
```

## Evidence — 2026-12-24

```
EURUSD 1500 bars (2022-03-02 -> 2026-12-18) close 1.06659 | regime trend_stressed
       vol 6.508% (21d) / 5.462% (63d) normal | jumps 9 (1.51/yr, 8.0% var)
       crowding crowded 0.66 net short squeeze long (report 2026-12-16)

  horizon  scale    scenario   share  Wilson 90%      gauss  cond(regime)  n
  1w 5d    ±0.92%   base       0.691  [0.671, 0.711]  0.683  0.798         84
                    upside     0.117  [0.104, 0.131]  0.136  0.107
                    downside   0.128  [0.114, 0.143]  0.136  0.095
                    tail       0.064  [0.055, 0.076]  0.045  0.000
                    tail split down 0.035 / up 0.030
  1m 21d   ±1.88%   base       0.643  [0.622, 0.663]  0.683  0.868         76
                    upside     0.133  [0.119, 0.148]  0.136  0.066
                    downside   0.166  [0.151, 0.183]  0.136  0.026
                    tail       0.058  [0.049, 0.069]  0.045  0.039
  3m 63d   ±2.73%   base       0.688  [0.667, 0.708]  0.683  0.703         74
                    upside     0.134  [0.120, 0.150]  0.136  0.216
                    downside   0.106  [0.093, 0.120]  0.136  0.068
                    tail       0.073  [0.062, 0.085]  0.045  0.014
                    tail split down 0.052 / up 0.021

XAUUSD 1500 bars (2022-02-22 -> 2026-12-18) close 3656.967 | regime range_normal
       vol 26.177% (21d) / 24.535% (63d) elevated | jumps 13 (2.19/yr, 16.3% var)
       crowding crowded 0.74 net short squeeze long (report 2026-12-16)

  horizon  scale     scenario   share  Wilson 90%      gauss  cond(regime)  n
  1w 5d    ±3.69%    base       0.659  [0.639, 0.679]  0.683  0.767        223
                     upside     0.153  [0.138, 0.169]  0.136  0.103
                     downside   0.105  [0.093, 0.119]  0.136  0.094
                     tail       0.083  [0.072, 0.095]  0.045  0.036
                     tail split down 0.029 / up 0.054
  1m 21d   ±7.56%    base       0.637  [0.616, 0.658]  0.683  0.633        221
                     upside     0.143  [0.128, 0.158]  0.136  0.181
                     downside   0.097  [0.085, 0.110]  0.136  0.118
                     tail       0.123  [0.110, 0.138]  0.045  0.068
                     tail split down 0.023 / up 0.101
  3m 63d   ±12.27%   base       0.574  [0.552, 0.596]  0.683  0.545        213
                     upside     0.269  [0.250, 0.289]  0.136  0.202
                     downside   0.057  [0.048, 0.069]  0.136  0.099
                     tail       0.099  [0.087, 0.113]  0.045  0.155
                     tail split down 0.000 / up 0.099

pool n = 1474 / 1458 / 1374 (1w / 1m / 3m) -> effective_n 294.8 / 69.4 / 21.8
```

Chaar cheezein is table se seedha nikalti hain.

**Pehli: tail har pair, har horizon par Gaussian se bhaari hai.** Realized ±2σ share
EURUSD 1w **0.064** (gauss 0.045), gold 1m **0.123** (2.7× gauss). Gold ka tail
**ek taraf** hai: 3m tail split down **0.000** / up **0.099**, 1m 0.023 / 0.101. Yani
"gold ka tail" is capture mein upar ki taraf tha — scenario tree tail ko dono taraf
rakhta hai aur split publish karta hai, warna yeh asymmetry chhup jati.

**Doosri: gold 3m ka base Gaussian se tang hai.** Base share **0.574** (gauss 0.683),
upside **0.269** (gauss 0.136) — 63-din ke outcomes is vol scale par Gaussian se zyada
bahar nikalte hain. Yeh wohi baat hai jo 09 ne coverage mein dekhi thi: 3m par vol
scaling kam padti hai. Scenario tree likelihood Gaussian assumption par nahi, realized
shares par khara hai — is liye woh is fat tail ko dikhata hai, chhupata nahi.

**Teesri: conditional regime shares unconditional se hat jati hain.** EURUSD 1m
`trend_stressed` cell (n=76) mein base **0.868** vs unconditional 0.643, tail 0.039;
3m cell mein upside 0.216 vs 0.134. EURUSD 1w cell (n=84) mein tail **0.000** —
cell chhota hai (84 outcomes, effective ~17), is liye yeh "tail khatam" nahi, sirf us
regime ke sample ka nateeja. `conditional_on_regime` sirf tab aata hai jab cell `>= 60`
ho; depth aur `n` saath publish hota hai.

**Chauthi: positioning sirf link hai.** Dono pairs par crowding crowded hai aur net
short — is liye upside par `tailwind`, downside par `headwind`, tail par `amplifier`.
Likelihood same rehti hai (test pin karta hai: crowding ke saath aur bagair har scenario
ka likelihood block identical). 05.10: crowding trigger nahi deti.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Trade signal / entry | Trigger observable level hai; scenario presence trade nahi |
| Options-implied distribution | Koi options source nahi — realized distribution hi hai |
| Fundamental/event-scenario authoring | 03/05 ke events sample-level hain; story se likelihood nahi banai jati |
| Spread cost ke saath net scenario | Bands gross log-returns; cost 02/04 ke records se alag |
| Intraday scenario tree | Daily bars; M1 capture 13 din ka hai |
| Live track record | Scenario history maujood nahi — walk-forward calibration 09 mein |

## Status

`implemented` — 33 tests, jin mein 8 asli captures par (`TestRealCapture`). Tests pin karte
hain: chaar scenarios lazmi (tail ke saath), likelihood ka sum 1 aur Wilson range share ko
cover kare, scenario tree `index`/`as_of` se aage ke bars par nahi badalta, unresolved
outcomes pool mein nahi aate, positioning likelihood nahi badalti, thin regime cell
unavailable rehti hai, aur record dono paths par schema validate karta hai.
