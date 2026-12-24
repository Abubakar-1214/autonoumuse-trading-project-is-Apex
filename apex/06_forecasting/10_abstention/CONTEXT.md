---
title: 06.10 — Forecast Uncertainty and Abstention Intelligence
component: abstention
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.10 — Forecast Uncertainty and Abstention Intelligence

## Kaam

Har forecast ke saath uski **uncertainty ko chaar alag sources mein tod kar** dikhana —
data, model, disagreement, missing evidence — aur ek **explicit deterministic abstention
policy** chalana: koi bhi threshold toota to jawab `no_trade` hai. Jahan abstain nahi
kiya, wahan historical walk-forward par **selective risk** (error rate when not
abstaining) aur coverage naapna.

Yeh component forecast khud nahi banata — 06.09 ki calibrated distribution leta hai aur
poochhta hai: kya us par bharosa kiya ja sake, aur kya us par trade karna chahiye.

## Research basis

| Baat | Kahan se |
|---|---|
| Reject option: ek prediction tab reject karo jab uski error ki qeemat expected gain se zyada ho; coverage aur selective risk ka trade-off | Chow (1970), *On optimum recognition error and reject tradeoff* |
| Selective classifier ka formal risk `R = E[error | not abstained]` aur coverage `C = P(not abstained)` | El-Yaniv & Wiener (2010), *On the foundations of noise-free selective classification*; Geifman & El-Yaniv (2017) |
| Uncertainty do qism ki hai: aleatoric (data/measurement) aur epistemic (model/parameter); inhe alag rakhna | Hüllermeier & Waegeman (2021), *Aleatoric and epistemic uncertainty in machine learning*; Gal & Ghahramani (2016) |
| Forecasts ka disagreement khud ek uncertainty signal hai; ensemble/forecast spread | Bates & Granger (1969), *The combination of forecasts*; Kuncheva & Whitaker (2003), diversity measures |
| Calibration tooti ho to probabilistic forecast par trade nahi — reliability pehle, sharpness baad mein | Gneiting, Balabdaoui & Raftery (2007); 06.09 calibration ka coverage table |
| Missing evidence ko impute nahi karna — absent evidence `unavailable` aisi hi rehti hai, aur decision us se badalti hai | Rubin (1976), missing-data mechanisms ka separation; APEX rule: ghalat data chupke se theek nahi hota |

Isi liye design: **ek merged confidence score nahi** — chaar alag sources (data, model,
disagreement, missing), har ek apni raw values ke saath, aur policy un raw thresholds par
chal-ti hai.

## Reads

