---
title: 02.04 — Dealer Inventory and Balance-Sheet Intelligence
component: dealer_inventory
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.04 — Dealer Inventory and Balance-Sheet Intelligence

## Kaam

Dealer inventory, risk warehousing aur balance-sheet constraints ke **mumkin** effects samajhna. Yeh inference hai, observation nahi.

## Reads

| Input | Path |
|---|---|
| Spread behaviour | `../05_spread_state/spread/<instrument>/<date>.jsonl` |
| Quote behaviour | `../../01_integrity/03_time_alignment/timeline/<date>.jsonl` |
| Funding conditions | `../../01_integrity/context/<instrument-id>/<date>.json` |

## Does

- Inventory-pressure hypothesis: spread widening + one-sided quotes = possible inventory skew
- Stress indicators: jab dealers risk kam karte hain
- Alternative explanations lazmi — month-end, event risk, ya funding

## Writes

| Output | Path |
|---|---|
| Inventory pressure | `pressure/<date>.jsonl` |

## Check

- Hypothesis calibration stress events par
- Kya hypothesis ne kuch naya bataya, ya sirf spread ko dohra diya

## Failure modes

| Kya | Rok |
|---|---|
| Opaque dealer positions ko directly observe karne ka daawa | `inferred` label; alternative explanations |
| Spread widening ko hamesha inventory samajhna | Event calendar aur session se cross-check |

## Code

| File | Kaam |
|---|---|
| `inventory.py` | `PressureSpec`, `window_stats`, `absorption`, `alternatives`, `redundancy`, `run` |
| `../../_tools/run_inventory.py` | Bars se pressure records (`pressure/<date>.jsonl`) |

```
python _tools/run_inventory.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json
```

Model (inference, observation nahi):

```
expected_move = lambda * signed_ticks           (flow ko itna hilana chahiye tha)
absorbed      = (expected - actual) / lambda   (kisi ne doosri side le li)
```

## Status

`implemented` — **asli 200 gold bars par chala hua** (2026-12-18, 14 windows):

```
lambda:            11.52 bps / 1000 signed ticks  (R^2 0.68, impact module se wahi)
cumulative absorb: +7,468 ticks
band (95%):        +/- 8,589 ticks
distinguishable:   false   <-- estimate apne hi band se chhota hai
skew direction:    absorbed_buying
labels:            3 insufficient | 6 volatility | 3 session | 2 unexplained
redundancy:        not measurable (spread din bhar 200 points par constant raha)
```

### Pehla jawab: "is sample par koi inventory skew padhi nahi ja sakti"

Yeh component ki nakami nahi, uska sahi jawab hai. +7,468 ticks ka estimate hai,
magar uska apna error band +/-8,589 ticks hai — yani estimate band ke andar hai aur
zero se distinguish nahi hoti. Jo system isko "dealers ne buying absorb ki" keh kar
trade karta, woh apne hi error bar par trade kar raha hota.

Isliye report mein `distinguishable_from_zero: false` aur headline lazmi hai. Baqi
numbers (direction, cumulative, per-window absorbed) reports mein hain — magar bina
significance ke, aur wahi baat har record ke saath.

### Alternative explanations lazmi hain, optional nahi

Har window ke saath woh sab kuch likha jata hai jo bina kisi inventory ke usi quote
ko paida kar sakta tha:

| Explanation | Kab |
|---|---|
| `month_end` | month ke aakhri 3 business days — rebalancing aur balance-sheet flows |
| `session_open` | asli session open ke pehle 30 minute (13:00 UTC = NY open; 14:40 nahi) |
| `volatility_regime` | window ka move per-bar sigma ke 2x se zyada |
| `scheduled_event` | events list di jaye to +/-60 minute |
| `weak_impact_fit` | lambda R^2 < 0.1 — yani absorption identify hi nahi hoti |

Session-open detection ghalti se hour-based thi (13 aur 14 dono flag ho rahe the), jis
se 14 mein se 8 windows "samjhaye ja chuke" ban jate the. Ab woh asli session open
instant ke against 30-minute tolerance par chalta hai — is liye 3 windows flag hote hain,
14 nahi.

### Redundancy check — kya isne kuch naya bataya?

Contract ka Check: *"kya hypothesis ne kuch naya bataya, ya sirf spread ko dohra diya?"*
`redundancy()` pressure score aur spread multiple ka correlation nikalta hai; 0.8 se
zyada par `redundant_with_spread: true`. Aaj spread din bhar constant tha (200 points),
is liye correlation **measure hi nahi ho sakta** — aur report wahi kehta hai, bajaye
fake number dene ke.

### Jo yeh component daawa nahi karta

- Kisi dealer ki position dekhna
- Kisi desk ya venue ko naam dena
- Yeh sabit karna ke spread widening ki wajah inventory hi thi
