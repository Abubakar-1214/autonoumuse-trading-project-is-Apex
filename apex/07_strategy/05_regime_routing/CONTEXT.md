---
title: 07.05 — Regime aur Horizon Routing
component: regime_routing
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.05 — Regime aur Horizon Routing

## Kaam

Har strategy ko us **regime aur horizon** tak route karna jahan uska edge walk-forward
mein tika. Strategy "hamesha on" nahi hoti — regime badla to applicability badalti hai,
aur change-point par strategy band. Routing **fusion se alag record** hai: fusion batata
hai kaunse signals ek hi baat hain, routing batata hai kis haalat mein kaunsi strategy
chalegi.

Aaj ka saaf jawab: **0 active, 0 reduced, 33 off** — kyunke 07.02 ka koi validation
verdict `validated` nahi, aur strategy-level `by_regime` evidence abhi maujood nahi.
Routing guess nahi karta; jo evidence nahi woh `off` hai.

## Reads

| Input | Path |
|---|---|
| Regime state (06.02) | `../../06_forecasting/02_market_regime/regime/EURUSD/2026-12-20.json`, `../../06_forecasting/02_market_regime/regime/XAUUSD/2026-12-20.json` |
| Change-point report (06.03) | `../../06_forecasting/03_change_point/changepoint/EURUSD/2026-12-20.json`, `../../06_forecasting/03_change_point/changepoint/XAUUSD/2026-12-20.json` |
| Horizon states (06.01) | `../../06_forecasting/01_multi_timeframe/state/EURUSD/2026-12-20.json`, `../../06_forecasting/01_multi_timeframe/state/XAUUSD/2026-12-20.json` |
| Calibration by regime (06.09) | `../../06_forecasting/09_calibration/forecast/EURUSD/2026-12-20.json`, `../../06_forecasting/09_calibration/forecast/XAUUSD/2026-12-20.json` — `by_regime` cells |
| Strategy candidates (07.02 validation) | `../02_research_protocol/validation/<hypothesis_id>/<date>.json` |
| Strategy spec (07.04, scaffolded) | `../04_strategy_library/library/<strategy_id>.json` — jab banega, `by_regime` yahan se bhi aa sakta hai |
| Strategy registry (07.01) | `../01_hypothesis_registry/registry/index.json` — candidate family ka source |

## Research basis — kya data sach mein maujood hai

| Cheez | Halat | Routing mein |
|---|---|---|
| Regime state (06.02) | **Maujood** — EURUSD `trend_stressed`, XAUUSD `range_normal`, 9 labels, `flip_rate` 0.24–0.28 | point-in-time state; `transition_alert` gate |
| Change-point report (06.03) | **Maujood** — EURUSD `historical_break` (active nahi), XAUUSD `no_break` | sirf **active** persistent break gate karta hai |
| Horizon states (06.01) | **Maujood** — 1w/1m/3m/12m labels + `z` | horizon match sirf **flag** — merge nahi |
| Calibration `by_regime` (06.09) | **Maujood** — 9 regime cells × 3 horizons, `min_samples: 30`, n 57–248 | fallback regime evidence (forecast model ka Brier skill) |
| Strategy-level `by_regime` OOS evidence | **Nahi** — 07.02 validation reports mein by_regime breakdown nahi | cell missing → `unknown` → `off`; jab aayega to calibration se prefer hoga |
| Validated strategy | **Nahi** — 0 validated, 8 rejected, 10 thin, 15 unavailable across both instruments | active sirf `validated` par |
| 04 strategy library specs | **Scaffolded** | run tool abhi 07.02 validation records use karta hai |
| Intraday regime / liquidity regime | **Nahi** — daily bars only | routing daily horizon par; limits mein |

**Correction (evidence-based):** calibration cell ka `skill_vs_random_walk` **forecast
model** ka Brier skill hai, strategy ka PnL nahi. Is liye record har cell ka `source`
batata hai (`calibration_by_regime` vs `strategy_by_regime`), aur limits mein saaf likha
hai ke yeh proxy evidence hai. Strategy-level by_regime cell aane par wahi prefer hoga
(`mean_net_pct` par score).

## Spec

**Record schema:** `apex.routing.record/v1` (`_shared/records.py`), required keys:
`instrument`, `as_of`, `available`, `data_through`, `regime`, `regime_context`,
`changepoint`, `horizons`, `strategies`, `summary`, `spec`, `limits`.

**Writes:** `routing/<instrument>/<date>.json` — ek instrument, ek as-of date.

**Strategy entry:** `strategy_id`, `horizon`, `direction`, `rule`, `model_family`,
`validation`, `current_regime`, `regime_applicability` (9 labels → `active | reduced |
off` + `evidence`, `n`, `metric`, `score`, `source`, `sizing_factor`, `reason`),
`gates` (`validation`, `regime`, `changepoint`, `regime_transition`, `horizon`),
`route`, `sizing_factor`, `reasons`.

**Route rules:**
- `active` = validation verdict `validated` **aur** current-regime cell positive;
  `sizing_factor: 1.0`
