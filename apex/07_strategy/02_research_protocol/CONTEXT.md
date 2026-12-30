---
title: 07.02 — Strategy Validation Protocol
component: research_protocol
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.02 — Strategy Validation Protocol

## Kaam

Pre-registered hypothesis ko **walk-forward out-of-sample** test se guzaarna — random-walk
aur unconditional baseline ke muqable, multiple-testing ke liye corrected — aur ek verdict
dena: `validated`, `rejected`, ya `thin` (sample chhota). Jahan data ya executable rule
maujood nahi wahan verdict `unavailable` hai, guess nahi.

Aaj ke 1500 daily bars par verdict **koi `validated` nahi** hai: 8 `rejected`, 10 `thin`,
15 `unavailable` (33 registered hypotheses mein se 18 daily-bar rules chal sakti hain).

## Research basis

| Baat | Kahan se |
|---|---|
| Walk-forward, purged CV; deflated Sharpe multiple testing theek karta hai | Notion "Backtest Standards"; Bailey & López de Prado (2014), *The Deflated Sharpe Ratio* |
| Random-walk baseline lazmi — FX par short horizon ka koi model isse aage nahi | Meese & Rogoff (1983) |
| First-half vs second-half sign consistency | `../../05_positioning/06_seasonality/CONTEXT.md` ka wahi protocol |
| Overlapping h-bar returns ka inference — HAC (Newey-West) standard errors | Newey & West (1987), *A Simple, Positive Semi-Definite, Heteroskedasticity and Autocorrelation Consistent Covariance Matrix* |
| Multiple comparisons ka simple conservative control | Bonferroni (1936) |

## Reads

| Input | Path |
|---|---|
| Hypothesis registry record (optional — 07.01) | `../01_hypothesis_registry/registry/index.json` → `registry/<hypothesis_id>.json` |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` |
| Cost model (07.06) | `../06_cost_model/cost/<instrument>/<date>.json` |
| Calibration baseline (06.09, context) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` |
| Rule engine (06.04) | `../../06_forecasting/04_trend_momentum/trend_momentum.py` — `signal_at`, `rows_from_bars`, `round_trip_cost_pct` |

**Input contract — 07.01 record se executable binding.** Registry record se yeh fields padhe
jate hain: `id`, `instrument`/`pair`, `horizon` (`1w`/`1m`/`3m` ya din), `direction`
(`up`→long-only, `down`→short-only, `two_sided`→both), `mechanism.key` (rule ka naam),
`status`, `data_ready`, `data_required`, `claim`. Optional override: record mein
`executable: {rule, instrument, horizon, direction}` ho to wahi binding use hoti hai.
Registry record na ho to `_tools/run_validation.py` built-in pre-registered family chalata
hai (3 rules × 2 instruments × 3 horizons = 18 tests, `tests_family_source: builtin_default`).
Aaj registry maujood hai aur `tests_family = 33` (registered total, blocked/rejected bhi
shamil — multiple-testing budget se woh nahi girte).

## Does

### 1. Executable rules (daily bars)

| Rule | Kya karta hai | Source |
|---|---|---|
| `momentum_persistence` | skip-week 63-din ROC z-score; `\|z\| ≥ 0.5` → direction long/short | 06.04 `signal_at` |
| `trend_continuation` | 55-din channel breakout → breakout direction | 06.04 `signal_at` |
| `reversal` | `(close − SMA21) / ATR14` `≥ +2.5` → short, `≤ −2.5` → long | 06.04 `signal_at` |

Rule signal har bar par **online** hai: `signal_at(rows, i)` sirf `rows[:i+1]` dekhta hai.
Direction filter: hypothesis long-only ho to short signals skip, short-only ulta, `both`
(registry: `two_sided`) dono taraf. Baqi mechanisms (carry, positioning, real yield,
dollar funding, options surface, etc.) ka daily-bar executable rule protocol mein nahi —
unka verdict `unavailable` hai, reason ke saath.

### 2. Walk-forward folds (purged)

`train_bars = 300`, `n_folds = 5`, horizon `h ∈ {5, 21, 63}` bars. Usable signal range
`[train_bars, n − 1 − h]` ko 5 chronological folds mein baanta jata hai:

- fold k ka **train** = `[0, test_start_k)`, **test** = `[test_start_k, test_end_k]`
- fold ke andar sirf `i ∈ [test_start, test_end − h]` signals — yani `i + h ≤ test_end`
  (purge: har fold ke aakhir ke h bars signal ke liye band, aur outcome agle fold mein
  nahi jata)
- fold ka `baseline_up_rate_train` sirf train window ke resolved outcomes se
- folds non-overlapping aur chronological; train expanding hai

### 3. Trade return aur cost

- raw forward return `%` = `(close[i+h] / close[i] − 1) × 100`
- gross = `sign × raw` (`long` = +1, `short` = −1)
- net = `gross − cost_pct`; hit = `net > 0`
- cost precedence: 07.06 cost model ka per-horizon per-side `round_trip_bps` (aaj EURUSD
  1w long 5.74 bps / short 2.0 bps; XAUUSD 1m long 38.78 bps / short 1.13 bps) → optional
  scalar `cost_bps` override → bar ke apne spread points × point size (06.04 wala tareeqa)
- cost record `as_of` se pehle ki date wali file se aata hai; record na ho to bar spread

### 4. Metrics

| Field | Formula |
|---|---|
| `n` | test trades (active signal bars, direction filter ke baad) |
| `effective_n` | `n / h` (overlapping outcomes) |
| `hit_rate_gross`, `hit_rate_net` | share `gross > 0`, share `net > 0` |
| `mean_gross_pct`, `mean_net_pct`, `median_net_pct` | per-trade, percent |
| `net_sharpe_per_trade` | `mean(net) / stdev(net)`; `net_sharpe_annualised = × √(252/h)` |
| `max_drawdown_pct` | additive cumulative net percent points ka peak-to-trough |
| `raw_t_hac` | Newey-West t-stat, Bartlett weights, lag = `h` |
| `raw_p` | one-sided `1 − Φ(t_hac)` |
| `deflated_sharpe_ratio` | Bailey–López de Prado (2014): `Φ((SR̂ − SR0)√(effective_n − 1) / √(1 − γ3·SR̂ + (γ4 − 1)/4·SR̂²))` |
| `SR0` | `√V[SR] · ((1−γ)Φ⁻¹(1−1/N) + γΦ⁻¹(1−1/(N·e)))`, γ = Euler–Mascheroni; `V[SR] = max(trial Sharpes ka variance, 1/(effective_n − 1))` |
| `bonferroni_p` | `min(1, raw_p × N)` |
| `corrected_p` | `max(bonferroni_p, deflated_p)` — dono clear karein |
| `stability` | chronological first/second half: n, mean net, hit net, Sharpe; `same_side`, `second_half_positive`, `decay_pct` |

`N = tests_family` = registry mein registered hypotheses ki tadaad (aaj 33); standalone
`validate_hypothesis` mein `N = 1`.

### 5. Baselines

| Baseline | Kya |
|---|---|
| `random_walk` | hit rate 0.5, gross mean 0.0, net mean = `−mean_cost` (zero mean + cost) |
| `unconditional` | wahi test dates par hypothesis ki fixed side (long; short-only par short; both par long), cost ke baad — hit rate aur mean net |
| `baseline_up_rate` | test dates ke sab raw forward returns mein `> 0` ka hissa |
| `edge_hit_vs_random_walk` | `hit_rate_net − 0.5` |
| `edge_net_vs_unconditional_pct` | `mean_net_pct − unconditional.mean_net_pct` |

### 6. Verdict

| Check | Shart |
|---|---|
| `sample` | `n ≥ 30` aur `effective_n ≥ 10` |
| `net_edge` | `mean_net_pct > 0` |
| `beats_random_walk` | `mean_net_pct > −cost` |
| `beats_unconditional` | `mean_net_pct > unconditional.mean_net_pct` |
| `second_half_same_side` | dono halves ka mean net same side par, aur second half positive |
| `significant` | `corrected_p ≤ alpha = 0.05` |

