---
title: 02.08 — Market Impact Intelligence
component: market_impact
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.08 — Market Impact Intelligence

## Kaam

Order size, urgency, volatility, liquidity aur venue ke mutabiq execution se expected price movement estimate karna.

## Reads

| Input | Path |
|---|---|
| Fill history | `fills/<broker>.jsonl` |
| Spread state | `../05_spread_state/spread/<instrument>/<date>.jsonl` |
| Volatility | `../../01_integrity/context/<instrument-id>/<date>.json` |

## Does

- Impact curve: size bucket ke hisaab se expected slippage
- Expected implementation shortfall
- Size buckets — chhote order ka impact bare order par extrapolate nahi hota

## Writes

| Output | Path |
|---|---|
| Impact curve | `curves/<instrument>.json` |

## Check

- Impact forecast error
- Realized shortfall vs model

## Failure modes

| Kya | Rok |
|---|---|
| Small historical orders se large-order impact extrapolate karna | Size buckets + conservative bounds |
| Sirf apne fills se seekh kar market ka impact samajhna | Live-vs-model monitoring |

## Code

| File | Kaam |
|---|---|
| `impact.py` | `ImpactSpec`, `calibrate`, `kyle_lambda`, `curve`, `spread_crossover`, `run` |
| `../../_tools/run_impact.py` | Bars se impact curve (`curves/<instrument>.json`) |

```
python _tools/run_impact.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json
```

Model: **square-root law**, aur `Y` data se fit hota hai, assume nahi:

```
impact_bps = Y * sigma_bps * sqrt(participation)
```

## Status

`implemented` — **asli 200 gold bars par calibrated** (2026-12-18, 199 bars):

```
Y:            0.617   (band 0.359 .. 1.030)
sigma_bps:    4.72    per bar (M1)
typical vol:  264 ticks (median bar)

participation   impact    band
      0.1%      0.09 bps  0.05 .. 0.15
      1.0%      0.29 bps  0.17 .. 0.49
      5.0%      0.65 bps  0.38 .. 1.09
     10.0%      0.92 bps  0.54 .. 1.54
    100.0%      2.91 bps  1.70 .. 4.86

Kyle lambda:  11.5 bps per 1000 ticks signed (R^2 0.68, 198 samples)
```

### Sab se kaam ki line: spread crossover

Jab tak aapka order median bar ke volume ka **3.56%** se chhota hai, aapki asli cost
**spread** hai (0.549 bps). Us se bara order ho to apna hi impact cost ban jata hai —
100% participation par 2.91 bps, yani spread ka paanch guna.

Yeh woh number hai jo batata hai ke strategy ko kitna bara trade karna chahiye, aur
kahan usko todkar execute karna lazmi ho jata hai. Iske bagair position sizing andha
hota hai: 1 bps ka edge wali strategy 5% participation par apna poora edge impact ko
de deti hai.

### Jo yeh curve jaan bujh kar nahi deta

Contract fills maangta hai, aur **abhi koi trade nahi hui**. Toh curve fills par nahi,
bar volume par calibrated hai (`calibration_source: bar_volume_proxy`) — yani yeh ek
**prior** hai, realized truth nahi. Har report ke `limits` mein likha hai:

- `lots_to_participation: not identifiable without an average trade size` — lots ko
  ticks mein badalne ka koi imandaron tareeqa nahi hai. Jo number bana kar dete, woh
  na hone se bura hota.
- `permanent_vs_temporary: not identifiable from bars`
- `own_fills: none yet; forecast error unmeasured until the first trade`

Pehli asli trade ke baad yeh curve fills par recalibrate hoga, aur phir forecasting
error ka naapna mumkin hoga (contract ka Check).
