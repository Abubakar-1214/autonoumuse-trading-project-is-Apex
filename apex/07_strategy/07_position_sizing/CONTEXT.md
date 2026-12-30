---
title: 07.07 — Position Sizing aur Risk Budgeting
component: position_sizing
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.07 — Position Sizing aur Risk Budgeting

## Kaam

Calibrated forecast distribution se **size** nikalna — confidence se nahi. Fractional
Kelly + vol targeting, cost ke baad net edge par; jab skill ya calibration theek na ho,
validated strategy na ho, ya net edge cost ke baad na bache to size **zero**
(`no_position`) — koi chhota made-up number nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Kelly fraction growth optimal hai magar estimate error par over-bet karta hai — fractional Kelly | Kelly (1956); Vince (1992); MacLean, Thorp & Ziemba (2011) |
| Continuous small-return Kelly approximation `f* = μ/σ²`; full Kelly leverage estimate error par blow-up karta hai, is liye cap 1/4 Kelly | Thorp (2006), *The Kelly criterion in blackjack, sports betting, and the stock market* |
| Vol targeting position risk ko equal karta hai | risk framework, research map §2.4; `../../04_rates/06_volatility/CONTEXT.md` |
| Sizing forecast distribution ka kaam hai, call ka nahi | `../../06_forecasting/09_calibration/CONTEXT.md` |
| Edge = expected move − cost; `min_edge_bps` (round trip + safety margin) se neeche koi edge "edge" nahi | `../06_cost_model/CONTEXT.md` |
| Per-trade risk budget: ek trade ka loss equity ka fixed % ho, stop distribution ki 80% band edge par | risk management convention; `stop_bps` forecast distribution se |
| Carry side par crash tail hoti hai (negative skew); carry-side size haircut | `../../06_forecasting/05_carry_premium/CONTEXT.md` (`crash_tail_present`); `uip_warning` |
| Validated strategy ke bagair size nahi | `../04_strategy_library/CONTEXT.md` (`library_state: empty`); `07_strategy/CONTEXT.md` non-negotiable #1 |
| Abstention bypass nahi hota | `../../06_forecasting/10_abstention/CONTEXT.md` — per-horizon `decision` |
| Reduced routing factor multiply hota hai (0.5), off → 0 | `../05_regime_routing/CONTEXT.md` (`sizing_factor`) |

## Reads

| Input | Path |
|---|---|
| Forecast + calibration (06.09) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` |
| Uncertainty + abstention (06.10) | `../../06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` |
| Cost model (07.06) | `../06_cost_model/cost/<instrument>/<date>.json` |
| Regime routing (07.05) | `../05_regime_routing/routing/<instrument>/<date>.json` |
| Carry premium (06.05) | `../../06_forecasting/05_carry_premium/carry/<instrument>/<date>.json` |
| Strategy library index (07.04) | `../04_strategy_library/library/index.json` |
| Instrument intel (lot, contract size) | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` |
| Risk limits / policy (07.09) | `../09_risk_limits/limits/<date>.json` — **nahi maujood (scaffolded)** |

## Research — jo data sach mein maujood hai

| Input | Halat (2026-12-20 captures) | Sizing mein |
|---|---|---|
| 06.09 forecast quantiles + calibration | **Maujood**, 1500 bars; EURUSD skill −0.0144 / −0.0631 / −0.1527, XAUUSD +0.0043 / −0.0017 / +0.0688 | gross edge distribution se; skill ≤ 0 → size 0 |
| 06.10 abstention | **Maujood**; pair-level `no_trade`; per-horizon 1w/1m `trade_allowed`, 3m `no_trade` (dono) | per-horizon gate + uncertainty shrink |
| 07.06 cost model | **Maujood**; EURUSD 2.0 bps short / 5.74–49.13 long; XAUUSD 1.13 short / 10.10–114.08 long | `round_trip_bps`, `min_edge_bps` per side × horizon |
| 07.05 routing | **Maujood**; 18 EURUSD / 15 XAUUSD strategies, **0 active** — sab `sizing_factor 0.0` | route factor 0 → `route_off` |
| 06.05 carry premium | **Maujood**; carry side `short` dono par; `crash_tail_present` | carry-side crash tail haircut ×0.75 |
| 07.04 strategy library | **Maujood, khali** — `library_state: empty`, 33 registered, 0 validated | `no_validated_strategy` |
| 06.08 scenarios | Scaffolded — nahi | — |
| Options / implied distribution | **Nahi** | distribution sirf 06.09 empirical quantiles se |
| Account equity / fills / execution | **Nahi — Layer 08 ka kaam** | `equity.available: false`, `lots.available: false`; size % of equity |
| 07.09 risk limits | **Nahi (scaffolded)** | spec default risk budget, `risk_limits.available: false` flag ke saath |

