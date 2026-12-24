---
title: 06.07 — Causal and Mechanism Reasoning Intelligence
component: mechanism
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.07 — Causal and Mechanism Reasoning Intelligence

## Kaam

Correlation se aage ja kar possible causal channel, assumptions aur alternative explanations identify karna.

## Research basis

| Baat | Kahan se |
|---|---|
| Rate differential = carry ka core; theory kehti hai wider USD differential → USD stronger, magar forward-premium literature isay itna seedha nahi maanti | Uncovered interest parity / Fama (1984) forward premium puzzle |
| Real yield gold ka opportunity cost hai (zero-yield asset) aur currency ka discount-rate channel | 04.01 yield_curve ka decomposition: nominal = real + breakeven; driver `real_yield` |
| Risk-off mein dollar haven demand; gold safe-haven theory | 04.09 risk_appetite ka haven ranking — capture mein gold `risk_asset` nikla (stress months mean −3.64%) |
| Dollar squeeze = broad dollar strong + funding tight | 04.08 dollar_funding ka `cycle` (cross-currency basis capture nahi hua) |
| Crowding contrarian theory vs positioning momentum: COT extremes ke baad reversion ya continuation — dono empirically dekhe gaye hain | 05.10 crowding ka note: "crowding vulnerability hai, timing nahi" |
| Observational data se causality nahi nikalti; theory ko evidence nahi ginna | Component ke apne failure modes (neeche) |

Isi liye design: **ek channel = ek theory + ek proxy + ek measurable sign test + ek falsification
statement**. Jo theory history mein nazar aayi woh `measured`, jo ulti nikli woh `contradicted`,
jiski history hi nahi woh `theoretical` ya `untested`. `causal` hamesha `false`.

## Reads

| Input | Path | Halat |
|---|---|---|
| Pair daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` | Maujood — 1500 bars |
| US real yield (FRED DFII10, monthly) | `../../tests/fixtures/fred_dfii10_monthly.json` | Maujood — 71 obs (2021-01 → 2026-11) |
| US 10y (FRED DGS10, monthly) | `../../tests/fixtures/fred_dgs10_monthly.json` | Maujood — 71 obs |
| EUR 10y (ECB AAA spot, daily) | `../../tests/fixtures/ecb_10y.csv` | **Thin — sirf ~3 mahine (2026-09 → 2026-12)** |
| VIX, S&P 500 (FRED, monthly) | `fred_vix.json`, `fred_sp500.json` | Maujood — 71 obs |
| Broad dollar (FRED DTWEXBGS, monthly) | `fred_dxy.json` | Maujood — 71 obs |
| SOFR, EFFR (FRED, monthly) | `fred_sofr.json`, `fred_fedfunds.json` | Maujood — 71 obs |
| COT speculative positioning (CFTC) | `cftc_cot_eurfx_history.json` (102 hafte), `cftc_cot_gold_history.json` (129 hafte) | Maujood |
| Upstream records (sirf current reading) | `../../04_rates/01_yield_curve/curve/{USD,EUR}/`, `../../04_rates/08_dollar_funding/funding/`, `../../04_rates/09_risk_appetite/risk/`, `../../04_rates/07_cross_asset/dependency/EURUSD/`, `../../05_positioning/10_crowding/crowding/<pair>/` | Maujood; record `as_of` se aage nahi padha jata |

## Does

Paanch channels ka **checklist**, har pair par (`rate_differential`, `real_yield`,
`risk_appetite`, `dollar_funding`, `positioning`). Har channel ke saath:

- **theory** aur **expected_sign** — proxy change aur next-period return ke darmiyan theory ka sign
- **current** — latest proxy reading → price par theoretical **direction** (`up` / `down` / `neutral` / `unavailable`); `usable` sirf tab jab channel `measured` ho
- **tests** — proxy change aur next-month return (positioning: forward 4-week return) ka correlation, `n`, `hit_rate`, `baseline_up_rate`, chronological halves
- **evidence_level** — `measured` / `contradicted` / `theoretical` / `untested` (definitions neeche)
- **falsification** — testable implication + woh observation jo usay ghalat sabit kare + `status` (`holds_in_capture` / `falsified_in_capture` / `pending`)

Top-level **summary** — level counts, falsification rate (`falsified / tested`),
strongest relationship, aur `directional_theory` (sab channels) vs `directional_measured`
(sirf measured channels) — yani competing channels alag rehte hain, ek ko poori wajah nahi
maana jata. `causal: false` har record mein.

### Evidence level — matlab aur rule

| Level | Matlab | Kab |
|---|---|---|
| `measured` | direct test ne theory ka sign diya | `n ≥ 24` aur `|r| ≥ 0.20` aur `sign(r) == expected_sign` |
| `contradicted` | test ne theory ke khilaf sign diya | `n ≥ 24` aur `|r| ≥ 0.20` aur `sign(r) != expected_sign` (kisi bhi test par) |
| `theoretical` | proxy capture mein nahi — sirf theory | sab tests `absent` |
| `untested` | test defined hai magar verdict tak nahi pahuncha (samples kam ya |r| floor se neeche) ya channel pair par applicable nahi | direct test `thin`/`inconclusive` (aur partial bhi) |

Partial test (e.g. US long yield leg akela, differential nahi) roll-up mein `measured` nahi
banata — woh sirf `supporting_tests` jaisi evidence hai.

### Test verdict — rule

| Verdict | `n < 24` | `|r| ≥ 0.20` | `|r| < 0.20` |
|---|---|---|---|
| `supports` | `thin` | theory ka sign | — |
| `contradicts` | — | ulta sign | — |
| `inconclusive` | — | — | yahi |

## Spec — record schema

```
mechanism/<pair>/<date>.json          schema: apex.mechanism.state/v1
  pair, as_of, available, causal (false), data_through, observations
  channels: { <name>: channel }
  summary:  { levels, tested, falsified, falsification{tested,falsified,rate},
              strongest_relationship, directional_theory, directional_measured, note }
  upstream: { curve_usd, curve_eur, funding, risk, cross_asset, crowding }
  spec:     MechanismSpec.to_dict()
  limits:   { causal, monthly, real_yield, rate_differential_history, funding_spread,
              positioning_overlap, positioning_coverage, in_sample, theory_direction,
              not_a_forecast, not_attribution }