- `thin` — `sample` check fail (chahe baqi kuch bhi ho); metrics phir bhi published
- `validated` — saare checks true
- `rejected` — sample kaafi hai magar koi check fail (`reason` = failed checks ki list)
- `unavailable` — bars kam, rule supported nahi, hypothesis blocked/data_ready false,
  ya instrument ka data nahi

## Logic design (step-by-step)

1. `rows = rows_from_bars(bars, as_of)` — `as_of` ke baad ke bars drop; `len < 320` →
   `unavailable`.
2. Hypothesis record normalise karo: rule, instrument, horizon (days), direction alias,
   status/data_ready. Blocked ya rule unsupported → `unavailable` + reason.
3. Har `(instrument, rule)` ke directions ek dafa compute hote hain: har index `i` par
   `signal_at(rows, i)` — sirf `rows[:i+1]` (online).
4. `walk_forward_folds(n, h, spec)`: usable range `[train_bars, n−1−h]`; `n_folds = 5`
   (agar range chhoti ho to folds kam); har fold `test = [start, end]`,
   `signal_end = end − h`.
5. Har fold ke har signal bar `i` par:
   - raw return `close[i+h]/close[i] − 1` (percent)
   - cost: cost model per-side bps → `cost_pct = bps/100`; warna bar spread se
   - active signal (rule direction, hypothesis direction filter ke andar) → trade row;
     har bar par unconditional baseline trade bhi
6. Sab folds ke trades jama karo → `metrics`, `baselines`, `stability`, `raw_t_hac`.
7. Family ke saare results ke per-trade Sharpes se trial variance; har record par
   deflated Sharpe + Bonferroni (`N = family size`), `corrected_p = max(dono)`.
8. Checks + verdict; record `_shared/records.py` ke `apex.validation.report/v1` se validate.

**Look-ahead kyun nahi hai:** signal bar `i` sirf `rows[:i+1]` se banta hai; outcome
`close[i+h]` hai aur shart `i+h ≤ fold.test_end` hai, yani test window ke andar resolve
hota hai. Parameter koi fit nahi hota — rule 06.04 se pre-registered hai, is liye train
window sirf baseline up-rate aur fold structure ke liye hai. Tests pin karte hain ke
`as_of` ke baad ke bars badalne se record nahi badalta aur index ke baad ka data direction
nahi badalta.

## Record schema — `apex.validation.report/v1`

| Key | Kya |
|---|---|
| `hypothesis_id`, `hypothesis`, `instrument`, `horizon`, `as_of` | identity (hypothesis mein claim, mechanism, rule, direction, status, falsification, source) |
| `available`, `verdict`, `reason` | `verdict ∈ {validated, rejected, thin, unavailable}`; reason failure/unavailable par |
| `data` | observations, period, `data_through`, `horizon_days` |
| `walk_forward` | `train_bars`, `folds` (train/test period, bars, purged, trades, baseline_up_rate_train, mean_net_pct), `n`, `effective_n` |
| `metrics` | n, effective_n, hit rates, mean/median net, Sharpe, max drawdown, cost median bps |
| `cost` | `source` (`cost_model`/`override`/`bar_spread`), `round_trip_bps_median`, `side_costs_bps` |
| `baselines` | `random_walk`, `unconditional`, `baseline_up_rate`, edges |
| `multiple_testing` | method, `tests_family`, `tests_family_source`, `family_ids`, raw/bonferroni/deflated/corrected p, DSR, `expected_max_sharpe`, `raw_t_hac`, `hac_lag` |
| `stability` | first_half, second_half, `same_side`, `second_half_positive`, `decay_pct` |
| `checks` | sample, net_edge, beats_random_walk, beats_unconditional, second_half_same_side, significant |
| `spec`, `limits` | configuration + caveats |

Envelope: [record-envelope](../../_shared/contracts/record-envelope.md).

**Unavailable paths:** `available: false`, `verdict: "unavailable"`, `reason`, aur baqi
sab required keys `{available: false, reason}` ke saath — schema `validate()` se guzarta hai.
Reasons: short bars, blocked/data_ready false (missing `data_required` ke naam),
mechanism ka daily-bar rule protocol mein nahi, unknown horizon/direction, instrument
ke bars ya point size nahi.