| Input | Path |
|---|---|
| EURUSD / gold daily bars (MT5, OHLC + spread) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` |
| Calibration + forecast (06.09) | `../../06_forecasting/09_calibration/calibration.py` — `forecast_state`, `daily_sigmas`, `standardised_outcomes`, `momentum_directions`, `regime_by_index`, `_choose_table`, `_ordered_quantiles`, `_share_above_zero` |
| Horizon conflicts (06.01) | `../../06_forecasting/01_multi_timeframe/multi_timeframe.py` — `multi_timeframe_state` |
| Regime (06.02) + trend hypotheses (06.04) | `../../06_forecasting/02_market_regime/market_regime.py`; `../../06_forecasting/04_trend_momentum/trend_momentum.py` — `signal_at`, `rows_from_bars` |
| Missing-evidence checklist records | disk par `<= as_of` ki tareekh wali records: `03_macro/01_macro_state/state/<ccy>/`, `04_rates/06_volatility/vol/<pair>/`, `05_positioning/10_crowding/crowding/<pair>/`, `05_positioning/07_narrative_topics/narrative/`, `04_rates/09_risk_appetite/risk/`, `04_rates/08_dollar_funding/funding/`, `06_forecasting/03_change_point/changepoint/<pair>/`, `06_forecasting/05_carry_premium/carry/<pair>/`, `06_forecasting/06_currency_strength/strength/`, `06_forecasting/07_mechanism/mechanism/<pair>/` |

Jo record `as_of` se **baad** ki tareekh ka hai woh ignore hota hai (point-in-time).
Jo folder maujood hai magar us tareekh tak koi record nahi, woh `unavailable` hai —
not-implemented components (options surface, implied distribution, cross-currency basis,
geopolitical risk) checklist mein `unavailable` rehte hain, guess nahi.

## Does

### 1. Uncertainty decomposition — chaar alag sources (koi merged score nahi)

| Source | Raw inputs | Score (0–1) |
|---|---|---|
| `data` | `stale_days` = as_of − last bar (calendar din); last 60 bars ke beech missing sessions (`max(0, gap − 3)` ka sum); invalid bars (non-positive OHLC ya duplicate date) last 60 mein | `max(stale/5, missing_sessions/2, invalid/1)` capped 1 |
| `model` (per horizon) | 06.09 calibration: `calibration_error` (max abs realized−nominal across 50/80), `brier.skill_vs_random_walk`, `effective_n = n/h`, current-regime cell `coverage_80` aur `n` | components: `cal_err/0.10`, `max(0,−skill)/0.10`, `(30−effective_n)/30`, `|cell_cov80−0.8|/0.20` (cell thin → 1); `score = max(components)` |
| `disagreement` | horizon forecasts ka `p_up` spread (max−min across available horizons); 06.01 `conflicts` list; 06.04 active hypotheses ke opposite directions | `max(spread/0.15, conflicts/1, opposing)` |
| `missing` | evidence checklist: 5 core items (weight 1) + 15 context items (weight 0.5); har item status `available` / `thin` (0.5 weight unmet) / `stale` / `unavailable` | unmet weight / total weight; `missing_core` list alag |

Core evidence: `daily_bars`, `forecast_calibration`, `regime`, `trend_momentum`,
`multi_timeframe`. Context evidence: `volatility`, `change_point`, `carry_premium`,
`currency_strength`, `mechanism`, `macro_state`, `positioning_crowding`,
`narrative_topics`, `risk_appetite`, `dollar_funding`, `intraday` (thin, 13-din capture),
`options_surface`, `implied_distribution`, `cross_currency_basis`, `geopolitical_risk`.
Record evidence `as_of` se `max_record_age_days = 7` din se purani ho to `stale`.

### 2. Explicit abstention policy — `abstention.v1`

Semantics: **any breach → `no_trade`**. Decision pair-level strict hai (kisi bhi
horizon ka koi bhi gate toota → `no_trade`), aur har horizon ka apna `decision` alag
publish hota hai (kyunki horizons merge nahi hote: 1w allow ho sakta hai aur 3m reject).

| Scope | Rule | Threshold |
|---|---|---|
| data | `max_stale_days` | ≤ 5 calendar din |
| data | `max_missing_sessions_60` | ≤ 2 |
| data | `max_invalid_bars_60` | 0 |
| model | `calibration_available` | 06.09 calibration maujood ho |
| model | `forecast_available` | 06.09 forecast maujood ho |
| model | `max_calibration_error` | ≤ 0.10 |
| model | `min_skill_vs_random_walk` | ≥ −0.10 |
| model | `min_effective_n` | ≥ 30 |
| model | `regime_cell_complete` | current regime cell `n ≥ 30` |
| model | `max_regime_coverage_error` | `|cov80 − 0.80| ≤ 0.20` |
| disagreement | `max_p_up_spread` | ≤ 0.15 |
| disagreement | `max_horizon_conflicts` | 0 |
| disagreement | `no_opposing_hypotheses` | true |
| missing | `core_evidence_complete` | core missing = 0 |
| missing | `max_missing_score` | ≤ 0.60 |

### 3. Selective risk (walk-forward backtest)

Har horizon par historical bars i (wahi start jo 06.09 walk-forward use karta hai) par
usi policy ko point-in-time dohraya jata hai:
- **error** = 1 agar realized return `r_{i,i+h}` 80% band `[q10, q90]` se bahar gira ho.
- **data gate** = bar i tak ke bar-dates/bars se (stale = 0 by construction).
- **model gate** = cumulative calibration stats **sirf un forecasts ke** jo bar i tak
  resolve ho chuke (`j + h <= i`) — as-of point-in-time, look-ahead nahi.
- **disagreement gate** = bar i par available horizons ke `p_up` spread.

Output per horizon: `coverage = allowed/n`, `error_rate_when_allowed` (selective risk),
`error_rate_when_abstained`, `base_error_rate`, `risk_gain = base − allowed`,
`abstention_reason_counts`, `effective_n = n/h`.

`missing` gate historical backtest mein evaluate nahi hota kyunke context records ki
history maujood nahi — record `excluded_gates` mein saaf likhta hai.

## Logic design (step-by-step)

1. `rows = rows_from_bars(bars, as_of)` — future bars drop. `len < 320` → `available:false`,
   `decision: no_trade` (saare schema keys ke saath), reason `min_bars`.
2. Live state:
   - `cal_state = forecast_state(pair, bars, as_of, cal_spec)` (06.09) — per horizon
     forecast + calibration; `regime = cal_state.regime`.
   - `labels = multi_timeframe_state(pair, bars, as_of)` → `conflicts`.
   - `directions = signal_at(rows, last, trend_spec)` → teen hypotheses ke directions.
   - `data = data_uncertainty(rows, last, as_of, spec)`.
   - `disagreement = max(spread/0.15, conflicts, opposing)`.
   - `evidence = build_evidence(...)` — derived core items + `scan_evidence` disk se
     (latest record `<= as_of`, age ≤ 7 din).
3. Per horizon model uncertainty 06.09 calibration block se; breaches list banao.
4. Policy: `breaches` (scope + rule + value + threshold); `decision = no_trade` agar
   koi bhi breach ho (pair-level ya horizon-level).
5. Selective risk: teen horizons ke liye walk-forward series banao (expanding pool,
   same `_choose_table` / `_ordered_quantiles` jo 06.09 use karta hai), phir point-in-time
   model snapshots + data + spread par policy chalao, outcomes se compare karo.
6. Record validate karke `uncertainty/<pair>/<date>.json` likho.

**Look-ahead kyun nahi hai:** live state sirf `rows[:last+1]` aur `<= as_of` records se;
backtest model snapshot bar `i` par sirf `j+h <= i` wale resolved forecasts se banta hai,
aur forecast khud `j <= i-h` wale outcomes se — wahi 06.09 ka rule. Test pin karte hain
ke `as_of` ke baad ke bars state nahi badalte, aur `as_of` ke baad ka record evidence
mein nahi aata.

## Record schema — `apex.abstention.state/v1`

| Key | Kya |
|---|---|
| `pair`, `as_of`, `available`, `data_through`, `observations`, `period` | header |
| `decision` | `trade_allowed` / `no_trade` — pair-level strict (any breach) |
| `decision_reasons` | breaches list (`scope`, `rule`, `value`, `threshold`) |
| `uncertainty` | `data`, `model`, `disagreement`, `missing` — chaar alag blocks, har ek `score` + raw components; **koi merged uncertainty score nahi** |
| `horizons.<h>` | `days`, `available`, `model_uncertainty` (score + components), `decision`, `reasons` |
| `policy` | `policy_id`, `semantics: any_breach_implies_no_trade`, `thresholds`, `breaches`, `n_rules_checked`, `decision` |
| `selective_risk` | `available`, `evaluated_gates`, `excluded_gates`, `error_definition`, `horizons.<h>` selective risk numbers |
| `evidence` | `score`, `total_weight`, `missing_core`, `items` (name, kind, weight, status, age_days, detail) |
| `spec`, `limits` | config + caveats |

## Failure modes

| Kya | Rok |
|---|---|
| Uncertainty ko sirf model confidence se represent karna | Chaar alag sources (`data`, `model`, `disagreement`, `missing`), koi merged score nahi |
| Abstention ko optional rakhna | Policy deterministic: `any_breach → no_trade`; breaches list record mein |
| Stale data par forecast dena | `max_stale_days` + `max_missing_sessions_60` gates; evidence staleness |
| Missing evidence ko ignore karna | Evidence checklist weighted missing score + core hard gate |
| Calibration tootne par bhi trade | `max_calibration_error`, `min_skill_vs_random_walk`, regime cell gates |
| Horizon merge karna | Per-horizon model uncertainty + decision; pair-level decision sirf strict `no_trade` |
| Selective risk ko in-sample dikhana | Backtest point-in-time: model snapshot `j+h <= i`; `effective_n = n/h` |
| As-of ke baad ka record use karna | `scan_evidence` sirf `<= as_of` files; test future record par pin karta hai |
| Missing gate ko backtest mein chhupana | `selective_risk.evaluated_gates` / `excluded_gates` explicitly |
| Threshold ko data par tune karna | Thresholds a priori, documented; raw values record mein taake audit ho sake |

## Code

| File | Kaam |
|---|---|
| `abstention.py` | `AbstentionSpec`, `data_uncertainty`, `model_uncertainty`, `disagreement_state`, `scan_evidence`, `build_evidence`, `selective_risk`, `abstention_state` |
| `../../_tools/run_abstention.py` | Daily bars + 06.09 + evidence scan se `uncertainty/<pair>/<date>.json` |
| `../../tests/test_abstention.py` | tests (mechanics, policy determinism, online/as-of, selective risk, schema, real captures) |

```
python _tools/run_abstention.py --date 2026-12-20
```

## Evidence — 2026-12-24

`python _tools/run_abstention.py --date 2026-12-20`, 1500 bars each, data through
2026-12-18 (as_of Sunday, stale 2 din):

```
EURUSD: decision no_trade | data 0.400 (stale 2d, missing 0, invalid 0) | model 1.000 | disagreement 0.527 (p_up spread 0.079) | missing 0.240 (core missing [])
  1w: trade_allowed | model 0.370 [cal_err 0.037, skill -0.0144, eff_n 244.0, regime cov80 0.866 n=67]
  1m: trade_allowed | model 0.631 [cal_err 0.046, skill -0.0631, eff_n 56.6,  regime cov80 0.881 n=59]
  3m: no_trade      | model 1.000 [cal_err 0.057, skill -0.1527, eff_n 16.9,  regime cov80 0.579 n=57]
        breaches: min_skill_vs_random_walk=-0.1527, min_effective_n=16.9, max_regime_coverage_error=0.221