- `reduced` = otherwise-active par active change-point (model family affected nahi) ya
  `06.02 transition_alert`; `sizing_factor: 0.5` (floor — do baar multiply nahi hota)
- `off` = thin/missing/non-positive cell, non-validated strategy, affected change-point,
  ya regime unavailable; `sizing_factor: 0.0` — gate ke liye `no_trade`
- `unknown` (thin/missing cell) kabhi `active` nahi banta

**Unavailable paths:** regime record missing/unavailable/stale/future →
`available: false`, `reason`, har strategy `off` + `regime_unavailable`. Change-point
record unavailable → otherwise-active strategy `reduced` (`changepoint_unavailable`,
conservative). Horizon state unavailable/missing → gate `available: false`, route
nahi badalti. Calibration cell missing → cell `off` + `evidence: missing`.

## Logic design (step-by-step)

1. **Source freshness** — har source ka `as_of` `day` ke muqable `0 ≤ age ≤ 7`
   (`max_source_age_days`). Stale/future source unavailable; validation record stale
   ho to strategy `validation_stale` → `off`.
2. **Regime view** — `regime` label, `trend`, `vol_regime`, `transitions.transition_alert`,
   `last_change_bars_ago`, `flip_rate`, `spells` (06.02 online state).
3. **Change-point view** — `break_state`, `active_breaks`, `affected_models`
   (06.03 active = persistent + recent break).
4. **Horizon view** — per-horizon `label`, `z`, `return_pct`, `vol_ann_pct`; states
   alag rakhe jate hain, koi merged overall trend nahi.
5. **Calibration cells** — per horizon `by_regime.cells` + `min_samples` (06.09).
6. **Strategy normalization** — validation record se `horizon`, `direction`, `rule`,
   `verdict`, optional `by_regime`. `model_family`: `momentum_persistence`,
   `trend_continuation`, `reversal` → `trend_momentum`; warna rule ka naam.
7. **Regime applicability map** — 9 labels ke liye:
   - strategy-level cell (agar hai) → score `mean_net_pct` (ya `skill_vs_random_walk`)
   - warna calibration cell → score `skill_vs_random_walk`
   - `n < min_samples` (30) ya `thin` ya n missing → `off`, evidence `thin`
   - score `> 0` → `active`; score `≤ 0` → `off`, evidence `non_positive`
   - cell ka explicit `route` (`reduced`/`off`/`active`) ho to wahi, sizing factor ke saath
8. **Validation gate** — verdict `validated` ke bagair active nahi; `unavailable` →
   `strategy_unavailable`, `rejected`/`thin` → `strategy_not_validated:<verdict>`.
9. **Change-point gate** — active break:
   - model family `affected_models` mein → `off` (`changepoint_affected`)
   - warna → `reduced` (`changepoint_active`)
   - report unavailable → `reduced` (`changepoint_unavailable`)
   - historical/no break → kuch nahi
10. **Transition gate** — `06.02 transition_alert` true → `reduced`
    (`regime_transition_alert`).
11. **Horizon match** — directional strategy (`up`/`down`) vs horizon state label:
    opposite → `conflict: true, aligned: false` (**flag only**, route nahi badalti);
    `flat` → `aligned: null`; `two_sided` → conflict nahi.
12. **Summary** — active/reduced/off counts, `by_reason`, `by_horizon`, all map-cell
    counts, current evidence sources, horizon conflicts.

**Look-ahead kyun nahi:** har source record apni `as_of` ke saath pin hai; run tool
`date ≤ as_of` latest dated file uthata hai, aur state stale/future source refuse karta
hai. Regime state 06.02 se already online hai, change-point 06.03 se online, horizon
states 06.01 se window-end `as_of` par. Koi parameter fit nahi hota; output deterministic.

## Does

- Har strategy ka `regime_applicability` map (9 labels): `active | reduced | off`, OOS
  evidence cell ke saath; thin/missing cell → `unknown` → `off`
- Live routing: aaj ke regime par kaunsi strategies chalengi — `routing/<instrument>/<date>.json`
- Validation verdict gate — active sirf `validated` strategy
- Change-point gate — affected model family `off`, warna `reduced`
- Regime transition alert → `reduced`
- Horizon match — strategy direction vs 06.01 horizon label; conflict sirf flag
- `reduced` sizing factor output field (0.5) jo `07_position_sizing` use karegi
- `off` ka matlab trade nahi — gate ke liye `no_trade`

## Writes

| Output | Path |
|---|---|
| Routing record | `routing/EURUSD/2026-12-20.json`, `routing/XAUUSD/2026-12-20.json` |

## Check

- Har `active` strategy ka regime evidence maujood aur validation `validated`
- Thin cell → `off` (koi guess nahi)
- Active change-point par routing badalti hai (`off` affected family, warna `reduced`)
- `reduced` factor 0.5 output field mein; `off` factor 0.0
- Horizon conflict flag hota hai, horizons merge nahi hote

```
python _tools/run_routing.py --date 2026-12-20
python -m unittest tests.test_regime_routing
```

## Failure modes

