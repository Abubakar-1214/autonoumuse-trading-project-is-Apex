---
title: 06.05 — Carry and Risk-Premium Intelligence
component: carry_premium
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.05 — Carry and Risk-Premium Intelligence

## Kaam

Carry ko do hisson mein naapna — **net carry** (jo hamare broker par milta hai) aur
**rate differential** (jo UIP ke hisaab se milna chahiye tha) — aur uske saath
**crash risk**: carry side ke khilaf kitne bare losses kabhi kabhi aate hain, aur woh
ek saal ke carry ke muqable kitne bare hain. Positive carry ko free return **nahi**
samjha jata.

## Research basis

| Baat | Kahan se |
|---|---|
| Carry trades ke returns negative skew hote hain: steady chhota carry, phir achanak bara loss (crash risk); high-interest currencies crises mein sharply depreciate hoti hain | Brunnermeier, Nagel & Pedersen (2008), *Carry Trades and Currency Crashes*, NBER Macroeconomics Annual 23 |
| High-interest currencies global FX volatility innovations ke saath negative co-move karti hain — unexpected high vol mein carry ki returns kam | Menkhoff, Sarno, Schmeling & Schrimpf (2012), *Carry Trades and Global Foreign Exchange Volatility*, Journal of Finance 67(2) |
| Forward premium / positive carry expected depreciation nahi batata | Fama (1984), *Forward and Spot Exchange Rates*; 04.03 ka `uip.warning` |
| Peso problem: sample mein crash na aaya ho to bhi crash risk ho sakta hai — is liye tail history ke saath sample ka size aur window likha jata hai | Burnside, Eichenbaum, Kleshchelski & Rebelo (2011), *Do Peso Problems Explain the Returns to the Carry Trade?* |

Isi liye design: **ek "carry score" nahi**, balke carry side, us par broker vs rate
carry, cost breakeven, aur us side ka loss tail alag alag publish hota hai. Jahan
benchmark ya evidence maujood nahi wahan `unavailable` hai, guess nahi.

## Reads

