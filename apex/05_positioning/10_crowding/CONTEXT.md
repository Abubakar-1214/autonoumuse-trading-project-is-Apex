---
title: 05.10 — Expectation and Crowding Intelligence
component: crowding
layer: 05
status: implemented
updated: 2026-12-19
---

# 05.10 — Expectation and Crowding Intelligence

## Kaam

Consensus, public positioning, options skew aur price response ko compare karke crowded narratives aur surprise vulnerability detect karna.

## Reads

| Input | Path |
|---|---|
| Positioning state (COT) | `../01_public_positioning/positioning/<contract>/<date>.json` |
| Realized vol aur jumps | `../../04_rates/06_volatility/vol/<instrument>/<date>.json` |
| Price bars (MT5) | `../../tests/fixtures/mt5_*_d1*.json` |
| Options skew | `../../04_rates/04_options_surface/` (blocked) |
| Events aur consensus | `../../01_integrity/09_event_news/` |

## Does

- Score = **positioning extremity** (0.5) + **vol percentile** (0.3) + **trap** (0.2)
- Lead driver: sab se extreme reliable COT category
- Price response: position jis side hai, price usi taraf gaya ya khilaf (trapped)
- `vulnerability` (naapa hua) aur `timing` (jaan bujh kar `null`) alag fields
- Scenario: squeeze side aur continuation — dono, prediction ke bagair

## Writes

| Output | Path |
|---|---|
| Crowding state | `crowding/<pair>/<date>.json` |

## Check

- Crowded-state calibration
- Drawdown-warning usefulness

## Failure modes

| Kya | Rok |
|---|---|
| Crowded trade ka matlab immediate reversal samajhna | `timing.value = null` + wajah; `scenarios` mein dono side |
| Skew ka intezaar karte rehna | Score skew ke bagair banta hai, aur `limits.no_options` yeh likhta hai |
| Ek hafte ke COT se faisla | Percentile 102 hafte ki history par; `lag_days` saath |
| Trapped aur winning crowding ko ek samajhna | `price.trapped` field alag; dono ka matlab mukhtalif |
| Missing part ko zero samajhna | Jab vol ya trap na ho to weights renormalise hote hain |

## Code

| File | Kaam |
|---|---|
| `crowding.py` | `CrowdingSpec`, `weekly_closes`, `price_change_pct`, `extremity`, `lead_driver`, `trap_score`, `label_for`, `crowding_state` |
| `../../_tools/run_crowding.py` | Positioning + bars + vol se crowding state (`crowding/<pair>/<date>.json`) |

## Evidence — 2026-12-19

```
EURUSD: score 0.66 -> crowded | driver other_reportable p0.01 (short, -9971) | price -7.08% (13w) | vol p0.55
        parts {'positioning': 0.98, 'volatility': 0.552, 'trap': 0.0} | trapped False | squeeze long
XAUUSD: score 0.74 -> crowded | driver commercial p0.97 (short, -190375) | price -16.36% (13w) | vol p0.89
        parts {'positioning': 0.938, 'volatility': 0.889, 'trap': 0.0} | trapped False | squeeze long
```

Dono pairs `crowded` hain magar **wajah mukhtalif hai** — aur yeh farq score ke andar
dikhta hai, sirf label mein nahi:

EURUSD ka score **0.66** hai jismein 0.98 positioning se aata hai magar vol sirf 0.55.
Yani position extreme hai, market chidchida nahi. Gold ka score **0.74** hai jismein
positioning 0.938 **aur** vol 0.889 dono oonche hain — bhara hua bhi, chidchida bhi.

Aur ek cheez jo is record ne saaf ki: dono pairs par **`trapped False`**, kyunke position
short hai aur price gir chuka hai (−7.08% EURUSD, −16.36% gold 13 hafton mein). Yani
crowding **jeetne wali side** par hai, haarne wali par nahi. Iska matlab hai ke
vulnerability trapped longs ka liquidation nahi, balke **squeeze** ka hai — aur isi liye
`squeeze long` likha hua hai. Agar price oopar chala jaye to yeh shorts ek saath band
honge.

Phir bhi `timing.value = null` hai, wajah ke saath: *"crowding se timing nahi nikalti — woh
trigger ki taraf se aati hai"*. Yeh line is component ka pura maqsad hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Options skew aur implied positioning | `04_options_surface` blocked hai; score skew ke bagair bana hai |
| ETF / fund flow crowding | Licensed data nahi |
| Consensus aur surprise vulnerability | Layer 01 ke events abhi sample-level hain |
| Reversal timing | Jaan bujh kar `null` — woh is component ka kaam nahi |

## Status

`implemented` — 24 tests, jin mein 6 asli captures par (`TestRealCapture`). Do tests asli
behaviour pin karte hain: `timing` hamesha withheld rehta hai, aur jab vol ya trap ka
hissa na ho to weights renormalise hote hain (missing ko zero maan lena score ko jhoota
neeche kar deta hai).
