---
title: 03.10 — Long-Run Valuation Intelligence
component: valuation
layer: 03
status: implemented
updated: 2026-12-18
---

# 03.10 — Long-Run Valuation Intelligence

## Kaam

PPP, real effective exchange rate, productivity aur model-based ranges se long-horizon valuation — aur gap ko entry signal na banana.

## Reads

| Input | Path |
|---|---|
| Price levels / REER (ECB SDMX) | `../../00_acquisition/04_raw_landing/objects/ecb/` |
| Macro state | `../01_macro_state/` |

## Does

- Valuation range, na ke point fair value
- Horizon alag rakhna: valuation mahina/chand saal ka sawaal hai, entry ka nahi
- Model disagreement aur uncertainty ko explicit rakhna

## Writes

| Output | Path |
|---|---|
| Valuation range | `valuation/<pair>/<date>.json` |

## Check

- Long-horizon explanatory power
- Range calibration

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Code

| File | Kaam |
|---|---|
| `valuation.py` | `ValuationSpec`, `align`, `relative_ppp`, `long_run_mean`, `verdict`, `run` |
| `../../_tools/run_valuation.py` | ECB FX + HICP index + FRED CPI se range (`valuation/<pair>/<date>.json`) |

```
python _tools/run_valuation.py --pair EURUSD --date 2026-12-19
```

## Status

`implemented` — **asli data par** (120 monthly obs, 2016-01 … 2025-12):

```
relative_ppp     actual 1.17087   fair value 1.00503   gap +16.50%
long_run_mean    actual 1.17087   120m mean           gap  +4.41%

verdict:  rich   (avg +10.46%, range [+4.41, +16.50], models agree)
horizon:  1-3 years  —  not_an_entry_signal: true
stale:    valuation month 2025-12 = 353 din purana
```

### Do models, aur dono ka apna sawaal

| Model | Sawal |
|---|---|
| `relative_ppp` | kya exchange rate relative prices ke saath chalta raha |
| `long_run_mean` | kya yeh apni hi multi-year range mein mehnga hai |

Dono positive hain, is liye verdict `rich` hai — magar **size par woh bilkul nahi milte**
(16.5% vs 4.4%). Ek "fair value" number deta to yeh farq chhup jata. Test isi farq ko pin
karta hai: `abs(ppp - mean) > 5` hona lazmi hai.

Aur agar models ulte hote, `models_agree: false` aur `gap_range_pct` dono report hote —
average se agreement banai nahi jati.

### Horizon: 16% gap ka matlab "kal long karo" nahi

`horizon_years: [1, 3]` aur `not_an_entry_signal: true` **structurally** har record mein
hain, prose mein nahi. Research ka control exactly yeh tha: *"valuation gap ko short-term
entry signal banana"*. 16% rich ek statement hai ke agle ek se teen saal mein EURUSD ke
liye headwind hai — yeh nahi ke agle hafte kya hoga.

Valuation month **2025-12** ka hai (353 din purana). Ek 1-3 saal ke statement ke liye yeh
tolerable hai, entry decision ke liye nahi — aur record yahi kehta hai, chhupata nahi.

### Haddein jo har report ke saath hain

| Hadd | Kyun |
|---|---|
| Consumer prices, tradeable goods nahi | traded goods ka convergence bohat tez hai |
| Rate differentials ignore | real rates currency ko saalon PPP se door rakh sakte hain |
| Base month ek choice hai | doosra base, doosri fair value |
| Horizon 1-3 saal | timing ka sawaal is layer mein hai hi nahi |
