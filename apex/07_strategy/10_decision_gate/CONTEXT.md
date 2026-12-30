---
title: 07.10 — Decision aur Routing Gate
component: decision_gate
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.10 — Decision aur Routing Gate

## Kaam

Layer 07 ka **final gate**: Layer 06 ke calibrated forecast aur abstention ko strategy
routing, cost, sizing, portfolio aur risk-limit verdict ke saath jod kar ek trade intent —
ya `no_trade` — emit karna. Hard rules deterministic hain: koi rule toota to `no_trade`,
opinion nahi. Yeh Layer 07 ka final output hai; order nahi bhejta aur Layer 08 ke pre-trade
risk ko bypass nahi karta.

## Research basis

| Baat | Kahan se |
|---|---|
| Forecast ek probability hai, trade nahi — calibrated skill random walk se aage na ho to directional edge nahi | `../../06_forecasting/09_calibration/CONTEXT.md` (`skill_vs_random_walk`) |
| Reject option: prediction tab reject karo jab us par bharosa na ho; abstention gate deterministic | `../../06_forecasting/10_abstention/CONTEXT.md` (`abstention.v1`, `any_breach_implies_no_trade`); Chow (1970) |
| Horizons alag: pair-level strict decision ek aggregate hai, har horizon ka apna `decision` hai (1w allow, 3m reject ho sakta hai) — ek horizon ka breach doosre ko nahi block karta | `../../06_forecasting/10_abstention/CONTEXT.md` §2 |
| Validated strategy ke bagair trade nahi | `../04_strategy_library/CONTEXT.md` (`library_state: empty`); `../../07_strategy/CONTEXT.md` non-negotiable #1 |
| Routing off / reduced — strategy kis regime mein chalti hai | `../05_regime_routing/CONTEXT.md` (`sizing_factor`) |
| Cost ke baad net edge hi edge hai | `../06_cost_model/CONTEXT.md` (`round_trip_bps`, `min_edge_bps`) |
| Size forecast distribution se, confidence se nahi; cap 1/4 Kelly | `../07_position_sizing/CONTEXT.md` |
| Portfolio limits aur 09 risk-limit verdict binding hain | `../08_portfolio_construction/CONTEXT.md`; `../09_risk_limits/CONTEXT.md` |
| Intent ek proposal hai — execution, pre-trade risk, fills, equity Layer 08 ka kaam | `../../07_strategy/CONTEXT.md`; `../../CONTEXT.md` |

## Reads

