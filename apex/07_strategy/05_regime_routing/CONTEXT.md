---
title: 07.05 — Regime aur Horizon Routing
component: regime_routing
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.05 — Regime aur Horizon Routing

## Kaam

Har strategy ko us **regime aur horizon** tak route karna jahan uska edge walk-forward
mein tika. Strategy "hamesha on" nahi hoti — regime badla to applicability badalti hai,
aur change-point par strategy band.

## Reads

| Input | Path |
|---|---|
| Strategy spec | `../04_strategy_library/library/<strategy_id>.json` |
| Regime state | `../../06_forecasting/02_market_regime/regime/<pair>/<date>.json` |
| Change-point report | `../../06_forecasting/03_change_point/changepoint/<instrument>/<date>.json` |
| Calibration by regime | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` — `by_regime` |
| Horizon states | `../../06_forecasting/01_multi_timeframe/state/<pair>/<date>.json` |

## Does

- Har strategy ka `regime_applicability` map: `regime → active | reduced | off`, OOS `by_regime` evidence se
- Cell mein `n < min_samples` ho ya `thin` ho → `unknown` → `off` (assume nahi karta)
- Change-point alert chal raha ho (recent structural break) → strategy `reduced` ya `off`, wajah `changepoint` ke saath
- Live routing: aaj ke regime par kaunsi active strategies chalengi — `routing/<instrument>/<date>.json`
- Horizon match: strategy ka horizon current horizon state ke khilaf na ho; conflict ho to flag (merge nahi)
- `reduced`: sizing factor < 1 (e.g., 0.5) jo `07_position_sizing` use karegi
- `off` ka matlab trade nahi — gate ke liye `no_trade`

## Writes

| Output | Path |
|---|---|
| Routing record | `routing/<instrument>/<date>.json` |

## Check

- Har `active` strategy ka regime evidence maujood
- Thin cell → `off` (koi guess nahi)
- Change-point par routing badalti hai

## Failure modes

| Kya | Rok |
|---|---|
| Strategy ko universal samajhna | regime applicability lazmi field |
| Thin regime cell par strategy on | `unknown` → `off` |
| Regime ko baad mein label karna | sirf point-in-time regime (`06.02`) |
| Change-point ke waqt purani strategy chalna | changepoint flag → `reduced`/`off` |
| Reduced factor chhup jaye | `reduced` ka sizing factor output field |

## Status

`scaffolded` — implementation order: 6.