```

Channel record ke required keys: `channel`, `applicable`, `theory`, `expected_sign`, `proxy`,
`frequency`, `current`, `tests`, `evidence_level`, `evidence_reason`, `falsification`.

Unavailable paths:

- Monthly closes `< 24` → `available: false`, `channels: {}`, `summary: {}`, `limits.reason`
- Koi proxy series nahi → test `absent` → channel `theoretical` (guess nahi)
- EUR 10y history 3 mahine → `differential_change` test `thin` (n=2), channel `untested`
- Gold par `rate_differential` → `applicable: false`, `current.direction: "unavailable"`
- COT history `< 30` hafte ya koi report nahi → test `absent`, current `unavailable` + reason
- Upstream record `as_of` ke baad ka ho → `upstream.<key>.available: false` aur current raw series se compute hota hai

## Logic design — algorithm

1. **Bars → monthly closes** (`monthly_closes`, `as_of` cutoff): har mahine ka aakhri close;
   `monthly_returns` = month-over-month % return. `daily_closes` positioning ke liye (sorted).
2. **Series prep** (sab `as_of` mahine tak truncate — `upto`): `changes(rows, 100)` barhne wale
   levels ko bp/delta mein badalta hai; `difference(us_10y, eur_10y)` differential banata hai.
3. **Har channel ke tests** — `correlation_test(name, proxy_map, return_map, expected_sign, spec)`:
   common mahinon par `r = pearson(proxy_change, next-month return)`; `hit_rate` = share jahan
   `sign(return) == expected_sign × sign(proxy_change)`; `baseline_up_rate`; halves = pehla vs doosra
   aadha `r` (sirf jab `n ≥ 2 × min_obs`). Verdict upar ke rule se.
4. **Positioning ka alag test** — `positioning_series`: COT reports ISO week par dedupe
   (`parse_cot`), speculative net = TFF `asset_mgr + lev_money + other_rept` (EUR_FX) ya legacy
   `noncomm` (GOLD). Har report ka percentile **expanding** history se (online — us hafte tak).
   Release = report date + 3 din; return = release par ya uske baad ke pehle trading day se
   `+20` trading days tak. Verdict wahi rule se; saath `extremes` (pct ≥ 0.90 / ≤ 0.10 ka hit
   rate aur mean forward) aur non-overlapping (har 4th report) correlation.
5. **Roll-up** — `_roll_up(tests)`: koi `contradicts` → `contradicted`; warna koi direct
   `supports` → `measured`; sab `absent` → `theoretical`; warna `untested` (not-applicable par
   `untested`). Reason mein test ke naam, `r` aur `n`.
6. **Current direction** — latest proxy change (`change_window` = 1 mahina; differential ke liye
   upstream curve ka 3-mahine ka `long_change_bps` farq). `implied_direction(change, expected_sign)`:
   `change × sign > 0` → `up`. Positioning: percentile ≥ 0.90 → `down`, ≤ 0.10 → `up`, warna
   `neutral`. `usable` = `evidence_level == measured`.
7. **Falsification** — `status`: `measured` → `holds_in_capture`, `contradicted` →
   `falsified_in_capture`, warna `pending`. Claim aur `falsified_if` har channel mein likha hua.
8. **Summary** — level counts, falsification rate, strongest `|r|`, aur direction lists.
9. **Point-in-time** — sab series, bars, COT aur upstream records `as_of` par cut; percentile
   expanding; forward return sirf release ke baad; `as_of` badalne par future data state nahi badal sakta.

## Writes

| Output | Path |
|---|---|
| Mechanism map | `mechanism/<pair>/<date>.json` |

## Check

- **Hypothesis falsification rate** — `summary.falsification = {tested, falsified, rate}`;
  2026-12-24 par EURUSD 0/3, XAUUSD 2/4.
- **Predictive usefulness** — `summary.strongest_relationship` aur har test ka `correlation`,
  `hit_rate` vs `baseline_up_rate`, `halves.same_sign`; record `apex.mechanism.state/v1` se validate hota hai.

## Failure modes

| Kya | Rok |
|---|---|
| Observational data se causality claim | `causal: false` default; `evidence_level` lazmi; `limits.causal` |
| Ek channel ko poori wajah samajhna | saare paanch channels saath; `directional_theory` vs `directional_measured`; `limits.not_attribution` |
| Theory ko evidence samajhna | `theoretical` alag; partial leg (`us_yield_only`) `measured` nahi banata |
| Ulti nikli theory chhupana | `contradicted` + `falsification.status = falsified_in_capture`; 2026-12-24: gold risk_appetite aur gold positioning |
| Thin history par verdict | `n < 24` → `thin`; direct test par channel `untested` |
| Look-ahead | har series `as_of` par cut; positioning percentile expanding, return release ke baad se; upstream record `as_of` check |
| Level aur change ko mix karna | `funding_spread_level` par `hit_rate: null` (level ka sign test nahi hota) |
| Overlapping observations chhupana | positioning test mein `non_overlapping` (har 4th report) saath; `limits.positioning_overlap` |

## Code

| File | Kaam |
|---|---|
| `mechanism.py` | `MechanismSpec`, `monthly_closes`, `daily_closes`, `monthly_returns`, `changes`, `difference`, `pearson`, `correlation_test`, `parse_cot`, `positioning_series`, `positioning_test`, `implied_direction`, `mechanism_state` |
| `../../_tools/run_mechanism.py` | Fixtures + upstream records se `mechanism/<pair>/<date>.json` (EURUSD, XAUUSD) |
| `../../tests/test_mechanism.py` | 38 tests (10 asli captures par — `TestRealCapture`) |

```
python _tools/run_mechanism.py --date 2026-12-24
```

## Evidence — 2026-12-24

```
EURUSD: 58 months (through 2026-12) | causal False
  channel            level        direct test                     r       n   verdict
  rate_differential  untested     differential_change             —       2   thin      (us_yield_only partial r -0.518, n=56)
  real_yield         measured     real_yield_change           -0.462     56   supports
  risk_appetite      measured     vix_change                  -0.423     56   supports  (sp500_return +0.376, n=56)
  dollar_funding     measured     broad_dollar                -0.919     56   supports  (funding_spread_level -0.082, n=56 inconclusive)
  positioning        untested     cot_net_percentile          +0.123     69   inconclusive
  levels: measured 3, untested 2 | falsification 0 of 3 tested (rate 0.0)
  directional_measured: down = real_yield, risk_appetite, dollar_funding