| Input | Path |
|---|---|
| Daily bars (MT5 OHLC + spread) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` |
| Broker swap + rate differential (04.03) | `../../04_rates/03_fx_forward/forward/` — records built from `../../tests/fixtures/mt5_swaps.json`, `../../tests/fixtures/ecb_estr_daily.csv`, `../../tests/fixtures/fred_sofr.json` |
| Realized vol + jumps (04.06) | `../../04_rates/06_volatility/vol/` — `regime`, `jumps.count`, `jumps.share_of_variance`, `spec.local_window`/`jump_z` |
| Vol rule (cross-check) | `../../04_rates/06_volatility/volatility.py` same local-sigma rule |

## Does

- **Carry side**: rate differential ka positive side (`basis: rate_differential`); benchmark
  na ho (metal) to broker swap ka best side (`basis: broker_swap`). Dono side ka broker
  swap aur rate carry record mein alag hain; `direction_agrees` batata hai dono ek taraf
  hain ya nahi
- **Net carry vs rate differential**: carry side par `broker_pct_per_year` (account ko
  milta hai) vs `rate_differential_pct_per_year` (UIP expected); gap bp mein (04.03 ka
  markup/asymmetry)
- **Performance** (`daily rebalanced` carry side, today's swap applied across the captured
  window — historical carry strategy ka backtest nahi): price/broker/rate totals, hit rate,
  skew, p05/p01, worst day, worst 5-day, max drawdown
- **Crash risk**: top 5 worst daily losses aur top 3 worst 5-day windows; har episode par
  local-sigma `z_local` aur `is_jump`; adverse jumps ki list (jumps jo carry side ke
  khilaf gaye), aur `worst_day_as_years_of_carry` (worst din = kitne saal ka carry);
  `checks` (negative skew, worst day > annual broker/rate carry, adverse jumps present)
- **Jump rule**: 04.06 wala hi local-sigma rule (window 21, `|z| > 4`), recompute kiya
  jata hai taake adverse jumps list bane — `matches_vol_record_count` cross-check karta hai
- **Cost**: median round-trip spread bps (`bar` ke apne spread se); carry se breakeven
  nights broker ke liye aur rate differential ke liye; carry 0 ya negative ho to breakeven
  `null` (kabhi nahi)
- **Vol context**: 04.06 record ka `regime`, expansion, jump count, `share_of_variance`,
  biggest/recent jumps; `implied.available = false` carry forward
- **Verdict** (deterministic label, score nahi): `positive_broker_carry`,
  `positive_on_rate_differential_only`, `no_positive_carry`, `no_rate_benchmark`;
  `crash_risk.label`: `crash_tail_present` / `no_crash_tail_in_window`
- **Unavailable paths**: carry record missing / as_of ke baad / swap terms nahi / bars <
  `min_bars` → poori state `available: false` + reason; vol record missing ya as_of ke baad
  → sirf `vol_context.available = false` (crash tail bars se phir bhi banta hai); metal
  rate benchmark → `rate_available: false` aur rate fields `null`

## Writes

| Output | Path |
|---|---|
| Carry state | `carry/<pair>/<date>.json` |

## Check

- Net carry performance: broker vs rate totals, hit rate, skew, max drawdown
- Tail loss: worst day, worst 5-day, adverse jumps, worst day in years of carry
- Record `_shared/records.py` ke `apex.carry_premium.state/v1` se validate hota hai

## Failure modes

| Kya | Rok |
|---|---|
| Positive carry ko free return samajhna | `crash_risk` tail + `worst_day_as_years_of_carry` + `checks` |
| Broker swap ko interbank carry samajhna | `carry.basis`, `net_carry.broker_minus_rate_bp`, `limits.broker_not_interbank` |
| Broker floor ko rate differential samajhna | broker aur rate alag fields; gap bp mein; `verdict` `positive_on_rate_differential_only` |
| Transaction cost ignore karna | `cost.round_trip_bps_median` + `breakeven_nights_broker` / `breakeven_nights_rate` |
| Aaj ki carry side ko historical strategy samajhna | `performance.assumption` + `limits.current_swap_over_history` |
| Look-ahead | `rows_from_bars` as_of ke baad ke bars drop karta hai; carry/vol record as_of guard; jump z sirf pichhle `local_window` returns se |
| Metal par jhoota rate benchmark | `no_rate_benchmark` verdict, `rate_available: false`, rate fields `null` |
| Thin history par guess | `min_bars` se kam bars par `available: false` |
| Stale vol record ka istemal | `vol_context` time check; crash tail apne bars se, vol rule ka cross-check `null` |

## Code

| File | Kaam |
|---|---|
| `carry_premium.py` | `CarryPremiumSpec`, `rows_from_bars`, `round_trip_cost_pct`, `carry_side`, `local_jump_map`, `vol_context`, `carry_premium_state` |
| `../../_tools/run_carry_premium.py` | 04_rates carry + vol records aur daily bars se `carry/<pair>/<date>.json` |
| `../../tests/test_carry_premium.py` | 34 tests (features, side selection, crash tail, as-of/online, schema, 9 real-capture tests) |

```
python _tools/run_carry_premium.py --date 2026-12-20
```

## Evidence — 2026-12-24

```
EURUSD: carry side short (rate_differential) | broker +0.00%/yr vs rate diff +1.59%/yr | positive_on_rate_differential_only
        window 2022-03-02 -> 2026-12-18 | price +1.26% broker +1.26% rate +8.07% | hit 0.518 skew -0.352 | max DD -21.76%
        worst day 2025-04-10 -2.80% (z 5.3, jump True) | worst 5d 2022-11-11 -4.20% | crash_tail_present
        jumps 9 total (vol rule) — 5 against carry, 4 with carry | matches vol record: True
        cost 1.51 bps round trip | breakeven nights: broker None rate 3.5