XAUUSD: decision no_trade | data 0.400 (stale 2d, missing 0, invalid 0) | model 1.000 | disagreement 0.500 (p_up spread 0.075) | missing 0.240 (core missing [])
  1w: trade_allowed | model 0.410 [cal_err 0.041, skill +0.0043, eff_n 244.0, regime cov80 0.813 n=198]
  1m: trade_allowed | model 0.400 [cal_err 0.040, skill -0.0017, eff_n 56.6,  regime cov80 0.842 n=196]
  3m: no_trade      | model 1.000 [cal_err 0.159, skill +0.0688, eff_n 16.9,  regime cov80 0.538 n=171]
        breaches: max_calibration_error=0.159, min_effective_n=16.9, max_regime_coverage_error=0.262
```

Selective risk walk-forward (data/model/disagreement gates; error = 80% band miss):

| pair | h | n (eff) | coverage | err allowed | err abstained | base | risk_gain |
|---|---|---|---|---|---|---|---|
| EURUSD | 1w | 1220 (244.0) | 0.714 | 0.246 | 0.215 | 0.237 | −0.009 |
| EURUSD | 1m | 1188 (56.6) | 0.423 | 0.275 | 0.224 | 0.246 | −0.029 |
| EURUSD | 3m | 1062 (16.9) | 0.000 | — | 0.257 | 0.257 | — |
| XAUUSD | 1w | 1220 (244.0) | 0.266 | 0.275 | 0.229 | 0.241 | −0.034 |
| XAUUSD | 1m | 1188 (56.6) | 0.114 | 0.221 | 0.242 | 0.240 | +0.019 |
| XAUUSD | 3m | 1062 (16.9) | 0.000 | — | 0.359 | 0.359 | — |

Chaar cheezein is table se seedha nikalti hain.

**Pehli: aaj ka jawab 3m par `no_trade` hai, 1w/1m par `trade_allowed` — aur pair-level
strict decision `no_trade`.** EURUSD 3m `min_skill_vs_random_walk` (−0.153), `effective_n`
(16.9 < 30) aur regime cell (cov80 0.579) se reject hota hai; gold 3m `max_calibration_error`
(0.159), `effective_n` (−) aur regime cell (0.538) se. 1w/1m ka model uncertainty 0.37–0.63
hai magar koi gate nahi toota. Evidence missing score 0.240 — core sab maujood, context
mein `currency_strength` thin (1/45 pairs), `mechanism` as_of 2026-12-20 tak koi record
nahi (pehla record 2026-12-24 ka hai), `intraday` thin, aur options/implied/basis/
geopolitical scaffolded.

**Doosri: 3m ka `effective_n` aaj ke history se structurally 30 tak nahi pohanch sakta.**
1500 bars par 3m walk-forward ke 1062 forecasts hain magar `effective_n = 1062/63 = 16.9`
— threshold 30 ke liye ~1890 bars chahiye. Isi liye selective risk ka coverage 3m par
**0.000** hai: policy ne pichhle ~4 saal ke har 3m forecast ko reject kiya. Yeh bug nahi,
honest natija hai — 3m ka calibrated band is history par verified nahi hota.

**Teesri: gates band-miss ko kam nahi karte — selective risk ka risk_gain mostly negative.**
EURUSD 1w/1m par allowed days ka error rate (0.246 / 0.275) base (0.237 / 0.246) se
**zyada** hai; gold 1w par bhi (−0.034); sirf gold 1m par +0.019. Yani `model` +
`disagreement` gates jo din allow karte hain woh 80% band miss ke hawaley se behtar din
nahi hain (kuch hawalon se kharaab — regime cell complete jab hota hai tab calibration
zyada tight hoti hai). Yeh is component ka sab se ahem imaandar jawab: **abstention policy
selectivity ka dawa nahi karti jab tak selective risk khud na dikhaye**, aur yahan woh
dikha rahi hai ke fayda nahi bana. `max_p_up_spread` 1w par 95/1220 (EURUSD) aur 654/1220
(gold) din reject karta hai — horizons ka p_up spread aksar 0.15 se zyada hota hai.

**Chauthi: data gate aaj pass hai magar 2 din ka weekend staleness already score 0.40 hai.**
2026-12-20 Sunday hai, aakhri bar Friday 2026-12-18 ka — `stale_days = 2`, `stale_limit = 5`
(threshold breach 5 se zyada par). 1500 bars mein last 60 ke andar koi gap > 3 din nahi,
koi invalid OHLC nahi. `missing` score 0.240 ka poora hissa context records ka hai
(core missing []).

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Naya forecast / probability | 06.09 ki distribution par policy lagti hai, forecast khud yahan nahi banta |
| Position size / Kelly | Policy sirf allow/abstain batati hai; sizing Layer 07 ka kaam |
| Options-implied uncertainty | Options sources maujood nahi — missing checklist mein `unavailable` |
| Intraday uncertainty | Daily bars; M1 capture 13 din ka |
| Live track record | Backtest walk-forward hai; live trades ka record nahi |
| Missing evidence ka impute | Absent evidence `unavailable` rehti hai aur gate ko trigger karti hai |
| Merged "confidence" score | Chaar sources alag; policy raw thresholds par chalti hai |

## Status

`implemented` — 36 tests in `../../tests/test_abstention.py` (4 asli captures par
`TestRealCapture`), sab pass. Tests pin karte hain: chaar uncertainty sources alag hain
aur koi merged confidence score nahi; `no_trade` iff koi breach; `as_of` ke baad ke bars
state nahi badalte; evidence scan as_of ke baad ke records ignore karta hai; model
snapshot point-in-time hai (`j + h <= i`); impossible policy sab kuch abstain karti hai;
aur real captures par numbers (EURUSD 1w cov80 0.866, skill −0.0144, eff_n 244; gold 3m
cal_err 0.159; selective risk coverage 0.714 / 0.266 / 0.000).