XAUUSD: 59 months (through 2026-12) | causal False
  channel            level         direct test                    r       n   verdict
  rate_differential  untested      not applicable (gold)          —       —   —
  real_yield         measured      real_yield_change          -0.369     57   supports
  risk_appetite      contradicted  vix_change                 -0.058     57   inconclusive  (sp500_return +0.205, n=57 contradicts)
  dollar_funding     measured      broad_dollar               -0.543     57   supports  (funding_spread_level -0.058, n=57 inconclusive)
  positioning        contradicted  cot_net_percentile         +0.225     96   contradicts
  levels: measured 2, contradicted 2, untested 1 | falsification 2 of 4 tested (rate 0.5)
  directional_measured: down = real_yield, dollar_funding
```

Paanch cheezein is output se seedhi nikalti hain.

**Pehli: rate differential ka statistical evidence maujood hi nahi.** EUR 10y capture sirf ~3
mahine ka hai, is liye `differential_change` ka `n = 2` (`thin`). Jo measured hai woh sirf US
long-yield leg hai (`r −0.518`, n=56) — aur woh differential nahi, partial proxy hai. Channel
isliye `untested` hai; differential ko "measured" kehna data se aage ka dawa hota.

**Doosri: gold par do theories capture ne khud ghalat sabit kin.** Safe-haven theory kehti hai
risk-off mein gold ooper — magar S&P 500 leg ka sign `+0.205` hai (ultra) aur VIX leg
`−0.058` (kuch nahi), aur stress months mein gold ka mean return `−3.64%` tha (04.09 risk
record). Contrarian positioning theory kehti hai crowded long → reversion; gold par `r = +0.225`
(n=96) — yani percentile barhne par forward return barha, continuation dikha. Dono
`contradicted` + `falsified_in_capture` hain, `falsification_rate` 0.5.

**Teesri: dollar ka leg strong hai, funding ka leg nahi.** Broad dollar `r −0.919` (EURUSD,
halves −0.927/−0.911) aur `−0.543` (gold) — `measured`. Magar SOFR−EFFR spread level ka sign
`−0.082` / `−0.058` hai (`inconclusive`): funding-stress ka apna leg is capture mein kuch nahi
kehta, aur cross-currency basis maujood hi nahi. Isliye channel `measured` hai magar reason
saaf batata hai ke measurement dollar leg se aaya.

**Chauthi: EURUSD positioning ab `inconclusive` hai, gold contradiction hai.** 30-hafte minimum
history ke baad EURUSD ka `cot_net_percentile` `r = +0.123` (n=69) floor 0.20 se neeche hai —
`untested`; non-overlapping subsample (har 4th report) `+0.359` hai, yani point estimate
continuation ki taraf hai magar sample chhota. Gold ka `+0.225` floor ke ooper hai → `contradicted`.

**Panchwi: theory ke both directions ek hi waqt mein.** XAUUSD par `directional_theory` mein
`risk_appetite` `up` kehta hai (VIX +2.43 points) jabke woh `contradicted` hai aur `usable:
false`; `directional_measured` mein sirf `real_yield` aur `dollar_funding` (down) hain. Contradicted
channel ka direction dikhaya jata hai magar usable nahi — yeh farq record mein explicit hai.

**Current readings (2026-11 / COT 2026-12-16):** US 10y real yield 2.78% (+18bp 1-month);
VIX 21.85 (+2.43); broad dollar 124.33 (+2.19% 1-month); USD−EUR 10y differential 1.716 pts
(+12.2bp 3-months, curve records se); COT speculative net percentile EURUSD 0.157 (long side),
gold 0.194 (long side) — dono neutral band mein, isliye positioning current `neutral`.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Causal claim | Observational data — `causal: false`; `evidence_level` sirf sign-test ka nateeja hai |
| EUR real yield / real yield differential | EUR real yield capture nahi hua (04.01) |
| Cross-currency basis funding stress | Basis capture nahi hua (04.08) |
| Daily-level mechanism test | Monthly overlap (~56 obs); daily event studies nahi |
| Granger / lead-lag causality | Sirf same-window / next-month sign test; lead-lag 02.07 ka kaam |
| Prediction / probability | Evidence levels probabilities nahi; calibration 09 ka kaam |
| Options / risk reversal positioning | Options capture nahi hua (04.04 blocked) |

## Status

`implemented` — 38 tests, jin mein 10 asli captures par (`TestRealCapture`). Tests pin karte hain:
`causal` hamesha false; theory ke khilaf sign `contradicted` hota hai chhupaya nahi jata; proxy
maujood na ho to `theoretical`; `as_of` ke baad ka data (bars, series, upstream record) state
nahi badal sakta; positioning percentile expanding hai aur return release ke baad se; aur
`funding_spread_level` par hit rate null hai. Real captures par EURUSD 3 measured / 2 untested
aur XAUUSD 2 measured / 2 contradicted / 1 untested — falsification rate 0.0 aur 0.5.