## Writes

| Output | Path |
|---|---|
| Validation result | `validation/<hypothesis_id>/<date>.json` |

## Check

- OOS hit rate vs baseline; net Sharpe; deflated significance (`corrected_p`)
- First-half / second-half consistency
- Koi in-sample-only jeet nahi; `validated` sirf saare checks ke baad

```
python _tools/run_validation.py --date 2026-12-20
python _tools/run_validation.py --date 2026-12-20 --no-registry     # built-in 18-test family
python -m unittest tests.test_research_protocol
```

## Failure modes

| Kya | Rok |
|---|---|
| In-sample overfit | walk-forward only, purged splits (`i+h ≤ fold end`); test window locked |
| Multiple testing se jhoota positive | `tests_family` = registry total; deflated Sharpe + Bonferroni; `corrected_p = max(dono)` |
| Baseline ke bagair "edge" | random-walk aur unconditional lazmi fields + checks |
| Cost bhoole hue gross Sharpe | verdict net-of-cost; 07.06 per-side cost model (carry asymmetry samet) |
| Chhote sample par dawa | `n < 30` ya `effective_n < 10` → `thin`, verdict nahi |
| Overlapping returns ka jhoota t-stat | HAC lag = h; `effective_n = n/h`; DSR effective_n par |
| First half ka edge second half mein palat jaye | `second_half_same_side` check + stability table |
| Horizon merge | har record ek hi horizon; 18 records alag (test pin karta hai) |
| Blocked / non-executable mechanism par number banana | `unavailable` + reason, guess nahi |
| Registry na milne par rules invent karna | built-in family fixed 18 tests hai, `tests_family_source: builtin_default` record mein |

## Code

| File | Kaam |
|---|---|
| `research_protocol.py` | `ValidationSpec`, `signal_directions`, `walk_forward_folds`, `newey_west_t`, `deflated_sharpe`, `validate_hypothesis`, `validate_family`, `default_family`, `load_registry`, `cost_overrides_from_model` |
| `../../_tools/run_validation.py` | Registry (ya built-in family) + cost model + daily bars → `validation/<hypothesis_id>/<date>.json` |
| `../../tests/test_research_protocol.py` | 33 tests (folds/purge, online/as-of, verdicts, baselines, multiple testing, schema, registry, real captures) |

## Evidence — 2026-12-24

```
tests_family=33 source=registry | cost_source=cost_model | validated=0 rejected=8 thin=10 unavailable=15

EURUSD (1500 bars, 2022-03-02 -> 2026-12-18)
  hypothesis                    verdict   n   eff    net%      hit    sr_ann  p_raw  p_corr same_side
  1w momentum_persistence       rejected 634  126.8  -0.0301   0.435  -0.254  0.6925 1.0    False
  1w trend_continuation         rejected  77   15.4  -0.1256   0.377  -1.100  0.8857 1.0    True
  1w reversal                   rejected 145   29.0  +0.0689   0.517  +0.687  0.2427 1.0    True
  1m momentum_persistence       rejected 554   26.4  -0.1751   0.428  -0.346  0.7769 1.0    False
  1m trend_continuation         thin      69    3.3  -0.2591   0.377  -0.716  0.9080 1.0    True
  1m reversal                   thin     143    6.8  +0.0127   0.545  +0.031  0.4819 1.0    False
  3m momentum_persistence       thin     436    6.9  -0.9618   0.401  -0.688  0.9900 1.0    True
  3m trend_continuation         thin      47    0.7  -0.8602   0.319  -0.641  0.9923 1.0    True
  3m reversal                   thin      90    1.4  +0.7077   0.733  +0.476  0.1211 1.0    False

XAUUSD (1500 bars, 2022-02-22 -> 2026-12-18)
  1w momentum_persistence       rejected 794  158.8  +0.2359   0.528  +0.616  0.0956 1.0    False
  1w trend_continuation         rejected 113   22.6  +0.2809   0.566  +0.626  0.2199 1.0    True
  1w reversal                   rejected 219   43.8  -0.1587   0.457  -0.364  0.6842 1.0    True
  1m momentum_persistence       rejected 719   34.2  +0.9368   0.583  +0.626  0.0840 1.0    True
  1m trend_continuation         thin     105    5.0  +1.3983   0.629  +1.016  0.0574 1.0    True
  1m reversal                   thin     195    9.3  -1.1265   0.390  -0.753  0.8815 1.0    True
  3m momentum_persistence       thin     548    8.7  +1.2465   0.533  +0.367  0.1281 1.0    True
  3m trend_continuation         thin      81    1.3  +2.6418   0.519  +0.642  0.0329 1.0    True
  3m reversal                   thin     140    2.2  -4.0161   0.343  -0.989  0.9862 1.0    True

unavailable (15): 5 blocked (options surface, rate benchmark, multi-pair panel, forward
points); 10 mechanisms jinka daily-bar executable rule protocol mein nahi (carry_premium,
positioning, dollar_funding, rate_differential, real_yield, risk_appetite).
```