Honest state: 33 hypotheses, 0 validated, library khali, routing sab off, skill ≤ 0 — is liye
aaj dono instruments par `no_position` nikalta hai, har horizon par `risk_pct: 0.0`.

## Spec — record schema `apex.sizing.state/v1`

```
instrument, as_of, available, result (position|no_position|unavailable), reason, reasons[],
data_through, risk_budget{}, inputs{}, horizons{}, spec{}, limits{}
```

| Key | Kya |
|---|---|
| `reasons[]` | aggregated gate breaches — `scope`, `rule`, `value`, `threshold`, `detail`, `horizons[]` |
| `risk_budget` | `risk_per_trade_pct 0.5`, `max_risk_per_trade_pct 1.0`, `min_risk_pct 0.01`, `kelly_fraction_of_full 0.25`, `vol_target_horizon_pct 1.0`, `carry_tail_haircut 0.75`, `source: spec_default_pending_07_09`, `risk_limits{available:false, reason}` |
| `inputs.forecast` | available, age_days, as_of, data_through, pair, regime, source |
| `inputs.cost` | available, age_days, as_of, data_through, estimated, source |
| `inputs.carry` | available, side, kind, verdict, crash_tail, long/short_pct_per_year, carry_as_of, age_days, uip_warning |
| `inputs.abstention` | available, decision (pair-level), as_of |
| `inputs.routing` | available, as_of |
| `inputs.strategy_library` | available, library_state, total, active, registered_total, validated_ids, as_of |
| `inputs.equity` | `available: false`, `value: null`, reason (Layer 08) |
| `inputs.instrument_intel` | available, contract_size, volume_min, volume_step (exness.json) |
| `horizons.<h>` | `days`, `decision` (`position`/`no_position`), `side` (argmax net edge), `risk_pct`, `notional_pct`, `lots{available, value, reason}`, `stop_bps`, `invalidation_return_pct`, `distribution{mean_pct, median_pct, sigma_pct, q10_pct, q90_pct, p_up, n_points, basis}`, `calibration{skill_vs_random_walk, calibration_error, effective_n, n}`, `edge{gross_edge_bps, round_trip_bps, min_edge_bps, safety_margin_bps, net_edge_bps, meets_min_edge, net_positive, passes, stop_bps}`, `by_side{long, short}`, `kelly{full_kelly, fractional_kelly, notional_pct, risk_pct}`, `vol_target{target_horizon_vol_pct, horizon_vol_pct, notional_pct, risk_pct}`, `cap{risk_budget_pct, max_risk_per_trade_pct, binding, risk_before_factors_pct}`, `factors{route, route_label, uncertainty, uncertainty_score, carry_tail, carry_tail_applied, combined}`, `abstention{}`, `routing{}`, `carry{}`, `gate{passed, reasons[]}` |

Unavailable paths:

| Halat | Result |
|---|---|
| Forecast ya cost record missing / stale (> 7 din) / future-dated | `available: false`, `result: unavailable`, `horizons: {}`, reason |
| Library khali / strategy index missing | `available: true`, `result: no_position`, `no_validated_strategy` / `strategy_library_unavailable` |
| Horizon forecast, calibration, cost side, abstention ya routing missing | us horizon par `no_position` + reason code; baqi horizons independent |
| Equity / price / instrument intel missing | `risk_pct` % of equity rehta hai; `lots.available: false` + reason |

## Does

- **Distribution se edge**: 06.09 ke calibrated quantile points (q10..q90, %) ka equal-weight
  mean = gross expected move; `gross_edge_bps(long) = mean × 100`,
  `gross_edge_bps(short) = −mean × 100`; `sigma_pct` = quantile points ka population σ
