---
title: 07.07 — Position Sizing aur Risk Budgeting
component: position_sizing
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.07 — Position Sizing aur Risk Budgeting

## Kaam

Calibrated forecast distribution se **size** nikalna — confidence se nahi. Fractional
Kelly + vol targeting, cost ke baad net edge par; jab skill ya calibration theek na ho to
size **zero**.

## Research basis

| Baat | Kahan se |
|---|---|
| Kelly fraction growth optimal hai magar estimate error par over-bet karta hai — fractional Kelly | Kelly (1956); Vince (1992); MacLean, Thorp & Ziemba (2011) |
| Vol targeting position risk ko equal karta hai | risk framework, research map §2.4; `../../04_rates/06_volatility/CONTEXT.md` |
| Sizing forecast distribution ka kaam hai, call ka nahi | `../../06_forecasting/09_calibration/CONTEXT.md` |

## Reads

| Input | Path |
|---|---|
| Forecast + calibration | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` |
| Uncertainty + abstention | `../../06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` |
| Cost model | `../06_cost_model/cost/<instrument>/<date>.json` |
| Risk limits / policy | `../09_risk_limits/limits/<date>.json` |
| Regime routing | `../05_regime_routing/routing/<instrument>/<date>.json` |
| Instrument intel (lot, contract size) | `../../01_integrity/07_instrument_intel/CONTEXT.md` |

## Does

- Edge input: forecast quantiles / `p_up` se expected move, **minus** `06_cost_model` ka `round_trip_bps`; net edge ≤ 0 → size 0
- Gate: `abstention == no_trade` ya `calibration.skill_vs_random_walk <= 0` ya calibration `unavailable` → size 0, wajah ke saath
- Sizing: fractional Kelly (cap ≤ 1/4 Kelly) aur vol-target dono ka **minimum**; per-trade risk cap `09_risk_limits` se
- Routing ka `reduced` factor size par multiply
- Uncertainty: band width / disagreement zyada ho to size shrinks (scale down, zero nahi jab tak gate pass ho)
- `units` / `lots`: instrument intel ke contract size aur pip value se integer lot rounding (neeche, upar nahi)
- Output: `risk_pct`, `notional`, `lots`, `stop_bps` / invalidation level, `sizing_basis`
- Equity input nahi — size % of risk budget par, absolute currency Layer 08 ke paas

## Writes

| Output | Path |
|---|---|
| Position size | `sizing/<instrument>/<date>.json` |

## Check

- Net edge after cost > 0 hi size > 0
- Max risk per trade limit ke andar
- Fractional Kelly cap respected

## Failure modes

| Kya | Rok |
|---|---|
| Confident forecast par over-sizing | skill ≤ 0 → 0; fractional Kelly cap |
| Cost bhoole hue expected move | net edge = gross − cost |
| Vol change par risk badal jana | vol targeting; `stop_bps` record |
| Abstain hone par bhi size | gate zero kare |
| Fractional lot / contract size ghalat | instrument intel se rounding |
| Regime `reduced` ignore | factor multiply lazmi |

## Status

`scaffolded` — implementation order: 8.