Chaar cheezein is table se seedha nikalti hain.

**Pehli: aaj ke 1500 bars par koi hypothesis `validated` nahi.** 18 executable tests mein
se 8 `rejected` aur 10 `thin` hain; raw p-value ka behtareen number **0.0329** hai
(XAUUSD 3m trend_continuation) magar 33 registered hypotheses ke tests_family par
`corrected_p = 1.0` — multiple-testing correction ke bagair yeh "edge" jhoota positive
hota. XAUUSD 1m momentum ka net mean **+0.94%** per trade (hit 0.583, raw p 0.084) bhi
tab tak candidate nahi jab tak correction aur unconditional baseline clear na ho.

**Doosri: carry asymmetry cost ke saath net edge girta hai.** 07.06 cost model se EURUSD
1w long ka round-trip **5.74 bps** (short 2.0 bps) aur XAUUSD 1m long **38.78 bps**
(short 1.13 bps) hai. Isi liye XAUUSD 1m momentum ka net mean bar-spread wale +1.23% se
**+0.94%** par aata hai, aur EURUSD 1m momentum −0.08% se **−0.18%** par. Verdict net
par hai, gross par nahi.

**Teesri: 3m par sample hi kaafi nahi.** 63-bar outcomes overlapping hain: XAUUSD 3m
trend_continuation ka net mean +2.64% hai magar n=81 → effective_n **1.3** (min 10) —
verdict `thin`, dawa nahi. 1m par bhi reversal/trend continuation ke effective_n 3–9
hain. Sirf 1w momentum/trend tests ke paas ~15–159 independent observations hain.

**Chauthi: stable edge bhi nahi.** Jo positive rahe (XAUUSD 1m momentum, EURUSD 1w
reversal) unka `same_side: True` hai magar corrected significance zero; jo raw
significant tha (XAUUSD 3m trend continuation) woh thin hai. EURUSD 1w momentum ka
sign second half mein palta hai (`same_side: False`). Yani gate ka default jawab aaj
bhi `no_trade` hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Naya signal / direction call | Protocol sirf pre-registered rule ko test karta hai; signal 06.04 se |
| Carry, positioning, real-yield hypotheses ki validation | Unka daily-bar executable rule protocol mein nahi (`unavailable`; rule apni jagah bane) |
| Intraday validation | Daily bars; M1 capture 13 din ka hai |
| Portfolio / multi-pair cross-section | Sirf EURUSD aur XAUUSD; cross-sectional hypotheses blocked |
| Live fills / track record | Execution Layer 08 ka kaam; cost model proxy use hota hai |
| Live registry status write-back | 07.01 registry ki status history 01 ka kaam hai; 07.02 verdict record deta hai |

## Status

`implemented` — 33 tests, jin mein 4 asli captures par (`TestRealCapture`) aur registry
contract test. Tests pin karte hain: folds chronological + purged (`i + h ≤ fold end`),
signal direction index ke baad ke bars par nahi badalta, `as_of` ke baad ke bars record
nahi badalte, synthetic persistent trend `validated` hota hai jabke Gaussian walk
`rejected`, cost verdict palat sakta hai, `tests_family` barhne par corrected p barhta
hai, thin sample `thin` deta hai, aur aaj ke captures par koi `validated` nahi.