- **Cost-aware**: `net_edge_bps = gross_edge_bps − round_trip_bps` (07.06, side × horizon);
  pass ke liye `net > 0` **aur** `gross >= min_edge_bps` (round trip + 25% safety margin)
- **Gates (koi bhi fail → us horizon par size 0)**:
  `skill_vs_random_walk > 0`, `06.10` horizon `decision == trade_allowed` (pair-level decision
  record mein alag), validated active strategy (07.04, instrument + horizon), routing
  `sizing_factor > 0`, forecast/calibration/cost available
- **Fractional Kelly**: `f* = μ_net / σ²` (continuous approximation, decimal returns),
  `fractional = kelly_fraction × f*`, `kelly_fraction = 0.25` hard cap (≤ 1/4 Kelly);
  `notional_pct = 100 × fractional`, `risk_pct = notional_pct × stop_bps / 100`
- **Vol targeting**: `notional_pct = 100 × vol_target_horizon_pct / sigma_pct` (1% horizon vol),
  same stop → `risk_pct`; size = `min(kelly, vol target, risk_budget_pct, max_risk_per_trade_pct)`
- **Stop**: `stop_bps = |q10| × 100` (long) / `q90 × 100` (short) — usi forecast distribution
  ki 80% band edge; `invalidation_return_pct` record hota hai (price stop Layer 08)
- **Factors**: routing `sizing_factor` × `(1 − model_uncertainty.score)` × carry tail
  (`0.75` agar side 06.05 ka carry side ho aur `crash_tail_present`); `combined` record
- **Cost-aware minimum size**: `risk_pct < min_risk_pct (0.01%)` → `no_position`
  (`below_minimum_size`); lots `volume_step` par **neeche** round, `volume_min` se neeche →
  `below_minimum_lot`
- **Lots**: sirf equity + entry price + instrument intel contract size/step milne par —
  `floor` to `volume_step`, kabhi upar nahi; equity na ho to `lots.available: false` (Layer 08)
- **Per-horizon independent**: 1w / 1m / 3m alag decisions; top-level `result` = `position`
  agar koi horizon position deta hai

## Logic design (step-by-step)

1. **Source freshness**: forecast, cost `as_of` se 7 din ke andar aur future-dated nahi.
   Forecast ya cost na ho → `unavailable` (horizons `{}`). Carry stale → carry context
   unavailable, haircut nahi.
2. **Per horizon (1w=5, 1m=21, 3m=63 bars)**:
   - `stats = distribution_stats(forecast.quantiles_pct)` → mean, median, sigma, q10, q90.
   - Har side ke liye `edge_for_side`: gross, round trip, min edge, net, stop, pass flags.
   - `side` = jis side ka `net_edge_bps` zyada (distribution decide karti hai, call nahi).
   - `kelly_size(net, sigma, stop)` → f*, fractional, notional_pct, risk_pct.
   - `vol_target_size(sigma, stop)` → notional_pct, risk_pct.
   - `raw_risk = min(kelly.risk_pct, vol.risk_pct, risk_budget_pct, max_risk_per_trade_pct)`.
   - Gates list (strategy, forecast, calibration, abstention, cost/edge, routing, stop).
   - Koi gate fail → `no_position`, `risk_pct 0`, `notional_pct 0`.
   - Warna `risk = raw_risk × route × (1 − uncertainty) × carry_tail`; `< 0.01%` →
     `below_minimum_size`; warna `notional = risk × 100 / stop_bps`, decision `position`.
   - Lots: equity + price + broker spec agar ho; `below_minimum_lot` → `no_position`.
3. **Roll-up**: `result = position` agar koi horizon position; reasons `(scope, rule)` par
   aggregate with horizon list; `reason` headline string.
4. Record validate karke `sizing/<instrument>/<date>.json` likho.

**Look-ahead kyun nahi:** koi price history scan nahi — sirf `<= as_of` pinned records
(06.09 forecast jo khud point-in-time hai, 07.06 cost, 06.05 carry, 06.10 abstention, 07.05
routing). Stale/future source refuse hota hai; output deterministic hai. Forward-looking
quantities forecast distribution se hi aate hain, usi din ke record se.

## Writes