| Kya | Rok |
|---|---|
| Strategy ko universal samajhna | `regime_applicability` lazmi field (9 labels) |
| Thin regime cell par strategy on | `n < min_samples` ya thin → `off` + evidence `thin` |
| Regime ko baad mein label karna | sirf point-in-time regime (`06.02`); source `as_of` freshness gate |
| Change-point ke waqt purani strategy chalna | active break → affected family `off`, warna `reduced` |
| Change-point record na hone par andha active | missing report → `reduced` (`changepoint_unavailable`) |
| Reduced factor chhup jaye | `reduced` ka `sizing_factor: 0.5` output field |
| Non-validated strategy ko active karna | validation gate: `validated` ke bagair `off` |
| Calibration skill ko strategy edge samajhna | cell `source` field + limits: 06.09 forecast model skill proxy hai |
| Horizon merge | states alag, conflict `gates.horizon` mein flag; koi overall trend nahi |
| Strategy-level evidence na hone par guess | missing cell → `off`, evidence `missing` |
| Stale/future source se aaj route karna | `max_source_age_days` 7; stale/future refuse |

## Code

| File | Kaam |
|---|---|
| `regime_routing.py` | `RoutingSpec`, `normalise_strategy`, `regime_applicability_map`, `horizon_match`, `route_strategy`, `routing_state` |
| `../../_tools/run_routing.py` | 06.02/06.03/06.01/06.09 + 07.02 validation records se `routing/<instrument>/<date>.json` |
| `../../tests/test_regime_routing.py` | 32 tests (evidence cells, gates, horizon flag, as-of, schema, real captures) |

## Evidence — 2026-12-24

```
EURUSD: regime trend_stressed (transition_alert True, last change 1 bar ago)
  changepoint: historical_break (active False, affected_models [])
  horizon states: 1w:flat, 1m:down, 3m:down, 12m:down | conflicts []
  strategies 18: active 0 | reduced 0 | off 18 | horizon conflicts 1
  by_reason: strategy_unavailable 9, strategy_not_validated:rejected 4, strategy_not_validated:thin 5
  regime map cells: active 6, reduced 0, off 156
  current cells (calibration_by_regime): 1w n=67 score -0.0069 | 1m n=59 score -0.1112 | 3m n=57 score -0.1424

XAUUSD: regime range_normal (transition_alert False, last change 12 bars ago)
  changepoint: no_break (active False, affected_models [])
  horizon states: 1w:flat, 1m:flat, 3m:down, 12m:down | conflicts []
  strategies 15: active 0 | reduced 0 | off 15 | horizon conflicts 0
  by_reason: strategy_unavailable 6, strategy_not_validated:rejected 4, strategy_not_validated:thin 5
  regime map cells: active 66, reduced 0, off 69
  current cells (calibration_by_regime): 1w n=198 score -0.0253 | 1m n=196 score -0.0585 | 3m n=171 score +0.0231
```

Teen baatein is output se seedha nikalti hain.

**Pehli: aaj koi strategy active nahi.** 33 mein se 0 active, 0 reduced, 33 off — kyunke
07.02 mein 0 `validated` (8 rejected, 10 thin, 15 unavailable) aur strategy-level
`by_regime` evidence maujood nahi. Routing ka jawab policy se aata hai, data ki kami ko
chhupata nahi: `by_reason` har strategy ki wajah deta hai.

**Doosri: gold 3m ka current regime cell positive hai magar strategy thin hai.**
XAUUSD `range_normal` × 3m calibration cell: n=171, skill **+0.0231** (map mein active),
lekin strategy verdict `thin` hai — is liye route `off` (`strategy_not_validated:thin`).
Yahi do alag gates ka farq hai: regime evidence aur strategy evidence dono chahiye.

**Teesri: EURUSD par ek horizon conflict flag hua.** `eurusd_3m_uncovered_interest_parity_up`
ki direction `up` hai jabke 06.01 ka 3m state `down` (z −1.91). Conflict flag hua
(`horizon_conflicts: 1`) magar horizons merge nahi kiye aur route waise hi `off`
(strategy unavailable) hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Signal fusion / redundancy | `03_signal_fusion` ka kaam — routing alag record hai |
| Trade direction / entry | Routing sirf applicability batata hai; direction `06.04`/`06.09` |
| Strategy-specific OOS by_regime evidence | 07.02 mein abhi nahi; record proxy source ke saath chalta hai |
| Intraday regime routing | Regime daily bars par; M1 capture thin |
| Position size / notional | `reduced` sirf factor 0.5 deta hai; sizing `07.07` |
| Regime probability / forecast | State routing hai; probability `06.09` |
| Automatic regime-switch trading | `flip_rate` 0.24–0.28; routing gated hai, roz switch nahi |

## Status

`implemented` — 32 tests, jin mein 5 asli captures par (`TestRealCapture`); `run_routing.py`
dono instruments par real records se chala aur `routing/<instrument>/2026-12-20.json` likhe.
Tests pin karte hain: thin/missing cell → `off`, active sirf `validated` + positive cell,
active change-point affected family ko `off` aur baqi ko `reduced`, missing change-point
conservative reduce, transition alert reduce, horizon conflict flag-only, stale/future
source refuse, aur aaj ke real records par 0 active / 33 off.
