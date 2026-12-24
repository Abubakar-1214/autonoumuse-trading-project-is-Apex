---
title: 02.09 — Adverse Selection Intelligence
component: adverse_selection
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.09 — Adverse Selection Intelligence

## Kaam

Estimate karna ke fill milne ke baad price against move hone ka risk kitna hai — quote toxicity.

## Reads

| Input | Path |
|---|---|
| Post-fill prices | `../../01_integrity/03_time_alignment/timeline/<date>.jsonl` |
| Order flow | `../02_order_flow/flow/<instrument>/<date>.jsonl` |
| Volatility context | `../../01_integrity/context/<instrument-id>/<date>.json` |

## Does

- Post-fill markout: fill ke baad 1s / 10s / 60s par price kahan gaya
- Toxicity score per venue aur per session
- Matched benchmark — usi volatility regime ka normal move

## Writes

| Output | Path |
|---|---|
| Toxicity score | `scores/<date>.jsonl` |

## Check

- Post-fill markout distribution
- Score calibration

## Failure modes

| Kya | Rok |
|---|---|
| Normal volatility ko toxicity samajhna | Matched benchmarks, context-conditioned analysis |
| Markout ko sirf apne favourable fills par dekhna | Sample bias check |

## Code

| File | Kaam |
|---|---|
| `adverse.py` | `MarkoutSpec`, `fills_from_bars`, `markouts`, `summarise`, `sample_bias`, `run` |
| `../../_tools/run_adverse.py` | Bars se markout + toxicity scores (`scores/<date>.jsonl`) |

```
python _tools/run_adverse.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json
```

## Status

`implemented` — **asli 200 gold bars par chala hua** (2026-12-18):

| Horizon | Fills | Raw markout | Benchmark | Excess | Excess (sigma) | Adverse share | Verdict |
|---|---|---|---|---|---|---|---|
| 1 bar | 199 | -0.84 bps | -0.26 bps | -0.58 bps | -0.19 | 61.3% | `neutral` |
| 5 bars | 195 | -0.97 bps | -1.21 bps | +0.24 bps | +0.04 | 51.8% | `benign` |
| 15 bars | 185 | -1.17 bps | -4.61 bps | +3.44 bps | +0.38 | 54.6% | `benign` |

**Overall: `neutral`.** Sample: coverage 1.0 (har bar par ek fill), 101 buy / 99 sell.

### Yeh table kyun zaroori hai — raw markout jhoot bolta hai

Dekho 15-bar line: raw markout **negative** hai (-1.17 bps). Usi din har direction
ka normal move **-4.61 bps** tha — yani market gir raha tha aur short side ko free
mein paisa mil raha tha. Us hisaab se maker ne benchmark se **+3.44 bps behtar** kiya.

Agar module sirf raw number dekhta, to woh is din ko "toxic" kehta aur trading rok
deta — jab ke asal mein us din flow ka side sahi tha. Research ne yahi likha tha:
*"normal volatility ko toxicity samajhna"*. Isliye verdict **excess par chalta hai**,
aur excess apni hi horizon volatility ke units mein hai, basis points mein nahi.

### Do haddein jo har score ke saath likhi hui hain

`fill_source: quote_cross_proxy` — **asli fills nahi hain.** Fill ka andaza yeh hai ke
har bar par aggressor quote cross karta hai aur aadha spread deta hai. Yeh proxy
structurally pessimistic hai: aggressor bar ke close ki position se padha jata hai,
is liye symmetric market mein woh hamesha bure sire par cross karta hua mana jata hai.
Asli fills aane par is module ka *input* badlega, uska maths nahi.

`resolution: M1` — contract 1s / 10s / 60s markouts maangta hai. Ek minute ke bars se
sab se chhoti imandaron horizon **ek minute** hai. Sub-minute markout ke liye
`01_integrity/01_market_ingest` ka tick path chahiye (`COPY_TICKS_ALL`), jo abhi
proven nahi hai.

### Sample bias guard

Jo fills apne faide mein hain unhi ko ginna sab se aam ghalti hai. `sample_bias()`
har score ke saath coverage, buy/sell count aur selection ka tareeqa likhta hai:
*every bar with a non-zero aggressor proxy, unconditioned on outcome*.