| Output | Path |
|---|---|
| Position size | `sizing/<instrument>/<date>.json` |

## Check

- Net edge after cost > 0 **aur** gross ≥ `min_edge_bps` hi size > 0
- Max risk per trade limit ke andar (`raw_risk <= max_risk_per_trade_pct`)
- Fractional Kelly cap respected (`kelly_fraction <= 0.25`)
- Validated strategy na ho to `no_position` (aaj dono instruments par)

## Failure modes

| Kya | Rok |
|---|---|
| Confident forecast par over-sizing | skill ≤ 0 → 0; fractional Kelly cap 1/4; risk cap |
| Cost bhoole hue expected move | net edge = gross − cost; `gross >= min_edge_bps` |
| Vol change par risk badal jana | vol targeting; `stop_bps` record |
| Abstain hone par bhi size | 06.10 per-horizon `decision` gate |
| Fractional lot / contract size ghalat | instrument intel se `floor` rounding, `volume_min` gate |
| Regime `reduced` ignore | routing `sizing_factor` multiply (final factor, regime cell nahi) |
| Bina validated strategy size | 07.04 library gate — aaj `no_validated_strategy` |
| Equity invent karna | `lots.available: false`, size % of equity |
| 07.09 limits na hone par bhi limiter claim karna | `risk_budget.source: spec_default_pending_07_09`, `risk_limits.available: false` |
| Carry tail ignore | carry-side `crash_tail_present` → ×0.75 haircut |
| Distribution ka tail overclaim | mean/sigma 5 quantile points se; limits mein `tails beyond q10/q90 not captured` |
| Purana / future record use | `as_of` + 7-din freshness gate; stale → `unavailable` |

## Code

| File | Kaam |
|---|---|
| `position_sizing.py` | `SizingSpec`, `distribution_stats`, `edge_for_side`, `kelly_size`, `vol_target_size`, `route_factor`, `abstention_factor`, `carry_context`, `carry_tail_factor`, `lots_for`, `sizing_state` |
| `../../_tools/run_sizing.py` | Captures se `sizing/<instrument>/<date>.json` |
| `../../tests/test_sizing.py` | 49 tests (distribution, edge, kelly/vol, gates, lots, schema, real captures) |

```
python _tools/run_sizing.py --date 2026-12-20
```

## Evidence — 2026-12-24

`python _tools/run_sizing.py --date 2026-12-20`, 1500 bars each, sources through 2026-12-18/19:

```
EURUSD: result no_position
  1w: side short | mean -0.1548% sigma 0.8088% | gross +15.48 − cost 2.0000 = net +13.48 (min 2.50) | stop  95.95 bps
      skill -0.0144 | abstention trade_allowed (0.37) | route off | carry_tail x0.75 | gates: skill_non_positive, route_off, no_validated_strategy
  1m: side short | mean -0.2225% sigma 1.8657% | gross +22.25 − cost 2.0000 = net +20.25 (min 2.50) | stop 227.52 bps
      skill -0.0631 | abstention trade_allowed (0.631) | route off | carry_tail x0.75 | gates: skill_non_positive, route_off, no_validated_strategy
  3m: side long  | mean +0.5855% sigma 2.8722% | gross +58.55 − cost 49.1341 = net +9.42 (min 61.42) | stop 324.48 bps
      skill -0.1527 | abstention no_trade (1.0) | route off | gates: skill_non_positive, abstention_no_trade, gross_edge_below_min_edge, route_off, no_validated_strategy
  cap on every horizon: risk_cap 0.5% | risk_pct 0.0 | notional_pct 0.0 | lots unavailable (no equity)

XAUUSD: result no_position
  1w: side long  | mean +0.2719% sigma 3.8835% | gross +27.19 − cost 10.0954 = net +17.09 (min 12.62) | stop  504.72 bps
      skill +0.0043 | abstention trade_allowed (0.41) | route off | edge PASSES | gates: route_off, no_validated_strategy
  1m: side short | mean -0.4386% sigma 9.0051% | gross +43.86 − cost 1.1312 = net +42.73 (min 1.41) | stop 1274.19 bps
      skill -0.0017 | abstention trade_allowed (0.4) | route off | carry_tail x0.75 | gates: skill_non_positive, route_off, no_validated_strategy
  3m: side long  | mean +2.0957% sigma 12.6111% | gross +209.57 − cost 114.0801 = net +95.49 (min 142.60) | stop 1232.77 bps
      skill +0.0688 | abstention no_trade (1.0) | route off | edge PASSES | gates: abstention_no_trade, route_off, no_validated_strategy
```