| Input | Path | Halat (2026-12-20/24 captures) |
|---|---|---|
| Forecast + calibration (06.09) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` | **Maujood**; EURUSD skill −0.0144 / −0.0631 / −0.1527, XAUUSD +0.0043 / −0.0017 / +0.0688 |
| Uncertainty + abstention (06.10) | `../../06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` | **Maujood**; pair-level `no_trade` dono, per-horizon 1w/1m `trade_allowed`, 3m `no_trade` dono |
| Regime routing (07.05) | `../05_regime_routing/routing/<instrument>/<date>.json` | **Maujood**; sab strategies `sizing_factor 0.0` (18 EURUSD / 15 XAUUSD, 0 active) |
| Cost model (07.06) | `../06_cost_model/cost/<instrument>/<date>.json` | **Maujood**; EURUSD round-trip 2.0 short / 5.74–49.13 long (spread estimated); XAUUSD 1.13 short / 10.10–114.08 long |
| Position sizing (07.07) | `../07_position_sizing/sizing/<instrument>/<date>.json` | **Maujood**; dono `result: no_position`, `risk_pct 0.0`, `notional_pct 0.0` |
| Portfolio target (07.08) | `../08_portfolio_construction/portfolio/<date>.json` | **Maujood** (2026-12-24); `empty: true`, `status: no_candidates`, `targets: []` |
| Limit verdict (07.09) | `../09_risk_limits/limits/<date>.json` | **Maujood** (2026-12-24) — `verdicts: []` kyunke portfolio khali; target par verdict binding, verdict na ho to fail-closed (`missing_data`) |
| Strategy library (07.04) | `../04_strategy_library/library/index.json` | **Maujood, khali** — `library_state: empty`, 33 registered, 0 validated |

Har source `as_of` par pinned hai; `as_of` se aage ya `max_source_age_days` (7) se purana
source refuse hota hai. Jo record nahi hai woh `unavailable` hai — guess nahi.

## Does

- Per instrument × horizon intent: `action` (`propose` ya `no_trade`), `direction`,
  `horizon`, `size` (`unit`, `notional`, `risk_pct`, `lots`), `entry` (next bar close),
  `invalidation`, `expiry`, `strategy_id`, `evidence` (refs + forecast `p_up` / quantiles /
  skill / cost / sizing / routing / abstention), `rationale`
- `no_trade` reason codes (deterministic; pehla match jeeta, baqi sab `reasons[]` mein):
  `abstention`, `no_validated_strategy`, `route_off`, `no_edge`, `net_edge_below_cost`,
  `limit_blocked`, `missing_data`, `calibration_unavailable`
- Hard rules — koi bhi breach to us horizon par `no_trade`:
  - **abstention**: 06.10 ka per-horizon `decision != trade_allowed` (pair-level strict
    `no_trade` evidence mein `pair_decision` + `pair_strict_no_trade` ke saath record hota
    hai; operative gate per-horizon hai kyunke horizons merge nahi hote — 06.10 §2)
  - **no_edge**: `calibration.skill_vs_random_walk <= 0`
  - **calibration_unavailable**: 06.09 calibration block missing / `available: false` / skill null
  - **no_validated_strategy**: 07.04 library mein is instrument × horizon ka koi `active`
    validated spec nahi (ya `library_state: empty`)
  - **route_off**: 07.05 routing ka is horizon ka max `sizing_factor <= 0`
  - **net_edge_below_cost**: `gross_edge_bps < min_edge_bps` ya `net_edge_bps <= 0`
    (sizing ke edge se; ya sizing ne khud `no_position` kaha)
  - **limit_blocked**: 07.08 portfolio `empty` / is instrument × horizon ka target nahi,
    ya 07.09 verdict `blocked` / target drop
  - **missing_data**: zaroori input (forecast, abstention, routing, cost, sizing, portfolio,
    library index, ya propose ke liye 09 verdict) missing / stale / future
- `propose` sirf tab jab koi bhi breach na ho: size `07.07`/`07.08`/`07.09` ka adjusted
  size hai (portfolio target ka notional, sizing ka `risk_pct`, target ka `lots`), aur
  `strategy_id` validated spec ka hai
- Horizons alag — koi merged decision nahi; top-level `decision` = `propose` agar koi
  horizon propose kare, warna `no_trade`
- Aaj ka expected output: har instrument par `no_trade` (1w/1m `no_validated_strategy`,
  3m `abstention`) — koi validated edge nahi, koi validated strategy nahi, routing off
- Layer 07 yahan khatam — yeh order nahi bhejta, na Layer 08 ke pre-trade risk ko bypass karta hai

## Spec — record schema `apex.decision.intent/v1`

Required keys: `instrument`, `as_of`, `available`, `decision`, `reason`, `reasons`,
`data_through`, `inputs`, `horizons`, `intents`, `gates`, `spec`, `limits`.

| Key | Kya |
|---|---|
| `instrument`, `as_of`, `available`, `decision`, `reason`, `data_through` | header + verdict; `decision` ∈ `propose` \| `no_trade` |
| `reasons[]` | unique breach codes aggregate: `code`, `horizons[]`, `scope`, `rule`, `value`, `threshold`, `detail` |
| `inputs` | per source: `available`, `as_of`, `age_days`, `reason`, plus source-specific summary (forecast pair/regime/data_through/horizons; abstention decision/pair strict; routing strategies; cost estimated; sizing result; portfolio status/empty/targets; risk_limits verdicts; strategy_library library_state/active/registered/validated) |
| `horizons.<1w|1m|3m>` | per-horizon intent: `horizon`, `days`, `action`, `reason`, `reasons[]`, `direction`, `size{unit, notional, risk_pct, notional_pct, lots, lots_available}`, `entry{type, note}`, `invalidation{return_pct, stop_bps, basis}`, `expiry{days, rule}`, `strategy_id`, `evidence{forecast, calibration, cost, edge, sizing, routing, abstention, portfolio, limits}`, `rationale` |
| `intents[]` | sirf `propose` horizon intents (Layer 08 consumer list) — aaj `[]` |
| `gates` | `hard_rules[]`, `reason_priority[]`, `per_horizon` (breach count per horizon), `outcome` (`proposed` / `no_trade`) |
| `spec` | horizons, max_source_age_days, min_skill_vs_random_walk, reason_priority, entry_type, execution_owner |
| `limits` | caveats — forecast probability nahi hai trade; intent order nahi; versions |

Unavailable paths:

| Halat | Result |
|---|---|
| Forecast / abstention record missing ya stale (> 7 din) | `available: false` (agar dono missing), `decision: no_trade`, har horizon `missing_data`; horizons `{}` nahi — teeno keys banti hain |
| Calibration block missing / `available: false` | us horizon par `calibration_unavailable` |
| Routing / cost / sizing / library index / portfolio missing ya stale | us horizon par `missing_data` |
| 07.09 limits record missing jab portfolio target maujood ho | us target par `missing_data` (`limit_verdict_missing`) — fail closed |
| 07.09 verdict `blocked` | `limit_blocked` |
| Library `empty` | `no_validated_strategy` |

## Logic design (step-by-step)

1. **Freshness**: har source `as_of` se 7 din ke andar aur future-dated nahi. Record na ho
   ya stale ho → available false + reason; gates us horizon par fail-closed.
2. **Contexts** (deterministic projections):
   - `forecast_context`: per horizon `skill_vs_random_walk` (brier), `calibration_error`,
     `p_up`, `quantiles_pct`, distribution mean/sigma, `calibration.available`.
   - `abstention_context`: pair-level `decision` + `decision_reasons`, per horizon
     `decision` + `model_uncertainty.score`.
   - `routing_context`: per horizon max `sizing_factor` over matching strategies → route
     `active` (≥ 1.0) / `reduced` (0 < f < 1) / `off` (≤ 0).
   - `cost_context`: per horizon × side `round_trip_bps`, `min_edge_bps`, `estimated`.
   - `sizing_context`: per horizon `decision`, `side`, `risk_pct`, `notional_pct`,
     `stop_bps`, `invalidation_return_pct`, `edge.gross_edge_bps` / `net_edge_bps` /
     `min_edge_bps` / `passes`.
   - `portfolio_context`: status, empty, `targets[]` keyed `(instrument, horizon)`,
     `excluded[]`.
   - `limits_context`: verdicts list + tolerant matcher (`candidate_id` / `target_id` /
     `(instrument, horizon, strategy_id)`); record shape 07.09 ke final schema par pin
     hoga, aaj absent.
   - `library_context`: `library_state`, active specs by `(instrument, horizon)`,
     `validated_ids`, registered total.
3. **Per horizon breaches** (sab evaluate hote hain, sirf pehla nahi):
   - records missing/stale → `missing_data` (scope `input`)
   - calibration block missing → `calibration_unavailable` (scope `calibration`)
   - `skill <= 0` → `no_edge` (scope `calibration`)
   - abstention per-horizon decision != `trade_allowed` → `abstention` (scope `abstention`)
   - active validated spec na ho → `no_validated_strategy` (scope `strategy`)
   - routing max factor <= 0 → `route_off` (scope `routing`)
   - edge: sizing ka `edge.passes` false ya `net_edge_bps <= 0` ya
     `gross_edge_bps < min_edge_bps` ya sizing `decision != position` (aur `no_position`
     wajah edge/size) → `net_edge_below_cost` (scope `edge`)
   - portfolio empty / target nahi / excluded → `limit_blocked` (scope `portfolio`);
     limits verdict `blocked` → `limit_blocked` (scope `limits`); verdict missing jab
     target ho → `missing_data` (scope `limits`)
4. **Reason selection**: `reason` = breach codes mein se pehla jo
   `reason_priority = [abstention, no_validated_strategy, route_off, no_edge,
   net_edge_below_cost, limit_blocked, missing_data, calibration_unavailable]` mein aata
   hai. Koi breach nahi → `propose`.
5. **Intent**:
   - `no_trade`: `direction: null`, size zeros + sizing ka would-be side/stop evidence mein;
     rationale breach list.
   - `propose`: direction = portfolio target ka direction (sizing side se match), size =
     target notional + sizing `risk_pct` / `notional_pct` + target lots, strategy_id =
     target ka validated spec, invalidation = sizing ka `invalidation_return_pct` +
     `stop_bps`, expiry = horizon days, entry = next bar close (Layer 08 execute karega).
6. **Roll-up**: `intents[]` = saare propose blocks; top-level `decision` = `propose` agar
   `intents` khali nahi; `reason` = pehla horizon (1w→1m→3m) ka `reason`; `reasons[]` code
   par aggregate with horizon list; `gates.outcome`.
7. Record validate karke `decision/<instrument>/<date>.json` likho.

**Look-ahead kyun nahi:** koi price history scan nahi, koi fit nahi. Har input record
`<= as_of` pinned hai (06.09 forecast, 06.10 abstention, 07.05 routing, 07.06 cost, 07.07
sizing, 07.08 portfolio, 07.04 library); stale/future refuse hota hai. Gate pure Boolean +
arithmetic hai — deterministic.

## Writes

| Output | Path |
|---|---|
| Trade intent | `decision/<instrument>/<date>.json` |

## Check

```
python _tools/run_decision_gate.py --date 2026-12-24
python -m unittest tests.test_decision_gate
```

- Hard rule override: har `propose` ka evidence chain maujood (validated strategy + net
  edge + routing + abstention + portfolio target + limit verdict)
- `no_trade` reason exact — priority order deterministic
- Layer 06 abstention / skill non-positive → `no_trade` (test pin kare)
- Horizons alag — 1w/1m ka jawab 3m ke breach se nahi badalta

## Failure modes

| Kya | Rok |
|---|---|
| Abstention ignore karke trade dena | deterministic gate; `no_trade` reason `abstention` |
| Zero-skill forecast par "thoda sa" trade | `skill_vs_random_walk <= 0` → `no_edge` |
| Cost ke neeche edge | `net_edge_below_cost` |
| Limit blocked phir bhi propose | limit verdict binding; `limit_blocked`; verdict missing → fail closed |
| Missing data ko ignore karke default | `missing_data` → `no_trade` |
| Horizons merge | alag intent per horizon; pair-level aggregate evidence mein |
| Gate ka Layer 08 ko bypass karna | intent proposal hai; execution Layer 08 mein |
| Portfolio target ko size se upar badhana | size target ka adjusted notional hi rehta hai |

## Code

| File | Kaam |
|---|---|
| `decision_gate.py` | `DecisionSpec`, `distribution_stats`, context builders, `horizon_intent`, `decision_state` |
| `../../_tools/run_decision_gate.py` | Captures se `decision/<instrument>/<date>.json` |
| `../../tests/test_decision_gate.py` | tests (gates, priority, propose path, missing/stale, schema, real captures) |

## Evidence — 2026-12-24

`python _tools/run_decision_gate.py --date 2026-12-24` (sources 2026-12-20 / portfolio 2026-12-24):

```
EURUSD: decision no_trade | reason no_validated_strategy | intents 0 | data_through 2026-12-24
  1w: no_trade | reason no_validated_strategy | skill -0.0144 | abstention trade_allowed (pair no_trade)
      route off x0.0 | edge gross 15.48 net 13.48 min 2.50 passes True
      breaches: no_edge, no_validated_strategy, route_off, limit_blocked
  1m: no_trade | reason no_validated_strategy | skill -0.0631 | abstention trade_allowed (pair no_trade)
      route off x0.0 | edge gross 22.25 net 20.25 min 2.50 passes True
      breaches: no_edge, no_validated_strategy, route_off, limit_blocked
  3m: no_trade | reason abstention | skill -0.1527 | abstention no_trade (pair no_trade)
      route off x0.0 | edge gross 58.55 net 9.42 min 61.42 passes False
      breaches: abstention, no_edge, no_validated_strategy, net_edge_below_cost, route_off, limit_blocked