XAUUSD: carry side short (broker_swap) | broker +0.00%/yr vs rate diff unavailable | no_rate_benchmark
        window 2022-02-22 -> 2026-12-18 | price -57.13% broker -57.13% rate unavailable | hit 0.478 skew +0.536 | max DD -73.18%
        worst day 2026-01-28 -6.58% (z 5.96, jump True) | worst 5d 2026-01-28 -10.51% | crash_tail_present
        jumps 13 total (vol rule) — 7 against carry, 6 with carry | matches vol record: True
        cost 1.49 bps round trip | breakeven nights: broker None rate None
```

Paanch cheezein is table se seedha nikalti hain.

**Pehli: "positive carry" hamare account par zero hai.** EURUSD ka rate differential short
side ko **+1.59%/yr** deta hai (€STR 2.443% vs SOFR 4.03%), magar broker ka short swap
**0.00%/yr** hai aur long **−1.95%/yr** — 04.03 wala gap **−158.7 bp**. Yani jo carry
strategy rate differential par bharosa karti, usay is broker par kuch nahi milta; long
karne par ulta lagta hai. Isi liye verdict `positive_on_rate_differential_only` hai.

**Doosri: rate carry (agar milta) 4.8 saal mein +8.07% deti, magar raaste mein −21.76% ka
drawdown.** Aaj ki short side ko window par hold karne par price rebalanced total **+1.26%**
aur rate carry ke saath **+8.07%**; hit rate 0.518, skew **−0.352**. Yani skewed return
profile wahi hai jo literature kehti hai — chhote chhote fayde aur beech mein bara loss.

**Teesri: ek din saal bhar ka carry kha jata hai.** Worst din **2025-04-10 −2.80%** (EUR up,
z 5.30 — jump) rate carry ke **1.76 saal** ke barabar hai. Worst 5-din window **−4.20%**
(2022-11-11). 9 jumps mein se **5 carry ke khilaf** gaye (sabse bare: +2.80%, +1.15%,
+1.39% EUR up). Isi liye `crash_risk.label: crash_tail_present` hai.

**Chauthi: cost ke saath breakeven rate carry se 3.5 raat, broker carry se kabhi nahi.**
Round-trip spread **1.51 bps** (median, bar ke apne spread se). Rate carry (1.59%/yr =
0.00435%/raat) se cost 3.5 raat mein cover hota hai; broker carry 0.00%/yr se kabhi nahi.
Aur ek 2.8% ka ding 644 raaton ka rate carry hai.

**Panchwi: gold carry trade nahi hai — aur uska tail bhi hai.** XAUUSD long swap
**−4.67%/yr**, short **0.00%/yr**, koi rate benchmark nahi (`no_rate_benchmark`). Jo
broker-best side (short) hai woh bhi 4.8 saal mein **−57.13%** rahi (gold rally), max DD
**−73.18%**, worst din **2026-01-28 −6.58%** (z 5.96 — jump) aur 13 jumps mein se **7
carry ke khilaf**. Yani "sasta swap" ek carry premium nahi, sirf short squeeze ka tail hai.

**Cross-check**: dono pairs par recomputed local-sigma jump count 04.06 ke record se
match karta hai (`matches_vol_record_count: true`; EURUSD 9, XAUUSD 13).

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Historical carry strategy backtest | Daily historical swap/rates nahi; `performance` aaj ki side ka window parcha hai |
| Interbank forward-implied carry | Forward points ka source nahi — 04.03 ka swap leg hi broker swap hai |
| Options-implied crash risk (risk reversals / skew) | FX options source nahi — crash tail realized bars se hai |
| Diversified carry portfolio / carry factor | Sirf ek pair (EURUSD) aur gold; cross-sectional carry ke liye multi-pair panel chahiye |
| Forecast / calibrated probability | Tail ka record hai, forecast nahi — calibration `09_calibration` mein |
| Vol forecast | 04.06 ka realized vol context hi use hota hai; GARCH/HAR nahi |

## Status

`implemented` — 34 tests, jin mein 9 asli captures par (`TestRealCapture`). Tests pin karte
hain: carry side rate differential se aati hai aur broker swap se alag rehti hai; crash tail
carry side ke loss par hai (raw return par nahi); `as_of` ke baad ka data state nahi badalta;
metal par rate benchmark `unavailable` hai; aur unavailable records bhi schema validate
karte hain.