Teen baatein is table se seedha nikalti hain.

**Pehli: aaj ka jawab `no_position` hai — aur teen alag wajahein hain, ek nahi.**
(1) 07.04 library khali hai (`33 registered, 0 validated, library_state: empty`) — koi
validated strategy nahi. (2) 07.05 routing ka final `sizing_factor` sab 0 hai (validation
`thin`/`rejected`/`unavailable` — regime cell dekh kar active nahi). (3) Skill: EURUSD
1w/1m/3m sab ≤ 0, XAUUSD 1m −0.0017; aur 3m par 06.10 ka abstention `no_trade` (calibration
error 0.159, effective_n 16.9). `risk_pct: 0.0`, `notional_pct: 0.0` — koi invented number
nahi.

**Doosri: gold 3m distribution asal mein positive hai — magar akele edge kafi nahi.**
XAUUSD 3m ka mean +2.0957% → long gross 209.57 bps, 07.06 round trip 114.08 → net +95.49 bps
(min edge 142.60 bps se upar). 06.09 skill +0.0688 bhi positive hai. Phir bhi record
`no_position` hai: 06.10 3m `no_trade` (calibration_error 0.159, effective_n 16.9 — 3m ka
calibrated band verify nahi hota) aur library mein validated strategy nahi. Distribution ka
positive mean alone size nahi banata — gate steps hain.

**Teesri: gold 1w edge bhi cost ke baad bachta hai magar route aur library block karte hain.**
Gold 1w long gross 27.19 bps, cost 10.10 → net +17.09 bps (min edge 12.62). Skill +0.0043
(barely positive). Magar route `off` (XAUUSD 1w cell −0.0253, strategy `thin`) aur
`no_validated_strategy`. Yani even a passing distribution+skill row is `no_position` today.

**Chauthi: Kelly estimate bara nikalta hai, is liye cap bind hota hai.** EURUSD 1w net 13.48
bps / σ 0.81% → full Kelly f* = 20.6× bankroll, fractional (÷4) bhi 5.15×; vol target risk
118.6% — dono `risk_cap 0.5%` se upar, is liye har horizon par `binding: risk_cap`. Isi liye
`kelly_fraction` ka 1/4 hard cap aur `max_risk_per_trade_pct` dono lagte hain. `1.0%`
vol-target (horizon) bhi ek a priori spec prior hai, tuned nahi.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Account equity, currency notional, order lots | Execution Layer 08 ka kaam — `equity.available: false`, `lots.available: false` |
| Price stop / entry level | Execution Layer 08; yahan sirf `stop_bps` aur `invalidation_return_pct` (forecast band edge) |
| 07.09 risk limits ka binding verdict | `09_risk_limits` scaffolded — spec default risk budget + flag |
| Portfolio-level sizing / correlation / VaR | 07.08 portfolio construction aur 07.09 limits |
| Options-implied distribution | Koi options data nahi |
| 06.08 scenarios se sizing | 06.08 scaffolded |
| Strategy validation / edge discovery | 07.02 / 07.04 ka kaam; yahan sirf gate |

## Status

`implemented` — 49 tests (`tests/test_sizing.py`), jin mein 6 asli captures par
(`TestRealCapture`). `run_sizing.py` dono instruments par real records se chala aur
`sizing/EURUSD/2026-12-20.json` + `sizing/XAUUSD/2026-12-20.json` likhe — dono par
`result: no_position`, `risk_pct: 0.0` (wajahein upar). Synthetic gate-pass tests pin
karte hain: distribution mean se edge, net = gross − round trip, `gross >= min_edge_bps`,
skill ≤ 0 → 0, abstention no_trade → 0, route off → 0, reduced ×0.5, fractional Kelly cap
1/4, vol-target min, risk cap, uncertainty shrink, carry-tail haircut, lots floor rounding,
and stale/future source refusal.