XAUUSD: decision no_trade | reason no_validated_strategy | intents 0 | data_through 2026-12-24
  1w: no_trade | reason no_validated_strategy | skill +0.0043 | abstention trade_allowed (pair no_trade)
      route off x0.0 | edge gross 27.19 net 17.09 min 12.62 passes True
      breaches: no_validated_strategy, route_off, limit_blocked
  1m: no_trade | reason no_validated_strategy | skill -0.0017 | abstention trade_allowed (pair no_trade)
      route off x0.0 | edge gross 43.86 net 42.73 min 1.41 passes True
      breaches: no_edge, no_validated_strategy, route_off, limit_blocked
  3m: no_trade | reason abstention | skill +0.0688 | abstention no_trade (pair no_trade)
      route off x0.0 | edge gross 209.57 net 95.49 min 142.60 passes True
      breaches: abstention, no_validated_strategy, route_off, limit_blocked
```

- Library: `empty`, 33 registered, 0 validated → `no_validated_strategy` har horizon par
- Portfolio: `empty: true`, `status: no_candidates`, `targets: []` → `limit_blocked` har horizon par
- 07.09 limits: record maujood, `verdicts: []` (portfolio khali) — koi target nahi is liye koi verdict match nahi; binding flag true
- 06.10 pair-level strict `no_trade` dono instruments par (evidence mein `pair_strict_no_trade: true`),
  magar operative per-horizon gate: 1w/1m `trade_allowed`, 3m `no_trade`

Test/verification:

- `python -m unittest tests.test_decision_gate` → **42 tests OK**
- `python -m unittest discover -s tests` → **1596 tests**, sirf 3 pre-existing
  `test_pipeline.TestPipelineComposes` failures (lineage, vintages, timeline) — koi naya nahi
- links check → 300 links / 107 files, all resolve
- paths check → no missing paths in implemented files

## Status

`implemented` — Layer 07 ka final output; aaj dono instruments par `no_trade`.
